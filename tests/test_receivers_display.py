"""Several receivers: turning extra ones off and on, choosing the main one, and which receiver the
spectrum and the waterfall show."""

from __future__ import annotations

import time

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.config import SOURCE_FILE, SOURCE_RTLTCP, AppConfig, ChannelConfig, RadioConfig
from sdrscanner.engine import Engine
from sdrscanner.receivers import ReceiverPool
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


def test_radio_config_enabled_round_trip():
    assert RadioConfig.from_dict({}).enabled is True
    assert RadioConfig.from_dict({"enabled": False}).enabled is False
    cfg = AppConfig(receivers=[RadioConfig(device_index=1, enabled=False)])
    assert AppConfig.from_dict(cfg.to_dict()).receivers[0].enabled is False


def test_turning_an_extra_receiver_off_and_on_while_running(monkeypatch):
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    cfg = AppConfig(channels=[ChannelConfig(name="a", frequency=152.0e6),
                              ChannelConfig(name="b", frequency=460.0e6),
                              ChannelConfig(name="c", frequency=851.0e6)])
    cfg.receivers = [RadioConfig(device_index=1), RadioConfig(device_index=2)]
    src = lambda c: SimulatedSource([SimTransmitter(152.0e6, -40)], realtime=True, noise_db=-80)  # noqa: E731
    main = Engine(cfg)
    main.source_factory = src
    pool = ReceiverPool(main, cfg)
    pool.sync()
    main.start()
    pool.start()
    try:
        r2, r3 = pool.extra
        end = time.time() + 10
        while time.time() < end and not (r2.running and r3.running):
            time.sleep(0.05)
        assert r2.running and r3.running and r2.config.receiver_filter and r3.config.receiver_filter
        cfg.receivers[0].enabled = False                   # Receiver 2 off
        pool.sync()
        assert pool.extra == [r2, r3]                      # nothing rebuilt
        assert not r2.running and r3.running and not r2.config.receiver_filter
        assert pool.engine_for(2) is None and pool.engine_for(3) is r3 and pool.engine_for(1) is main
        cfg.receivers[0].enabled = True                    # and on again
        pool.sync()
        assert pool.extra == [r2, r3] and r2.running and r2.config.receiver_filter
    finally:
        pool.stop()
        main.stop()


def test_disabled_receivers_are_not_started():
    cfg = AppConfig()
    cfg.receivers = [RadioConfig(device_index=1, enabled=False)]
    pool = ReceiverPool(Engine(cfg), cfg)
    pool.sync()
    started = []
    pool.extra[0].start = lambda: started.append(1)
    pool.start()
    assert not started


# ---------------------------------------------------------------------------- dialog
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_make_main_swaps_dongles_and_keeps_roles(app):
    from sdrscanner.gui.trunking import ReceiversDialog, describe_radio
    main = RadioConfig(device_index=0, gain_db=20.0, bias_tee=True)
    extra = [RadioConfig(device_index=1, role="voice", gain_db=40.0),
             RadioConfig(source=SOURCE_RTLTCP, tcp_host="10.0.0.5", tcp_port=1234)]
    dlg = ReceiversDialog(extra, main=main)
    assert dlg.list.count() == 2 and "follows trunked calls" in dlg.list.item(0).text()
    dlg.list.setCurrentRow(0)
    dlg._make_main()
    new_main, recs = dlg.result_main(), dlg.result_receivers()
    assert dlg.main_changed and new_main.device_index == 1 and new_main.gain_db == 40.0
    assert recs[0].device_index == 0 and recs[0].bias_tee and recs[0].role == "voice"   # the job stays
    assert describe_radio(recs[1]) == "rtl_tcp 10.0.0.5:1234"
    # Unticking turns a receiver off; it keeps its settings.
    from PySide6.QtCore import Qt
    dlg.list.item(1).setCheckState(Qt.Unchecked)
    assert dlg.result_receivers()[1].enabled is False and dlg.result_receivers()[1].tcp_host == "10.0.0.5"
    # A main receiver playing an IQ file can't be swapped out (extra receivers can't play files).
    from unittest import mock
    dlg2 = ReceiversDialog([RadioConfig(device_index=1)], main=RadioConfig(source=SOURCE_FILE, file_path="x.wav"))
    dlg2.list.setCurrentRow(0)
    with mock.patch("sdrscanner.gui.trunking.QMessageBox.information") as info:
        dlg2._make_main()
    assert info.called and not dlg2.main_changed and dlg2.result_main().source == SOURCE_FILE


# ---------------------------------------------------------------------------- main window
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
        w.close()
        w.deleteLater()
    app.processEvents()


def _rows(center, fs, level, n=4):
    return ([center] * n, [np.full(2048, level, np.float32) for _ in range(n)], center, fs)


def test_spectrum_and_waterfall_can_show_different_receivers(window):
    cfg = AppConfig()
    cfg.receivers = [RadioConfig(device_index=1)]
    w = window(cfg)
    sv = w.spectrum
    main, extra = _rows(152.2e6, 2.4e6, -80.0), _rows(851.2e6, 2.4e6, -60.0)
    w._show_spectrum(main, [extra])                       # default: both show the main receiver
    assert not sv.is_split and (sv._lo, sv._wlo) == (151.0, 151.0)
    w.set_display_receiver("waterfall", 2)
    w._show_spectrum(main, [extra])
    assert sv.is_split
    assert (sv._lo, sv._hi) == (151.0, 153.4) and (sv._wlo, sv._whi) == (850.0, 852.4)
    assert sv._wf[0].mean() == pytest.approx(-60.0) and sv._avg.mean() == pytest.approx(-80.0)
    assert sv.wf_plot.getViewBox().viewRange()[0][0] >= 850.0 - 1e-6       # the waterfall's own range
    w.set_display_receiver("spectrum", 2)                 # both on receiver 2: linked again
    w._show_spectrum(main, [extra])
    assert not sv.is_split and (sv._lo, sv._wlo) == (850.0, 850.0)
    # A receiver that is turned off isn't shown: back to the main one.
    cfg.receivers[0].enabled = False
    w._show_spectrum(main, [extra])
    assert (sv._lo, sv._wlo) == (151.0, 151.0)
    w._rebuild_view_source_menus()
    texts = [a.text() for a in w.display_source_menus["waterfall"].actions()]
    assert texts[0].startswith("Receiver 1 (main)") and texts[1].endswith("(off)")


def test_receivers_menu_turns_receivers_on_and_off(window):
    cfg = AppConfig()
    cfg.receivers = [RadioConfig(device_index=1), RadioConfig(device_index=2)]
    w = window(cfg)
    w._rebuild_receiver_menus()
    acts = [a for a in w.receivers_menu.actions() if a.isCheckable()]
    assert len(acts) == 2 and all(a.isChecked() for a in acts)
    acts[1].setChecked(False)
    assert cfg.receivers[1].enabled is False and cfg.receivers[0].enabled is True
    w.set_all_receivers_enabled(False)
    assert not any(r.enabled for r in cfg.receivers)
    w._rebuild_receiver_menus()
    assert any(a.text() == "Turn all extra receivers on" for a in w.receivers_menu.actions())


def test_view_settings_receiver_choices_are_validated():
    from sdrscanner.gui.view import ViewSettings
    v = ViewSettings(spectrum_receiver=0, waterfall_receiver=True).validate()
    assert v.spectrum_receiver == 1 and v.waterfall_receiver == 1
    assert ViewSettings(waterfall_receiver=3).validate().waterfall_receiver == 3
