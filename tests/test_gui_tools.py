"""GUI tests for: adding all enabled channels to a monitor list, playing the Activity log's recordings one
after another, the bug report, and the recordings folder's storage limit."""

import pytest

pytest.importorskip("PySide6.QtWidgets", reason="Qt libraries not available")

from PySide6.QtWidgets import QApplication  # noqa: E402

from sdrscanner.config import AppConfig, ChannelConfig, ChannelGroup  # noqa: E402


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


def _cfg() -> AppConfig:
    chans = [ChannelConfig(name=f"C{i}", frequency=150e6 + i * 25e3, enabled=(i != 2)) for i in range(5)]
    return AppConfig(channels=chans, groups=[ChannelGroup("Fire", [chans[0].id])])


# ---------------------------------------------------------------------------- monitor lists
def test_add_all_enabled_channels_to_a_monitor_list(window):
    cfg = _cfg()
    win = window(cfg)
    enabled = [c.id for c in cfg.channels if c.enabled]
    win._fill_add_enabled_menu()
    labels = [a.text() for a in win.add_enabled_menu.actions() if a.text()]
    assert labels == ["Fire (+3)", "New list…"]
    assert win.add_enabled_to_list("Fire") == 3
    assert cfg.group("Fire").ids == enabled                          # in order, nothing twice
    assert win.add_enabled_to_list("Fire") == 0
    win._fill_add_enabled_menu()
    assert not win.add_enabled_menu.actions()[0].isEnabled()        # nothing left to add
    assert win.add_enabled_to_list("Night") == 4                     # a new list is made
    assert cfg.group("Night").ids == enabled
    assert win.list_combo.findData("Night") >= 0


def test_lists_dialog_adds_all_enabled(window):
    from sdrscanner.gui.lists import ListsDialog
    cfg = _cfg()
    win = window(cfg)
    dlg = ListsDialog(cfg, win, select="Fire")
    texts = [dlg.members.item(i).text() for i in range(dlg.members.count())]
    assert texts[2].endswith("— disabled") and not texts[1].endswith("— disabled")
    assert dlg.add_all_enabled() == 3
    assert sorted(dlg.result_groups()[0].ids) == sorted(c.id for c in cfg.channels if c.enabled)
    assert cfg.group("Fire").ids == [cfg.channels[0].id]             # the dialog works on a copy
    dlg.groups.clear()
    dlg._refresh_lists()
    assert not dlg.enabled_b.isEnabled() and dlg.add_all_enabled() == 0


# ---------------------------------------------------------------------------- Activity log player
class FakePlayer:
    """Stands in for the audio output: a recording 'plays' until the test says it ended."""

    def __init__(self):
        self.played: list[tuple[str, str]] = []
        self.paused = False
        self.volume = 1.0
        self._done = True
        self.closed = False

    def play(self, path, device_key=""):
        from pathlib import Path
        if Path(path).name == "broken.wav":
            raise ValueError("not a recording")
        self.played.append((Path(path).name, device_key))
        self._done = False
        return 2.0

    def stop(self):
        self._done = True

    def done(self):
        return self._done

    def position(self):
        return 0.5

    def set_paused(self, on):
        self.paused = on

    def close(self):
        self.closed = True

    def end(self):
        self._done = True


def _log_window(window, tmp_path, names):
    """A window whose Activity log has a row per name (oldest first); '' = not recorded, a name ending in
    '.gone' = recorded but deleted since."""
    import time as _t
    from sdrscanner.activity import ActivityEvent
    cfg = AppConfig(channels=[ChannelConfig(name="Fire", frequency=154e6, audio_device="Speakers")])
    win = window(cfg)
    fake = FakePlayer()
    win.log_player.player = fake
    t = _t.time()
    for i, name in enumerate(names):
        path = ""
        if name:
            path = str(tmp_path / name)
            if not name.endswith(".gone"):
                (tmp_path / name).write_bytes(b"RIFF")
        win._add_event(ActivityEvent(cfg.channels[0].id if i == 0 else "other", f"Ch{i}", 154e6, t + i,
                                     t + i + 1, -40.0, None, path))
    return win, fake


