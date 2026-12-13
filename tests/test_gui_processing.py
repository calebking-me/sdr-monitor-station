"""GUI for the processing chain, calibration and spurs (#1-#9)."""

import numpy as np
import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sdrscanner.config import AppConfig, ChannelConfig  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_channel_dialog_processing_and_scan_pages(app):
    from sdrscanner.gui.channels import ChannelDialog
    c = ChannelConfig(name="X", frequency=146.52e6, nr=0.4, notches=[[1200, 50, 30]], lockout=True, dwell_s=3.0)
    d = ChannelDialog(c, None, "Edit")
    p, sr = d.processing, d.scan_rec
    assert p.nr.value() == 40 and p.notch_rows[0][0].isChecked() and sr.lockout.isChecked()
    assert sr.dwell_on.isChecked() and sr.dwell.value() == 3.0
    p.if_nr.setValue(25)
    p.vad.setChecked(True)
    p.eq[0].setValue(4)
    p.notch_rows[0][0].setChecked(False)
    sr.dwell_on.setChecked(False)
    sr.every.setValue(4)
    sr.post.setValue(2.0)
    d.apply()
    assert (c.if_nr, c.vad, c.eq_low_db, c.notches, c.dwell_s, c.scan_every, c.post_roll) == \
        (0.25, True, 4.0, [], -1.0, 4, 2.0)


def test_radio_settings_noise_blanker_and_corrections(app):
    from sdrscanner.gui.settings import SettingsDialog
    cfg = AppConfig()
    d = SettingsDialog(cfg)
    d.nb.setValue(12)
    d.dcfix.setChecked(True)
    d.iqfix.setChecked(True)
    d.apply()
    assert cfg.noise_blanker == 12 and cfg.radio.dc_correction and cfg.radio.iq_correction


class _FakeEngine:
    running = True

    def __init__(self, result):
        self.measure_result = None
        self._result = result
        self.changed = 0

    def measure_reference(self, freq, seconds):
        self.measure_result = dict(self._result, freq=freq)

    def radio_changed(self):
        self.changed += 1


def test_calibration_dialog_applies_the_suggestion(app):
    from sdrscanner.gui.calibration import CalibrationDialog
    cfg = AppConfig()
    eng = _FakeEngine({"offset_hz": -4875.0, "snr_db": 60.0, "ppm": -30.0, "suggested_ppm": 30})
    d = CalibrationDialog(eng, cfg)
    d.preset.setCurrentIndex(7)                         # NOAA 162.550
    assert abs(d.freq.value() - 162.55) < 1e-6
    d.measure()
    d._poll()
    assert d.apply_btn.isEnabled() and "30 ppm" in d.result_label.text()
    d.apply_correction()
    assert cfg.radio.ppm == 30 and eng.changed == 1
    eng._result = {"error": "No steady carrier found"}
    d.measure()
    d._poll()
    assert "No steady carrier" in d.result_label.text() and not d.apply_btn.isEnabled()


def test_spur_dialog_learns_and_saves(app):
    from sdrscanner.gui.calibration import SpurDialog

    class Spec:
        _lo, _hi = 145.0, 147.4

        def __init__(self):
            s = np.random.default_rng(3).normal(-100, 1.0, 2048)
            s[500] += 25
            self._avg = s

        def _freq_axis(self, n):
            return self._lo + (np.arange(n) + 0.5) * (self._hi - self._lo) / n

    cfg = AppConfig()
    d = SpurDialog(cfg, Spec())
    d.learn()
    assert d.table.rowCount() == 1 and "1 added" in d.note.text()
    d.learn()                                           # the same spur is not added twice
    assert d.table.rowCount() == 1
    d.accept()
    assert len(cfg.spurs) == 1 and abs(cfg.spurs[0][0] - (145.0 + 500.5 * 2.4 / 2048) * 1e6) < 2000


def test_prefs_dialog_round_trip(app):
    from sdrscanner.gui.prefs import PrefsDialog
    from sdrscanner.prefs import StreamConfig, UserPrefs
    chans = [ChannelConfig(name="A"), ChannelConfig(name="B")]
    p = UserPrefs(record_format="flac", retention_days=30, streams=[StreamConfig(name="Feed", host="10.0.0.2")])
    d = PrefsDialog(p, chans)
    assert d.fmt.currentData() == "flac" and d.days.value() == 30
    d.gb.setValue(5)
    d.replay.setValue(120)
    ed = d.streams
    assert ed.name.text() == "Feed" and ed.host.text() == "10.0.0.2"
    ed.enabled.setChecked(True)
    ed.kind.setCurrentIndex(ed.kind.findData("rtp"))
    ed.which.item(1).setSelected(True)
    ed._add()
    ed.name.setText("Second")
    d.apply()
    assert p.retention_gb == 5 and p.replay_seconds == 120
    assert [s.name for s in p.streams] == ["Feed", "Second"]
    assert p.streams[0].enabled and p.streams[0].kind == "rtp" and p.streams[0].channels == [chans[1].id]
