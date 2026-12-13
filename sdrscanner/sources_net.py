"""More IQ sources (#10, #12): SoapySDR devices, SpyServer and KiwiSDR.

* SoapySDR: uses the SoapySDR Python bindings when they are installed (they
  come with the SoapySDR / PothosSDR installers, not from pip). SoapyRemote
  works through it ("driver=remote,remote=host").
* SpyServer: the native SpyServer protocol (TCP, default port 5555), IQ
  stream only, 16-bit samples. Read-only clients are fine: if the server does
  not give us control, we receive wherever it is tuned.
* KiwiSDR: the WebSocket sound stream in IQ mode (12 kHz wide, so one channel
  at a time; it retunes like a scanner would). Public receivers only - no
  password support - and please respect each KiwiSDR owner's time limits.
"""

from __future__ import annotations

import base64
import os
import socket
import struct
import time
from typing import Optional

import numpy as np

from .config import RadioConfig
from .sources import IQSource, SourceError

# --------------------------------------------------------------------------- SoapySDR


def soapy_available() -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec("SoapySDR") is not None
    except (ImportError, ValueError):
        return False


def list_soapy_devices() -> list[str]:
    import SoapySDR
    out = []
    for d in SoapySDR.Device.enumerate():
        kw = dict(d)
        out.append(", ".join(f"{k}={v}" for k, v in kw.items() if k in ("driver", "label", "serial", "remote")))
    return out


class SoapySource(IQSource):
    name = "SoapySDR"
    retune_settle = 0.05

    def __init__(self, cfg: RadioConfig):
        super().__init__()
        self.cfg = cfg
        self._dev = None
        self._stream = None
        self._buf: Optional[np.ndarray] = None

    def open(self, center: float) -> None:
        try:
            import SoapySDR
            from SoapySDR import SOAPY_SDR_CF32, SOAPY_SDR_RX
        except Exception as e:
            raise SourceError("SoapySDR is not installed (install SoapySDR with its Python bindings, "
                              f"e.g. from the PothosSDR or radioconda installers): {e}") from e
        try:
            self._dev = SoapySDR.Device(self.cfg.soapy_args or "")
            rate = self.cfg.soapy_rate or self.cfg.sample_rate
            self._dev.setSampleRate(SOAPY_SDR_RX, 0, rate)
            self.sample_rate = float(self._dev.getSampleRate(SOAPY_SDR_RX, 0))
            self.set_center(center)
            self.set_gain(self.cfg.agc, self.cfg.gain_db)
            if self.cfg.ppm:
                self.set_ppm(self.cfg.ppm)
            self._stream = self._dev.setupStream(SOAPY_SDR_RX, SOAPY_SDR_CF32)
            self._dev.activateStream(self._stream)
            self._rx = SOAPY_SDR_RX
        except Exception as e:
            self.close()
            raise SourceError(f"Could not open the SoapySDR device ({self.cfg.soapy_args or 'default'}): {e}") from e

    def read(self, n: int) -> np.ndarray:
        if self._dev is None:
            raise SourceError("SoapySDR device not open")
        if self._buf is None or len(self._buf) != n:
            self._buf = np.empty(n, np.complex64)
        got = 0
        tries = 0
        while got < n:
            sr = self._dev.readStream(self._stream, [self._buf[got:]], n - got, timeoutUs=1_000_000)
            if sr.ret > 0:
                got += sr.ret
            elif sr.ret == -4:                    # SOAPY_SDR_OVERFLOW: samples were lost; carry on
                continue
            else:
                tries += 1
                if tries > 5:
                    raise SourceError(f"SoapySDR read failed (error {sr.ret})")
        return self._buf.copy()

    def close(self) -> None:
        if self._dev is not None:
            try:
                if self._stream is not None:
                    self._dev.deactivateStream(self._stream)
                    self._dev.closeStream(self._stream)
            except Exception:
                pass
            self._dev = None
            self._stream = None

    def set_center(self, center: float) -> None:
        if self._dev is not None:
            from SoapySDR import SOAPY_SDR_RX
            self._dev.setFrequency(SOAPY_SDR_RX, 0, float(center))
        self.center = float(center)

    def set_gain(self, agc: bool, gain_db: float) -> None:
        if self._dev is None:
            return
        from SoapySDR import SOAPY_SDR_RX
        try:
            if self._dev.hasGainMode(SOAPY_SDR_RX, 0):
                self._dev.setGainMode(SOAPY_SDR_RX, 0, bool(agc))
            if not agc:
                self._dev.setGain(SOAPY_SDR_RX, 0, float(gain_db))
        except Exception:
            pass

    def set_ppm(self, ppm: int) -> None:
        if self._dev is None:
            return
        from SoapySDR import SOAPY_SDR_RX
        try:
            self._dev.setFrequencyCorrection(SOAPY_SDR_RX, 0, float(ppm))
        except Exception:
            pass

    def describe(self) -> str:
        return f"SoapySDR {self.cfg.soapy_args or '(default device)'}"


