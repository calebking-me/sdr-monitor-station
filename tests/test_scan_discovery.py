"""Scanning and discovery: weighting and dwell (#16), lockouts (#15), search (#13), finds to
channels (#14) and scheduling (#17)."""

from __future__ import annotations

import time
from datetime import datetime

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import AppConfig, ChannelConfig, ScanConfig
from sdrscanner.engine import Engine
from sdrscanner.scan import ScanController
from sdrscanner.schedule import Rule, ScheduleApplier, Scheduler, clean_rules
from sdrscanner.search import Hit, SearchController, SearchSettings, channel_for_hit, find_peaks
from sdrscanner.tools.sim_source import SimTransmitter, SimulatedSource


class _Audio:
    def __init__(self, *a):
        self.enabled = False

    def write(self, *a):
        pass

    def close_unused(self, keep):
        pass

    def close_all(self):
        pass


# ---------------------------------------------------------------------------- weighting (#16)

def test_sets_checked_every_nth_pass():
    ctl = ScanController(ScanConfig(), 3, 0)
    ctl.set_weights([1, 3, 1], [None] * 3)
    visits = []
    for _ in range(18):
        nxt = ctl.next_index(weighted=True)
        ctl.enter(nxt)
        visits.append(nxt)
    assert visits.count(1) <= visits.count(0) / 3 + 1.5       # set 1 only every third pass
    assert visits.count(1) >= 2
    ctl.enter(0)
    assert ctl.next_index() == 1                              # stepping by hand reaches every set


def test_all_sets_weighted_never_stalls():
    ctl = ScanController(ScanConfig(), 2, 0)
    ctl.set_weights([5, 5], [None, None])
    assert ctl.next_index(weighted=True) in (0, 1)


def test_per_set_dwell():
    cfg = ScanConfig(listen_time=0.2, dwell_time=5.0)
    ctl = ScanController(cfg, 2, 0)
    ctl.set_weights([1, 1], [0.5, None])
    assert not ctl.update(0.1, True)
    assert not ctl.update(0.3, False)
    assert ctl.update(0.3, False)                             # 0.6 s quiet > own 0.5 s dwell (not 5 s)


# ---------------------------------------------------------------------------- lockout (#15)

def test_lockouts_leave_reception():
    a = ChannelConfig(name="A", frequency=146.52e6)
    b = ChannelConfig(name="B", frequency=146.55e6, lockout=True)
    c = ChannelConfig(name="C", frequency=146.58e6)
    cfg = AppConfig(channels=[a, b, c])
    cfg.session_lockouts.add(c.id)
    assert [x.name for x in cfg.monitored_channels()] == ["A"]
    assert cfg.is_locked_out(b) and cfg.is_locked_out(c) and not cfg.is_locked_out(a)
    again = AppConfig.from_dict(cfg.to_dict())
    assert [x.name for x in again.monitored_channels()] == ["A", "C"]   # session lockouts aren't saved


# ---------------------------------------------------------------------------- search (#13)

def _row(n=2048, fs=2.4e6, center=146e6, peaks=()):
    rng = np.random.default_rng(0)
    row = rng.normal(-100, 1.0, n)
    freqs = center + (np.arange(n) + 0.5 - n / 2) * fs / n
    for f, lvl in peaks:
        i = int(np.argmin(np.abs(freqs - f)))
        row[i - 2:i + 3] = lvl
    return row, freqs


def test_find_peaks():
    row, freqs = _row(peaks=[(146.52e6, -70), (145.5e6, -85)])
    found = find_peaks(row, freqs, 10)
    assert len(found) == 2
    assert abs(found[0][0] - 145.5e6) < 3000 and abs(found[1][0] - 146.52e6) < 3000


def test_search_controller_snaps_and_ignores_edges_spurs_and_lockouts():
    s = SearchSettings(start_hz=145e6, stop_hz=147e6, step_hz=12_500, dwell_s=0.1, threshold_db=10,
                       lockouts=[[146.2e6, 5000]])
    ctl = SearchController(s, 2.4e6, spurs=[[145.8e6, 5000]],
                           channels=[ChannelConfig(name="Simplex", frequency=146.52e6)])
    assert len(ctl.centers) == 2
    c = ctl.center
    row, _ = _row(center=c, peaks=[(146.5203e6, -70), (145.8e6, -70), (146.2e6, -70),
                                   (c + 1.15e6, -70), (c, -60)])
    nxt = ctl.update(c, row, 0.2, 1000.0)
    assert nxt == ctl.centers[1]
    hits = {h.frequency: h for h in ctl.snapshot()}
    assert set(hits) == {146_525_000} or set(hits) == {146_512_500, 146_525_000} or 146_525_000 in hits
    assert all(f not in hits for f in (145_800_000, 146_200_000))      # spur, lockout
    h = hits[146_525_000]
    assert h.channel == "Simplex" and h.snr_db > 20


