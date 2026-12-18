"""Main application window."""

from __future__ import annotations

import html
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, QEvent, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QFont, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QHeaderView,
    QInputDialog,
    QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSpinBox,
    QSplitter,
    QSystemTrayIcon, QTableWidget, QTableWidgetItem, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from .. import __version__
from ..activity import ActivityEvent, event_row, export_csv
from ..channel_io import export_channels_csv, import_channels_csv
from ..config import (
    DEFAULT_BANDWIDTH, MAX_CHANNELS, MAX_GROUPS, MAX_SCAN_DWELL, MAX_SCAN_LISTEN, MIN_SCAN_LISTEN, MODE_AM,
    MODE_FM, MODE_LSB, MODE_USB, SOURCE_FILE, SSB_MODES, AppConfig, ChannelConfig, ChannelGroup, guess_mode,
    last_profile_path, load_profile, save_profile, unique_group_name,
)
from ..engine import LISTEN_ID, Engine
from ..planner import plan_center, plan_scan
from ..plugins.api import WORD_WRAP
from ..plugins.manager import PluginManager, PluginStore, plugin_search_dirs, user_plugin_dir
from . import palette, themes
from .bulk import BulkEditDialog
from .channels import ChannelDialog, ChannelList, ChannelStrip, fine_tune_box
from .lists import ListsDialog
from .display import DisplayDialog
from .picker import ChannelPickerDialog, describe_import
from .plugins import PluginsDialog, RecordTable
from .settings import SettingsDialog
from .spectrum import SpectrumView
from .timeline import ActivityTimeline
from .view import COLORMAPS, LABEL_MODES, ViewSettings
from .widgets import plain_label

LOG_COLUMNS = ["Start", "Channel", "Frequency (MHz)", "Mode", "Duration (s)", "Peak (dBFS)", "Tone",
               "Recording"]
ALERT_REPEAT_S = 15.0           # at most one alert per channel in this time
PLUGIN_BEEP_S = 1.0             # at most one beep for plugin alerts in this time
SCAN_STATE_TEXT = {"scanning": "scanning", "active": "active", "dwell": "dwell – waiting for a reply",
                   "hold": "hold", "priority": "priority check", "listening": "paused while listening"}
LISTEN_STEP_HZ = {MODE_FM: 1_250.0, MODE_AM: 1_000.0, MODE_USB: 100.0, MODE_LSB: 100.0}
MANAGE_LISTS = "__manage__"
MAX_LOG_ROWS = 5000
CLEANUP_LIMIT_S = 300            # how often the storage limit is checked (besides after each recording)
RESIZE_MARGIN = 6
APP_TITLE = "SDR Multi-Channel Scanner"

SHORTCUTS = (
    ("F5", "Start / stop receiving"), ("Ctrl+N", "Add a channel"), ("Ctrl+P", "Add channels from a preset"),
    ("Ctrl+I", "Import channels from CSV"), ("Ctrl+O / Ctrl+S", "Open / save profile"),
    ("Ctrl+B", "Borderless window on/off"), ("F11", "Full screen on/off"), ("Esc", "Leave full screen"),
    ("Ctrl+M", "Streamlined view: hide menu bar, toolbar and tabs"),
    ("Alt+drag", "Move a borderless window from anywhere"),
    ("Click / Ctrl+click / Shift+click", "Select channels"), ("Ctrl+A", "Select all channels"),
    ("Ctrl+E", "Edit the selected channels together"), ("Alt+Up / Alt+Down", "Move the selected channels"),
    ("Drag a channel", "Reorder channels"), ("Del", "Delete the selected channels"),
    ("Ctrl+L", "Manage channel lists"), ("Ctrl+1 … Ctrl+9", "Monitor channel list 1 … 9"),
    ("Ctrl+`", "Monitor all channels"),
    ("F6", "Scan on/off (step between sets of channels too far apart for one tuning)"),
    ("F7", "Hold on the current scan set"), ("F8 / Shift+F8", "Next / previous scan set"),
    ("Ctrl+Up / Ctrl+Down", "Master volume up / down"), ("Ctrl+Shift+M", "Mute all channels on/off"),
    ("Ctrl+R", "Replay the last 30 seconds of the channel heard last"),
    ("Ctrl+Shift+B", "Report a bug: screenshot, logs and your description saved together"),
    ("Click spectrum", "Listen there without adding a channel (Esc stops)"),
    ("Auto (on a channel)", "Squelch from the noise floor; again: +1 dB; Shift+click: -1 dB"),
    ("Ctrl+0", "Show the full captured band"), ("Ctrl+=", "Zoom to the enabled channels"),
    ("Mouse wheel / drag", "Zoom / pan the spectrum and waterfall"),
    ("Double-click spectrum", "Add a channel at that frequency"), ("Right-click spectrum", "More actions"),
)


def menu_text(text: str) -> str:
    """User text for a menu entry ('&' would otherwise become a keyboard mnemonic)."""
    return text.replace("&", "&&")


def tooltip_text(text: str) -> str:
    """Rich-text tooltip with user data escaped (Qt would otherwise render HTML in it)."""
    return "<qt>" + html.escape(text).replace("\n", "<br>") + "</qt>"