# --------------------------------------------------------------------------- SpyServer
SPY_PROTOCOL = (2 << 24) | (0 << 16) | 1700
SPY_CMD_HELLO, SPY_CMD_SET_SETTING = 0, 2
SPY_SET_STREAMING_MODE, SPY_SET_STREAMING_ENABLED, SPY_SET_GAIN = 0, 1, 2
SPY_SET_IQ_FORMAT, SPY_SET_IQ_FREQUENCY, SPY_SET_IQ_DECIMATION = 100, 101, 102
SPY_STREAM_IQ = 1
SPY_FORMAT_INT16 = 2
SPY_MSG_DEVICE_INFO, SPY_MSG_CLIENT_SYNC = 0, 1
SPY_MSG_UINT8_IQ, SPY_MSG_INT16_IQ, SPY_MSG_INT24_IQ, SPY_MSG_FLOAT_IQ = 100, 101, 102, 103
SPY_DEVICE_NAMES = {0: "invalid", 1: "Airspy One", 2: "Airspy HF+", 3: "RTL-SDR"}
SPY_MAX_BODY = 4 * 1024 * 1024


def spy_command(cmd: int, body: bytes) -> bytes:
    return struct.pack("<II", cmd, len(body)) + body


def spy_setting(setting: int, *values: int) -> bytes:
    return spy_command(SPY_CMD_SET_SETTING, struct.pack("<I", setting) + b"".join(
        struct.pack("<I", v & 0xFFFFFFFF) for v in values))


def spy_hello(client: str = "SDRScanner") -> bytes:
    return spy_command(SPY_CMD_HELLO, struct.pack("<I", SPY_PROTOCOL) + client.encode("ascii")[:64])


