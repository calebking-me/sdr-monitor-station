"""Priority checks while scanning, and click-to-listen."""

import time

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import AppConfig, ChannelConfig, ScanConfig, guess_mode
from sdrscanner.engine import LISTEN_ID, Engine
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource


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


@pytest.fixture
def audio(monkeypatch):
    holder = {}
    monkeypatch.setattr(engine_mod, "AudioManager", lambda *a: holder.setdefault("a", Capture()))
    return holder


def run(eng, seconds, on_poll=None):
    events, states = [], []
    end = time.time() + seconds
    while time.time() < end:
        s = eng.poll()
        events += s.events
        if s.scan is not None and (not states or states[-1] != (s.scan.index, s.scan.state)):
            states.append((s.scan.index, s.scan.state))
        if on_poll:
            on_poll(s)
        time.sleep(0.02)
    return events, states


def busy_and_priority(monkeypatch, prio_bursts, interval):
    """A busy (never stopping) channel on one set and a priority channel on another."""
    src = SimulatedSource([SimTransmitter(146.52e6, -40), SimTransmitter(462.5625e6, -40, bursts=prio_bursts)])
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    busy = ChannelConfig(name="Busy", frequency=146.52e6, squelch_db=-60, hold_time=2.0, record=True)
    prio = ChannelConfig(name="Prio", frequency=462.5625e6, squelch_db=-60, priority=True, hang_time=0.2)
    cfg = AppConfig(channels=[busy, prio])
    cfg.scan = ScanConfig(enabled=True, listen_time=0.2, dwell_time=0.5, priority_interval=interval)
    return Engine(cfg), src, cfg, busy, prio


def test_priority_check_moves_to_an_active_priority_channel(monkeypatch, audio, tmp_path):
    eng, src, cfg, busy, prio = busy_and_priority(monkeypatch, [(2.0, 4.0)], interval=0.5)
    cfg.recordings_dir = str(tmp_path)
    eng.start()
    try:
        heard = {}
        events, states = run(eng, 3.6, lambda s: heard.setdefault("at", time.time())
                             if s.channels.get(prio.id) and s.channels[prio.id].open else None)
    finally:
        eng.stop()
    events += eng.poll().events
    sp = eng._scan_plan
    p_set = sp.set_index_of(prio.id)
    assert (p_set, "priority") in states                 # it looked while staying on the busy set
    assert (p_set, "active") in states                   # ...and stayed once the priority channel spoke
    assert "at" in heard
    names = [e.channel_name for e in events]
    assert "Prio" in names and "Busy" in names


def test_priority_checks_do_not_split_the_busy_recording(monkeypatch, audio, tmp_path):
    eng, src, cfg, busy, prio = busy_and_priority(monkeypatch, [(100, 101)], interval=0.5)   # silent
    cfg.recordings_dir = str(tmp_path)
    eng.start()
    try:
        events, states = run(eng, 3.5)
    finally:
        eng.stop()
    events += eng.poll().events
    p_set = eng._scan_plan.set_index_of(prio.id)
    looks = sum(1 for i, st in states if i == p_set and st == "priority")
    assert looks >= 3                                     # regular checks...
    busy_events = [e for e in events if e.channel_name == "Busy"]
    assert len(busy_events) == 1                          # ...but one transmission, one recording
    assert busy_events[0].duration > 2.5


def test_no_priority_checks_when_off(monkeypatch, audio):
    eng, src, cfg, busy, prio = busy_and_priority(monkeypatch, [(100, 101)], interval=0.0)
    eng.start()
    try:
        _, states = run(eng, 2.0)
    finally:
        eng.stop()
    assert not any(st == "priority" for _, st in states)
    assert len(src.retunes) <= 2                          # stays on the busy set


def test_listen_in_fixed_mode(monkeypatch, audio):
    src = SimulatedSource([SimTransmitter(146.70e6, -40, audio_hz=900)])
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    cfg = AppConfig(channels=[ChannelConfig(name="A", frequency=146.52e6, squelch_db=-60)])
    eng = Engine(cfg)
    eng.start()
    try:
        assert eng.poll() is not None
        time.sleep(0.5)
        eng.set_listen(ChannelConfig(name="Listen", frequency=146.70e6, squelch_db=-150.0, hold_time=0.0))
        assert eng.listening
        ok = False
        end = time.time() + 5
        while time.time() < end and not ok:
            st = eng.poll().channels.get(LISTEN_ID)
            ok = st is not None and st.open and st.rssi_db > -45
            time.sleep(0.05)
        assert ok
        n = len(audio["a"].written)
        time.sleep(0.5)
        played = np.concatenate(audio["a"].written[n:])
        assert np.std(played) > 0.05                       # heard without being a channel
        eng.set_listen(None)
        time.sleep(0.4)
        assert LISTEN_ID not in eng.poll().channels
        events = eng.poll().events
    finally:
        eng.stop()
    events += eng.poll().events
    assert not any(e.channel_id == LISTEN_ID for e in events)       # never logged or recorded
    assert all(c.id != LISTEN_ID for c in cfg.channels)