def test_search_through_the_engine(monkeypatch):
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    txs = [SimTransmitter(146.52e6, -45), SimTransmitter(147.30e6, -50)]
    src = SimulatedSource(txs, realtime=False, noise_db=-80)
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    eng = Engine(AppConfig(channels=[ChannelConfig(name="Simplex", frequency=146.52e6)]))
    eng.start()
    try:
        eng.start_search(SearchSettings(start_hz=144e6, stop_hz=148e6, dwell_s=0.2))
        end = time.time() + 40
        while time.time() < end and not (eng.search and eng.search.sweeps >= 1):
            time.sleep(0.05)
        hits = {round(h.frequency / 1e3): h for h in eng.search.snapshot()}
    finally:
        eng.stop_search()
        time.sleep(0.2)
        eng.stop()
    assert 146520 in hits and 147300 in hits, sorted(hits)
    assert hits[146520].channel == "Simplex" and not hits[147300].channel
    assert len(src.retunes) >= 2


def test_finds_become_channels():
    ch = channel_for_hit(Hit(146.52e6, -60, 30, 14_000, 0, 0))
    assert ch.mode == "FM" and ch.bandwidth == 12_500 and ch.frequency == 146.52e6
    assert channel_for_hit(Hit(162.55e6, -60, 30, 20_000, 0, 0)).bandwidth == 25_000
    air = channel_for_hit(Hit(121.5e6, -60, 30, 6_000, 0, 0))
    assert air.mode == "AM" and air.bandwidth == 8_000


# ---------------------------------------------------------------------------- schedule (#17)

def test_rules_and_midnight():
    night = Rule(action="receive", start="22:00", end="06:00", days=[4])          # Friday night
    assert night.active(datetime(2026, 12, 11, 23, 0))                            # Fri 23:00
    assert night.active(datetime(2026, 12, 12, 5, 59))                            # Sat 05:59 (Fri's rule)
    assert not night.active(datetime(2026, 12, 12, 6, 0))
    assert not night.active(datetime(2026, 12, 12, 23, 0))                        # Saturday night: no
    day = Rule(action="scan", start="08:00", end="17:00", days=[0, 1, 2, 3, 4])
    assert day.active(datetime(2026, 12, 14, 8, 0)) and not day.active(datetime(2026, 12, 13, 9, 0))
    assert "weekdays" in day.describe()


def test_scheduler_edges_and_applier():
    rules = [Rule(action="list", start="08:00", end="09:00", value="Commute"),
             Rule(action="receive", start="08:30", end="10:00")]

    class App:
        running = False
        lst = "All"
        scan = False
        log = []

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

        def active_list(self):
            return self.lst

        def set_list(self, name):
            self.lst = name

        def scanning(self):
            return self.scan

        def set_scan(self, on):
            self.scan = on

        def message(self, text):
            self.log.append(text)

    app = App()
    sch, applier = Scheduler(), ScheduleApplier(app)
    applier.apply(sch.tick(rules, datetime(2026, 12, 14, 8, 10)))
    assert app.lst == "Commute" and not app.running
    applier.apply(sch.tick(rules, datetime(2026, 12, 14, 8, 40)))
    assert app.running
    assert sch.tick(rules, datetime(2026, 12, 14, 8, 41)) == []                  # no edge, no action
    applier.apply(sch.tick(rules, datetime(2026, 12, 14, 9, 5)))
    assert app.lst == "All" and app.running                                      # list restored
    applier.apply(sch.tick(rules, datetime(2026, 12, 14, 10, 1)))
    assert not app.running and len(app.log) == 4


def test_rules_are_validated_and_saved():
    warnings = []
    rules = clean_rules([{"action": "receive", "start": "07:00", "end": "08:00", "days": [0, 9, "x", 3]},
                         {"action": "explode", "start": "07:00", "end": "08:00"},
                         {"action": "scan", "start": "25:00", "end": "08:00"}, "junk"], warnings.append)
    assert len(rules) == 1 and rules[0].days == [0, 3] and len(warnings) == 2
    cfg = AppConfig.from_dict({"schedule": [{"action": "list", "start": "06:00", "end": "07:30",
                                             "value": "Morning"}]})
    assert AppConfig.from_dict(cfg.to_dict()).schedule[0].value == "Morning"


# ---------------------------------------------------------------------------- GUI

@pytest.fixture(scope="module")
def app():
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_schedule_dialog_round_trip(app):
    from sdrscanner.gui.schedule import ScheduleDialog
    d = ScheduleDialog([Rule(action="list", start="06:30", end="07:15", days=[5, 6], value="Wx")], ["Wx", "Air"])
    (r,) = d.rules()
    assert (r.action, r.start, r.end, r.days, r.value) == ("list", "06:30", "07:15", [5, 6], "Wx")
    d._add_row(Rule())
    assert len(d.rules()) == 2


def test_search_panel(app):
    from sdrscanner.gui.search import SearchPanel
    s = SearchSettings()
    p = SearchPanel(s)
    started = []
    p.startRequested.connect(started.append)
    p.start.setValue(150.0)
    p.stop.setValue(140.0)                       # swapped: fixed up
    p.go.setChecked(True)
    assert started and started[0].start_hz == 140e6 and started[0].stop_hz == 151e6
    hits = [Hit(146.52e6, -60, 30, 12000, time.time(), time.time(), 3, "Simplex")]
    p.update_hits(hits, 0, 0, 2)
    assert p.table.rowCount() == 1 and p.table.item(0, 7).text() == "Simplex"
    added = []
    p.addChannel.connect(added.append)
    p.table.selectRow(0)
    p._add()
    p._lock()
    assert added and s.lockouts and s.lockouts[0][0] == 146.52e6
