"""SSB (USB/LSB) demodulation, fine tune, and SSB in channels, CSV and the GUI."""

import time
from dataclasses import asdict

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.channel_io import export_channels_csv, import_channels_csv, parse_channels_csv
from sdrscanner.config import SSB_HANG_TIME, AppConfig, ChannelConfig
from sdrscanner.dsp import AUDIO_RATE, ChannelBank, Channelizer
from sdrscanner.engine import Engine
from sdrscanner.planner import plan_center
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource

FS = 2_400_000.0
F0 = 100.3e6


def demod(txs, cfg, seconds=1.2, at_frame=None, change=None, noise_db=-60.0):
    src = SimulatedSource(txs, realtime=False, noise_db=noise_db)
    src.open(100e6)
    x = src.read(int(seconds * FS))
    chz = Channelizer(FS, 100e6)
    bank = ChannelBank(chz, [cfg])
    out, rssi = [], []
    for i, X in chz.frames(x):
        if change is not None and i == at_frame:
            change()
        f = bank.process(X, i)
        out.append(f.audio[0])
        rssi.append(f.rssi[0])
    y = np.concatenate(out)
    return y, float(np.median(rssi[10:])), bank


def pitch(y):
    y = y[len(y) // 3:]
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    return float(np.fft.rfftfreq(len(y), 1 / AUDIO_RATE)[np.argmax(spec)])


@pytest.mark.parametrize("mode", ["USB", "LSB"])
def test_ssb_demodulates_the_right_sideband(mode):
    cfg = ChannelConfig(frequency=F0, mode=mode, bandwidth=2_700, squelch_db=-120)
    y, _, _ = demod([SimTransmitter(F0, -50, mode=mode, audio_hz=1000)], cfg)
    assert pitch(y) == pytest.approx(1000, abs=5)
    assert 0.3 < np.std(y[len(y) // 3:]) * np.sqrt(2) < 0.6          # AGC level ~ the other modes
    other = "LSB" if mode == "USB" else "USB"
    _, inside, _ = demod([SimTransmitter(F0, -50, mode=mode)], cfg, noise_db=-100)
    _, leak, _ = demod([SimTransmitter(F0, -50, mode=other)], cfg, noise_db=-100)
    assert inside - leak > 50                                         # opposite sideband rejected


def test_fine_tune_corrects_mistuning_live_without_a_rebuild():
    tx = [SimTransmitter(F0, -50, mode="USB", audio_hz=1000)]
    cfg = ChannelConfig(frequency=F0 - 200, mode="USB", squelch_db=-120)
    y, _, _ = demod(tx, cfg)
    assert pitch(y) == pytest.approx(1200, abs=10)                   # 200 Hz off: wrong pitch
    cfg = ChannelConfig(frequency=F0 - 200, mode="USB", squelch_db=-120, fine_tune_hz=200)
    y, _, _ = demod(tx, cfg)
    assert pitch(y) == pytest.approx(1000, abs=5)
    cfg = ChannelConfig(frequency=F0 - 200, mode="USB", squelch_db=-120)
    y, _, bank = demod(tx, cfg, at_frame=10, change=lambda: setattr(cfg, "fine_tune_hz", 200.0))
    assert pitch(y) == pytest.approx(1000, abs=5) and bank.rows[0].fine == 200.0
    assert cfg.dsp_key() == ChannelConfig(**{**asdict(cfg), "fine_tune_hz": 0.0}).dsp_key()


def test_ssb_agc_levels_strong_and_weak_signals():
    levels = []
    for lvl in (-30, -55, -75):
        y, _, _ = demod([SimTransmitter(F0, lvl, mode="USB")], ChannelConfig(frequency=F0, mode="USB",
                                                                         squelch_db=-120), noise_db=-80)
        levels.append(np.std(y[len(y) // 3:]))
    assert max(levels) / min(levels) < 1.6                           # 45 dB of input range, ~same output


def test_fine_tune_during_a_transmission_keeps_one_recording(monkeypatch, tmp_path):
    class Silent:
        enabled = False

        def __init__(self, *a):
            pass

        def write(self, *a):
            pass

        def close_unused(self, k):
            pass

        def close_all(self):
            pass
    monkeypatch.setattr(engine_mod, "AudioManager", Silent)
    src = SimulatedSource([SimTransmitter(14.2e6, -40, mode="USB", bursts=[(0.5, 2.5)])],
                          tune_range=(0.5e6, 1766e6))            # as with direct sampling
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    ch = ChannelConfig(name="20 m", frequency=14.2e6, mode="USB", bandwidth=2_700, squelch_db=-70, record=True,
                       hang_time=0.5)
    cfg = AppConfig(channels=[ch], recordings_dir=str(tmp_path))
    eng = Engine(cfg)
    eng.start()
    events = []
    try:
        end = time.time() + 3.5
        while time.time() < end:
            s = eng.poll()
            events += s.events
            if s.channels.get(ch.id) and s.channels[ch.id].open and not ch.fine_tune_hz:
                ch.fine_tune_hz = 30.0                    # clarifier turned while listening
            time.sleep(0.05)
    finally:
        eng.stop()
    events += eng.poll().events
    assert ch.fine_tune_hz == 30.0
    assert len(events) == 1 and events[0].mode == "USB" and events[0].duration > 2.0


def test_ssb_channel_model():
    usb = ChannelConfig.from_dict({"frequency": 14.2e6, "mode": "usb", "bandwidth": 2700, "ctcss_hz": 100,
                                   "dcs_code": "023", "fine_tune_hz": 9999})
    assert usb.mode == "USB" and usb.ctcss_hz is None and usb.dcs_code is None and usb.tone_text() == ""
    assert usb.fine_tune_hz == 5000.0                                # clamped
    usb.fine_tune_hz = 0.0
    assert usb.passband() == (14.2e6 + 300, 14.2e6 + 3000)
    lsb = ChannelConfig(frequency=7.2e6, mode="LSB", bandwidth=2400, fine_tune_hz=-100)
    assert lsb.passband() == (7.2e6 - 100 - 2700, 7.2e6 - 100 - 300)
    assert ChannelConfig(frequency=146e6, bandwidth=12500).passband() == (146e6 - 6250, 146e6 + 6250)
    # The planner keeps the occupied sideband (not frequency +- bw/2) in the usable span.
    plan = plan_center([ChannelConfig(frequency=146e6, mode="USB")], FS)
    assert plan.usable_lo <= 146e6 + 300 and 146e6 + 3000 <= plan.usable_hi


def test_ssb_in_csv_and_chirp(tmp_path):
    r = parse_channels_csv("name,frequency,mode,bandwidth,clarifier\n20m,14.2,USB,2.4,-40\n40m,7.2,lsb,,\n")
    a, b = r.channels
    assert (a.mode, a.bandwidth, a.fine_tune_hz, a.hang_time) == ("USB", 2_400.0, -40.0, SSB_HANG_TIME)
    assert (b.mode, b.bandwidth) == ("LSB", 2_700.0)
    p = tmp_path / "ssb.csv"
    export_channels_csv([a, b], p)
    back = import_channels_csv(p)
    assert [(c.mode, c.bandwidth, c.fine_tune_hz) for c in back.channels] == \
        [("USB", 2_400.0, -40.0), ("LSB", 2_700.0, 0.0)]
    chirp = ("Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode\n"
             "0,6m call,50.125,,0,,88.5,88.5,023,NN,USB\n1,CB 38,27.385,,0,,88.5,88.5,023,NN,LSB\n")
    r = parse_channels_csv(chirp)
    assert [(c.name, c.mode, c.bandwidth) for c in r.channels] == [("6m call", "USB", 2_700.0),
                                                                  ("CB 38", "LSB", 2_700.0)]
    cw = parse_channels_csv("frequency,mode\n14.2,CW\n")
    assert not cw.channels and "USB and LSB" in cw.errors[0]


@pytest.fixture
def app():
    pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    from sdrscanner.gui.main_window import MainWindow
    from sdrscanner.gui.view import ViewSettings
    made = []

    def make(cfg=None):
        w = MainWindow(cfg or AppConfig(), view=ViewSettings(), persist_view=False)
        w._autosave = False
        made.append(w)
        return w
    yield make
    for w in made:
        w.engine.stop()
        w.close()


def test_channel_dialog_and_strip_for_ssb(window):
    from sdrscanner.gui.channels import ChannelDialog
    cfg = AppConfig(channels=[ChannelConfig(name="20 m", frequency=14.2e6, mode="USB", bandwidth=2_700),
                              ChannelConfig(name="FM", frequency=146.52e6)])
    win = window(cfg)
    usb, fm = cfg.channels
    strip = win.channel_list.strips[usb.id]
    assert strip.fine.isVisibleTo(strip) and not win.channel_list.strips[fm.id].fine.isVisibleTo(strip)
    strip.fine.setValue(120)
    assert usb.fine_tune_hz == 120.0                     # live, no dialog needed
    assert "+120 Hz" in strip.name.text()
    ch = ChannelConfig(name="new", frequency=7.2e6)
    dlg = ChannelDialog(ch, win)
    dlg.mode.setCurrentIndex(dlg.mode.findData("LSB"))
    assert dlg.bw.currentData() == 2_700.0 and dlg.hang.value() == SSB_HANG_TIME
    assert not dlg.tone_sq.isEnabled() and not dlg.deemph.isEnabled()
    dlg.fine.setValue(-50)
    dlg.apply()
    assert (ch.mode, ch.bandwidth, ch.hang_time, ch.fine_tune_hz) == ("LSB", 2_700.0, SSB_HANG_TIME, -50.0)
    dlg.mode.setCurrentIndex(dlg.mode.findData("FM"))
    assert dlg.hang.value() == 0.5 and dlg.bw.currentData() == 12_500.0