def test_log_player_plays_recordings_one_after_another(window, tmp_path):
    win, fake = _log_window(window, tmp_path, ["a.wav", "", "b.wav.gone", "c.wav", "broken.wav", "d.wav"])
    lp = win.log_player
    gain = win.engine.shared_audio
    assert lp.order.currentData() == "oldest" and lp.auto.isChecked() and lp.mute_live.isChecked()
    assert lp.play()                                           # nothing selected: the oldest first
    assert fake.played == [("a.wav", "Speakers")]             # on its channel's output device
    assert gain.gain == 0.0 and "Playing: Ch0" in lp.status.text() and "0:00 / 0:02" in lp.status.text()
    assert win.log_table.selectionModel().selectedRows()[0].row() == 5
    fake.end()
    lp._tick()                                                 # skips the unrecorded and the deleted ones
    assert [p for p, _ in fake.played] == ["a.wav", "c.wav"] and lp.playing
    fake.end()
    lp._tick()                                                 # the broken file is reported and skipped
    assert [p for p, _ in fake.played] == ["a.wav", "c.wav", "d.wav"]
    fake.end()
    lp._tick()
    assert not lp.playing and gain.gain == 1.0 and lp.status.text() == "Played to the end of the log"


def test_log_player_order_skip_pause_and_stop(window, tmp_path):
    win, fake = _log_window(window, tmp_path, ["a.wav", "b.wav", "c.wav"])
    lp = win.log_player
    gain = win.engine.shared_audio
    lp.order.setCurrentIndex(lp.order.findData("newest"))
    win._log_double_clicked(0, 2)                              # the newest row
    assert [p for p, _ in fake.played] == ["c.wav"]
    assert lp.skip(1) and fake.played[-1][0] == "b.wav"
    assert lp.skip(-1) and fake.played[-1][0] == "c.wav"
    assert not lp.skip(-1)                                     # nothing newer
    lp.pause_b.setChecked(True)
    assert fake.paused and gain.gain == 1.0                    # live audio back while paused
    fake.end()
    lp._tick()
    assert lp.playing and fake.played[-1][0] == "c.wav"        # paused: doesn't move on
    lp.pause_b.setChecked(False)                               # it ended while paused: on to the next
    assert not fake.paused and gain.gain == 0.0 and fake.played[-1][0] == "b.wav"
    lp.auto.setChecked(False)
    fake.end()
    lp._tick()
    assert not lp.playing and gain.gain == 1.0                 # one only
    assert fake.played[-1][0] == "b.wav"
    lp.mute_live.setChecked(False)
    assert lp.play(1) and gain.gain == 1.0
    lp.mute_live.setChecked(True)
    assert gain.gain == 0.0
    win._clear_log()
    assert not lp.playing and gain.gain == 1.0
    assert lp.play() is False and lp.status.text() == "The log is empty"


def test_log_player_mutes_every_receiver_and_lost_rows(window, tmp_path):
    from sdrscanner.config import RadioConfig
    win, fake = _log_window(window, tmp_path, ["a.wav", ""])
    win.config.receivers = [RadioConfig(device_index=1)]
    win.pool.sync(win.config)
    assert win.pool.extra[0].shared_audio is win.engine.shared_audio   # one gain for every receiver
    win._log_double_clicked(0, 1)                               # not recorded: nothing plays
    assert fake.played == [] and "not recorded" in win.statusBar().currentMessage()
    assert win.log_player.play(1) and win.pool.extra[0].shared_audio.gain == 0.0
    win.log_table.removeRow(1)                                  # trimmed from the log while playing
    win.log_player._tick()
    assert not win.log_player.playing and win.engine.shared_audio.gain == 1.0
    win.close()
    assert fake.closed


def test_reading_recordings_for_playback(tmp_path):
    import numpy as np
    from sdrscanner.activity import make_recorder
    from sdrscanner.playback import read_recording, resample
    tone = (0.5 * np.sin(2 * np.pi * 440 * np.arange(48_000) / 48_000)).astype(np.float32)
    for fmt in ("wav", "flac"):
        rec = make_recorder(tmp_path, "Fire", 154e6, 1_700_000_000.0 + len(fmt), fmt)
        rec.write(tone)
        rec.close()
        x, rate = read_recording(rec.path)
        assert rate == 16_000 and abs(len(x) - 16_000) < 10 and 0.45 < np.abs(x).max() < 0.55
        y = resample(x, rate, 48_000)
        assert abs(len(y) - 48_000) < 30
    (tmp_path / "junk.wav").write_bytes(b"not a wav file")
    with pytest.raises((ValueError, OSError)):
        read_recording(tmp_path / "junk.wav")


