"""Voice through an external decoder program (DSD-FME or compatible), over local sockets.

NXDN voice uses the AMBE+2 vocoder, which this program doesn't include. The user
points the plugin at their own DSD-FME executable. For each voice channel the plugin:

* listens on 127.0.0.1 (a random free port) and starts the program with
  ``-i tcp:127.0.0.1:<port>`` and ``-fi`` (NXDN48) or ``-fn`` (NXDN96): the program
  connects and reads 48 kHz 16-bit mono "discriminator" audio. The plugin sends it a
  clean four-level signal rebuilt from the symbols it recovered itself;
* receives the decoded voice on a UDP socket bound to 127.0.0.1 (``-o udp:...``):
  8 kHz 16-bit mono.

Encrypted calls are never decrypted: no keys are ever passed. Both sockets accept
only connections / datagrams from this computer.
"""

from __future__ import annotations

import os
import queue
import shlex
import socket
import subprocess
import threading
import time
from typing import Callable, Optional

import numpy as np

CONNECT_TIMEOUT_S = 15.0
OUT_RATE = 8000


def build_args(exe: str, extra: str, baud: int, tcp_port: int, udp_port: int) -> list[str]:
    args = [exe, "-i", f"tcp:127.0.0.1:{tcp_port}", "-o", f"udp:127.0.0.1:{udp_port}",
            "-fi" if baud == 2400 else "-fn"]
    if extra.strip():
        args += shlex.split(extra, posix=os.name != "nt")
    return args


class VoiceDecoder:
    """One decoder program for one voice channel."""

    def __init__(self, exe: str, extra: str, baud: int, on_audio: Callable[[np.ndarray], None],
                 on_message: Callable[[str], None] = lambda s: None):
        self.baud = baud
        self.key: Optional[tuple] = None      # what it was started with (the plugin reuses idle ones)
        self.on_audio = on_audio              # float32 mono at 8 kHz
        self.on_message = on_message
        self.closing = False
        self.connected = False
        self.failed = False                   # it never connected: treated as stopped
        self.started = time.monotonic()
        self.q: queue.Queue = queue.Queue(maxsize=50)
        self._lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._lsock.bind(("127.0.0.1", 0))
        self._lsock.listen(1)
        self._lsock.settimeout(0.5)
        self._usock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._usock.bind(("127.0.0.1", 0))
        self._usock.settimeout(0.5)
        self._conn: Optional[socket.socket] = None
        args = build_args(exe, extra, baud, self._lsock.getsockname()[1], self._usock.getsockname()[1])
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, creationflags=flags,
                                         cwd=os.path.dirname(exe) or None)
        except (OSError, ValueError):
            self._close_sockets()
            raise
        self._threads = [threading.Thread(target=self._sender, name="nxdn-voice-in", daemon=True),
                         threading.Thread(target=self._receiver, name="nxdn-voice-out", daemon=True)]
        for t in self._threads:
            t.start()

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None and not self.closing and not self.failed

    def feed(self, x: np.ndarray) -> None:
        pcm = np.clip(np.asarray(x, np.float32) * 32767.0, -32767, 32767).astype("<i2")
        try:
            self.q.put_nowait(pcm.tobytes())
        except queue.Full:
            pass

    def _sender(self) -> None:
        deadline = time.monotonic() + CONNECT_TIMEOUT_S
        while not self.closing and self._conn is None:
            try:
                conn, addr = self._lsock.accept()
            except socket.timeout:
                if time.monotonic() > deadline or self.proc.poll() is not None:
                    self.failed = True
                    if not self.closing:
                        self.on_message("the voice decoder program did not connect; check its path and that it "
                                        "is DSD-FME (or supports -i tcp:host:port)")
                    return
                continue
            except OSError:
                return
            if addr[0] != "127.0.0.1":
                conn.close()
                continue
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._conn = conn
            self.connected = True
        while not self.closing:
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            if data is None:
                break
            try:
                self._conn.sendall(data)
            except OSError:
                break

    def _receiver(self) -> None:
        while not self.closing:
            try:
                data, addr = self._usock.recvfrom(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if addr[0] != "127.0.0.1" or len(data) < 4:
                continue
            a = np.frombuffer(data[:len(data) // 2 * 2], "<i2").astype(np.float32) / 32768.0
            try:
                self.on_audio(a)
            except Exception:
                pass

    def _close_sockets(self) -> None:
        for s in (self._conn, self._lsock, self._usock):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    def close(self) -> None:
        if self.closing:
            return
        self.closing = True
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
        self._close_sockets()
        for t in self._threads:
            t.join(timeout=1.0)