def test_listening_pauses_the_scan(monkeypatch, audio):
    src = SimulatedSource([])
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    cfg = AppConfig(channels=[ChannelConfig(name="A", frequency=146.52e6), ChannelConfig(name="B", frequency=462.5625e6)])
    cfg.scan = ScanConfig(enabled=True, listen_time=0.15)
    eng = Engine(cfg)
    eng.start()
    try:
        run(eng, 0.6)
        s = eng.poll()
        center = s.center
        eng.set_listen(ChannelConfig(frequency=center + 100e3))
        _, states = run(eng, 1.0)
        assert states and all(st == "listening" for _, st in states[1:])
        n = len(src.retunes)
        run(eng, 0.6)
        assert len(src.retunes) == n                       # no retunes while listening
        eng.set_listen(None)
        run(eng, 0.8)
        assert len(src.retunes) > n                        # scanning again
    finally:
        eng.stop()


def test_guess_mode():
    assert guess_mode(121.5e6) == "AM" and guess_mode(27.185e6) == "AM"
    assert guess_mode(7.2e6) == "LSB" and guess_mode(14.2e6) == "USB"
    assert guess_mode(146.52e6) == "FM" and guess_mode(462.5625e6) == "FM"


# --------------------------------------------------------------------------- GUI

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


def pump(app, cond, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_click_to_listen_in_the_window(window, app, monkeypatch, audio):
    from sdrscanner.gui import main_window as mw
    src = SimulatedSource([SimTransmitter(146.70e6, -40)])
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    cfg = AppConfig(channels=[ChannelConfig(name="A", frequency=146.52e6)])
    win = window(cfg)
    win.show()
    win.listen_at(146.7e6)                                 # not running: just a hint
    assert win._listen_cfg is None and not win.listen_bar.isVisible()
    win.toggle_running()
    try:
        win.spectrum.listenRequested.emit(146.70031e6)     # what a click on the spectrum sends
        assert win.listen_bar.isVisible() and win.engine.listening
        assert win._listen_cfg.frequency == 146.70e6 and win._listen_cfg.mode == "FM"   # 1.25 kHz raster
        assert win.listen_freq.text() == "146.7000 MHz"
        assert win.spectrum.listen_items[0].isVisible()
        assert pump(app, lambda: win.listen_level.text().endswith("dBFS"))
        win.listen_mode.setCurrentIndex(win.listen_mode.findData("USB"))
        win._listen_mode_changed()
        assert win._listen_cfg.mode == "USB" and win._listen_cfg.bandwidth == 2_700
        win.listen_fine.setValue(150)
        assert win._listen_cfg.fine_tune_hz == 150
        monkeypatch.setattr(mw.ChannelDialog, "exec", lambda self: 1)
        win._listen_add()                                  # becomes a real channel, listening stops
        assert len(cfg.channels) == 2
        added = cfg.channels[-1]
        assert (added.frequency, added.mode, added.fine_tune_hz) == (146.70e6, "USB", 150)
        assert win._listen_cfg is None and not win.listen_bar.isVisible() and not win.engine.listening
        win.listen_at(146.62e6)
        win._escape()                                      # Esc stops listening
        assert win._listen_cfg is None
        win.listen_at(146.62e6)
    finally:
        win.toggle_running()                               # stopping also stops listening
    assert win._listen_cfg is None and not win.listen_bar.isVisible()


def test_single_click_waits_for_a_possible_double_click(app):
    from sdrscanner.gui.spectrum import SpectrumView
    from sdrscanner.gui.view import ViewSettings
    from PySide6.QtWidgets import QWidget
    parent = QWidget()
    sp = SpectrumView(ViewSettings(), parent)
    got = []
    sp.listenRequested.connect(got.append)
    sp._click_hz = 146.7e6
    sp._click_timer.start(50)
    assert pump(app, lambda: got == [146.7e6], 2)
    sp._click_timer.start(200)
    sp._click_timer.stop()                                 # a double-click cancels the listen
    pump(app, lambda: False, 0.4)
    assert got == [146.7e6]
    parent.deleteLater()
