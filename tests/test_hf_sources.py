"""HF support in the sources: upconverter offset, direct sampling and the bias tee."""

import socket
import struct
import sys
import threading
import types

import numpy as np
import pytest

from sdrscanner.config import AppConfig, RadioConfig
from sdrscanner.dsp import complex_to_u8
from sdrscanner.sources import RtlSdrSource, RtlTcpSource, direct_sampling_mode


def fake_rtl_tcp():
    """A server that sends some IQ and records every command, in order."""
    received = []
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def serve():
        conn, _ = srv.accept()
        conn.sendall(b"RTL0" + struct.pack(">II", 5, 29))
        conn.settimeout(2)
        conn.sendall(complex_to_u8(np.zeros(4096, np.complex64)).tobytes())
        data = b""
        try:
            while True:                    # TCP may split or merge commands: parse 5-byte frames at the end
                d = conn.recv(4096)
                if not d:
                    break
                data += d
        except OSError:
            pass
        conn.close()
        received.extend(struct.unpack(">BI", data[i:i + 5]) for i in range(0, len(data) - len(data) % 5, 5))
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return srv, t, received


def test_direct_sampling_mode_choice():
    assert direct_sampling_mode(RadioConfig(direct_sampling="off"), 7e6) == 0
    assert direct_sampling_mode(RadioConfig(direct_sampling="i"), 146e6) == 1
    assert direct_sampling_mode(RadioConfig(direct_sampling="q"), 146e6) == 2
    auto = RadioConfig(direct_sampling="auto")
    assert direct_sampling_mode(auto, 7.2e6) == 2 and direct_sampling_mode(auto, 27e6) == 0
    auto.upconverter_hz = 125e6                    # an upconverter handles HF instead
    assert direct_sampling_mode(auto, 7.2e6) == 0


def test_rtl_tcp_direct_sampling_auto_and_bias_tee():
    srv, t, received = fake_rtl_tcp()
    cfg = RadioConfig(tcp_host="127.0.0.1", tcp_port=srv.getsockname()[1], direct_sampling="auto", bias_tee=True)
    src = RtlTcpSource(cfg)
    src.open(7_200_000)
    assert src.center == 7_200_000
    src.read(4096)
    src.set_center(146_520_000)                    # VHF: back to the tuner
    src.set_center(14_200_000)                     # HF again
    src.close()
    t.join(2)
    srv.close()
    cmds = [(c, v) for c, v in received if c in (1, 9, 14)]
    assert cmds == [(9, 2), (1, 7_200_000), (14, 1), (9, 0), (1, 146_520_000), (9, 2), (1, 14_200_000),
                    (14, 0)]                       # bias tee switched off again on close


def test_rtl_tcp_upconverter_offset():
    srv, t, received = fake_rtl_tcp()
    cfg = RadioConfig(tcp_host="127.0.0.1", tcp_port=srv.getsockname()[1], upconverter_hz=125e6)
    src = RtlTcpSource(cfg)
    src.open(7_200_000)
    assert src.center == 7_200_000                 # the app works in antenna frequencies
    src.read(4096)                                 # (closing with unread data would reset the connection)
    src.close()
    t.join(2)
    srv.close()
    assert dict(received)[1] == 132_200_000         # the dongle is tuned 125 MHz higher
    assert 9 not in dict(received) and 14 not in dict(received)


class FakeRtlSdr:
    """Stands in for pyrtlsdr's RtlSdr."""

    instances = []
    bias_supported = True

    def __init__(self, device_index=0):
        self.calls = []
        self.sample_rate = 0.0
        self._fc = 0.0
        FakeRtlSdr.instances.append(self)

    @property
    def center_freq(self):
        return self._fc

    @center_freq.setter
    def center_freq(self, v):
        self.calls.append(("freq", int(v)))
        self._fc = float(int(v))

    gain = 0
    freq_correction = 0

    def set_direct_sampling(self, mode):
        self.calls.append(("ds", mode))

    def set_bias_tee(self, on):
        if not self.bias_supported:
            raise IOError("rtlsdr_set_bias_tee returned -1")
        self.calls.append(("bias", on))

    def read_bytes(self, n):
        return bytes(n)

    def close(self):
        self.calls.append(("close",))


@pytest.fixture
def fake_rtlsdr(monkeypatch):
    FakeRtlSdr.instances = []
    FakeRtlSdr.bias_supported = True
    monkeypatch.setitem(sys.modules, "rtlsdr", types.SimpleNamespace(RtlSdr=FakeRtlSdr))
    return FakeRtlSdr


def test_usb_dongle_hf_settings(fake_rtlsdr):
    src = RtlSdrSource(RadioConfig(direct_sampling="auto", bias_tee=True))
    src.open(7_200_000)
    src.set_center(146_000_000)
    src.close()
    calls = fake_rtlsdr.instances[0].calls
    assert calls == [("ds", 2), ("freq", 7_200_000), ("bias", True), ("ds", 0), ("freq", 146_000_000),
                     ("bias", False), ("close",)]
    src = RtlSdrSource(RadioConfig(upconverter_hz=125e6))
    src.open(3_900_000)
    assert src.center == 3_900_000 and fake_rtlsdr.instances[1].calls[0] == ("freq", 128_900_000)


def test_unsupported_bias_tee_is_a_note_not_a_failure(fake_rtlsdr):
    fake_rtlsdr.bias_supported = False
    src = RtlSdrSource(RadioConfig(bias_tee=True))
    src.open(146e6)
    assert src.notes and "Bias tee" in src.notes[0]
    with pytest.raises(RuntimeError):
        src.set_bias_tee(True)                     # switching it on later reports the problem
    src.close()


def test_radio_hf_settings_are_validated_and_saved():
    cfg = AppConfig.from_dict({"radio": {"direct_sampling": "Q", "upconverter_hz": 125e6, "bias_tee": "yes"}})
    r = cfg.radio
    assert (r.direct_sampling, r.upconverter_hz, r.bias_tee) == ("q", 125e6, True)
    back = AppConfig.from_dict(cfg.to_dict()).radio
    assert (back.direct_sampling, back.upconverter_hz, back.bias_tee) == ("q", 125e6, True)
    bad = AppConfig.from_dict({"radio": {"direct_sampling": "z", "upconverter_hz": -5, "bias_tee": "?"}})
    assert (bad.radio.direct_sampling, bad.radio.upconverter_hz, bad.radio.bias_tee) == ("off", 0.0, False)
    assert len(bad.load_warnings) == 3