class SpyServerSource(IQSource):
    name = "SpyServer"
    retune_settle = 0.2

    def __init__(self, cfg: RadioConfig):
        super().__init__()
        self.cfg = cfg
        self._sock: Optional[socket.socket] = None
        self.info: dict = {}
        self.sync: dict = {}
        self._pending = np.zeros(0, np.complex64)

    def _recv(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            part = self._sock.recv(n - len(buf))
            if not part:
                raise OSError("connection closed by the server")
            buf += part
        return bytes(buf)

    def _message(self) -> tuple[int, int, bytes]:
        head = self._recv(20)
        _proto, mtype, _stream, _seq, size = struct.unpack("<IIIII", head)
        if size > SPY_MAX_BODY:
            raise OSError("message too large")
        return mtype & 0xFFFF, _seq, self._recv(size)

    def open(self, center: float) -> None:
        port = int(self.cfg.tcp_port) if self.cfg.tcp_port != 1234 else 5555
        try:
            self._sock = socket.create_connection((self.cfg.tcp_host, port), timeout=5)
            self._sock.settimeout(5)
            self._sock.sendall(spy_hello())
            deadline = time.time() + 5
            while (not self.info or not self.sync) and time.time() < deadline:
                mtype, _, body = self._message()
                if mtype == SPY_MSG_DEVICE_INFO and len(body) >= 48:
                    v = struct.unpack("<12I", body[:48])
                    self.info = dict(zip(("type", "serial", "max_rate", "max_bw", "decim_stages", "gain_stages",
                                          "max_gain", "min_freq", "max_freq", "resolution", "min_decim",
                                          "forced_format"), v))
                elif mtype == SPY_MSG_CLIENT_SYNC and len(body) >= 36:
                    v = struct.unpack("<9I", body[:36])
                    self.sync = dict(zip(("can_control", "gain", "device_center", "iq_center", "fft_center",
                                          "min_iq_center", "max_iq_center", "min_fft", "max_fft"), v))
        except (OSError, struct.error) as e:
            self.close()
            raise SourceError(f"Cannot connect to SpyServer at {self.cfg.tcp_host}:{port}: {e}") from e
        if not self.info or not self.info.get("max_rate"):
            self.close()
            raise SourceError("The server did not answer like a SpyServer")
        # The most decimation that still gives at least the sample rate chosen in the settings.
        max_rate = self.info["max_rate"]
        decim = max(self.info.get("min_decim", 0), 0)
        while decim < self.info.get("decim_stages", 0) and max_rate / 2 ** (decim + 1) >= self.cfg.sample_rate:
            decim += 1
        self.sample_rate = float(max_rate / 2 ** decim)
        if not self.sync.get("can_control"):
            self.notes.append("SpyServer: this connection cannot tune (another client controls the server, or "
                              "the server does not allow it); receiving where it is tuned")
        cmds = [spy_setting(SPY_SET_STREAMING_MODE, SPY_STREAM_IQ), spy_setting(SPY_SET_IQ_FORMAT, SPY_FORMAT_INT16),
                spy_setting(SPY_SET_IQ_DECIMATION, decim)]
        try:
            for c in cmds:
                self._sock.sendall(c)
            self.set_center(center)
            self.set_gain(self.cfg.agc, self.cfg.gain_db)
            self._sock.sendall(spy_setting(SPY_SET_STREAMING_ENABLED, 1))
        except OSError as e:
            self.close()
            raise SourceError(f"SpyServer: {e}") from e

    def read(self, n: int) -> np.ndarray:
        if self._sock is None:
            raise SourceError("SpyServer not connected")
        parts = [self._pending]
        have = len(self._pending)
        try:
            while have < n:
                mtype, _, body = self._message()
                if mtype == SPY_MSG_INT16_IQ:
                    v = np.frombuffer(body[: len(body) // 4 * 4], "<i2").astype(np.float32) / 32768.0
                elif mtype == SPY_MSG_UINT8_IQ:
                    v = (np.frombuffer(body, np.uint8).astype(np.float32) - 127.5) / 128.0
                elif mtype == SPY_MSG_FLOAT_IQ:
                    v = np.frombuffer(body[: len(body) // 8 * 8], "<f4")
                elif mtype == SPY_MSG_CLIENT_SYNC and len(body) >= 36:
                    self.sync["iq_center"] = struct.unpack("<9I", body[:36])[3]
                    continue
                else:
                    continue
                x = (v[0::2] + 1j * v[1::2]).astype(np.complex64)
                parts.append(x)
                have += len(x)
        except (OSError, struct.error) as e:
            self.close()
            raise SourceError(f"SpyServer connection lost: {e}") from e
        allx = np.concatenate(parts)
        self._pending = allx[n:]
        return allx[:n]

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def set_center(self, center: float) -> None:
        if self._sock is not None and self.sync.get("can_control", 1):
            self._sock.sendall(spy_setting(SPY_SET_IQ_FREQUENCY, int(round(center))))
            self.center = float(int(round(center)))
        elif self.sync.get("iq_center"):
            self.center = float(self.sync["iq_center"])
        self._pending = np.zeros(0, np.complex64)

    def set_gain(self, agc: bool, gain_db: float) -> None:
        if self._sock is None or not self.sync.get("can_control", 1) or agc:
            return
        steps = max(1, int(self.info.get("max_gain", 0)))
        index = int(round(min(1.0, max(0.0, gain_db / 50.0)) * steps))
        self._sock.sendall(spy_setting(SPY_SET_GAIN, index))

    @property
    def tunable(self) -> bool:                          # type: ignore[override]
        return bool(self.sync.get("can_control", 1))

    def describe(self) -> str:
        dev = SPY_DEVICE_NAMES.get(self.info.get("type", 0), "device")
        return f"SpyServer {self.cfg.tcp_host} ({dev})"


# --------------------------------------------------------------------------- KiwiSDR
KIWI_RATE_GUESS = 12_000.0
KIWI_MAX_FRAME = 1024 * 1024
KIWI_UPSAMPLE = 8          # 12 kHz -> 96 kHz: the channelizer needs room around its 48 kHz channels


class Upsampler:
    """Integer-factor interpolation (zero-stuff + low-pass), continuous across blocks."""

    def __init__(self, factor: int, taps_per_phase: int = 16):
        from scipy.signal import firwin
        self.factor = factor
        self.h = (firwin(factor * taps_per_phase, 0.9 / factor) * factor).astype(np.float32)
        self.zi = np.zeros(len(self.h) - 1, np.complex64)

    def process(self, x: np.ndarray) -> np.ndarray:
        from scipy.signal import lfilter
        up = np.zeros(len(x) * self.factor, np.complex64)
        up[:: self.factor] = x
        y, self.zi = lfilter(self.h, 1.0, up, zi=self.zi)
        return y.astype(np.complex64)


def ws_client_handshake(sock, host: str, path: str) -> None:
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                  "User-Agent: SDRScanner\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        c = sock.recv(1)
        if not c:
            raise OSError("connection closed during the WebSocket handshake")
        head += c
        if len(head) > 16_384:
            raise OSError("bad handshake")
    if not head.startswith(b"HTTP/1.1 101"):
        raise OSError(head.split(b"\r\n")[0].decode("latin-1")[:100])


def ws_client_frame(text: str, opcode: int = 1) -> bytes:
    data = text.encode()
    mask = os.urandom(4)
    n = len(data)
    head = bytes([0x80 | opcode]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n))
    return head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data))


def ws_client_read(sock) -> tuple[int, bytes]:
    def exact(k):
        buf = b""
        while len(buf) < k:
            p = sock.recv(k - len(buf))
            if not p:
                raise OSError("connection closed")
            buf += p
        return buf
    b0, b1 = exact(2)
    n = b1 & 0x7F
    if n == 126:
        n = struct.unpack("!H", exact(2))[0]
    elif n == 127:
        n = struct.unpack("!Q", exact(8))[0]
    if n > KIWI_MAX_FRAME:
        raise OSError("frame too large")
    mask = exact(4) if b1 & 0x80 else None
    data = exact(n)
    if mask:
        data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
    return b0 & 0x0F, data


def kiwi_iq(payload: bytes) -> Optional[np.ndarray]:
    """IQ samples from a KiwiSDR 'SND' frame in IQ mode (flags, seq, S-meter, GPS header, big-endian int16)."""
    if not payload.startswith(b"SND") or len(payload) < 3 + 1 + 4 + 2 + 10:
        return None
    body = payload[3 + 1 + 4 + 2 + 10:]
    v = np.frombuffer(body[: len(body) // 4 * 4], ">i2").astype(np.float32) / 32768.0
    return (v[0::2] + 1j * v[1::2]).astype(np.complex64)


class KiwiSource(IQSource):
    name = "KiwiSDR"
    retune_settle = 0.3

    def __init__(self, cfg: RadioConfig):
        super().__init__()
        self.cfg = cfg
        self._sock: Optional[socket.socket] = None
        self._pending = np.zeros(0, np.complex64)
        self._last_keepalive = 0.0
        self._up = Upsampler(KIWI_UPSAMPLE)

    def _send(self, text: str) -> None:
        self._sock.sendall(ws_client_frame(text))

    def open(self, center: float) -> None:
        port = int(self.cfg.tcp_port) if self.cfg.tcp_port != 1234 else 8073
        host = self.cfg.tcp_host
        try:
            self._sock = socket.create_connection((host, port), timeout=10)
            self._sock.settimeout(10)
            ws_client_handshake(self._sock, f"{host}:{port}", f"/{int(time.time())}/SND")
            for cmd in ("SET auth t=kiwi p=", "SERVER DE CLIENT sdrscanner SND", "SET compression=0",
                        "SET AR OK in=12000 out=48000", "SET agc=1 hang=0 thresh=-100 slope=6 decay=1000 manGain=50",
                        "SET squelch=0 max=0", "SET genattn=0", "SET gen=0 mix=-1"):
                self._send(cmd)
        except OSError as e:
            self.close()
            raise SourceError(f"Cannot connect to the KiwiSDR at {host}:{port}: {e}") from e
        self.sample_rate = KIWI_RATE_GUESS * KIWI_UPSAMPLE
        self.set_center(center)
        # Wait for the server's sample rate and the first samples (it refuses with "MSG too_busy" etc.).
        deadline = time.time() + 10
        while time.time() < deadline:
            op, data = self._frame()
            if data.startswith(b"MSG"):
                text = data[4:].decode("latin-1", "replace")
                for part in text.split():
                    k, _, v = part.partition("=")
                    if k == "sample_rate":
                        try:
                            if 4000 <= float(v) <= 40000:
                                self.sample_rate = float(v) * KIWI_UPSAMPLE
                        except ValueError:
                            pass
                    elif k in ("too_busy", "redirect", "badp", "down", "inactivity_timeout"):
                        self.close()
                        raise SourceError(f"The KiwiSDR refused the connection ({k})")
            elif data.startswith(b"SND"):
                x = kiwi_iq(data)
                if x is not None:
                    self._pending = self._up.process(x)
                return
        self.close()
        raise SourceError("The KiwiSDR sent no audio")

    def _frame(self) -> tuple[int, bytes]:
        try:
            op, data = ws_client_read(self._sock)
        except (OSError, struct.error) as e:
            self.close()
            raise SourceError(f"KiwiSDR connection lost: {e}") from e
        if op == 8:
            self.close()
            raise SourceError("The KiwiSDR closed the connection")
        return op, data

    def read(self, n: int) -> np.ndarray:
        if self._sock is None:
            raise SourceError("KiwiSDR not connected")
        parts, have = [self._pending], len(self._pending)
        while have < n:
            if time.time() - self._last_keepalive > 5:
                self._send("SET keepalive")
                self._last_keepalive = time.time()
            _, data = self._frame()
            if data.startswith(b"SND"):
                x = kiwi_iq(data)
                if x is not None:
                    x = self._up.process(x)
                    parts.append(x)
                    have += len(x)
        allx = np.concatenate(parts)
        self._pending = allx[n:]
        return allx[:n]

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def set_center(self, center: float) -> None:
        if self._sock is not None:
            self._send(f"SET mod=iq low_cut=-6000 high_cut=6000 freq={center / 1e3:.3f}")
        self.center = float(center)
        self._pending = np.zeros(0, np.complex64)

    def describe(self) -> str:
        return f"KiwiSDR {self.cfg.tcp_host}"