class MainWindow(QMainWindow):
    _updateResult = Signal(object)       # update-check result, marshalled to the GUI thread

    def __init__(self, config: AppConfig, profile_path: Path | None = None,
                 view: ViewSettings | None = None, persist_view: bool = True,
                 plugins: PluginManager | None = None):
        super().__init__()
        self.config = config
        self.profile_path = profile_path
        self.view = view if view is not None else ViewSettings.load()
        self._persist_view = persist_view
        self._autosave = True          # save the session as last_profile.json on close
        # Plugins: the user's plugin folder and settings only for a real session (not tests / self-test).
        self.plugins = plugins if plugins is not None else self._make_plugins(persist_view)
        self._plugin_tabs: dict[str, QWidget] = {}
        self._status_seen: dict[str, tuple] = {}        # plugin id -> (status version, panel) shown
        self._plugin_beep = 0.0
        ChannelStrip.decoder_name = staticmethod(self.plugins.name_of)
        self.engine = Engine(config)
        self.engine.plugins = self.plugins
        self.plugins.attach_bus(self.engine.bus)
        from ..receivers import ReceiverPool
        from ..trunking import FollowRouter, make_lookup
        self.pool = ReceiverPool(self.engine, config, self.plugins)
        self.router = FollowRouter(self.plugins, lambda: self.pool.engines, lambda: self.config,
                                   lambda text: self.engine._message(text))
        self.plugins.lookup_fn = make_lookup(lambda: self.config)
        # Per-user preferences (recording, replay, streams...): never from profiles; not in tests.
        from ..prefs import UserPrefs
        from ..streaming import StreamHub
        self.prefs = UserPrefs.load() if persist_view else UserPrefs()
        self.engine.prefs = self.prefs
        self.engine.replay.seconds = self.prefs.replay_seconds
        self.streams = StreamHub(lambda text: self.engine._message(text))
        self.engine.streams = self.streams
        if persist_view:
            self.streams.configure(self.prefs.streams)
        self._cleanup_due = 0.0
        from ..activity import RecordingsCleaner
        self.cleaner = RecordingsCleaner()              # recordings clean-up, off the GUI thread
        self._rec_bytes: Optional[int] = None           # our recordings' size at the last clean-up
        from ..services import Services
        self.services = Services(self.engine, lambda: self.config, self.plugins,
                                 report=lambda text: self.engine._message(text), apply=self._remote_control)
        self.services.extra_engines = lambda: list(self.pool.extra)     # the web API sees every receiver
        if persist_view:
            if self.prefs.data_log:
                self.services.open_log(self.config.effective_recordings_dir())
            if self.services.configure(self.prefs):
                self._save_prefs()
        self.engine.spectrum_fft = self.view.fft_size
        self.events: list[ActivityEvent] = []
        self._last_band = None
        self._was_running = False
        self._mode_before_fullscreen = "normal"
        self._heard: dict[str, list] = {}          # channel id -> [last end time, count, airtime]
        self._prev_open: dict[str, bool] = {}
        self._alerted: dict[str, float] = {}
        self._tray = None
        self._app_filter = False
        self._last_scan = None          # engine.ScanStatus from the last poll
        self._listen_cfg: ChannelConfig | None = None
        self._listen_engine = self.engine               # the receiver that listens (click on the spectrum)
        self._scan_tip_key = None
        palette.apply(QApplication.instance(), themes.palette_id(self.view.theme, self.view.appearance))
        self.menuBar().setNativeMenuBar(False)       # keep it in-window (needed for borderless dragging)
        self.resize(1280, 900)
        self._update_title()

        self._build_actions()
        self._build_ui()
        self._sync_plugin_tabs()
        for problem in self.plugins.problems:
            self.messages.appendPlainText(f"Plugin not loaded: {problem.source}: {problem.error}")
        self._build_window_controls()
        self.rebuild_channels()
        self._apply_view(initial=True)
        self._update_plan_preview()
        self._sync_master_controls()
        self._sync_bias_action()
        self._show_load_warnings(config)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(40)
        self.timeline_timer = QTimer(self)
        self.timeline_timer.timeout.connect(self._slow_tick)
        self.timeline_timer.start(500)

        from ..schedule import ScheduleApplier, Scheduler
        self._scheduler = Scheduler()
        self._schedule_applier = ScheduleApplier(_ScheduleTarget(self))
        self._updateResult.connect(self._on_update_result)
        if self._persist_view and self.view.check_updates:
            QTimer.singleShot(2500, lambda: self._run_update_check(manual=False))

    # ================================================================ building
    def _action(self, text, slot=None, shortcut=None, checkable=False, tip=None) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.setCheckable(checkable)
        if tip:
            a.setToolTip(tip)
            a.setStatusTip(tip)
        if slot is not None:
            (a.toggled if checkable else a.triggered).connect(slot)
        self.addAction(a)            # shortcuts keep working when menu/toolbar are hidden
        return a

    def _build_actions(self) -> None:
        A = self._action
        self.act_start = A("▶ Start", self.toggle_running, "F5", tip="Start / stop receiving")
        self.act_add = A("＋ Add channel…", lambda: self.add_channel(), "Ctrl+N")
        self.act_presets = A("☰ Add from preset…", self.add_from_preset, "Ctrl+P",
                             tip="FRS, GMRS, MURS, CB, NOAA weather, marine, PMR446, aviation…")
        self.act_import = A("⇪ Import CSV…", self.import_channels, "Ctrl+I",
                            tip="Add channels from a CSV file (including CHIRP exports)")
        self.act_export_ch = A("Export channels to CSV…", self.export_channels)
        self.act_settings = A("⚙ Radio settings…", self.open_settings)
        self.act_bias = A("Bias tee (antenna power)", self.set_bias_tee, checkable=True,
                           tip="Put 4.5 V on the antenna connector to power an LNA or active antenna "
                               "(RTL-SDR Blog dongles)")
        self.act_iq = A("● Record IQ", self._toggle_iq, checkable=True,
                        tip="Record the raw wideband IQ to a SigMF file for later playback")
        self.act_edit_sel = A("Edit selected channels…", self.edit_selected, "Ctrl+E",
                              tip="Change one or more settings of several channels at once")
        self.act_select_all = A("Select all channels", lambda: self.channel_list.select_all(), "Ctrl+A")
        self.act_move_up = A("Move up", lambda: self.move_selected("up"), "Alt+Up")
        self.act_move_down = A("Move down", lambda: self.move_selected("down"), "Alt+Down")
        self.act_move_top = A("Move to top", lambda: self.move_selected("top"))
        self.act_move_bottom = A("Move to bottom", lambda: self.move_selected("bottom"))
        self.act_duplicate = A("Duplicate selected", self.duplicate_selected)
        self.act_delete_sel = A("Delete selected…", self.delete_selected, "Del")
        self.act_lists = A("Manage channel lists…", self.manage_lists, "Ctrl+L",
                           tip="Named groups of channels you can switch between")
        self.act_streamlined = A("Streamlined view (hide bars)", lambda v: self._set_view("streamlined", v),
                                 "Ctrl+M", checkable=True,
                                 tip="Hide the menu bar, toolbars and panel tabs - press Ctrl+M to bring them back")
        self.act_bug = A("Report a bug…", self.report_bug, "Ctrl+Shift+B",
                         tip="Save a screenshot, the logs and your description of the problem in one folder "
                             "(Ctrl+Shift+B)")
        self.act_mute_all = A("🔊", self.set_master_mute, "Ctrl+Shift+M", checkable=True,
                              tip="Mute all channels (Ctrl+Shift+M)")
        self.act_vol_up = A("Master volume up", lambda: self.nudge_master_volume(0.05), "Ctrl+Up")
        self.act_vol_down = A("Master volume down", lambda: self.nudge_master_volume(-0.05), "Ctrl+Down")
        self.act_scan = A("⟳ Scan", self.set_scan_enabled, "F6", checkable=True,
                          tip="Scan: step the receiver between sets of channels that are too far apart to "
                              "receive with one tuning (F6)")
        self.act_hold = A("⏸ Hold", self.set_scan_hold, "F7", checkable=True,
                          tip="Stay on the current scan set (F7)")
        self.act_scan_prev = A("⏮ Previous set", lambda: self.scan_step(-1), "Shift+F8",
                               tip="Go to the previous scan set now (Shift+F8)")
        self.act_scan_next = A("⏭ Next set", lambda: self.scan_step(1), "F8",
                               tip="Go to the next scan set now (F8)")
        self.act_replay = A("⟲ Replay", lambda: self.replay(None), "Ctrl+R",
                            tip="Play the last 30 seconds of the most recently active channel again (Ctrl+R)")

        tb = QToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        self.toolbar = tb
        self.addToolBar(tb)
        for a in (self.act_start, self.act_add, self.act_presets, self.act_import, self.act_settings, self.act_iq,
                  self.act_replay):
            tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(QLabel(" Monitor: "))
        self.list_combo = QComboBox()
        self.list_combo.setMinimumWidth(200)
        self.list_combo.setToolTip("Which channel list to receive (Ctrl+1…9, Ctrl+` for all)")
        self.list_combo.activated.connect(self._on_list_combo)
        tb.addWidget(self.list_combo)
        tb.addSeparator()
        tb.addAction(self.act_mute_all)
        self.master_slider = QSlider(Qt.Horizontal)
        self.master_slider.setRange(0, 100)
        self.master_slider.setFixedWidth(130)
        self.master_slider.setToolTip("Master volume for every channel (Ctrl+Up / Ctrl+Down)")
        self.master_slider.valueChanged.connect(self._on_master_slider)
        tb.addWidget(self.master_slider)
        self.master_label = plain_label("")
        self.master_label.setFixedWidth(44)
        tb.addWidget(self.master_label)

        stb = QToolBar("Scanner")
        stb.setObjectName("scan_toolbar")
        stb.setMovable(False)
        self.addToolBarBreak()
        self.addToolBar(stb)
        self.scan_toolbar = stb
        for a in (self.act_scan, self.act_hold, self.act_scan_prev, self.act_scan_next):
            stb.addAction(a)
        stb.addSeparator()
        stb.addWidget(QLabel(" Speed "))
        self.scan_speed = QDoubleSpinBox(decimals=2, minimum=MIN_SCAN_LISTEN, maximum=MAX_SCAN_LISTEN,
                                         singleStep=0.05, suffix=" s per set")
        self.scan_speed.setToolTip("Scan speed: how long each set is checked for activity before the receiver "
                                   "moves on. Lower is faster; channels with CTCSS/DCS get the extra time "
                                   "their tone needs automatically.")
        self.scan_speed.valueChanged.connect(self._on_scan_speed)
        stb.addWidget(self.scan_speed)
        stb.addWidget(QLabel(" Dwell "))
        self.scan_dwell = QDoubleSpinBox(decimals=1, minimum=0.0, maximum=MAX_SCAN_DWELL, singleStep=0.5,
                                         suffix=" s")
        self.scan_dwell.setToolTip("Dwell time: how long to stay on a set after a transmission ends, "
                                   "to hear the reply, before scanning resumes")
        self.scan_dwell.valueChanged.connect(self._on_scan_dwell)
        stb.addWidget(self.scan_dwell)
        for w in (self.scan_speed, self.scan_dwell):
            w.setKeyboardTracking(False)          # typed values apply when editing ends, not per keystroke
        stb.addSeparator()
        self.scan_status = plain_label("")
        self.scan_status.setStyleSheet("padding: 0 6px")
        stb.addWidget(self.scan_status)

        mb = self.menuBar()
        m = mb.addMenu("&File")
        m.addAction(A("&Open profile…", self.open_profile, QKeySequence.Open))
        m.addAction(A("&Save profile", self.save_profile, QKeySequence.Save))
        m.addAction(A("Save profile &as…", self.save_profile_as))
        m.addSeparator()
        m.addAction(self.act_import)
        m.addAction(self.act_export_ch)
        m.addAction(A("Export activity &log (CSV)…", self.export_log))
        m.addAction(A("Open recordings folder", self.open_recordings_folder))
        m.addSeparator()
        m.addAction(A("Preferences…", self.open_prefs,
                      tip="Recording format and clean-up, instant replay, audio streams, alerts, web access"))
        m.addSeparator()
        m.addAction(A("E&xit", self.close, "Ctrl+Q"))

        m = mb.addMenu("&Channels")
        m.addAction(self.act_add)
        m.addAction(self.act_presets)
        m.addAction(self.act_import)
        m.addAction(self.act_export_ch)
        m.addSeparator()
        m.addAction(self.act_lists)
        self.add_enabled_menu = m.addMenu("Add all enabled channels to list")
        self.add_enabled_menu.aboutToShow.connect(self._fill_add_enabled_menu)
        m.addSeparator()
        for a in (self.act_select_all, self.act_edit_sel, self.act_move_up, self.act_move_down,
                  self.act_move_top, self.act_move_bottom, self.act_duplicate, self.act_delete_sel):
            m.addAction(a)
        m.addSeparator()
        m.addAction(A("Enable all", lambda: self._set_all_enabled(True)))
        m.addAction(A("Disable all", lambda: self._set_all_enabled(False)))
        m.addAction(A("Sort by frequency", self.sort_channels))
        m.addAction(A("Set squelch for all…", self.set_all_squelch))
        m.addSeparator()
        m.addAction(A("Remove all channels…", self.remove_all_channels))

        self.bookmark_menu = mb.addMenu("&Bookmarks")
        self.bookmark_menu.aboutToShow.connect(self._fill_bookmarks)

        m = mb.addMenu("&Radio")
        for a in (self.act_start, self.act_settings, self.act_iq, self.act_bias):
            m.addAction(a)
        m.addAction(A("Calibrate frequency…", self.open_calibration,
                      tip="Measure and correct the dongle's frequency error against a known carrier"))
        m.addAction(A("Schedule…", self.open_schedule,
                      tip="Receive, scan or switch channel lists at set times of day"))
        m.addAction(A("Spurs (birdies)…", self.open_spurs,
                      tip="Frequencies the receiver itself generates: notched out and ignored by search"))
        self.receivers_menu = m.addMenu("Receivers")
        self.receivers_menu.setToolTipsVisible(True)
        self.receivers_menu.aboutToShow.connect(self._rebuild_receiver_menus)
        self._rebuild_receiver_menus()
        m.addSeparator()
        for a in (self.act_scan, self.act_hold, self.act_scan_prev, self.act_scan_next):
            m.addAction(a)
        m.addSeparator()
        for a in (self.act_mute_all, self.act_vol_up, self.act_vol_down):
            m.addAction(a)

        m = mb.addMenu("&View")
        sub = m.addMenu("Theme")
        self.theme_group = QActionGroup(self)
        self.theme_actions = {}
        for key, info in themes.THEMES.items():
            a = A(info["label"], checkable=True, tip=info["blurb"])
            a.triggered.connect(lambda _=False, k=key: self.set_theme(k))
            self.theme_group.addAction(a)
            sub.addAction(a)
            self.theme_actions[key] = a
        sub = m.addMenu("Appearance")
        self.appearance_group = QActionGroup(self)
        self.appearance_actions = {}
        tips = {"light": "The light version of the theme", "dark": "The dark version of the theme",
                "contrast": "Black, white and strong colours for the best legibility (the theme's colours and "
                            "shapes give way; its fonts stay)"}
        for key, label in themes.APPEARANCES:
            a = A(label, checkable=True, tip=tips[key])
            a.triggered.connect(lambda _=False, k=key: self.set_appearance(k))
            self.appearance_group.addAction(a)
            sub.addAction(a)
            self.appearance_actions[key] = a
        m.addAction(A("Fonts…", self.open_fonts, tip="Choose the font of each kind of text"))
        sub = m.addMenu("Text size")
        self.scale_group = QActionGroup(self)
        self.scale_actions = {}
        for pct in (90, 100, 115, 130, 150, 175, 200):
            a = A(f"{pct}%", checkable=True)
            a.triggered.connect(lambda _=False, v=pct / 100: self.set_text_scale(v))
            self.scale_group.addAction(a)
            sub.addAction(a)
            self.scale_actions[pct] = a
        sub = m.addMenu("Language")
        from .i18n import available
        lang_group = QActionGroup(self)
        for code in [""] + available():
            a = A(code or "System language", checkable=True)
            a.setChecked(self.view.language == code)
            a.triggered.connect(lambda _=False, c=code: self.set_language(c))
            lang_group.addAction(a)
            sub.addAction(a)
        self.act_smeter = A("S-meter on channels", checkable=True,
                            tip="Show S-units next to each channel's meter (calibrate S9 in Display settings)")
        self.act_smeter.toggled.connect(self.set_smeter)
        m.addAction(self.act_smeter)
        m.addAction(A("Pop out current panel", self.pop_out_tab,
                      tip="Move the panel tab that is showing into its own window (close it to put it back)"))
        m.addAction(A("Save spectrum && waterfall image…", self.save_spectrum_image))
        sub = m.addMenu("Layout")
        self.layout_group = QActionGroup(self)
        self.layout_actions = {}
        for key, label in (("vertical", "Spectrum above channels"), ("horizontal", "Side by side")):
            a = A(label, checkable=True)
            a.triggered.connect(lambda _=False, k=key: self.set_layout(k))
            self.layout_group.addAction(a)
            sub.addAction(a)
            self.layout_actions[key] = a
        m.addSeparator()
        self.act_show_spec = A("Show spectrum", lambda v: self._set_view("show_spectrum", v), checkable=True)
        self.act_show_wf = A("Show waterfall", lambda v: self._set_view("show_waterfall", v), checkable=True)
        self.act_show_panel = A("Show channel panel", lambda v: self._set_view("show_panel", v), checkable=True)
        self.act_show_tb = A("Show toolbars", lambda v: self._set_view("show_toolbar", v), checkable=True)
        self.act_show_sb = A("Show status bar", lambda v: self._set_view("show_statusbar", v), checkable=True)
        self.act_compact = A("Compact channel strips", lambda v: self._set_view("compact_strips", v),
                             checkable=True)
        for a in (self.act_show_spec, self.act_show_wf, self.act_show_panel, self.act_show_tb,
                  self.act_show_sb, self.act_compact, self.act_streamlined):
            m.addAction(a)
        # With extra receivers: which one the spectrum and the waterfall show (they may differ).
        self.display_source_menus = {"spectrum": m.addMenu("Spectrum shows"),
                                     "waterfall": m.addMenu("Waterfall shows")}
        for menu in self.display_source_menus.values():
            menu.aboutToShow.connect(self._rebuild_view_source_menus)
        self._rebuild_view_source_menus()
        sub = m.addMenu("Channel labels")
        self.label_group = QActionGroup(self)
        self.label_actions = {}
        for key, label in LABEL_MODES:
            a = A(label, checkable=True)
            a.triggered.connect(lambda _=False, k=key: self._set_view("channel_labels", k))
            self.label_group.addAction(a)
            sub.addAction(a)
            self.label_actions[key] = a
        sub = m.addMenu("Waterfall colours")
        self.cmap_group = QActionGroup(self)
        self.cmap_actions = {}
        for key, label in COLORMAPS:
            a = A(label, checkable=True)
            a.triggered.connect(lambda _=False, k=key: self._set_view("colormap", k))
            self.cmap_group.addAction(a)
            sub.addAction(a)
            self.cmap_actions[key] = a
        self.act_peak = A("Peak hold", lambda v: self._set_view("peak_hold", v), checkable=True)
        m.addAction(self.act_peak)
        m.addSeparator()
        m.addAction(A("Zoom to channels", self.zoom_to_channels, "Ctrl+="))
        m.addAction(A("Show full band", lambda: self.spectrum.zoom_full(), "Ctrl+0"))
        m.addSeparator()
        sub = m.addMenu("Window mode")
        self.mode_group = QActionGroup(self)
        self.mode_actions = {}
        for key, label, sc in (("normal", "Normal window", None), ("borderless", "Borderless window", "Ctrl+B"),
                               ("fullscreen", "Full screen", "F11")):
            # Shortcut shown in the menu; bound once below as a toggle (avoids ambiguous shortcuts).
            a = A(f"{label}\t{sc}" if sc else label, checkable=True)
            a.triggered.connect(lambda _=False, k=key: self._on_mode_action(k))
            self.mode_group.addAction(a)
            sub.addAction(a)
            self.mode_actions[key] = a
        # Ctrl+B / F11 act as toggles rather than plain selections.
        QShortcut(QKeySequence("Ctrl+B"), self, lambda: self.set_window_mode(
            "normal" if self.view.window_mode == "borderless" else "borderless"))
        QShortcut(QKeySequence("F11"), self, self.toggle_fullscreen)
        QShortcut(QKeySequence("Esc"), self, self._escape)
        for n in range(1, 10):
            QShortcut(QKeySequence(f"Ctrl+{n}"), self, lambda n=n: self._switch_list_number(n))
        QShortcut(QKeySequence("Ctrl+`"), self, lambda: self.set_active_list(""))
        self.act_on_top = A("Always on top", self.set_always_on_top, checkable=True)
        m.addAction(self.act_on_top)
        m.addSeparator()
        m.addAction(A("Display settings…", self.open_display_settings))

        m = mb.addMenu("Plu&gins")
        m.addAction(A("&Plugins…", self.open_plugins))
        m.addAction(A("Open plugin &folder", self.open_plugin_folder))

        m = mb.addMenu("&Help")
        m.addAction(self.act_bug)
        m.addSeparator()
        m.addAction(A("Keyboard shortcuts", self.show_shortcuts))
        m.addAction(A("Check for updates…", self.check_updates_now))
        m.addAction(A("About", self.show_about))

    def _build_ui(self) -> None:
        self.spectrum = SpectrumView(self.view)
        self.spectrum.frequencyDoubleClicked.connect(lambda f: self.add_channel(f))
        self.spectrum.addChannelRequested.connect(lambda f: self.add_channel(f))
        self.spectrum.zoomToChannelsRequested.connect(self.zoom_to_channels)
        self.spectrum.listenRequested.connect(self.listen_at)
        self.spectrum.extra_actions = [self.act_streamlined] + [menu.menuAction()
                                                                for menu in self.display_source_menus.values()]
        self._build_listen_bar()
        spec_box = QWidget()
        spec_lay = QVBoxLayout(spec_box)
        spec_lay.setContentsMargins(0, 0, 0, 0)
        spec_lay.setSpacing(0)
        spec_lay.addWidget(self.listen_bar)
        spec_lay.addWidget(self.spectrum, 1)
        self.spec_box = spec_box

        self.channel_list = ChannelList()
        self.channel_list.reorderRequested.connect(self.reorder_channels)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.channel_list)

        self.timeline = ActivityTimeline()
        tl_scroll = QScrollArea()
        tl_scroll.setWidgetResizable(True)
        tl_scroll.setWidget(self.timeline)
        self.timeline_minutes = QSpinBox(minimum=1, maximum=240, suffix=" min")
        self.timeline_minutes.setValue(self.config.timeline_minutes)
        self.timeline_minutes.valueChanged.connect(self._on_timeline_minutes)
        clear_tl = QPushButton("Clear")
        clear_tl.clicked.connect(lambda: (self.engine.clear_history(), self._refresh_timeline()))
        tl_box = QWidget()
        tl_lay = QVBoxLayout(tl_box)
        tl_lay.setContentsMargins(2, 2, 2, 2)
        row = QHBoxLayout()
        row.addWidget(QLabel("Show last"))
        row.addWidget(self.timeline_minutes)
        row.addStretch(1)
        row.addWidget(clear_tl)
        tl_lay.addLayout(row)
        tl_lay.addWidget(tl_scroll)

        self.log_table = QTableWidget(0, len(LOG_COLUMNS))
        self.log_table.setHorizontalHeaderLabels(LOG_COLUMNS)
        self.log_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.log_table.horizontalHeader().setStretchLastSection(True)
        self.log_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.log_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.log_table.verticalHeader().setVisible(False)
        self.log_table.cellDoubleClicked.connect(self._log_double_clicked)
        self.log_table.setToolTip("Double-click a row with a recording to play it")
        self.log_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.log_table.customContextMenuRequested.connect(self._log_menu)
        from .logplayer import LogPlayer
        self.log_player = LogPlayer(self.log_table, live_gain=lambda: self.engine.shared_audio,
                                    device_of=self._device_of_channel,
                                    volume=lambda: self.config.master_volume)
        export = QPushButton("Export CSV…")
        export.clicked.connect(self.export_log)
        clear = QPushButton("Clear")
        clear.clicked.connect(self._clear_log)
        log_box = QWidget()
        lay = QVBoxLayout(log_box)
        lay.setContentsMargins(2, 2, 2, 2)
        row = QHBoxLayout()
        row.addWidget(self.log_player, 1)
        row.addWidget(clear)
        row.addWidget(export)
        lay.addLayout(row)
        lay.addWidget(self.log_table)

        self.messages = QPlainTextEdit(readOnly=True)
        self.messages.setMaximumBlockCount(1000)

        from .search import SearchPanel
        self.search_panel = SearchPanel(self.config.search)
        self.search_panel.startRequested.connect(self.start_search)
        self.search_panel.stopRequested.connect(self.stop_search)
        self.search_panel.addChannel.connect(self.add_found_channel)
        self.search_panel.listen.connect(self.listen_at)

        self.spectrum.setAccessibleName("Spectrum and waterfall")
        self.spectrum.setAccessibleDescription("Click a frequency to listen to it")
        self.tabs = QTabWidget()
        self.tabs.setAccessibleName("Panels")
        self.tabs.addTab(scroll, "Channels")
        self.tabs.addTab(tl_box, "Activity timeline")
        self.tabs.addTab(log_box, "Activity log")
        self.tabs.addTab(self.search_panel, "Search")
        self.tabs.addTab(self.messages, "Messages")
        from .mapview import MapPanel
        from .stats import StatsPanel
        from ..config import user_config_dir
        self.map_panel = MapPanel(self.plugins.positions_snapshot, lambda: self.prefs.map_tiles,
                                  lambda: self.prefs.lookups_online, user_config_dir() / "tiles",
                                  f"SDRScanner/{__version__}")
        self.stats_panel = StatsPanel(lambda: self.services.datalog)
        self.tabs.addTab(self.map_panel, "Map")
        self.tabs.addTab(self.stats_panel, "Statistics")
        self.tabs.currentChanged.connect(self._tab_changed)

        self.main_split = QSplitter(Qt.Vertical)
        self.main_split.addWidget(self.spec_box)
        self.main_split.addWidget(self.tabs)
        self.main_split.setSizes([420, 480])
        self.main_split.setChildrenCollapsible(False)
        self.setCentralWidget(self.main_split)

        self.status_src = plain_label("Stopped")
        self.status_plan = plain_label("")
        self.status_load = plain_label("")
        sb = self.statusBar()
        sb.addWidget(self.status_src)
        sb.addWidget(self.status_plan, 1)
        sb.addPermanentWidget(self.status_load)
        # A temporary message replaces these two. Qt hides them itself, but not always (they could reappear
        # and be drawn over the message), so their visibility follows the message here.
        sb.messageChanged.connect(self._status_message_changed)

    def _status_message_changed(self, text: str) -> None:
        for w in (self.status_src, self.status_plan):
            w.setVisible(not text)

    def _build_window_controls(self) -> None:
        """Title + minimise/maximise/close in the menu bar corner, shown in borderless mode."""
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 2, 0)
        lay.setSpacing(0)
        self._title_label = plain_label(APP_TITLE)
        self._title_label.setAttribute(Qt.WA_TransparentForMouseEvents)   # drags reach the menu bar
        self._title_label.setStyleSheet("padding: 0 12px")
        lay.addWidget(self._title_label)
        for text, tip, slot in (("—", "Minimise", self.showMinimized),
                                ("▢", "Maximise / restore", self._toggle_maximized),
                                ("✕", "Close", self.close)):
            b = QToolButton(text=text)
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.setFixedSize(34, 24)
            b.clicked.connect(slot)
            lay.addWidget(b)
        self._win_controls = w
        self._title_label.setText(self.windowTitle())
        self.menuBar().setCornerWidget(w, Qt.TopRightCorner)
        self.menuBar().installEventFilter(self)
        w.hide()

    # ================================================================ view options
    def _apply_view(self, initial: bool = False) -> None:
        v = self.view
        self.theme_actions[v.theme].setChecked(True)
        self.appearance_actions[v.appearance].setChecked(True)
        pct = min(self.scale_actions, key=lambda k: abs(k / 100 - v.text_scale))
        self.scale_actions[pct].setChecked(True)
        self._apply_look()
        self.act_smeter.blockSignals(True)
        self.act_smeter.setChecked(v.smeter)
        self.act_smeter.blockSignals(False)
        ChannelStrip.smeter_s9 = v.smeter_s9 if v.smeter else None
        self.spectrum.set_bookmarks(self.config.bookmarks)
        self.layout_actions[v.layout].setChecked(True)
        self.label_actions[v.channel_labels].setChecked(True)
        self.cmap_actions[v.colormap].setChecked(True)
        self.mode_actions[v.window_mode].setChecked(True)
        for act, val in ((self.act_show_spec, v.show_spectrum), (self.act_show_wf, v.show_waterfall),
                         (self.act_show_panel, v.show_panel), (self.act_show_tb, v.show_toolbar),
                         (self.act_show_sb, v.show_statusbar), (self.act_compact, v.compact_strips),
                         (self.act_peak, v.peak_hold), (self.act_on_top, v.always_on_top),
                         (self.act_streamlined, v.streamlined)):
            act.blockSignals(True)
            act.setChecked(val)
            act.blockSignals(False)
        self.main_split.setOrientation(Qt.Horizontal if v.layout == "horizontal" else Qt.Vertical)
        self.spectrum.set_parts(v.show_spectrum, v.show_waterfall)
        self.spectrum.setVisible(v.show_spectrum or v.show_waterfall)
        self.spec_box.setVisible(v.show_spectrum or v.show_waterfall or self.listen_bar.isVisibleTo(self))
        self.tabs.setVisible(v.show_panel)
        # Streamlined view: no menu bar, toolbar or tab bar - just spectrum, waterfall and channels.
        self.menuBar().setVisible(not v.streamlined)
        self.toolbar.setVisible(v.show_toolbar and not v.streamlined)
        self.scan_toolbar.setVisible(v.show_toolbar and not v.streamlined)
        self.tabs.tabBar().setVisible(not v.streamlined)
        self.statusBar().setVisible(v.show_statusbar)
        self._update_app_filter()
        if v.colormap == "theme":
            self.spectrum.set_colormap_stops(themes.waterfall(v.theme, v.appearance))
        else:
            self.spectrum.set_colormap(v.colormap)
        self.spectrum.set_options(v.averaging, v.waterfall_speed, v.auto_levels, v.level_min,
                                  v.level_max, v.peak_hold, v.channel_labels)
        for e in self.pool.engines:                     # every receiver's spectrum and waterfall
            e.spectrum_fft = v.fft_size
        if initial:
            if v.geometry:
                self.restoreGeometry(QByteArray.fromBase64(v.geometry.encode("ascii")))
            if v.splitter:
                self.main_split.restoreState(QByteArray.fromBase64(v.splitter.encode("ascii")))
            self.tabs.setCurrentIndex(v.tab)
            self._apply_window_flags(show=False)

    def _set_view(self, field: str, value) -> None:
        setattr(self.view, field, value)
        v = self.view
        if not (v.show_spectrum or v.show_waterfall or v.show_panel):
            v.show_panel = True                 # never hide everything
        if field == "compact_strips":
            self.rebuild_channels()
        self._apply_view()
        if field == "streamlined" and value:
            self.statusBar().showMessage("Streamlined view - press Ctrl+M (or right-click the spectrum) to "
                                         "show the menus again", 8000)

    # ---------------------------------------------------------------- interface & accessibility (#47, #48)
    def set_text_scale(self, value: float) -> None:
        self._set_view("text_scale", value)

    def set_language(self, code: str) -> None:
        self.view.language = code
        from .i18n import install
        install(QApplication.instance(), code)
        self.statusBar().showMessage("The language applies fully after a restart", 6000)

    def set_smeter(self, on: bool) -> None:
        self._set_view("smeter", bool(on))

    def pop_out_tab(self) -> None:
        from PySide6.QtWidgets import QDockWidget
        i = self.tabs.currentIndex()
        if i <= 0:
            self.statusBar().showMessage("Choose a panel tab other than Channels to pop out", 5000)
            return
        w, title = self.tabs.widget(i), self.tabs.tabText(i)
        self.tabs.removeTab(i)
        dock = QDockWidget(title, self)
        dock.setObjectName(f"dock-{title}")
        dock.setWidget(w)
        dock.setAllowedAreas(Qt.AllDockWidgetAreas)
        dock.setAttribute(Qt.WA_DeleteOnClose)

        def back(*_):
            if w.parent() is not self.tabs:
                self.tabs.insertTab(min(i, self.tabs.count()), w, title)
                w.show()
        dock.destroyed.connect(back)
        dock.visibilityChanged.connect(lambda vis: None if vis else dock.close())
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        dock.setFloating(True)
        dock.resize(640, 420)
        dock.show()

    def save_spectrum_image(self) -> None:
        default = str(self.config.effective_recordings_dir() / f"spectrum_{datetime.now():%Y%m%d_%H%M%S}.png")
        path, _ = QFileDialog.getSaveFileName(self, "Save spectrum image", default, "PNG image (*.png)")
        if path and not self.spec_box.grab().save(path, "PNG"):
            self._notify("Save image", "Could not save the image.", QMessageBox.Warning)

    def _fill_bookmarks(self) -> None:
        m = self.bookmark_menu
        m.clear()
        m.addAction(self._action("Add bookmark…", self.add_bookmark))
        m.addAction(self._action("Remove all bookmarks…", self.clear_bookmarks))
        if self.config.bookmarks:
            m.addSeparator()
        for b in sorted(self.config.bookmarks, key=lambda b: b[0]):
            a = self._action(f"{b[0] / 1e6:.4f} MHz  {b[1]}")
            a.triggered.connect(lambda _=False, b=b: self.goto_bookmark(b))
            m.addAction(a)

    def add_bookmark(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        from ..config import MAX_BOOKMARKS, clean_bookmarks
        start = self._listen_cfg.frequency / 1e6 if self._listen_cfg is not None else \
            (self.engine.center / 1e6 if self.engine.running else 146.52)
        mhz, ok = QInputDialog.getDouble(self, "Add bookmark", "Frequency (MHz)", start, 0.1, 6000, 5)
        if not ok:
            return
        name, ok = QInputDialog.getText(self, "Add bookmark", "Name")
        if not ok:
            return
        mode = self._listen_cfg.mode if self._listen_cfg is not None else ""
        self.config.bookmarks = clean_bookmarks(self.config.bookmarks + [[mhz * 1e6, name, mode]])[:MAX_BOOKMARKS]
        self.spectrum.set_bookmarks(self.config.bookmarks)

    def clear_bookmarks(self) -> None:
        if self.config.bookmarks and self._ask("Bookmarks", f"Remove all {len(self.config.bookmarks)} bookmarks?"):
            self.config.bookmarks = []
            self.spectrum.set_bookmarks([])

    def goto_bookmark(self, b) -> None:
        if b[2]:
            self._listen_cfg = ChannelConfig(name="Listen", frequency=b[0], mode=b[2])
        self.listen_at(b[0])

    def _apply_look(self) -> None:
        """Appearance, theme and fonts: the palette, the style sheet and every kind of text's font."""
        v = self.view
        app = QApplication.instance()
        if not hasattr(self, "_base_font"):
            themes.load_fonts()
            if not hasattr(MainWindow, "_system_font"):     # the system's font, before any theme changed it
                MainWindow._system_font = QFont(app.font())
            self._base_font = QFont(MainWindow._system_font)
            self._base_point_size = self._base_font.pointSizeF()
        palette.apply(app, themes.palette_id(v.theme, v.appearance))
        point = themes.base_point_size(v.theme, self._base_font.pointSizeF()) * v.text_scale
        fonts = themes.effective_fonts(v.theme, v.fonts)
        themes.set_current(fonts, point)
        f = QFont(self._base_font)
        fam, scale = fonts["ui"]
        if fam:
            f.setFamily(fam)
        f.setPointSizeF(point * scale)
        app.setFont(f)
        sheet = themes.style_sheet(v.theme, v.appearance) + themes.font_style_sheet(fonts, point)
        if app.styleSheet() != sheet:                   # re-styling every widget is slow: only on a change
            app.setStyleSheet(sheet)
        self.timeline.setFont(themes.font_for("names", f))

    def set_theme(self, key: str) -> None:
        """A whole new design (in the current appearance); the waterfall takes the theme's own colours."""
        if key not in themes.THEMES:
            return
        self.view.theme = key
        self.view.colormap = "theme"
        self._refresh_look()

    def set_appearance(self, key: str) -> None:
        """Light, dark or high contrast: the current theme follows."""
        if key not in themes.APPEARANCE_KEYS:
            return
        self.view.appearance = key
        self._refresh_look()

    def open_fonts(self) -> None:
        from .fontsdialog import FontsDialog
        dlg = FontsDialog(self.view.theme, self.view.fonts, self)
        if dlg.exec():
            self.view.fonts = dlg.result_fonts()
            self._refresh_look()

    def _refresh_look(self) -> None:
        self._apply_look()
        self.spectrum.apply_theme()
        self.spectrum.set_bookmarks(self.config.bookmarks)
        self.channel_list.refresh_all()
        self.timeline.update()
        self.update()
        self._apply_view()

    def set_layout(self, name: str) -> None:
        self.view.layout = name
        self._apply_view()

    def open_display_settings(self) -> None:
        dlg = DisplayDialog(self.view, self.engine.sample_rate or self.config.radio.sample_rate, self)
        if dlg.exec():
            dlg.apply()
            self._apply_view()

    def zoom_to_channels(self) -> None:
        chans = self.config.monitored_channels()
        sc = self._last_scan
        if self.engine.scanning and sc is not None and sc.state != "single":
            ids = set(sc.sets[sc.index].channel_ids)          # the set being received
            chans = [c for c in chans if c.id in ids] or chans
        if not chans:
            self.spectrum.zoom_full()
            return
        lo = min(c.frequency - c.bandwidth / 2 for c in chans)
        hi = max(c.frequency + c.bandwidth / 2 for c in chans)
        self.spectrum.zoom_to(lo, hi)

    # ---------------------------------------------------------------- window modes
    def present(self) -> None:
        """Show the window in its saved mode (used at start-up)."""
        self._apply_window_flags(show=True)

    def set_window_mode(self, mode: str) -> None:
        if mode == "fullscreen" and self.view.window_mode != "fullscreen":
            self._mode_before_fullscreen = self.view.window_mode
        self.view.window_mode = mode
        self.mode_actions[mode].setChecked(True)
        self._apply_window_flags(show=True)

    def _on_mode_action(self, mode: str) -> None:
        self.set_window_mode(mode)

    def toggle_fullscreen(self) -> None:
        if self.view.window_mode == "fullscreen":
            self.set_window_mode(self._mode_before_fullscreen or "normal")
        else:
            self.set_window_mode("fullscreen")

    def _escape(self) -> None:
        if self._listen_cfg is not None:
            self.stop_listening()
        elif self.view.window_mode == "fullscreen":
            self.toggle_fullscreen()

    def set_always_on_top(self, on: bool) -> None:
        self.view.always_on_top = bool(on)
        self._apply_window_flags(show=self.isVisible())

    def _toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _apply_window_flags(self, show: bool) -> None:
        mode = self.view.window_mode
        flags = Qt.Window
        if mode == "borderless":
            flags |= Qt.FramelessWindowHint
        if self.view.always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        if self.windowFlags() != flags:
            self.setWindowFlags(flags)          # hides the window; shown again below
        self._win_controls.setVisible(mode == "borderless")
        self._update_margins()
        self.setMouseTracking(mode == "borderless")
        self._update_app_filter()
        if not show:
            return
        if mode == "fullscreen":
            self.showFullScreen()
        elif self.isFullScreen():
            self.showNormal()
        else:
            self.show()

    def _update_margins(self) -> None:
        m = RESIZE_MARGIN if (self.view.window_mode == "borderless" and not self.isMaximized()) else 0
        self.setContentsMargins(m, m, m, m)

    def changeEvent(self, ev) -> None:
        if ev.type() == QEvent.WindowStateChange:
            self._update_margins()
        super().changeEvent(ev)

    def _edges_at(self, pos: QPoint):
        edges = Qt.Edge(0)
        if self.view.window_mode != "borderless" or self.isMaximized():
            return edges
        r = self.rect()
        if pos.x() <= RESIZE_MARGIN:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= r.width() - RESIZE_MARGIN:
            edges |= Qt.Edge.RightEdge
        if pos.y() <= RESIZE_MARGIN:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= r.height() - RESIZE_MARGIN:
            edges |= Qt.Edge.BottomEdge
        return edges

    def mouseMoveEvent(self, ev) -> None:
        e = self._edges_at(ev.position().toPoint())
        L, R, T, B = Qt.Edge.LeftEdge, Qt.Edge.RightEdge, Qt.Edge.TopEdge, Qt.Edge.BottomEdge
        if e in (L | T, R | B):
            self.setCursor(Qt.SizeFDiagCursor)
        elif e in (R | T, L | B):
            self.setCursor(Qt.SizeBDiagCursor)
        elif e in (L, R):
            self.setCursor(Qt.SizeHorCursor)
        elif e in (T, B):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev) -> None:
        self.unsetCursor()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev) -> None:
        e = self._edges_at(ev.position().toPoint())
        if ev.button() == Qt.LeftButton and e != Qt.Edge(0) and self.windowHandle():
            self.windowHandle().startSystemResize(e)
            return
        super().mousePressEvent(ev)

    def _update_app_filter(self) -> None:
        """Alt+drag moves a borderless window from anywhere (needed when the menu bar is hidden)."""
        want = self.view.window_mode == "borderless"
        app = QApplication.instance()
        if want and not self._app_filter:
            app.installEventFilter(self)
        elif not want and self._app_filter:
            app.removeEventFilter(self)
        self._app_filter = want

    def eventFilter(self, obj, ev) -> bool:
        if (self._app_filter and ev.type() == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton
                and ev.modifiers() & Qt.AltModifier and isinstance(obj, QWidget) and obj.window() is self
                and self.windowHandle()):
            self.windowHandle().startSystemMove()
            return True
        if obj is self.menuBar() and self.view.window_mode == "borderless":
            t = ev.type()
            if t in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and ev.button() == Qt.LeftButton:
                if self.menuBar().actionAt(ev.position().toPoint()) is None:
                    if t == QEvent.MouseButtonDblClick:
                        self._toggle_maximized()
                    elif self.windowHandle():
                        self.windowHandle().startSystemMove()
                    return True
        return super().eventFilter(obj, ev)

    def paintEvent(self, ev) -> None:
        super().paintEvent(ev)
        if self.view.window_mode == "borderless" and not self.isMaximized():
            p = QPainter(self)
            p.setPen(QPen(palette.color("border"), 1))
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))

    # ================================================================ channels
    def rebuild_channels(self) -> None:
        visible = self.config.visible_channels()
        empty = ""
        if self.config.active_group and not visible:
            empty = (f"The channel list '{html.escape(self.config.active_group)}' is empty. Add channels to it "
                     "with <b>Channels → Manage channel lists…</b> or the channel's right-click menu.")
        self.channel_list.rebuild(visible, self._connect_strip, self.view.compact_strips, empty)
        self.spectrum.set_channels(self.config.monitored_channels())
        self._refresh_list_combo()
        self._refresh_heard()

    def _connect_strip(self, s: ChannelStrip) -> None:
        s.structureChanged.connect(self._channels_changed)
        s.editRequested.connect(self.edit_channel)
        s.deleteRequested.connect(self.delete_channel)
        s.contextRequested.connect(self._strip_menu)

    def _channels_changed(self) -> None:
        self.pool.sync(self.config)
        self.spectrum.set_channels(self.config.monitored_channels())
        self._update_plan_preview()

    def _ask(self, title: str, text: str) -> bool:
        box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.Yes | QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        return box.exec() == QMessageBox.Yes

    def _notify(self, title: str, text: str, icon=QMessageBox.Information, details: str = "") -> None:
        box = QMessageBox(icon, title, text, QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        if details:
            box.setDetailedText(details)
        box.exec()

    # ---------------------------------------------------------------- updates
    def check_updates_now(self) -> None:
        """Help -> Check for updates: always report the result, even when up to date."""
        self._run_update_check(manual=True)

    def _run_update_check(self, manual: bool) -> None:
        """Query GitHub for a newer release on a background thread (never blocks the GUI)."""
        from .. import update as _update

        def worker() -> None:
            res: dict = {"manual": manual, "fetched": False, "info": None}
            try:
                info = _update.fetch_latest()
                res["fetched"] = info is not None
                if info is not None and _update.is_newer(info.version, __version__):
                    if manual or not (self.view.update_skip and
                                      _update.parse_version(self.view.update_skip) >=
                                      _update.parse_version(info.version)):
                        res["info"] = info
            except Exception:
                pass
            try:
                self._updateResult.emit(res)
            except RuntimeError:
                pass                     # the window is gone
        threading.Thread(target=worker, name="update-check", daemon=True).start()

    def _on_update_result(self, res: dict) -> None:
        info = res.get("info")
        if info is not None:
            self._show_update(info)
        elif res.get("manual"):
            if res.get("fetched"):
                self._notify("Check for updates", f"You are running the latest version ({__version__}).")
            else:
                self._notify("Check for updates",
                             "Could not reach GitHub to check for updates.\n\n"
                             "Check your internet connection and try again.", QMessageBox.Warning)

    def _show_update(self, info) -> None:
        notes = info.notes.strip()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("Update available")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"SDR Scanner {info.version} is available.\nYou are running {__version__}.")
        if notes:
            box.setDetailedText(notes)
        download = box.addButton("Open download page", QMessageBox.AcceptRole)
        skip = box.addButton("Skip this version", QMessageBox.DestructiveRole)
        box.addButton("Later", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is download:
            QDesktopServices.openUrl(QUrl(info.url))
        elif clicked is skip:
            self.view.update_skip = info.version
            if self._persist_view:
                self.view.save()

    def add_channel(self, freq: float | None = None, like: ChannelConfig | None = None) -> bool:
        """Add a channel (dialog). `like` pre-fills mode, bandwidth and fine tune."""
        if len(self.config.channels) >= MAX_CHANNELS:
            self._notify("Add channel", f"The channel list is full ({MAX_CHANNELS} channels).")
            return False
        n = len(self.config.channels) + 1
        if freq is None:
            freq = self.config.channels[-1].frequency + 25_000 if self.config.channels else (
                self.engine.center or self.config.radio.manual_center)
        ch = ChannelConfig(name=f"Channel {n}", frequency=float(freq), color=self.config.next_color())
        if like is not None:
            ch.mode, ch.bandwidth, ch.fine_tune_hz = like.mode, like.bandwidth, like.fine_tune_hz
            ch.deemphasis_us = like.deemphasis_us
            if ch.mode in SSB_MODES:
                ch.hang_time = 1.5
        active = self.config.group(self.config.active_group)
        if active is not None:
            active.ids.append(ch.id)              # new channels join the list being monitored
        dlg = ChannelDialog(ch, self, "Add channel", self.config.groups, self._decoder_choices())
        if dlg.exec():
            dlg.apply()
            self.config.channels.append(ch)
            self.rebuild_channels()
            self._channels_changed()
            return True
        if active is not None:
            active.ids.remove(ch.id)
        return False

    # ================================================================ click to listen
    def _build_listen_bar(self) -> None:
        bar = QWidget()
        bar.setObjectName("listen_bar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(6, 3, 6, 3)
        self.listen_freq = plain_label("")
        self.listen_mode = QComboBox()
        for label, mode in (("FM", MODE_FM), ("AM", MODE_AM), ("USB", MODE_USB), ("LSB", MODE_LSB)):
            self.listen_mode.addItem(label, mode)
        self.listen_mode.activated.connect(self._listen_mode_changed)
        self.listen_fine = fine_tune_box(0.0)
        self.listen_fine.valueChanged.connect(self._listen_fine_changed)
        self.listen_level = plain_label("")
        self.listen_level.setMinimumWidth(110)
        add = QPushButton("Add as channel…")
        add.clicked.connect(self._listen_add)
        stop = QPushButton("■ Stop (Esc)")
        stop.clicked.connect(self.stop_listening)
        lay.addWidget(QLabel("🎧 Listening"))
        lay.addWidget(self.listen_freq)
        lay.addWidget(self.listen_mode)
        lay.addWidget(QLabel("Tune"))
        lay.addWidget(self.listen_fine)
        lay.addWidget(self.listen_level)
        lay.addStretch(1)
        lay.addWidget(add)
        lay.addWidget(stop)
        bar.setToolTip("Click anywhere on the spectrum to listen there. Scanning pauses while you listen.")
        bar.hide()
        self.listen_bar = bar

    def listen_at(self, freq: float) -> None:
        """Hear a frequency without adding a channel (click on the spectrum)."""
        if not self.engine.running:
            self.statusBar().showMessage("Start the receiver (F5) to listen", 5000)
            return
        mode = self._listen_cfg.mode if self._listen_cfg is not None else guess_mode(freq)
        step = LISTEN_STEP_HZ[mode]
        cfg = ChannelConfig(name="Listen", frequency=float(round(freq / step) * step), mode=mode,
                            bandwidth=DEFAULT_BANDWIDTH[mode], squelch_db=-150.0, hang_time=0.0,
                            deemphasis_us=750.0 if mode == MODE_FM else 0.0, hold_time=0.0)
        self._listen_cfg = cfg
        engine = self._engine_for_listen(cfg.frequency)
        if engine is not self._listen_engine:
            self._listen_engine.set_listen(None)       # the other dongle stops listening
            self._listen_engine = engine
        engine.set_listen(cfg)
        self._sync_listen_bar()

    def _engine_for_listen(self, freq: float):
        """The receiver to listen with: the one the spectrum shows if its tuning covers `freq`, else any
        other receiver whose tuning does (not one that retunes for trunked calls), else the main one."""
        shown = self.pool.engine_for(self._display_receiver(self.view.spectrum_receiver))
        return self.pool.engine_covering(freq, prefer=shown) or self.engine

    def stop_listening(self) -> None:
        if self._listen_cfg is None:
            return
        self._listen_cfg = None
        self._listen_engine.set_listen(None)
        self._sync_listen_bar()

    def _listen_mode_changed(self) -> None:
        cfg = self._listen_cfg
        if cfg is None:
            return
        mode = self.listen_mode.currentData()
        cfg.mode, cfg.bandwidth = mode, DEFAULT_BANDWIDTH[mode]
        cfg.deemphasis_us = 750.0 if mode == MODE_FM else 0.0
        self._listen_engine.set_listen(cfg)         # a new mode needs a new DSP chain
        self._sync_listen_bar()

    def _listen_fine_changed(self, value: int) -> None:
        if self._listen_cfg is not None:
            self._listen_cfg.fine_tune_hz = float(value)    # applied live
            self.spectrum.set_listen(self._listen_cfg.passband())

    def _listen_add(self) -> None:
        cfg = self._listen_cfg
        if cfg is not None and self.add_channel(cfg.frequency, like=cfg):
            self.stop_listening()

    def _sync_listen_bar(self) -> None:
        cfg = self._listen_cfg
        self.listen_bar.setVisible(cfg is not None)
        if cfg is None:
            self.spectrum.set_listen(None)
            self.listen_level.setText("")
        else:
            self.listen_freq.setText(f"{cfg.frequency / 1e6:.4f} MHz")
            self.listen_mode.setCurrentIndex(self.listen_mode.findData(cfg.mode))
            self.listen_fine.blockSignals(True)
            self.listen_fine.setValue(int(round(cfg.fine_tune_hz)))
            self.listen_fine.blockSignals(False)
            self.spectrum.set_listen(cfg.passband())
        self._apply_view()

    def edit_channel(self, ch_id: str) -> None:
        ch = self.config.channel(ch_id)
        if ch is None:
            return
        dlg = ChannelDialog(ch, self, f"Edit {ch.name}", self.config.groups, self._decoder_choices())
        if dlg.exec():
            dlg.apply()
            if ch_id in self.channel_list.strips and ch in self.config.visible_channels():
                self.channel_list.strips[ch_id].refresh_from_config()
            else:
                self.rebuild_channels()            # it left the list being shown
            self._refresh_list_combo()
            self._channels_changed()

    def _selection_or(self, cid: str | None = None) -> list[str]:
        sel = list(self.channel_list.selected)
        if cid is not None and cid not in sel:
            sel = [cid]
            self.channel_list.set_selection(sel)
        return sel

    def delete_channel(self, ch_id: str) -> None:
        ch = self.config.channel(ch_id)
        if ch is None or not self._ask("Delete channel", f"Delete '{ch.name}'?"):
            return
        self._remove_channels([ch_id])

    def delete_selected(self) -> None:
        ids = self._selection_or()
        if not ids:
            return
        names = [self.config.channel(i).name for i in ids if self.config.channel(i)]
        text = f"Delete '{names[0]}'?" if len(names) == 1 else f"Delete {len(names)} channels?"
        if self._ask("Delete channels", text):
            self._remove_channels(ids)

    def _remove_channels(self, ids) -> None:
        drop = set(ids)
        self.config.channels[:] = [c for c in self.config.channels if c.id not in drop]
        self.config.prune_groups()
        for cid in drop:
            self.engine.mute_until.pop(cid, None)
        self.channel_list.set_selection([])
        self.rebuild_channels()
        self._channels_changed()

    def duplicate_selected(self) -> None:
        ids = self._selection_or()
        new_ids = []
        for cid in ids:
            src = self.config.channel(cid)
            if src is None or len(self.config.channels) >= MAX_CHANNELS:
                continue
            dup = src.copy(id=ChannelConfig().id, name=(src.name + " copy")[:64], color=self.config.next_color())
            self.config.channels.insert(self.config.channels.index(src) + 1, dup)
            for g in self.config.groups:
                if cid in g.ids:
                    g.ids.append(dup.id)
            new_ids.append(dup.id)
        self.rebuild_channels()
        self.channel_list.set_selection(new_ids)
        self._channels_changed()

    def edit_selected(self) -> None:
        ids = list(self.channel_list.selected)
        dlg = BulkEditDialog(self.config, ids, self, noise_of=self._noise_of)
        if dlg.exec():
            n = dlg.apply()
            self.rebuild_channels()
            self.channel_list.set_selection(dlg.changed_ids)
            self._channels_changed()
            self.statusBar().showMessage(f"Updated {n} channel(s)", 5000)

    def _noise_of(self, cid: str):
        strip = self.channel_list.strips.get(cid)
        return strip.noise_db if strip is not None else None

    # ---------------------------------------------------------------- ordering
    def _visible_ids(self) -> list[str]:
        return [c.id for c in self.config.visible_channels()]

    def _apply_visible_order(self, new_ids: list[str]) -> None:
        """Reorder the shown channels; channels hidden by the active list keep their places."""
        wanted = set(new_ids)
        slots = [i for i, c in enumerate(self.config.channels) if c.id in wanted]
        by_id = {c.id: c for c in self.config.channels}
        for slot, cid in zip(slots, new_ids):
            self.config.channels[slot] = by_id[cid]
        keep = list(self.channel_list.selected)
        self.rebuild_channels()
        self.channel_list.set_selection(keep)

    def reorder_channels(self, ids: list[str], index: int) -> None:
        vis = self._visible_ids()
        moving = [i for i in vis if i in set(ids)]
        if not moving:
            return
        rest = [i for i in vis if i not in set(moving)]
        insert_at = len([i for i in vis[:index] if i not in set(moving)])
        self._apply_visible_order(rest[:insert_at] + moving + rest[insert_at:])

    def move_selected(self, how: str) -> None:
        vis = self._visible_ids()
        sel = set(self.channel_list.selected)
        if not sel:
            return
        if how == "top":
            new = [i for i in vis if i in sel] + [i for i in vis if i not in sel]
        elif how == "bottom":
            new = [i for i in vis if i not in sel] + [i for i in vis if i in sel]
        else:
            new = list(vis)
            rng = range(1, len(new)) if how == "up" else range(len(new) - 2, -1, -1)
            step = -1 if how == "up" else 1
            for i in rng:
                j = i + step
                if new[i] in sel and new[j] not in sel:
                    new[i], new[j] = new[j], new[i]
        if new != vis:
            self._apply_visible_order(new)

    # ---------------------------------------------------------------- channel lists
    def _refresh_list_combo(self) -> None:
        c = self.list_combo
        c.blockSignals(True)
        c.clear()
        c.addItem(f"All channels ({len(self.config.channels)})", "")
        for g in self.config.groups:
            c.addItem(f"{g.name} ({len(g.ids)})", g.name)
        c.insertSeparator(c.count())
        c.addItem("Manage lists…", MANAGE_LISTS)
        c.setCurrentIndex(max(0, c.findData(self.config.active_group)))
        c.blockSignals(False)

    def _on_list_combo(self, index: int) -> None:
        data = self.list_combo.itemData(index)
        if data == MANAGE_LISTS:
            self._refresh_list_combo()
            self.manage_lists()
        else:
            self.set_active_list(data or "")

    def _switch_list_number(self, n: int) -> None:
        if 1 <= n <= len(self.config.groups):
            self.set_active_list(self.config.groups[n - 1].name)

    def set_active_list(self, name: str) -> None:
        g = self.config.group(name) if name else None
        self.config.active_group = g.name if g is not None else ""
        self.channel_list.set_selection([])
        self.rebuild_channels()
        self._channels_changed()
        label = f"'{g.name}' ({len(g.ids)} channels)" if g is not None else "all channels"
        self.statusBar().showMessage(f"Monitoring {label}", 5000)

    def manage_lists(self) -> None:
        dlg = ListsDialog(self.config, self, select=self.config.active_group)
        if dlg.exec():
            self.config.groups = dlg.result_groups()
            if self.config.active_group and self.config.group(self.config.active_group) is None:
                self.config.active_group = ""
            self.rebuild_channels()
            self._channels_changed()

    def _add_to_list(self, ids: list[str], name: str) -> None:
        g = self.config.group(name)
        if g is None:
            if len(self.config.groups) >= MAX_GROUPS:
                return
            g = ChannelGroup(unique_group_name(self.config, name))
            self.config.groups.append(g)
        for cid in ids:
            if cid not in g.ids:
                g.ids.append(cid)
        self._refresh_list_combo()
        if self.config.active_group == g.name:
            self.rebuild_channels()
            self._channels_changed()

    def _new_list_from(self, ids: list[str]) -> None:
        text, ok = QInputDialog.getText(self, "New channel list", "List name:")
        if ok and text.strip():
            self._add_to_list(ids, text)

    def _enabled_ids(self) -> list[str]:
        return [c.id for c in self.config.channels if c.enabled]

    def _fill_add_enabled_menu(self) -> None:
        menu = self.add_enabled_menu
        menu.clear()
        ids = self._enabled_ids()
        for g in self.config.groups:
            new = len(set(ids) - set(g.ids))
            a = menu.addAction(f"{menu_text(g.name)} (+{new})", lambda name=g.name: self.add_enabled_to_list(name))
            a.setEnabled(new > 0)
        if self.config.groups:
            menu.addSeparator()
        a = menu.addAction("New list…", lambda: self._new_list_from(self._enabled_ids()))
        a.setEnabled(bool(ids))

    def add_enabled_to_list(self, name: str) -> int:
        """Add every enabled channel to a monitor list (made if it doesn't exist). Returns how many were new."""
        ids = self._enabled_ids()
        g = self.config.group(name)
        new = len(set(ids) - set(g.ids)) if g is not None else len(ids)
        if ids:
            self._add_to_list(ids, name)
        self.statusBar().showMessage(f"Added {new} enabled channel{'s' if new != 1 else ''} to '{name}'"
                                     if ids else "No channels are enabled", 5000)
        return new

    def _remove_from_active_list(self, ids: list[str]) -> None:
        g = self.config.group(self.config.active_group)
        if g is not None:
            g.ids = [i for i in g.ids if i not in set(ids)]
            self.rebuild_channels()
            self._channels_changed()

    # ---------------------------------------------------------------- strip context menu
    def _strip_menu(self, cid: str, pos) -> None:
        ch = self.config.channel(cid)
        if ch is None:
            return
        ids = self._selection_or(cid)
        n = len(ids)
        menu = QMenu(self)
        menu.addAction("Edit…", lambda: self.edit_channel(cid))
        menu.addAction(f"Edit {n} channels together…" if n > 1 else "Edit with bulk editor…", self.edit_selected)
        menu.addSeparator()
        for act in (self.act_move_up, self.act_move_down, self.act_move_top, self.act_move_bottom):
            menu.addAction(act)
        menu.addSeparator()
        sub = menu.addMenu("Add to channel list")
        for g in self.config.groups:
            a = sub.addAction(menu_text(g.name), lambda name=g.name: self._add_to_list(ids, name))
            a.setCheckable(True)
            a.setChecked(all(i in g.ids for i in ids))
        if self.config.groups:
            sub.addSeparator()
        sub.addAction("New list…", lambda: self._new_list_from(ids))
        if self.config.active_group:
            menu.addAction(f"Remove from '{menu_text(self.config.active_group)}'",
                           lambda: self._remove_from_active_list(ids))
        menu.addSeparator()
        sub = menu.addMenu("Mute for")
        for minutes in (5, 15, 60):
            sub.addAction(f"{minutes} minutes", lambda m=minutes: self.mute_for(ids, m * 60))
        if any(self.engine.mute_until.get(i, 0) > time.time() for i in ids):
            menu.addAction("Unmute now", lambda: self.mute_for(ids, 0))
        chans_sel = [c for c in (self.config.channel(i) for i in ids) if c is not None]
        locked = bool(chans_sel) and all(self.config.is_locked_out(c) for c in chans_sel)
        if locked:
            menu.addAction("Remove lockout", lambda: self.set_lockout(ids, None))
        else:
            menu.addAction("Lock out", lambda: self.set_lockout(ids, "permanent"))
            menu.addAction("Lock out until the program closes", lambda: self.set_lockout(ids, "session"))
        strip = self.channel_list.strips.get(cid)
        st = strip.last_status if strip is not None else None
        if ch.mode == MODE_FM and st is not None and (st.dcs or st.tone):
            label = f"DCS {st.dcs}" if st.dcs else f"CTCSS {st.tone:.1f}"
            menu.addAction(f"Use detected {label} as tone squelch", lambda: self.learn_tone(cid))
        menu.addAction("Set squelch from noise floor", lambda: self.auto_squelch(ids))
        menu.addAction("Replay last 30 s", lambda: self.replay(cid))
        menu.addAction("Save last 60 s as WAV…", lambda: self.save_replay(cid))
        choices = self._decoder_choices()
        if choices:
            sub = menu.addMenu("Decoders")
            chans = [c for c in (self.config.channel(i) for i in ids) if c is not None]
            for pid, name, on, modes in choices:
                label = name + ("" if on else " (plugin off)")
                if not all(c.mode in modes for c in chans):
                    label += f" ({'/'.join(modes)} only)"
                a = sub.addAction(menu_text(label))
                a.setCheckable(True)
                a.setChecked(all(pid in c.decoders for c in chans))
                a.toggled.connect(lambda checked, pid=pid: self.set_decoder(ids, pid, checked))
        menu.addSeparator()
        menu.addAction(self.act_duplicate)
        menu.addAction(self.act_delete_sel)
        if self.view.streamlined:
            menu.addSeparator()
            menu.addAction(self.act_streamlined)
        menu.exec(pos)
        menu.deleteLater()                  # a child of the window: kept for good otherwise, one per right-click

    def set_lockout(self, ids: list[str], kind: Optional[str]) -> None:
        """Lock channels out of reception and scanning ('permanent' / 'session'), or clear it (None)."""
        for cid in ids:
            ch = self.config.channel(cid)
            if ch is None:
                continue
            ch.lockout = kind == "permanent"
            if kind == "session":
                self.config.session_lockouts.add(cid)
            else:
                self.config.session_lockouts.discard(cid)
        self.channel_list.refresh_all()
        self.pool.sync(self.config)
        self._update_plan_preview()

    def mute_for(self, ids: list[str], seconds: float) -> None:
        until = time.time() + seconds
        for cid in ids:
            if seconds > 0:
                self.engine.mute_until[cid] = until
            else:
                self.engine.mute_until.pop(cid, None)
        self._refresh_temp_mutes()

    def learn_tone(self, cid: str) -> None:
        ch = self.config.channel(cid)
        strip = self.channel_list.strips.get(cid)
        st = strip.last_status if strip is not None else None
        if ch is None or st is None:
            return
        if st.dcs:
            ch.dcs_code, ch.dcs_polarity, ch.ctcss_hz = st.dcs[:3], st.dcs[3:] or "N", None
        elif st.tone:
            ch.ctcss_hz, ch.dcs_code = st.tone, None
        strip.refresh_from_config()
        self.statusBar().showMessage(f"{ch.name}: tone squelch set to {ch.tone_text()}", 5000)

    def auto_squelch(self, ids: list[str]) -> None:
        for cid in ids:
            strip = self.channel_list.strips.get(cid)
            if strip is not None and strip.noise_db is not None:
                strip.auto_squelch(fresh=True)

    def _add_control_channels(self, chans: list[tuple[str, float]], plugin: str = "p25") -> None:
        """Control channels chosen in a trunking plugin's Sites (Channel plans) tab: channels it decodes."""
        have = {round(c.frequency) for c in self.config.channels}
        new = [ChannelConfig(name=name, frequency=freq, mode="FM", bandwidth=12_500.0, squelch_db=-50.0,
                             deemphasis_us=0.0, mute=True, decoders=[plugin])
               for name, freq in chans if round(freq) not in have]
        if new:
            self.add_channels(new)

    def add_channels(self, channels: list[ChannelConfig], replace: bool = False, list_name: str = "",
                     monitor: bool = False, memberships: dict | None = None) -> int:
        """Add (or replace with) a batch of channels, e.g. from CSV import or a preset."""
        if replace:
            self.config.channels.clear()
            self.config.prune_groups()
        ids = {c.id for c in self.config.channels}
        added: list[str] = []
        id_map: dict[str, str] = {}
        for c in channels:
            if len(self.config.channels) >= MAX_CHANNELS:
                break
            orig = c.id
            if c.id in ids:
                c = c.copy(id=ChannelConfig().id)
            if not c.color:
                c.color = self.config.next_color()
            self.config.channels.append(c)
            ids.add(c.id)
            id_map[orig] = c.id
            added.append(c.id)
        for orig, names in (memberships or {}).items():
            if orig in id_map:
                for name in names:
                    self._add_to_list([id_map[orig]], name)
        active = self.config.group(self.config.active_group)
        if active is not None and not list_name:
            active.ids.extend(i for i in added if i not in active.ids)
        if list_name and added:
            name = unique_group_name(self.config, list_name)
            if len(self.config.groups) < MAX_GROUPS:
                self.config.groups.append(ChannelGroup(name, list(added)))
                if monitor:
                    self.config.active_group = name
        self.rebuild_channels()
        self._channels_changed()
        self.statusBar().showMessage(f"Added {len(added)} channel(s)", 6000)
        return len(added)

    def add_from_preset(self) -> None:
        dlg = ChannelPickerDialog(self.config, self, title="Add channels from a preset list", use_presets=True)
        if dlg.exec():
            name, monitor = dlg.new_list()
            self.add_channels(dlg.selected_channels(), dlg.replace_existing(), name, monitor)

    def import_channels(self, path: str | None = None) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Import channels", "",
                                                  "Channel lists (*.csv *.txt);;All files (*)")
            if not path:
                return
        try:
            res = import_channels_csv(path)
        except (OSError, ValueError) as e:
            self._notify("Import channels", f"Could not read {Path(path).name}:\n{e}", QMessageBox.Warning)
            return
        if not res.channels:
            self._notify("Import channels", f"No usable channels were found in {Path(path).name}.",
                         QMessageBox.Warning, "\n".join(res.errors + res.warnings))
            return
        dlg = ChannelPickerDialog(
            self.config, self, title="Import channels", candidates=res.channels,
            source_text=describe_import(Path(path).name, res.format, len(res.channels), res.rows_read),
            problems=res.errors + res.warnings, list_name=Path(path).stem[:40])
        if dlg.exec():
            name, monitor = dlg.new_list()
            self.add_channels(dlg.selected_channels(), dlg.replace_existing(), name, monitor, res.memberships)

    def export_channels(self) -> None:
        chans = self.config.visible_channels()
        if not chans:
            self._notify("Export channels", "There are no channels to export.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export channels", "channels.csv", "CSV (*.csv)")
        if path:
            n = export_channels_csv(chans, path, self.config.groups_of)
            self.statusBar().showMessage(f"Exported {n} channels to {path}", 6000)

    def _set_all_enabled(self, on: bool) -> None:
        for c in self.config.visible_channels():
            c.enabled = on
        self.channel_list.refresh_all()
        self._channels_changed()

    def sort_channels(self) -> None:
        vis = sorted(self.config.visible_channels(), key=lambda c: (c.frequency, c.name))
        self._apply_visible_order([c.id for c in vis])

    def set_all_squelch(self) -> None:
        chans = self.config.visible_channels()
        if not chans:
            return
        val, ok = QInputDialog.getDouble(self, "Set squelch for all", "Squelch level (dBFS):",
                                         chans[0].squelch_db, -150, 0, 0)
        if ok:
            for c in chans:
                c.squelch_db = float(val)
            self.channel_list.refresh_all()

    def remove_all_channels(self) -> None:
        if self.config.channels and self._ask("Remove all channels",
                                              f"Remove all {len(self.config.channels)} channels?"):
            self._remove_channels([c.id for c in self.config.channels])

    def _update_plan_preview(self) -> None:
        r = self.config.radio
        self._sync_scan_controls()
        if self.engine.running:
            return
        if r.source == SOURCE_FILE:
            self.status_plan.setText("IQ file playback: centre frequency comes from the recording"
                                     + (" (a recording cannot be retuned, so it is not scanned)"
                                        if self.config.scan.enabled else ""))
            self.status_plan.setToolTip("")
            self.scan_status.setText("")
            return
        monitored = self.config.monitored_channels()
        sc = self.config.scan
        if sc.enabled:
            sp = plan_scan(monitored, r.sample_rate)
            if len(sp.sets) > 1:
                self._show_scan_sets(sp.sets, None, sp.cycle_seconds(sc.listen_time))
                self.scan_status.setText(f"{len(sp.sets)} sets – press Start to scan")
                return
            self.scan_status.setText("all channels fit in one tuning" if sp.sets else "")
        else:
            self.scan_status.setText("")
        plan = plan_center(monitored, r.sample_rate, r.auto_center or sc.enabled, r.manual_center)
        self._show_plan(plan)

    def _show_plan(self, plan) -> None:
        if plan is None:
            return
        text = f"Centre {plan.center / 1e6:.4f} MHz, usable {plan.usable_lo / 1e6:.3f}–{plan.usable_hi / 1e6:.3f} MHz"
        if plan.warnings:
            text = "⚠ " + plan.warnings[0] + (f" (+{len(plan.warnings) - 1} more)" if len(plan.warnings) > 1 else "")
            tips = list(plan.warnings)
            if plan.out_of_band and not self.config.scan.enabled and self.config.radio.source != SOURCE_FILE:
                text += " – turn on Scan (F6) to reach every channel"
                tips.append("Scan (F6) steps the receiver between sets of channels so every channel is covered.")
            self.status_plan.setToolTip(tooltip_text("\n".join(tips)))
        else:
            self.status_plan.setToolTip("")
        if self.status_plan.text() != text:
            self.status_plan.setText(text)

    def _show_scan_sets(self, sets, current, cycle: float) -> None:
        """Status bar summary of the scan sets (tooltip lists them). Called on every tick while scanning."""
        key = (id(sets), len(sets), current, round(cycle, 1))
        if key == self._scan_tip_key and self.status_plan.text().startswith("Scanning"):
            return
        self._scan_tip_key = key
        names = {c.id: c.name for c in self.config.channels}
        lines = []
        for i, s in enumerate(sets):
            ns = [names[cid] for cid in s.channel_ids if cid in names]
            shown = ", ".join(ns[:6]) + (f" +{len(ns) - 6}" if len(ns) > 6 else "")
            lines.append(f"{'▶ ' if i == current else ''}Set {s.number}: {s.label()} ({shown})")
        self.status_plan.setText(f"Scanning {len(sets)} sets · full cycle ≈ {cycle:.1f} s when quiet")
        self.status_plan.setToolTip(tooltip_text("\n".join(lines)))

    def set_bias_tee(self, on: bool) -> None:
        if on and not self.config.radio.bias_tee and not self._ask(
                "Bias tee", "Turn on the bias tee? This puts about 4.5 V on the antenna connector.\n\n"
                            "Only do this with an LNA or active antenna made to be powered this way - "
                            "a DC short can damage the dongle."):
            self._sync_bias_action()
            return
        self.config.radio.bias_tee = bool(on)
        self.engine.radio_changed()
        self._sync_bias_action()

    def _sync_bias_action(self) -> None:
        self.act_bias.blockSignals(True)
        self.act_bias.setChecked(self.config.radio.bias_tee)
        self.act_bias.blockSignals(False)
        self.act_bias.setEnabled(self.config.radio.source != SOURCE_FILE)

    # ================================================================ master volume
    def set_master_mute(self, on: bool) -> None:
        self.config.master_mute = bool(on)           # read by the engine on every block
        self._sync_master_controls()

    def nudge_master_volume(self, delta: float) -> None:
        self.master_slider.setValue(int(round((self.config.master_volume + delta) * 100)))

    def _on_master_slider(self, value: int) -> None:
        self.config.master_volume = value / 100.0
        self._sync_master_controls()

    def _sync_master_controls(self) -> None:
        c = self.config
        if self.master_slider.value() != int(round(c.master_volume * 100)):
            self.master_slider.blockSignals(True)
            self.master_slider.setValue(int(round(c.master_volume * 100)))
            self.master_slider.blockSignals(False)
        if self.act_mute_all.isChecked() != c.master_mute:
            self.act_mute_all.blockSignals(True)
            self.act_mute_all.setChecked(c.master_mute)
            self.act_mute_all.blockSignals(False)
        self.act_mute_all.setText("🔇" if c.master_mute else "🔊")
        self.act_mute_all.setToolTip(("Unmute" if c.master_mute else "Mute") + " all channels (Ctrl+Shift+M)")
        self.master_label.setText("muted" if c.master_mute else f"{c.master_volume * 100:.0f}%")
        self.master_slider.setEnabled(not c.master_mute)

    # ================================================================ scanning
    def set_scan_enabled(self, on: bool) -> None:
        self.config.scan.enabled = bool(on)
        self.pool.sync(self.config)
        self._update_plan_preview()

    def set_scan_hold(self, on: bool) -> None:
        self.engine.scan_hold = bool(on)

    def scan_step(self, step: int) -> None:
        if self.engine.scanning:
            self.engine.scan_step(step)

    def _on_scan_speed(self, value: float) -> None:
        self.config.scan.listen_time = float(value)           # the scanner reads it live
        if not self.engine.running:
            self._update_plan_preview()

    def _on_scan_dwell(self, value: float) -> None:
        self.config.scan.dwell_time = float(value)

    def _sync_scan_controls(self, scanning: bool | None = None) -> None:
        sc = self.config.scan
        for w, v in ((self.scan_speed, sc.listen_time), (self.scan_dwell, sc.dwell_time)):
            if abs(w.value() - v) > 1e-9:
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
        for a, v in ((self.act_scan, sc.enabled), (self.act_hold, self.engine.scan_hold)):
            if a.isChecked() != v:
                a.blockSignals(True)
                a.setChecked(v)
                a.blockSignals(False)
        scanning = self.engine.scanning if scanning is None else scanning
        self.act_hold.setEnabled(sc.enabled)
        self.act_scan_prev.setEnabled(scanning)
        self.act_scan_next.setEnabled(scanning)

    def _show_scan_status(self, sc) -> None:
        if sc is None:
            if self.scan_status.text():
                self.scan_status.setText("")
            return
        if sc.state == "single":
            text = "all channels fit in one tuning"
        else:
            cur = sc.sets[sc.index]
            text = f"Set {cur.number}/{len(sc.sets)} · {cur.label()} · {SCAN_STATE_TEXT.get(sc.state, sc.state)}"
            if sc.skipped:
                text += f" · {len(sc.skipped)} skipped"
            self._show_scan_sets(sc.sets, sc.index, sc.cycle_seconds)
        if self.scan_status.text() != text:
            self.scan_status.setText(text)

    def _show_load_warnings(self, cfg: AppConfig) -> None:
        if cfg.load_warnings:
            for w in cfg.load_warnings:
                self.messages.appendPlainText(f"Profile: {w}")
            self.statusBar().showMessage(
                f"Profile loaded with {len(cfg.load_warnings)} warning(s) - see the Messages tab", 10000)

    def _update_title(self) -> None:
        name = f" – {self.profile_path.name}" if self.profile_path else ""
        self.setWindowTitle(APP_TITLE + name)
        if hasattr(self, "_title_label"):
            self._title_label.setText(self.windowTitle())

    # ================================================================ running
    def toggle_running(self) -> None:
        if self.engine.running:
            self.engine.stop()
            self.pool.stop()
            self.act_iq.setChecked(False)
        else:
            self._start_all()
        self._sync_run_state()

    def _start_all(self) -> None:
        """Start the main receiver and the extra ones that are turned on."""
        self.pool.sync(self.config)
        self.engine.start()
        self.pool.start()

    def _sync_run_state(self) -> None:
        running = self.engine.running
        self.act_start.setText("■ Stop" if running else "▶ Start")
        if not running:
            self.stop_listening()
            self.status_src.setText("Stopped")
            self._last_scan = None
            self._update_plan_preview()

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.config, self, prefs=self.prefs)
        if not dlg.exec():
            return
        limit = self.prefs.retention_gb
        restart = dlg.apply()
        if self.prefs.retention_gb != limit:          # the storage limit is a per-user preference
            if self._persist_view:
                try:
                    self.prefs.save()
                except OSError as e:
                    self._notify("Storage limit", f"Could not save the preferences:\n{e}", QMessageBox.Warning)
            self._cleanup_due = 0.0
        if self.engine.running:
            if restart:
                self.engine.stop()
                self.engine.start()
            else:
                self.engine.radio_changed()
        self._update_plan_preview()
        self._sync_scan_controls()
        self._sync_bias_action()

    def _toggle_iq(self, on: bool) -> None:
        if on:
            if not self.engine.running:
                self._notify("Record IQ", "Start the receiver first.")
                self.act_iq.setChecked(False)
                return
            d = self.config.effective_recordings_dir()
            try:
                d.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                self._notify("Record IQ", f"Cannot create {d}:\n{e}", QMessageBox.Warning)
                self.act_iq.setChecked(False)
                return
            self.engine.start_iq_recording(str(d / f"iq_{datetime.now():%Y%m%d_%H%M%S}"))
        else:
            self.engine.stop_iq_recording()

    def _tick(self) -> None:
        snap = self.engine.poll()
        self.router.tick()
        extras = self.pool.poll_extra()
        main_rows = (snap.spectrum_centers, snap.spectrum_rows, snap.center, snap.sample_rate)
        extra_rows = [(x.spectrum_centers, x.spectrum_rows, x.center, x.sample_rate) for x in extras]
        for extra in extras:                           # extra receivers (#11): their channels and events
            for cid, st in extra.channels.items():
                if st.state not in ("not_in_list", "disabled", "locked_out") or cid not in snap.channels:
                    snap.channels[cid] = st
            snap.events += extra.events
            snap.messages += extra.messages
        if self._was_running and not snap.running:
            self.engine.stop()               # ended by itself (file finished, error): release devices
            self.pool.stop()                 # and the extra receivers stop with it
            self.act_iq.setChecked(False)
        if snap.running != self._was_running:
            self._was_running = snap.running
            self._sync_run_state()
        for m in snap.messages:
            self.messages.appendPlainText(m)
            self.statusBar().showMessage(m.split("\n")[0], 8000)
        self._show_spectrum(main_rows, extra_rows)
        for cid, strip in self.channel_list.strips.items():
            st = snap.channels.get(cid)
            strip.update_status(st if snap.running else None)
        self.spectrum.set_active({cid: st.open for cid, st in snap.channels.items()})
        for cid, st in snap.channels.items():
            was = self._prev_open.get(cid, False)
            if st.open and not was:
                self._on_channel_opened(cid)
            self._prev_open[cid] = st.open
        for ev in snap.events:
            self._add_event(ev)
        self._poll_plugins()
        if self._listen_cfg is not None:
            st = snap.channels.get(LISTEN_ID)
            text = ("outside this tuning" if st is not None and st.state == "out_of_band" else
                    f"{st.rssi_db:.1f} dBFS" if st is not None and st.state in ("idle", "active") else "")
            if self.listen_level.text() != text:
                self.listen_level.setText(text)
        if snap.running:
            state = "receiving" if snap.source_ok else "waiting for source"
            self.status_src.setText(f"{state} · {snap.center / 1e6:.4f} MHz · {snap.sample_rate / 1e6:.3f} MS/s"
                                    + (" · ● IQ REC" if snap.iq_recording else ""))
            running = [x for x in extras if x.running]
            if running:                             # every receiver's load: main / extra ones
                loads = " / ".join(f"{x.dsp_load * 100:.0f}%" for x in [snap] + running)
                dropped = snap.dropped + sum(x.dropped for x in running)
                self.status_load.setText(f"DSP load {loads}  dropped {dropped}")
                self.status_load.setToolTip("DSP load of the main receiver / the extra receivers")
            else:
                self.status_load.setText(f"DSP load {snap.dsp_load * 100:.0f}%  dropped {snap.dropped}")
            scanning = snap.scan is not None and snap.scan.state != "single"
            if not scanning:
                self._show_plan(snap.plan)
            self._show_scan_status(snap.scan)
            self._last_scan = snap.scan
            if scanning != self.act_scan_next.isEnabled():
                self._sync_scan_controls(scanning)
        else:
            self.status_load.setText("")

    def _display_receiver(self, number: int, available: int | None = None) -> int:
        """The receiver the spectrum / waterfall shows: `number` if it exists and is on, else 1 (main)."""
        recs = self.config.receivers
        i = number - 2
        if number <= 1 or i >= len(recs) or not recs[i].enabled:
            return 1
        if available is not None and i >= available:
            return 1                                  # (not set up yet)
        return number

    def _show_spectrum(self, main_rows: tuple, extra_rows: list) -> None:
        """Spectrum and waterfall rows from the receivers chosen in View > Spectrum / Waterfall shows."""
        def rows_of(number: int) -> tuple:
            return main_rows if number <= 1 else extra_rows[number - 2]

        def groups_of(data: tuple) -> list:
            # Rows are grouped by the tuning they were taken at; while scanning, each scan set
            # keeps its own waterfall (SpectrumView remembers one per band).
            groups: list[tuple[float, list]] = []
            for c, row in zip(data[0], data[1]):
                if groups and groups[-1][0] == c:
                    groups[-1][1].append(row)
                else:
                    groups.append((c, [row]))
            return groups
        spec_n = self._display_receiver(self.view.spectrum_receiver, len(extra_rows))
        wf_n = self._display_receiver(self.view.waterfall_receiver, len(extra_rows))
        if spec_n == wf_n:
            if self.spectrum.is_split:
                self.spectrum.set_split(False)
                self._last_band = None
            data = rows_of(spec_n)
            if data[3] <= 0:
                return
            show = self.view.show_spectrum or self.view.show_waterfall
            groups = groups_of(data)
            for c, rows in groups:
                self._set_band(c, data[3])
                if show:
                    self.spectrum.add_rows(rows)
            if not groups:
                self._set_band(data[2], data[3])
            return
        if not self.spectrum.is_split:
            self.spectrum.set_split(True)
        spec, wf = rows_of(spec_n), rows_of(wf_n)
        if spec[3] > 0:
            groups = groups_of(spec) or [(spec[2], [])]
            for c, rows in groups:
                self.spectrum.set_spectrum_band(c - spec[3] / 2, c + spec[3] / 2, c)
                if self.view.show_spectrum:
                    self.spectrum.add_spectrum_rows(rows)
        if wf[3] > 0:
            groups = groups_of(wf) or [(wf[2], [])]
            for c, rows in groups:
                self.spectrum.set_waterfall_band(c - wf[3] / 2, c + wf[3] / 2)
                if self.view.show_waterfall:
                    self.spectrum.add_waterfall_rows(rows)

    def set_display_receiver(self, part: str, number: int) -> None:
        """View > Spectrum shows / Waterfall shows: which receiver (1 = main)."""
        if part == "spectrum":
            self.view.spectrum_receiver = int(number)
        else:
            self.view.waterfall_receiver = int(number)
        self._last_band = None
        self._rebuild_view_source_menus()

    def _rebuild_view_source_menus(self) -> None:
        from .trunking import describe_radio
        menus = getattr(self, "display_source_menus", None)
        if not menus:
            return
        names = [f"Receiver 1 (main): {describe_radio(self.config.radio)}"]
        names += [f"Receiver {i + 2}: {describe_radio(r)}" + ("" if r.enabled else " (off)")
                  for i, r in enumerate(self.config.receivers)]
        for part, menu in menus.items():
            menu.clear()
            current = self.view.spectrum_receiver if part == "spectrum" else self.view.waterfall_receiver
            shown = self._display_receiver(current)
            group = QActionGroup(menu)
            for n, text in enumerate(names, start=1):
                act = menu.addAction(text)
                act.setCheckable(True)
                act.setChecked(n == shown)
                act.setEnabled(n == 1 or self.config.receivers[n - 2].enabled)
                group.addAction(act)
                act.triggered.connect(lambda _=False, part=part, n=n: self.set_display_receiver(part, n))

    def _set_band(self, center: float, fs: float) -> None:
        band = (center - fs / 2, center + fs / 2, center)
        if band != self._last_band:
            self._last_band = band
            self.spectrum.set_band(*band)

    def _slow_tick(self) -> None:
        self.services.tick()
        w = self.tabs.currentWidget()
        if w is self.map_panel:
            self.map_panel.refresh(self.plugins.position_seq)
        elif w is self.stats_panel:
            self.stats_panel.refresh(force=False)
        self._refresh_timeline()
        self._refresh_temp_mutes()
        self._refresh_search()
        self._schedule_tick()
        self._maybe_cleanup()

    # ---------------------------------------------------------------- search (#13, #14)
    def start_search(self, settings) -> None:
        if not self.engine.running:
            self._start_all()
            self._sync_run_state()
        if self.act_scan.isChecked():
            self.act_scan.setChecked(False)        # searching replaces scanning
        self.engine.start_search(settings)

    def stop_search(self) -> None:
        self.engine.stop_search()

    def _refresh_search(self) -> None:
        ctl = self.engine.search
        self.search_panel.set_running(ctl is not None and self.engine.running)
        if ctl is not None:
            if self.search_panel.cleared:
                ctl.clear()
                self.search_panel.cleared = False
            self.search_panel.update_hits(ctl.snapshot(), ctl.sweeps, ctl.index, len(ctl.centers))

    def add_found_channel(self, hit) -> None:
        from ..search import channel_for_hit
        ch = channel_for_hit(hit)
        if self.add_channel(ch.frequency, like=ch):
            self.messages.appendPlainText(f"Added a channel at {ch.frequency / 1e6:.4f} MHz from the search. "
                                          "Right-click it to set the squelch from the noise floor or use a "
                                          "detected CTCSS/DCS tone.")

    # ---------------------------------------------------------------- recording, replay, prefs (#35-#39)
    def open_prefs(self) -> None:
        from .prefs import PrefsDialog
        dlg = PrefsDialog(self.prefs, self.config.channels, self)
        if not dlg.exec():
            return
        dlg.apply()
        self.engine.replay.seconds = self.prefs.replay_seconds
        self.streams.configure(self.prefs.streams)
        self._apply_prefs_extra()
        if self._persist_view:
            try:
                self.prefs.save()
            except OSError as e:
                self._notify("Preferences", f"Could not save the preferences:\n{e}", QMessageBox.Warning)
        self._cleanup_due = 0.0

    def _apply_prefs_extra(self) -> None:
        """Alerts, web API and the activity database."""
        if self.prefs.data_log and self._persist_view:
            self.services.open_log(self.config.effective_recordings_dir())
        elif not self.prefs.data_log and self.services.datalog is not None:
            self.services.datalog.close()
            self.services.datalog = None
        self.services.configure(self.prefs)
        self.map_panel._update_tiles()

    def _save_prefs(self) -> None:
        if not self._persist_view:
            return
        try:
            self.prefs.save()
        except OSError as e:
            self.messages.appendPlainText(f"Could not save the preferences: {e}")

    def _tab_changed(self, index: int) -> None:
        w = self.tabs.widget(index)
        if w is self.stats_panel:
            self.stats_panel.refresh()
        elif w is self.map_panel:
            self.map_panel.refresh(self.plugins.position_seq)
            self.map_panel._update_tiles()

    def _remote_control(self, action: str, args: dict) -> None:
        """A control from the web API (#44), applied through the window's own actions."""
        if action == "start":
            if not self.engine.running:
                self.toggle_running()
        elif action == "stop":
            if self.engine.running:
                self.toggle_running()
        elif action == "channel":
            ch = self.config.channel(args["id"])
            if ch is None:
                return
            for key in ("enabled", "mute", "solo", "record", "volume"):
                if key in args:
                    setattr(ch, key, args[key])
            if "lockout" in args:
                self.set_lockout([ch.id], "permanent" if args["lockout"] else None)
            self.channel_list.refresh_all()
            self._channels_changed()
        elif action == "listen":
            if args.get("mode"):            # listen_at keeps the current listen mode
                self._listen_cfg = ChannelConfig(name="Listen", frequency=args["frequency"], mode=args["mode"])
            self.listen_at(args["frequency"])
        elif action == "stop_listen":
            self.stop_listening()
        elif action == "scan_step":
            self.scan_step(args["step"])
        elif action == "scan_hold":
            self.set_scan_hold(args["on"])
        elif action == "mute_all":
            self.set_master_mute(args["on"])
        elif action == "replay":
            self.replay(args["id"], args["seconds"])

    def _maybe_cleanup(self) -> None:
        self._collect_cleanup()
        now = time.time()
        if now < self._cleanup_due or not self._persist_view:
            return
        p = self.prefs
        # With a storage limit, check every few minutes (and straight after a recording passes it).
        self._cleanup_due = now + (CLEANUP_LIMIT_S if p.retention_gb > 0 else 3600)
        if self.services.datalog is not None:
            # The database keeps what the recordings keep, and at most a year.
            days = min(p.retention_days, 365.0) if p.retention_days > 0 else 365.0
            try:
                self.services.datalog.prune(days)
            except Exception:
                pass
        self.clean_recordings_now()

    def clean_recordings_now(self) -> bool:
        """Apply the clean-up settings (age, storage limit) on a worker thread. False if there are none or a
        clean-up is already running."""
        p = self.prefs
        return self.cleaner.start(self.config.effective_recordings_dir(), p.retention_days, p.retention_gb)

    def _collect_cleanup(self) -> None:
        for n, freed, used, error in self.cleaner.take_results():
            if used is not None:
                self._rec_bytes = used[0]
            stamp = f"[{datetime.now():%H:%M:%S}]"
            if error:
                self.messages.appendPlainText(f"{stamp} Recording clean-up failed: {error}")
            elif n:
                limit = (f", keeping them under {self.prefs.retention_gb:g} GB"
                         if self.prefs.retention_gb > 0 else "")
                self.messages.appendPlainText(f"{stamp} Recording clean-up: deleted {n} old recording(s), "
                                              f"{freed / 1e6:.1f} MB{limit}")

    def _note_recording(self, path: str) -> None:
        """A new recording: if it takes the folder past the storage limit, clean up at the next tick."""
        limit = self.prefs.retention_gb
        if limit <= 0 or not path or self._rec_bytes is None:
            return
        try:
            self._rec_bytes += Path(path).stat().st_size
        except OSError:
            return
        if self._rec_bytes > limit * 1024 ** 3:
            self._cleanup_due = 0.0

    def replay(self, cid: Optional[str], seconds: float = 30.0) -> None:
        got, length = self.engine.replay_now(cid, seconds)
        ch = self.config.channel(got) if got else None
        self.statusBar().showMessage(
            f"Replaying {length:.0f} s of {ch.name}" if ch and length else "Nothing to replay yet", 4000)

    def save_replay(self, cid: str, seconds: float = 60.0) -> None:
        _, audio = self.engine.replay.take(cid, seconds)
        ch = self.config.channel(cid)
        if not len(audio) or ch is None:
            self._notify("Save replay", "Nothing has been heard on this channel yet.")
            return
        from ..activity import safe_filename
        default = str(self.config.effective_recordings_dir() /
                      f"replay_{datetime.now():%Y%m%d_%H%M%S}_{safe_filename(ch.name)}.wav")
        path, _ = QFileDialog.getSaveFileName(self, "Save replay", default, "WAV audio (*.wav)")
        if not path:
            return
        import wave
        try:
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(48_000)
                w.writeframes((audio.clip(-1, 1) * 32767).astype("<i2").tobytes())
        except OSError as e:
            self._notify("Save replay", f"Could not save:\n{e}", QMessageBox.Warning)

    # ---------------------------------------------------------------- schedule (#17)
    def _rebuild_receiver_menus(self) -> None:
        """Radio > Receivers: set-up, and each extra receiver on or off with one click."""
        from .trunking import describe_radio
        m = self.receivers_menu
        m.clear()
        a = m.addAction("Extra receivers…", self.open_receivers)
        a.setToolTip("Use more dongles or SDR servers at the same time; choose the main one")
        recs = self.config.receivers
        if recs:
            m.addSeparator()
            for i, r in enumerate(recs):
                act = m.addAction(f"Receiver {i + 2}: {describe_radio(r)}")
                act.setCheckable(True)
                act.setChecked(r.enabled)
                act.toggled.connect(lambda on, i=i: self.set_receiver_enabled(i, on))
            m.addSeparator()
            any_on = any(r.enabled for r in recs)
            m.addAction("Turn all extra receivers off" if any_on else "Turn all extra receivers on",
                        lambda: self.set_all_receivers_enabled(not any_on))
        self._rebuild_view_source_menus()

    def set_receiver_enabled(self, index: int, on: bool) -> None:
        """Turn extra receiver `index` (0 = Receiver 2) on or off, at once (it keeps its settings)."""
        if not 0 <= index < len(self.config.receivers):
            return
        self.config.receivers[index].enabled = bool(on)
        self.pool.sync(self.config)
        self._update_plan_preview()
        self.statusBar().showMessage(f"Receiver {index + 2} turned {'on' if on else 'off'}", 5000)

    def set_all_receivers_enabled(self, on: bool) -> None:
        for r in self.config.receivers:
            r.enabled = bool(on)
        self.pool.sync(self.config)
        self._update_plan_preview()
        self.statusBar().showMessage(f"Extra receivers turned {'on' if on else 'off'}", 5000)

    def open_receivers(self) -> None:
        from .trunking import ReceiversDialog
        dlg = ReceiversDialog(self.config.receivers, self, main=self.config.radio)
        if dlg.exec():
            receivers = dlg.result_receivers()
            if dlg.main_changed and dlg.result_main() is not None:
                # Another dongle becomes the main receiver: restart everything on the new sources.
                was_running = self.engine.running
                if was_running:
                    self.engine.stop()
                    self.pool.stop()
                self.config.radio = dlg.result_main()
                self.config.receivers = receivers
                self.pool.sync(self.config)
                self._sync_bias_action()
                if was_running:
                    self.pool.sync(self.config)
                    self.engine.start()
                    self.pool.start()
                    self._sync_run_state()
            else:
                self.config.receivers = receivers
                self.pool.sync(self.config)
            self._rebuild_receiver_menus()
            self._update_plan_preview()

    def _trunk_edit(self, pid: str):
        """A copy of the trunking data for a plugin's settings tabs (talkgroups, sites, systems, following)."""
        import dataclasses

        from .trunkpages import TrunkEdit
        return TrunkEdit(pid, self.config.trunk_systems.copy(), dataclasses.replace(self.config.trunking))

    def _apply_trunk_edit(self, edit) -> None:
        from .trunkpages import apply_trunk_edit
        self.config.trunk_systems = apply_trunk_edit(self.config.trunk_systems, edit)
        self.config.trunking = edit.settings
        if edit.new_channels:
            self._add_control_channels(edit.new_channels, edit.plugin)

    def open_schedule(self) -> None:
        from .schedule import ScheduleDialog
        dlg = ScheduleDialog(self.config.schedule, [g.name for g in self.config.groups], self)
        if dlg.exec():
            self.config.schedule = dlg.rules()
            self._scheduler.reset()
            self._schedule_tick()

    def _schedule_tick(self) -> None:
        if not self._persist_view and not getattr(self, "_schedule_in_tests", False):
            return                                   # tests / self-test: never act on the clock
        self._schedule_applier.apply(self._scheduler.tick(self.config.schedule))

    def _refresh_timeline(self) -> None:
        if self.tabs.currentIndex() == 1 and self.tabs.isVisible():
            self.timeline.set_data(self.config.visible_channels(), self.engine.history_snapshot(),
                                   self.timeline_minutes.value())

    def _refresh_temp_mutes(self) -> None:
        now = time.time()
        mutes = self.engine.mute_until
        for cid, until in list(mutes.items()):
            if until <= now:
                mutes.pop(cid, None)
        for cid, strip in self.channel_list.strips.items():
            strip.set_temp_mute(mutes.get(cid))

    # ---------------------------------------------------------------- plugins
    def _make_plugins(self, persist: bool) -> PluginManager:
        recordings = lambda: Path(self.config.effective_recordings_dir())      # noqa: E731
        if persist:
            pm = PluginManager(PluginStore(), user_dir=user_plugin_dir(), user_dirs=plugin_search_dirs(),
                               recordings_dir=recordings, entry_points=True)
        else:
            pm = PluginManager(PluginStore(persist=False), recordings_dir=recordings)
        pm.discover()
        return pm

    def _decoder_choices(self) -> list[tuple[str, str, bool, tuple]]:
        """(plugin id, name, on, channel modes) of every loaded plugin, for channel settings."""
        return [(lp.id, lp.name, lp.enabled, tuple(lp.cls.modes)) for lp in self.plugins.plugins()]

    def set_decoder(self, ids: list[str], pid: str, on: bool) -> None:
        """Attach a plugin to channels, or detach it."""
        for cid in ids:
            ch = self.config.channel(cid)
            if ch is None:
                continue
            if on and pid not in ch.decoders:
                ch.decoders.append(pid)
            elif not on and pid in ch.decoders:
                ch.decoders.remove(pid)
        self.channel_list.refresh_all()
        self.pool.sync(self.config)

    def open_plugins(self) -> None:
        dlg = PluginsDialog(self.plugins, self.open_plugin_folder, self,
                            trunk=(self._trunk_edit, self._apply_trunk_edit))
        dlg.pluginsChanged.connect(self._plugins_changed)
        dlg.settingsChanged.connect(self._apply_plugin_view)
        dlg.exec()

    def _apply_plugin_view(self, pid: str) -> None:
        """Settings of a plugin that the program uses for its tab: word wrap, and the columns to show."""
        panel = self._plugin_tabs.get(pid)
        lp = self.plugins.get(pid)
        if panel is None or lp is None:
            return
        values = self.plugins.settings_of(pid)
        if hasattr(panel, "set_word_wrap") and any(s.key == WORD_WRAP for s in lp.cls.settings):
            panel.set_word_wrap(bool(values.get(WORD_WRAP)))
        fn = getattr(lp.cls, "visible_columns", None)
        if hasattr(panel, "set_visible_columns") and callable(fn):
            defaults = {s.key: s.default for s in lp.cls.settings}
            try:
                keys = fn(lambda k: values.get(k, defaults.get(k)))
                panel.set_visible_columns(None if keys is None else list(keys))
            except Exception as e:                 # the plugin's code: report it, show every column
                self.messages.appendPlainText(f"Plugin {lp.name}: choosing its columns failed: {e}")
                panel.set_visible_columns(None)

    def _plugin_columns_hidden(self, pid: str, keys: list) -> None:
        if keys:
            self.view.hidden_columns[pid] = list(keys)
        else:
            self.view.hidden_columns.pop(pid, None)

    def _plugins_changed(self) -> None:
        self._sync_plugin_tabs()
        self.channel_list.refresh_all()
        self.pool.sync(self.config)

    def open_calibration(self) -> None:
        from .calibration import CalibrationDialog
        CalibrationDialog(self.engine, self.config, self).exec()

    def open_spurs(self) -> None:
        from .calibration import SpurDialog
        if SpurDialog(self.config, self.spectrum, self).exec():
            self.pool.sync(self.config)             # rebuild the channel filters with the notches

    def open_plugin_folder(self) -> None:
        folder = self.plugins.user_dir or user_plugin_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._notify("Plugins", f"Cannot create the plugin folder:\n{e}", QMessageBox.Warning)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _sync_plugin_tabs(self) -> None:
        """One tab per plugin that is on and shows something (its table or its own panel)."""
        for lp in self.plugins.plugins():
            have = lp.id in self._plugin_tabs
            if lp.enabled and not have:
                panel = None
                try:
                    panel = lp.instance.create_panel(self) if lp.instance is not None else None
                except Exception as e:
                    self.messages.appendPlainText(f"Plugin {lp.name}: its panel failed: {e}")
                if panel is None and lp.cls.columns:
                    panel = RecordTable(lp.cls.columns)
                    panel.set_hidden_columns(self.view.hidden_columns.get(lp.id, []))
                    panel.columnsChanged.connect(lambda keys, pid=lp.id: self._plugin_columns_hidden(pid, keys))
                if panel is not None:
                    self._plugin_tabs[lp.id] = panel
                    self.tabs.addTab(panel, lp.name)
                    self._apply_plugin_view(lp.id)
            elif not lp.enabled and have:
                panel = self._plugin_tabs.pop(lp.id)
                self.tabs.removeTab(self.tabs.indexOf(panel))
                panel.deleteLater()

    def _poll_plugins(self) -> None:
        pm = self.plugins
        for m in pm.take_messages():
            self.messages.appendPlainText(m)
        for name, text in pm.take_alerts():
            self._plugin_alert(name, text)
        for pid, panel in self._plugin_tabs.items():
            records = pm.take_records(pid)
            if records:
                try:
                    panel.add_records(records)
                except Exception as e:
                    self.messages.appendPlainText(f"Plugin {pm.name_of(pid)}: its panel failed: {e}")
            seq, lines = pm.status_of(pid)
            if self._status_seen.get(pid) != (seq, id(panel)) and hasattr(panel, "set_status"):
                self._status_seen[pid] = (seq, id(panel))
                try:
                    panel.set_status(lines)
                except Exception as e:
                    self.messages.appendPlainText(f"Plugin {pm.name_of(pid)}: its panel failed: {e}")

    def _plugin_alert(self, name: str, text: str) -> None:
        line = f"{name}: {text}"
        self.messages.appendPlainText(f"[{datetime.now():%H:%M:%S}] Alert: {line}")
        shown = False
        if self.config.alert_popup:
            tray = self._ensure_tray()
            if tray is not None:
                tray.showMessage(f"SDR Scanner – {name}", text, QSystemTrayIcon.Information, 8000)
                shown = True
        if not shown:
            self.statusBar().showMessage(f"⚑ {line}", 10000)
        now = time.monotonic()
        if self.config.alert_sound and now - self._plugin_beep >= PLUGIN_BEEP_S:
            self._plugin_beep = now
            QApplication.beep()

    # ---------------------------------------------------------------- alerts and "last heard"
    def _on_channel_opened(self, cid: str) -> None:
        ch = self.config.channel(cid)
        if ch is None or not ch.alert:
            return
        now = time.time()
        if now - self._alerted.get(cid, 0.0) < ALERT_REPEAT_S:
            return
        self._alerted[cid] = now
        text = f"{ch.name} is active ({ch.frequency / 1e6:.4f} MHz)"
        self.messages.appendPlainText(f"[{datetime.now():%H:%M:%S}] Alert: {text}")
        shown = False
        if self.config.alert_popup:
            tray = self._ensure_tray()
            if tray is not None:
                tray.showMessage("SDR Scanner", text, QSystemTrayIcon.Information, 6000)
                shown = True
        if not shown:
            self.statusBar().showMessage(f"⚑ {text}", 8000)
        if self.config.alert_sound:
            QApplication.beep()

    def _ensure_tray(self):
        if self._tray is None and QSystemTrayIcon.isSystemTrayAvailable():
            self._tray = QSystemTrayIcon(QApplication.windowIcon(), self)
            self._tray.setToolTip(APP_TITLE)
            self._tray.activated.connect(lambda *_: (self.showNormal(), self.raise_(), self.activateWindow()))
            self._tray.show()
        return self._tray

    def _note_heard(self, ev: ActivityEvent) -> None:
        h = self._heard.setdefault(ev.channel_id, [0.0, 0, 0.0])
        h[0] = max(h[0], ev.end)
        h[1] += 1
        h[2] += ev.duration

    def _refresh_heard(self) -> None:
        for cid, strip in self.channel_list.strips.items():
            h = self._heard.get(cid)
            if not h:
                strip.set_heard("")
                continue
            last, count, airtime = h
            strip.set_heard(f"last {datetime.fromtimestamp(last):%H:%M:%S} · {count}×",
                            f"{count} transmission(s), {airtime:.0f} s on air this session")

    def _on_timeline_minutes(self, v: int) -> None:
        self.config.timeline_minutes = v
        self._refresh_timeline()

    # ================================================================ log
    def _add_event(self, ev: ActivityEvent) -> None:
        self.events.append(ev)
        if len(self.events) > 50_000:
            del self.events[:10_000]
        row = event_row(ev)
        self.log_table.insertRow(0)
        vals = [row["start"], row["channel"], row["frequency_mhz"], row["mode"], row["duration_s"],
                row["peak_dbfs"], ev.tone_text, row["recording"]]
        for i, v in enumerate(vals):
            item = QTableWidgetItem(v)
            if i == 0:
                item.setData(Qt.UserRole, ev.recording)
                item.setData(Qt.UserRole + 1, ev.channel_id)
            self.log_table.setItem(0, i, item)
        if self.log_table.rowCount() > MAX_LOG_ROWS:
            self.log_table.removeRow(self.log_table.rowCount() - 1)
        self._note_heard(ev)
        self._refresh_heard()
        if ev.recording:
            self._note_recording(ev.recording)

    def _log_recording(self, row: int) -> Optional[Path]:
        """The recording of a log row, if it was recorded and is still on disk (says why not otherwise)."""
        item = self.log_table.item(row, 0)
        path = item.data(Qt.UserRole) if item is not None else ""
        if not path:
            self.statusBar().showMessage("That transmission was not recorded", 4000)
            return None
        p = Path(path)
        if not p.is_file():
            self.statusBar().showMessage(f"Recording not found: {p.name}", 5000)
            return None
        return p

    def _log_double_clicked(self, row: int, _col: int) -> None:
        if self._log_recording(row) is not None:
            self.log_player.play(row)

    def _device_of_channel(self, cid: str) -> str:
        ch = self.config.channel(cid) if cid else None
        return ch.audio_device if ch is not None else ""

    def _log_menu(self, pos) -> None:
        row = self.log_table.rowAt(pos.y())
        menu = QMenu(self)
        if row >= 0:
            item = self.log_table.item(row, 0)
            has = bool(item is not None and item.data(Qt.UserRole))
            a = menu.addAction("Play", lambda: self._log_recording(row) and self.log_player.play(row))
            a.setEnabled(has)
            a = menu.addAction("Open with another program",
                               lambda: self._open_log_recording_outside(row))
            a.setEnabled(has)
            menu.addSeparator()
        if self.log_player.playing:
            menu.addAction("Stop playing", self.log_player.stop)
        menu.addAction("Open recordings folder", self.open_recordings_folder)
        menu.exec(self.log_table.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _open_log_recording_outside(self, row: int) -> None:
        p = self._log_recording(row)
        if p is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def open_recordings_folder(self) -> None:
        d = self.config.effective_recordings_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._notify("Recordings", f"Cannot create {d}:\n{e}", QMessageBox.Warning)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def _clear_log(self) -> None:
        self.log_player.stop()
        self.events.clear()
        self.log_table.setRowCount(0)

    def export_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export activity log", f"activity_{datetime.now():%Y%m%d_%H%M}.csv", "CSV (*.csv)")
        if path:
            n = export_csv(self.events, path)
            self.statusBar().showMessage(f"Exported {n} events to {path}", 6000)

    # ================================================================ help
    def show_shortcuts(self) -> None:
        rows = "".join(f"<tr><td><b>{html.escape(k)}</b>&nbsp;&nbsp;</td><td>{html.escape(v)}</td></tr>"
                       for k, v in SHORTCUTS)
        box = QMessageBox(QMessageBox.NoIcon, "Keyboard shortcuts", f"<table>{rows}</table>", QMessageBox.Ok, self)
        box.setTextFormat(Qt.RichText)
        box.exec()

    # ================================================================ bug report
    def report_bug(self) -> None:
        """Ask what went wrong, then save it with a screenshot, the logs and the program's state."""
        from .bugreport import BugReportDialog, png_bytes
        shot = self.grab()                          # before the dialog covers the window
        dlg = BugReportDialog(shot, self)
        if not dlg.exec():
            return
        saved = self.save_bug_report(dlg.comments(), png_bytes(shot) if dlg.include_shot.isChecked() else None,
                                     logs=dlg.include_logs.isChecked(), settings=dlg.include_settings.isChecked())
        if saved is None:
            return
        folder, archive = saved
        box = QMessageBox(QMessageBox.Information, "Report a bug",
                          f"Saved to:\n{folder}\n\nShare REPORT.md and screenshot.png from that folder, or "
                          f"the whole report as {archive.name}. Nothing has been sent anywhere.",
                          QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        open_b = box.addButton("Open folder", QMessageBox.ActionRole)
        box.exec()
        if box.clickedButton() is open_b:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def save_bug_report(self, comments: dict, screenshot_png: Optional[bytes] = None, logs: bool = True,
                        settings: bool = True, folder: Optional[Path] = None):
        """Write a bug report; returns (folder, zip) or None (after saying why)."""
        from ..bugreport import write_report
        try:
            report, conf = self._bug_report_data(logs, settings)
            report["comments"] = dict(comments)
            out = write_report(report, conf, screenshot_png, folder=folder)
        except OSError as e:
            self._notify("Report a bug", f"Could not save the report:\n{e}", QMessageBox.Warning)
            return None
        self.statusBar().showMessage(f"Bug report saved: {out[0]}", 8000)
        return out

    def _bug_report_data(self, logs: bool, settings: bool) -> tuple[dict, dict]:
        from dataclasses import asdict
        from ..bugreport import environment, tail
        from ..config import RECEIVER_ROLES, user_config_dir
        from .trunking import describe_radio
        cfg = self.config
        enabled = [c for c in cfg.channels if c.enabled]
        summary = {
            "Receiving": "yes" if self.engine.running else "no",
            "Channels": f"{len(cfg.channels)} ({len(enabled)} enabled)",
            "Monitoring": f"list '{cfg.active_group}'" if cfg.active_group else "all channels",
            "Channel lists": len(cfg.groups),
            "Scanning": "on" if cfg.scan.enabled else "off",
            "Master volume": f"{cfg.master_volume:.2f}" + (" (muted)" if cfg.master_mute else ""),
            "Spectrum / waterfall show receiver": f"{self.view.spectrum_receiver} / {self.view.waterfall_receiver}",
            "Window": f"{self.view.window_mode}, layout {self.view.layout}, theme "
                      f"{themes.label(self.view.theme)} ({self.view.appearance})",
        }
        engines = [(1, self.engine, cfg.radio, "main: channels and scanning")]
        extras = list(self.pool.extra)
        for n, r in enumerate(cfg.receivers):
            e = extras[n] if n < len(extras) else None
            engines.append((n + 2, e, r, RECEIVER_ROLES.get(r.role, r.role)))
        receivers = []
        for number, e, r, role in engines:
            receivers.append({
                "number": number, "source": describe_radio(r), "role": role,
                "enabled": "yes" if (number == 1 or r.enabled) else "no",
                "running": "yes" if e is not None and e.running else "no",
                "sample_rate": f"{r.sample_rate / 1e6:.3f} MS/s", "gain": f"{r.gain_db:g} dB",
                "dsp_load": f"{100 * getattr(e, '_dsp_load', 0.0):.0f} %" if e is not None else "",
                "dropped": getattr(e, "_dropped", 0) if e is not None else ""})
        plugins = [{"id": lp.id, "version": lp.cls.version, "enabled": "yes" if lp.enabled else "no",
                    "status": lp.error or ("on" if lp.enabled else "off"), "skipped": lp.dropped,
                    "source": "built-in" if lp.builtin else lp.source} for lp in self.plugins.plugins()]
        report = {"environment": environment(),
                  "state": {"summary": summary, "receivers": receivers, "plugins": plugins,
                            "plugin_problems": [f"{p.source}: {p.error}" for p in self.plugins.problems]}}
        if logs:
            report["messages"] = self.messages.toPlainText()[-60_000:]
            report["activity"] = "\n".join(
                f"{datetime.fromtimestamp(ev.start):%Y-%m-%d %H:%M:%S}  {ev.channel_name}  "
                f"{ev.frequency / 1e6:.4f} MHz  {ev.duration:.1f} s  {ev.peak_dbfs:.0f} dBFS"
                + (f"  {ev.tone_text}" if ev.tone_text else "")
                + (f"  {Path(ev.recording).name}" if ev.recording else "")
                for ev in reversed(self.events[-40:]))
            folder = user_config_dir()
            report["crash_log"] = tail(folder / "crash.txt")
            report["output_log"] = tail(folder / "log.txt")
        conf: dict = {}
        if settings:
            view = asdict(self.view)
            for k in ("geometry", "splitter"):          # window layout blobs, no help in a report
                view.pop(k, None)
            conf = {"profile": cfg.to_dict(), "preferences": self.prefs.to_dict(), "view": view,
                    "plugin_settings": {lp.id: self.plugins.settings_of(lp.id) for lp in self.plugins.plugins()}}
        return report, conf

    def show_about(self) -> None:
        self._notify("About", f"{APP_TITLE} {__version__}\n\nMonitors several FM/AM voice channels at once "
                              "with one RTL-SDR.\nMIT licence.")

    # ================================================================ profiles
    def _replace_config(self, cfg: AppConfig) -> None:
        was_running = self.engine.running
        self.engine.stop()
        self.pool.stop()
        self.config = cfg
        old = self.engine
        # The new engine keeps the event bus (plugins, database, web API and alerts listen to it)
        # and the per-user preferences, replay buffer and streams.
        self.engine = Engine(cfg, bus=old.bus)
        self.engine.plugins = self.plugins
        self.engine.prefs = old.prefs
        self.engine.replay = old.replay
        self.engine.streams = old.streams
        self.engine.shared_audio = old.shared_audio      # e.g. live audio kept quiet while a recording plays
        self.engine.source_factory = old.source_factory
        self.engine.spectrum_fft = self.view.fft_size
        old._decodes.close()
        old.bus.unsubscribe(old._decodes)
        self.services.engine = self.engine
        from ..receivers import ReceiverPool
        self.pool = ReceiverPool(self.engine, cfg, self.plugins)
        self.pool.sync(cfg)
        self.timeline_minutes.setValue(cfg.timeline_minutes)
        self._listen_cfg, self._listen_engine = None, self.engine
        self._sync_listen_bar()
        self._last_band = None
        self._last_scan = None
        self._heard.clear()
        self._prev_open.clear()
        self.spectrum.set_bookmarks(cfg.bookmarks)
        self.channel_list.set_selection([])
        self.rebuild_channels()
        self._update_plan_preview()
        self._sync_master_controls()
        self._sync_bias_action()
        self._show_load_warnings(cfg)
        if was_running:
            self.engine.start()
            self.pool.start()                           # the extra receivers too
        self._sync_run_state()

    def open_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open profile", str(self.profile_path or ""), "Profiles (*.json)")
        if not path:
            return
        try:
            cfg = load_profile(path)
        except (OSError, ValueError) as e:
            self._notify("Open profile", f"Could not load profile:\n{e}", QMessageBox.Warning)
            return
        self.profile_path = Path(path)
        self._update_title()
        self._replace_config(cfg)

    def save_profile(self) -> None:
        if self.profile_path is None:
            self.save_profile_as()
            return
        try:
            save_profile(self.config, self.profile_path)
        except OSError as e:
            self._notify("Save profile", f"Could not save:\n{e}", QMessageBox.Warning)
            return
        self.statusBar().showMessage(f"Saved {self.profile_path}", 4000)

    def save_profile_as(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save profile", str(self.profile_path or "scanner_profile.json"),
                                              "Profiles (*.json)")
        if path:
            self.profile_path = Path(path)
            self._update_title()
            self.save_profile()

    def closeEvent(self, ev) -> None:
        self.log_player.close_player()
        self.engine.stop()
        self.pool.stop()
        self.streams.stop()
        self.plugins.shutdown()
        self.services.close()
        if self._autosave:
            try:
                save_profile(self.config, last_profile_path())
            except OSError:
                pass
        if self._persist_view:
            v = self.view
            if v.window_mode != "fullscreen":
                v.geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
            v.splitter = bytes(self.main_split.saveState().toBase64()).decode("ascii")
            v.tab = self.tabs.currentIndex()
            try:
                v.save()
            except OSError:
                pass
        super().closeEvent(ev)


class _ScheduleTarget:
    """What the scheduler acts on (the window's own controls, so the GUI stays in step)."""

    def __init__(self, win):
        self.win = win

    @property
    def running(self) -> bool:
        return self.win.engine.running

    def start(self) -> None:
        if not self.win.engine.running:
            self.win.toggle_running()

    def stop(self) -> None:
        if self.win.engine.running:
            self.win.toggle_running()

    def active_list(self) -> str:
        return self.win.config.active_group

    def set_list(self, name: str) -> None:
        self.win.set_active_list(name)
        self.win._refresh_list_combo()

    def scanning(self) -> bool:
        return self.win.config.scan.enabled

    def set_scan(self, on: bool) -> None:
        self.win.act_scan.setChecked(bool(on))

    def message(self, text: str) -> None:
        self.win.messages.appendPlainText(f"[{datetime.now():%H:%M:%S}] {text}")
