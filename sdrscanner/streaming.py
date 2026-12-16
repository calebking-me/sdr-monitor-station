"""Audio streaming (#35): send what the scanner hears to the network.

    udp       raw 16-bit little-endian mono PCM datagrams (20 ms each) - easy to play
              with e.g. `ffplay -f s16le -ar 16000 -ac 1 udp://0.0.0.0:7355`
    rtp       RTP with L16 payload (RFC 3551: big-endian), dynamic payload type 96
    icecast   an Ogg Opus / Vorbis stream PUT to an Icecast 2.4+ mount point

Each streamer runs on its own thread with a bounded queue: the DSP thread hands
it audio and never waits; if the network is slow, the oldest audio is dropped.
Destinations come from the per-user preferences, never from profiles.
"""

from __future__ import annotations

import base64
import queue
import random
import socket
import struct
import threading
import time
from collections import deque
from typing import Callable, Optional

import numpy as np

from .prefs import StreamConfig

RATE = 48_000
PACKET_S = 0.02
QUEUE_BLOCKS = 200
RECONNECT_S = 5.0
SIDE_MAX = RATE                 # an extra receiver's audio kept for mixing in (1 s)


def _decimate(x: np.ndarray, rate: int) -> np.ndarray:
    # The audio is already band-limited to 3 kHz by the voice filter, so plain decimation is clean.
    step = max(1, RATE // rate)
    return x[::step]


class _SocketWriter:
    """File-like sink for libsndfile's virtual IO: sequential writes go to the socket.

    libsndfile calls write() from C, where a Python exception can't propagate (it would be
    swallowed and the encoder would carry on into a dead socket). So a failed send is
    remembered in `broken` instead, and the encoding loop checks it and reconnects.
    """

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.pos = 0
        self.broken: Optional[OSError] = None

    def _send(self, data: bytes) -> None:
        if self.broken is not None:
            return
        try:
            self.sock.sendall(data)
        except OSError as e:
            self.broken = e

    def write(self, data) -> int:
        self._send(bytes(data))
        self.pos += len(data)
        return len(data)

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        target = offset if whence == 0 else self.pos + offset if whence == 1 else self.pos
        if target != self.pos:
            raise OSError("a network stream can't seek")
        return self.pos

    def read(self, n: int = -1) -> bytes:
        return b""

    def flush(self) -> None:
        pass


class AudioStreamer:
    def __init__(self, cfg: StreamConfig, message: Callable[[str], None] = lambda t: None):
        self.cfg = cfg
        self.message = message
        self.q: queue.Queue = queue.Queue(maxsize=QUEUE_BLOCKS)
        self.sent = 0
        self.dropped = 0
        self.error = ""
        self._stop = threading.Event()
        self._side: dict[str, deque] = {}             # extra receivers' audio waiting to be mixed in
        self._side_n: dict[str, int] = {}
        self._side_lock = threading.Lock()
        self._t = threading.Thread(target=self._run, name=f"stream-{cfg.kind}", daemon=True)
        self._t.start()

    def wants(self, channel_id: str) -> bool:
        return not self.cfg.channels or channel_id in self.cfg.channels

    def push(self, mono48k: np.ndarray, source: Optional[str] = None) -> None:
        """Audio at 48 kHz from a DSP thread (never blocks).

        The main receiver's audio (source None) sets the pace of the stream; an extra receiver's (source =
        its name) waits here and is mixed into the main receiver's next blocks, so the stream carries the
        channels of every dongle.
        """
        x = np.asarray(mono48k, dtype=np.float32)
        if source is not None:
            with self._side_lock:
                q = self._side.setdefault(source, deque())
                q.append(x)
                n = self._side_n.get(source, 0) + len(x)
                while n > SIDE_MAX and q:               # the main receiver isn't taking it: keep the latest
                    n -= len(q.popleft())
                self._side_n[source] = n
            return
        if self._side:
            with self._side_lock:
                for src, q in self._side.items():
                    if not q:
                        continue
                    if x is mono48k or not x.flags.writeable:
                        x = x.copy()
                    got = 0
                    while got < len(x) and q:
                        a = q[0]
                        k = min(len(x) - got, len(a))
                        x[got:got + k] += a[:k]
                        got += k
                        if k == len(a):
                            q.popleft()
                        else:
                            q[0] = a[k:]
                    self._side_n[src] = max(0, self._side_n.get(src, 0) - got)
            x = np.clip(x, -1.0, 1.0)
        try:
            self.q.put_nowait(x)
        except queue.Full:
            self.dropped += 1
            try:
                self.q.get_nowait()
                self.q.put_nowait(x)
            except (queue.Empty, queue.Full):
                pass

    def stop(self) -> None:
        self._stop.set()
        self._t.join(timeout=3)

    # ------------------------------------------------------------------ worker
    def _blocks(self):
        while not self._stop.is_set():
            try:
                yield self.q.get(timeout=0.2)
            except queue.Empty:
                continue

    def _run(self) -> None:
        try:
            if self.cfg.kind in ("udp", "rtp"):
                self._run_udp()
            else:
                while not self._stop.is_set():
                    try:
                        self._run_icecast()
                    except (OSError, RuntimeError) as e:
                        self.error = str(e)
                        self.message(f"Stream {self.cfg.name}: {e}; retrying in {RECONNECT_S:.0f} s")
                        self._stop.wait(RECONNECT_S)
        except Exception as e:                       # never take the program down
            self.error = f"{type(e).__name__}: {e}"
            self.message(f"Stream {self.cfg.name} stopped: {self.error}")

    def _run_udp(self) -> None:
        cfg = self.cfg
        try:
            info = socket.getaddrinfo(cfg.host, cfg.port, type=socket.SOCK_DGRAM)[0]
        except OSError as e:
            self.error = f"cannot resolve {cfg.host}: {e}"
            self.message(f"Stream {cfg.name}: {self.error}")
            return
        sock = socket.socket(info[0], socket.SOCK_DGRAM)
        per = int(cfg.rate * PACKET_S)
        buf = np.zeros(0, dtype=np.float32)
        seq, ts, ssrc = random.randrange(65536), random.randrange(1 << 32), random.randrange(1 << 32)
        try:
            for block in self._blocks():
                buf = np.concatenate((buf, _decimate(block, cfg.rate)))
                while len(buf) >= per:
                    pcm = np.clip(buf[:per], -1, 1)
                    buf = buf[per:]
                    if cfg.kind == "rtp":
                        payload = (pcm * 32767).astype(">i2").tobytes()
                        hdr = struct.pack(">BBHII", 0x80, 96, seq & 0xFFFF, ts & 0xFFFFFFFF, ssrc)
                        seq += 1
                        ts += per
                        data = hdr + payload
                    else:
                        data = (pcm * 32767).astype("<i2").tobytes()
                    try:
                        sock.sendto(data, info[4])
                        self.sent += len(data)
                    except OSError as e:
                        self.error = str(e)
        finally:
            sock.close()

    def _run_icecast(self) -> None:
        import soundfile as sf
        cfg = self.cfg
        sock = socket.create_connection((cfg.host, cfg.port), timeout=10)
        try:
            auth = base64.b64encode(f"{cfg.user}:{cfg.password}".encode()).decode()
            head = (f"PUT {cfg.mount} HTTP/1.1\r\nHost: {cfg.host}:{cfg.port}\r\n"
                    f"Authorization: Basic {auth}\r\nContent-Type: audio/ogg\r\n"
                    f"Ice-Name: {cfg.name}\r\nIce-Public: 0\r\nUser-Agent: SDRScanner\r\n"
                    "Transfer-Encoding: chunked\r\nExpect: 100-continue\r\n\r\n")
            sock.sendall(head.encode("ascii", "replace"))
            reply = sock.recv(1024).decode("latin-1", "replace")
            code = reply.split(" ", 2)[1] if " " in reply else "?"
            if code not in ("100", "200"):
                raise RuntimeError(f"Icecast refused the stream ({reply.splitlines()[0] if reply else 'no reply'})")
            self.error = ""
            self.message(f"Stream {cfg.name}: connected to {cfg.host}:{cfg.port}{cfg.mount}")
            out = _Chunked(sock)
            subtype = "OPUS" if cfg.codec == "opus" else "VORBIS"
            rate = 48000 if cfg.codec == "opus" and cfg.rate not in (8000, 16000, 48000) else cfg.rate
            enc = sf.SoundFile(out, "w", rate, 1, format="OGG", subtype=subtype)
            try:
                for block in self._blocks():
                    enc.write(np.clip(_decimate(block, rate), -1, 1).astype(np.float32))
                    self.sent = out.pos
                    if out.broken is not None:
                        raise OSError(f"connection lost ({out.broken})")
            finally:
                out.broken = out.broken or OSError("closing")     # nothing more to the socket
                try:
                    enc.close()
                except Exception:
                    pass
            out.end()
        finally:
            sock.close()


class _Chunked(_SocketWriter):
    """HTTP chunked transfer encoding over the socket."""

    def write(self, data) -> int:
        data = bytes(data)
        if data:
            self._send(f"{len(data):X}\r\n".encode() + data + b"\r\n")
            self.pos += len(data)
        return len(data)

    def end(self) -> None:
        try:
            self.sock.sendall(b"0\r\n\r\n")
        except OSError:
            pass


class StreamHub:
    """The running streamers, rebuilt when the preferences change."""

    def __init__(self, message: Callable[[str], None] = lambda t: None):
        self.message = message
        self.streamers: list[AudioStreamer] = []

    def configure(self, streams: list[StreamConfig]) -> None:
        self.stop()
        self.streamers = [AudioStreamer(s, self.message) for s in streams if s.enabled]

    def stop(self) -> None:
        for s in self.streamers:
            s.stop()
        self.streamers = []

    def status(self) -> list[tuple[str, int, int, str]]:
        return [(s.cfg.name, s.sent, s.dropped, s.error) for s in self.streamers]


def wait_sent(streamer: AudioStreamer, nbytes: int, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if streamer.sent >= nbytes:
            return True
        time.sleep(0.02)
    return False
