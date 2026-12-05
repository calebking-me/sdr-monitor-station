"""Master volume / mute-all and the Auto squelch button."""

import time

import numpy as np
import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtWidgets import QApplication  # noqa: E402

import sdrscanner.engine as engine_mod  # noqa: E402
from sdrscanner.config import AppConfig, ChannelConfig  # noqa: E402
from sdrscanner.engine import ChannelStatus, Engine  # noqa: E402
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    from sdrscanner.gui.main_window import MainWindow
    from sdrscanner.gui.view import ViewSettings
    made = []

    def make(cfg=None, **view):
        w = MainWindow(cfg or AppConfig(), view=ViewSettings(**view), persist_view=False)
        w._autosave = False
        made.append(w)
        return w
    yield make
    for w in made:
        w.engine.stop()
        w.close()


def test_master_volume_controls_and_profile(window):
    cfg = AppConfig(channels=[ChannelConfig(name="A", frequency=146.52e6)])
    win = window(cfg)
    assert win.master_slider.value() == 100 and win.master_label.text() == "100%"
    win.master_slider.setValue(40)
    assert cfg.master_volume == pytest.approx(0.4) and win.master_label.text() == "40%"
    win.act_vol_up.trigger()
    win.act_vol_up.trigger()
    assert cfg.master_volume == pytest.approx(0.5)
    for _ in range(30):
        win.act_vol_down.trigger()
    assert cfg.master_volume == 0.0                      # clamped by the slider
    win.act_mute_all.trigger()
    assert cfg.master_mute and win.act_mute_all.text() == "🔇" and win.master_label.text() == "muted"
    assert not win.master_slider.isEnabled()
    back = AppConfig.from_dict(cfg.to_dict())
    assert (back.master_volume, back.master_mute) == (0.0, True)
    bad = AppConfig.from_dict({"master_volume": 7, "master_mute": "maybe"})
    assert (bad.master_volume, bad.master_mute) == (1.0, False) and len(bad.load_warnings) == 2
    # A loaded profile brings its own master settings into the toolbar.
    win._replace_config(AppConfig(master_volume=0.25))
    assert win.master_slider.value() == 25 and not win.act_mute_all.isChecked()


class Capture:
    def __init__(self, *a):
        self.enabled = True
        self.written = []

    def write(self, key, stereo):
        self.written.append(stereo.copy())

    def close_unused(self, keys):
        pass

    def close_all(self):
        pass


def test_master_volume_scales_and_mute_all_silences(monkeypatch):
    holder = {}
    monkeypatch.setattr(engine_mod, "AudioManager", lambda *a: holder.setdefault("a", Capture()))
    src = SimulatedSource([SimTransmitter(146.52e6, -40, audio_hz=700)])
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    cfg = AppConfig(channels=[ChannelConfig(name="A", frequency=146.52e6, squelch_db=-60)])
    eng = Engine(cfg)
    eng.start()

    def level(seconds=0.6):
        time.sleep(0.3)                       # let the change reach the audio
        n = len(holder["a"].written)
        time.sleep(seconds)
        return float(np.std(np.concatenate(holder["a"].written[n:])[:, 0]))
    try:
        end = time.time() + 10
        while time.time() < end and not holder.get("a", Capture()).written:
            time.sleep(0.05)
        full = level()
        cfg.master_volume = 0.5
        half = level()
        cfg.master_mute = True
        muted = level()
    finally:
        eng.stop()
    assert full > 0.05
    assert half == pytest.approx(full / 2, rel=0.15)
    assert muted == 0.0


def test_auto_squelch_steps(window):
    cfg = AppConfig(channels=[ChannelConfig(name="A", frequency=146.52e6, squelch_db=-50)])
    win = window(cfg)
    ch = cfg.channels[0]
    strip = win.channel_list.strips[ch.id]
    assert strip.auto_squelch() is False and ch.squelch_db == -50          # nothing measured yet
    strip.update_status(ChannelStatus(rssi_db=-85, noise_db=-90.4))
    assert strip.auto_squelch() and ch.squelch_db == -82                    # noise + 8 dB
    assert strip.auto_squelch() and ch.squelch_db == -81                    # again: +1 dB
    assert strip.auto_squelch() and ch.squelch_db == -80
    assert strip.auto_squelch(step=-1) and ch.squelch_db == -81             # Shift+click: -1 dB
    assert strip.auto_squelch() and ch.squelch_db == -80                    # still "unchanged": +1 dB
    strip.squelch.setValue(-70)                                             # moved by hand
    assert strip.auto_squelch() and ch.squelch_db == -82                    # starts from the noise again
    assert strip.auto_squelch() and ch.squelch_db == -81
    win.auto_squelch([ch.id])                                               # menu: always from the noise
    assert ch.squelch_db == -82
    # While the scanner is elsewhere the last measurement is used.
    strip.update_status(ChannelStatus(state="scanning", scan_set=2))
    strip.squelch.setValue(-60)
    assert strip.auto_squelch() and ch.squelch_db == -82
    # Never above 0 dBFS.
    strip.squelch.setValue(0)
    strip._auto_level = 0.0
    assert strip.auto_squelch() and ch.squelch_db == 0