# ---------------------------------------------------------------------------- bug report
def test_bug_report_has_the_users_words_logs_and_no_secrets(window, tmp_path, monkeypatch):
    import json
    import zipfile
    from sdrscanner.config import user_config_dir
    from sdrscanner.gui.bugreport import png_bytes
    from sdrscanner.prefs import StreamConfig
    cfg = _cfg()
    win = window(cfg)
    win.prefs.streams = [StreamConfig(kind="icecast", password="hunter2", host="radio.example.com")]
    win.prefs.alerts = {"smtp_password": "s3cret", "to": "someone@example.com",
                        "webhook_url": "https://hooks.example.com/services/T000/B000/XYZ"}
    win.prefs.api = {"enabled": True, "token": "abcd1234"}
    win.plugins.set_settings("p25", {"decoder": str(__import__("pathlib").Path.home() / "dsd" / "dsd-fme.exe")})
    win.messages.appendPlainText("[12:00:01] Plugin P25 trunking: band plan not received yet")
    folder = user_config_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "crash.txt").write_text("Traceback (most recent call last):\nOSError: [WinError 6] The handle is invalid\n")
    shot = png_bytes(win.grab())
    out, archive = win.save_bug_report({"what": "The log won't save: see https://example.com/my/page",
                                        "expected": "", "steps": "1. Start\n2. Save the log"},
                                       shot, folder=tmp_path)
    files = sorted(p.name for p in out.iterdir())
    assert files == ["REPORT.md", "report.json", "screenshot.png", "settings.json"]
    assert (out / "screenshot.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    md = (out / "REPORT.md").read_text(encoding="utf-8")
    # The user's words come first and are kept as written; then the summary, receivers, plugins, logs.
    order = [md.index(h) for h in ("## What happened", "## Steps", "## Summary", "## Receivers", "## Plugins",
                                   "## Messages", "## Errors", "## Settings")]
    assert order == sorted(order) and "## What the user expected" not in md
    assert "https://example.com/my/page" in md and "band plan not received yet" in md
    assert "[WinError 6]" in md and "| 1 | RTL-SDR #0 |" in md and "| p25 |" in md
    everything = md + (out / "report.json").read_text(encoding="utf-8") + (out / "settings.json").read_text(
        encoding="utf-8")
    for secret in ("hunter2", "s3cret", "abcd1234", "someone@example.com", "XYZ", str(__import__("pathlib").Path.home())):
        assert secret not in everything, secret
    settings = json.loads((out / "settings.json").read_text(encoding="utf-8"))
    assert settings["preferences"]["streams"][0]["password"] == "<hidden>"
    assert settings["preferences"]["api"]["token"] == "<hidden>"
    assert settings["plugin_settings"]["p25"]["decoder"].startswith("~")
    assert len(settings["profile"]["channels"]) == 5 and "geometry" not in settings["view"]
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["comments"]["steps"] == "1. Start\n2. Save the log"
    assert report["environment"]["program"].startswith("SDR Scanner")
    with zipfile.ZipFile(archive) as z:
        assert sorted(n.split("/")[-1] for n in z.namelist()) == files
    # Without logs, settings or a screenshot (the user's choice), those are left out.
    out2, _ = win.save_bug_report({"what": "x"}, None, logs=False, settings=False, folder=tmp_path)
    assert out2 != out and sorted(p.name for p in out2.iterdir()) == ["REPORT.md", "report.json", "settings.json"]
    assert "WinError" not in (out2 / "REPORT.md").read_text(encoding="utf-8")
    assert json.loads((out2 / "settings.json").read_text(encoding="utf-8")) == {}


def test_bug_report_dialog_and_hotkey(window, monkeypatch):
    from PySide6.QtGui import QKeySequence
    from sdrscanner.gui.bugreport import BugReportDialog
    win = window()
    assert win.act_bug.shortcut() == QKeySequence("Ctrl+Shift+B") and win.act_bug in win.actions()
    dlg = BugReportDialog(win.grab(), win)
    dlg.what.setPlainText("  It froze  ")
    assert dlg.comments() == {"what": "It froze", "expected": "", "steps": ""}
    assert dlg.include_shot.isChecked() and dlg.include_logs.isChecked() and dlg.include_settings.isChecked()
    assert not BugReportDialog(None, win).include_shot.isEnabled()
    saved = []
    monkeypatch.setattr("sdrscanner.gui.bugreport.BugReportDialog.exec", lambda self: 0)
    monkeypatch.setattr(win, "save_bug_report", lambda *a, **k: saved.append(a))
    win.report_bug()                                           # cancelled: nothing saved
    assert saved == []


def test_redaction_rules():
    from sdrscanner.bugreport import clean_text, redact
    r = redact({"password": "x", "api_key": "y", "keywords": "fire", "author": "me", "token": "",
                "nested": [{"smtpPassword": "z", "url": "https://u:p@host.example/a/b?k=v"}], "port": 8000})
    assert r == {"password": "<hidden>", "api_key": "<hidden>", "keywords": "fire", "author": "me", "token": "",
                 "nested": [{"smtpPassword": "<hidden>", "url": "https://host.example/…"}], "port": 8000}
    assert clean_text("mail me@x.org or see http://10.0.0.5:8080/") == "mail <e-mail> or see http://10.0.0.5:8080"


# ---------------------------------------------------------------------------- recordings storage limit
def _recordings(folder, sizes_ages):
    """Recordings named like the program's, with sizes (bytes) and ages (seconds)."""
    import os
    import time as _t
    now = _t.time()
    out = []
    for i, (size, age) in enumerate(sizes_ages):
        f = folder / f"20261201_12{i:04d}_Fire_154.1000MHz.wav"
        f.write_bytes(b"x" * size)
        os.utime(f, (now - age, now - age))
        out.append(f)
    return out


def test_storage_limit_in_radio_settings(window, tmp_path):
    from sdrscanner.gui.settings import SettingsDialog
    rec = tmp_path / "rec"
    rec.mkdir()
    _recordings(rec, [(600_000, 3600), (400_000, 600)])
    (rec / "iq_20261201_120000.sigmf-data").write_bytes(b"x" * 2_000_000)
    cfg = AppConfig(recordings_dir=str(rec))
    win = window(cfg)
    dlg = SettingsDialog(cfg, win, prefs=win.prefs)
    assert dlg.limit.value() == 0.0 and dlg.limit.specialValueText() == "no limit"
    assert dlg.usage.text() == ("Recordings now: 976.6 KB in 2 files; other files (IQ recordings, your own): "
                                "1.9 MB, never deleted")
    dlg.limit.setValue(0.5)
    dlg.apply()
    assert win.prefs.retention_gb == 0.5 and "retention_gb" not in cfg.to_dict()    # per user, not in profiles
    assert SettingsDialog(cfg, win, prefs=win.prefs).limit.value() == 0.5
    assert not SettingsDialog(cfg, win).limit.isEnabled()


def test_storage_limit_cleans_up_in_the_background(window, tmp_path):
    rec = tmp_path / "rec"
    rec.mkdir()
    files = _recordings(rec, [(500_000, 7200), (500_000, 3600), (500_000, 1800), (500_000, 30)])
    mine = rec / "holiday.wav"
    mine.write_bytes(b"x" * 3_000_000)
    win = window(AppConfig(recordings_dir=str(rec)))
    win.prefs.retention_gb = 1_200_000 / 1024 ** 3          # room for two of the four
    assert win.clean_recordings_now() and win.cleaner.wait()
    win._collect_cleanup()
    assert [f.exists() for f in files] == [False, False, True, True] and mine.exists()
    assert win._rec_bytes == 1_000_000
    assert "deleted 2 old recording(s), 1.0 MB, keeping them under" in win.messages.toPlainText()
    # A new recording that takes the folder past the limit brings the next clean-up forward.
    win._cleanup_due = 1e18
    new = _recordings(rec, [(500_000, 10)])[0]
    win._note_recording(str(new))
    assert win._cleanup_due == 0.0 and win._rec_bytes == 1_500_000
    # Recordings less than two minutes old are never deleted, even over the limit.
    assert win.clean_recordings_now() and win.cleaner.wait()
    win._collect_cleanup()
    assert not files[2].exists() and files[3].exists() and new.exists()
    win.prefs.retention_gb = 0.0
    assert not win.clean_recordings_now()                   # no limit, no age: nothing to do


def test_cleanup_failure_is_reported_not_raised(window, tmp_path, monkeypatch):
    import sdrscanner.activity as act
    win = window(AppConfig(recordings_dir=str(tmp_path)))
    win.prefs.retention_gb = 1.0
    monkeypatch.setattr(act, "cleanup_recordings", lambda *a, **k: 1 / 0)
    assert win.clean_recordings_now() and win.cleaner.wait()
    win._collect_cleanup()
    assert "Recording clean-up failed: ZeroDivisionError" in win.messages.toPlainText()


# ---------------------------------------------------------------------------- several dongles
def test_click_to_listen_uses_the_dongle_that_covers_the_frequency(window, monkeypatch):
    from sdrscanner.config import RadioConfig
    cfg = AppConfig(channels=[ChannelConfig(name="a", frequency=151e6)])
    cfg.receivers = [RadioConfig(device_index=1), RadioConfig(device_index=2, role="voice")]
    win = window(cfg)
    win.pool.sync(cfg)
    main, rx2, rx3 = win.engine, *win.pool.extra
    listened = {}
    for e, centre in ((main, 151e6), (rx2, 851e6), (rx3, 852e6)):
        e._running, e._center, e._fs = True, centre, 2.4e6   # as if receiving there
        monkeypatch.setattr(e, "set_listen", lambda c, e=e: listened.__setitem__(e.name or "main", c))
    try:
        win.listen_at(851.5e6)                               # only the second dongle covers it
        assert win._listen_engine is rx2 and listened["Receiver 2"].frequency == 851.5e6
        win.listen_at(151.2e6)                               # back on the main one; the other stops
        assert win._listen_engine is main and listened["Receiver 2"] is None
        assert listened["main"].frequency == 151.2e6
        win.listen_at(852.9e6)                               # a dongle that follows trunked calls isn't used
        assert win._listen_engine is main and "Receiver 3" not in listened
        rx2._center = 151e6                                  # both cover it: the one the spectrum shows
        win.view.spectrum_receiver = 2
        win.listen_at(151.1e6)
        assert win._listen_engine is rx2
        win.stop_listening()
        assert listened["Receiver 2"] is None and win._listen_cfg is None
    finally:
        for e in (main, rx2, rx3):
            e._running = False


def test_extra_receivers_have_the_main_receivers_radio_options(window):
    from sdrscanner.config import RadioConfig
    from sdrscanner.gui.trunking import ReceiversDialog
    cfg = AppConfig()
    cfg.receivers = [RadioConfig(device_index=1, bias_tee=True, direct_sampling="q", upconverter_hz=125e6)]
    win = window(cfg)
    dlg = ReceiversDialog(cfg.receivers, win, main=cfg.radio)
    assert dlg.bias.isChecked() and dlg.direct.currentData() == "q" and dlg.upconv.value() == 125.0
    dlg.dcfix.setChecked(True)
    dlg.iqfix.setChecked(True)
    dlg.bias.setChecked(False)
    r = dlg.result_receivers()[0]
    assert r.dc_correction and r.iq_correction and not r.bias_tee
    assert r.upconverter_hz == 125e6 and r.direct_sampling == "q"
    assert cfg.receivers[0].bias_tee                              # the dialog works on a copy
    win.pool.sync(cfg)
    win.view.fft_size = 4096
    win._apply_view()
    assert [e.spectrum_fft for e in win.pool.engines] == [4096, 4096]


def test_web_api_and_headless_remote_controls_see_every_receiver(monkeypatch):
    from sdrscanner.config import RadioConfig
    from sdrscanner.engine import ChannelStatus, Engine
    from sdrscanner.receivers import ReceiverPool
    from sdrscanner.services import apply_to_engine
    from sdrscanner.webapi import build_snapshot
    near, far = ChannelConfig(name="near", frequency=151e6), ChannelConfig(name="far", frequency=851e6)
    cfg = AppConfig(channels=[near, far])
    cfg.receivers = [RadioConfig(device_index=1)]
    main = Engine(cfg)
    pool = ReceiverPool(main, cfg)
    pool.sync()
    rx2 = pool.extra[0]
    main._status = {near.id: ChannelStatus(state="idle", rssi_db=-50.0),
                    far.id: ChannelStatus(state="not_in_list")}
    rx2._status = {far.id: ChannelStatus(state="active", rssi_db=-30.0, open=True)}
    snap = build_snapshot(main, cfg, [rx2])
    by = {c["name"]: c for c in snap["channels"]}
    assert by["far"]["state"] == "active" and by["far"]["open"] and by["far"]["rssi_db"] == -30.0
    assert by["near"]["state"] == "idle" and [r["number"] for r in snap["status"]["receivers"]] == [1, 2]
    listened = {}
    for e, centre in ((main, 151e6), (rx2, 851e6)):
        e._running, e._center, e._fs = True, centre, 2.4e6
        monkeypatch.setattr(e, "set_listen", lambda c, e=e: listened.__setitem__(e.name or "main", c))
    try:
        apply_to_engine(main, cfg, "listen", {"frequency": 851.2e6}, pool)
        assert listened["Receiver 2"].frequency == 851.2e6 and listened["main"] is None
        apply_to_engine(main, cfg, "stop_listen", {}, pool)
        assert listened == {"main": None, "Receiver 2": None}
        apply_to_engine(main, cfg, "listen", {"frequency": 400e6})          # nobody covers it: the main one
        assert listened["main"].frequency == 400e6
    finally:
        for e in (main, rx2):
            e._running = False
