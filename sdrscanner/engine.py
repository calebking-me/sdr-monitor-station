"""Receiver engine: reader thread -> DSP thread -> audio, recordings, GUI snapshots.

The GUI never touches the DSP state directly. Live settings (squelch, volume,
pan, mute, solo, record) are read from the shared ChannelConfig objects every
frame. Structural changes (add/remove/retune a channel) are signalled with
`channels_changed()` and applied by the DSP thread at the next chunk.

Scanning: when the monitored channels do not fit in one tuning and scanning is
on, the DSP thread receives one scan set at a time and asks the reader thread
to retune between sets (planner.plan_scan, scan.ScanController). Every retune
request has a sequence number; the reader tags each chunk with the request it
was read after, and the DSP thread drops chunks from before the latest one.

Plugins (decoders): every chunk, the channels with plugins attached hand their
discriminator output and/or audio to the PluginManager (`plugins`), which runs
each plugin on its own thread; a plugin may also supply a channel's audio.
"""

from __future__ import annotations

import queue
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .activity import ActivityEvent, IqRecorder, make_recorder
from .calibrate import IqCorrector, measure_peak
from .chain import NoiseBlanker
from .audio import AudioManager, pan_gains
from .config import AppConfig, ChannelConfig
from .dsp import AUDIO_RATE, ChannelBank, Channelizer, IqTap, spectrum_db
from .events import EventBus
from .planner import Plan, ScanPlan, ScanSet, classify, plan_center, plan_scan
from .prefs import UserPrefs
from .replay import ReplayStore
from .search import SearchController
from .scan import TONE_WAIT_CTCSS, TONE_WAIT_DCS, ScanController
from .sources import CHUNK_SAMPLES, EndOfStream, IQSource, SourceError, make_source

SPECTRUM_FFT_SIZES = (1024, 2048, 4096, 8192)
RECONNECT_DELAY = 2.0
CENTER_TOLERANCE_HZ = 500.0     # a chunk tuned this close to a scan set's centre belongs to that set
PREBUFFER_MAX_S = 1.5           # audio kept while a tone-squelched channel's tone is being decoded
WRONG_TONE_MEMORY_S = 20.0      # forget a wrong-tone carrier after this long at the latest
LISTEN_ID = "__listen__"        # id of the temporary click-to-listen channel
FOLLOW_PREFIX = "follow:"       # ids of temporary trunking "follow" channels
FOLLOW_GRACE_S = 1.5            # a follow channel may stay silent this long before its first transmission
PRIORITY_LOOK_S = 0.25          # how long a priority check listens (plus the tone decode if needed)


def chunk_size(fs: float) -> int:
    """Samples per read: CHUNK_SAMPLES, or about 55 ms for slow sources (KiwiSDR, narrow servers)."""
    if fs <= 0 or fs >= 500_000:
        return CHUNK_SAMPLES
    return max(4096, int(fs * 0.055) // 256 * 256)


@dataclass
class Chunk:
    samples: np.ndarray
    fs: float
    center: float
    seq: int = 0              # the retune request this chunk was read after
    pos: int = 0              # position of samples[0] in the source's stream (discarded samples count)


@dataclass
class ChannelStatus:
    rssi_db: float = -120.0
    noise_db: float = -120.0
    open: bool = False
    carrier: bool = False
    tone: Optional[float] = None
    dcs: Optional[str] = None
    state: str = "idle"       # idle | active | scanning | out_of_band | disabled | not_in_list | stopped
    scan_set: int = 0         # number of the channel's scan set while scanning (0 = not scanning)


@dataclass
class ScanStatus:
    sets: list[ScanSet]       # in frequency order (do not modify)
    index: int                # set being received
    state: str                # scanning | active | dwell | hold, or "single" when one tuning covers all
    cycle_seconds: float      # time to check every set once while all are quiet
    skipped: list[int] = field(default_factory=list)   # sets the receiver could not tune to


@dataclass
class Snapshot:
    spectrum_rows: list[np.ndarray] = field(default_factory=list)
    spectrum_centers: list[float] = field(default_factory=list)    # tuning of each row
    spectrum_lo: float = 0.0
    spectrum_hi: float = 0.0
    center: float = 0.0
    sample_rate: float = 0.0
    channels: dict[str, ChannelStatus] = field(default_factory=dict)
    events: list[ActivityEvent] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    running: bool = False
    source_ok: bool = False
    dsp_load: float = 0.0
    dropped: int = 0
    plan: Optional[Plan] = None
    scan: Optional[ScanStatus] = None
    iq_recording: Optional[str] = None


@dataclass
class _OpenEvent:
    key: tuple               # channel's dsp_key when the transmission started
    name: str
    frequency: float
    mode: str
    start: float
    peak: float
    tone: Optional[float]
    dcs: Optional[str]
    recorder: Optional[object]       # activity.WavRecorder / SoundFileRecorder
    last_open: float = 0.0   # time of the last frame with the squelch open
    holding: bool = False    # squelch closed, waiting up to hold_time for the signal to return
    gap: int = 0             # samples of silence to write if it does return
    post_left: int = 0       # post-roll samples still to record after the squelch closed (#39)
    post_written: int = 0
    trigger: str = "squelch"  # keep the recording: always (squelch) / if a tone was decoded / if decoded


class SharedAudio:
    """Audio state shared by every receiver (the main engine and the extra ones hold the same object).

    `gain` is a gain on live audio at the speakers, lowered while the Activity log plays a recording (streams,
    recordings and instant replay keep full level). note_priority() tells every receiver when a priority
    channel is on air on any of them, so it turns down the channels of the other dongles too.
    """

    PRIORITY_HOLD_S = 0.3

    def __init__(self) -> None:
        self.gain = 1.0
        self._priority: dict[str, float] = {}         # receiver -> priority audible until (time)

    def note_priority(self, receiver: str, on: bool, now: float) -> bool:
        """This receiver has a priority channel audible (or not). True if any receiver has one now."""
        if on:
            self._priority[receiver] = now + self.PRIORITY_HOLD_S
            return True
        self._priority.pop(receiver, None)
        return any(until > now for until in list(self._priority.values()))


class Engine:
    def __init__(self, config: AppConfig, bus: Optional[EventBus] = None, name: str = ""):
        self.config = config
        self._lock = threading.Lock()
        self._running = False
        self._threads: list[threading.Thread] = []
        self._q: queue.Queue[Chunk] = queue.Queue(maxsize=24)

        self._spectrum: deque[tuple[float, np.ndarray]] = deque(maxlen=64)
        self._status: dict[str, ChannelStatus] = {}
        self._events: deque[ActivityEvent] = deque()
        self._messages: deque[str] = deque(maxlen=200)
        # (channel_id, start, end or None) for the activity timeline
        self.history: deque[tuple[str, float, Optional[float]]] = deque(maxlen=20000)
        self._history_lock = threading.Lock()
        self._open_events: dict[str, _OpenEvent] = {}

        self._center = 0.0
        self._fs = 0.0
        self._source_ok = False
        self._source_tunable = True
        self._dsp_load = 0.0
        self._dropped = 0
        self._plan: Optional[Plan] = None
        self.spectrum_fft = 2048          # display FFT size; may be changed while running

        self._dirty = threading.Event()
        self._radio_dirty = threading.Event()
        # Retune requests from the DSP thread to the reader thread: (sequence number, centre).
        self._tune_seq = 0
        self._tune_req: Optional[tuple[int, float]] = None
        self._tune_failed: Optional[tuple[int, float]] = None
        # Scanning (DSP thread). The GUI sets scan_hold and queues scan_step / scan_goto commands.
        self._scan_plan: Optional[ScanPlan] = None
        self._scan: Optional[ScanController] = None
        self._scan_on = False
        self._scan_skip: set[float] = set()          # centres the receiver failed to tune to
        self._scan_cmds: deque[tuple[str, int]] = deque(maxlen=8)
        self._scan_rebuild = False                    # rebuild the bank for the set just moved to
        # Tone squelch (DSP thread): pre-buffered audio, audio delay lines, wrong-tone carriers.
        self._pre: dict[str, deque] = {}
        self._pre_since: dict[str, float] = {}
        self._delay: dict[str, deque] = {}
        self._wrong_tone: dict[str, float] = {}
        # Priority checks while scanning (DSP thread).
        self._look: Optional[dict] = None             # a priority check in progress
        self._suspended: set[str] = set()             # transmissions of the set the check left
        self._resume_idx: Optional[int] = None        # set to resume them on
        self._stream_t = 0.0                          # stream seconds received while scanning
        self._prio_seen: dict[int, float] = {}        # priority set -> stream time last received
        self._prio_sets: set[int] = set()
        # Click-to-listen: a temporary channel received with the others (set from the GUI thread).
        self._listen: Optional[ChannelConfig] = None
        # Trunking (#18): temporary channels following voice grants (requests from the GUI thread).
        self._follow_cmds: deque = deque()
        self._follow_chans: dict[str, dict] = {}          # channel id -> {"cfg", "id", "last", "hold"}
        self.follow_ended: deque = deque(maxlen=500)       # (follow id, reason), taken by the follow router
        # A receiver for trunked voice calls: it retunes to cover its follow channels (set by ReceiverPool).
        self.follow_tune = False
        # Extra receivers: the main receiver's config, for the settings every receiver shares and that
        # change while running (master volume and mute, priority ducking, noise blanker, tone
        # pre-buffering, recordings folder). None = this engine's own config (the main receiver).
        self.shared: Optional[AppConfig] = None
        self.scan_hold = False
        self._iq_request: Optional[str] = None      # path to start, "" to stop
        self._iq_rec: Optional[IqRecorder] = None
        self.audio: Optional[AudioManager] = None
        # Makes the IQ source from the radio settings (the self-test plugs in a simulator).
        self.source_factory: Optional[Callable[[object], IQSource]] = None
        # channel id -> unix time until which the channel is muted (temporary mutes)
        self.mute_until: dict[str, float] = {}
        # Plugins (a PluginManager, set by the application): fed from the DSP thread.
        self.plugins = None
        self._plug_end: dict[str, tuple[int, int]] = {}   # channel id -> (channelizer id, stream pos fed to)
        self._iq_taps: dict[tuple[str, float], IqTap] = {}  # (channel id, wanted rate) -> tap
        self._iq_end: dict[str, int] = {}                  # channel id -> stream position IQ was fed to
        # Everything that happens, for loggers, the web API, metrics and service plugins.
        self.bus = bus if bus is not None else EventBus()
        self.name = name                                   # "" for the main receiver, "Receiver 2"...
        self._nb = NoiseBlanker()
        self._iqfix = IqCorrector()
        self._status_t = 0.0
        # Frequency calibration (#8): measure where a reference carrier really appears.
        self._measure: Optional[dict] = None
        self.measure_result: Optional[dict] = None
        # Search mode (#13): sweeps a range; replaces scanning while it runs.
        self.search: Optional[SearchController] = None
        self._search_request: Optional[object] = None      # SearchSettings to start, False to stop
        # Audio & recording (#35-#39). prefs come from the per-user preferences (set by the app).
        self.prefs = UserPrefs()
        self.replay = ReplayStore(self.prefs.replay_seconds)
        self.streams = None                                 # streaming.StreamHub
        self._replay_play: dict[str, deque] = {}            # device key -> float32 blocks to play
        self.shared_audio = SharedAudio()                   # shared with extra receivers
        self.stream_source: Optional[str] = None            # extra receivers: their audio joins the main one's
        self._all_monitored: list = []                      # every receiver's channels (solo across dongles)
        self._preroll: dict[str, deque] = {}                # channel id -> recent pre-gate frames
        self._pending_close: list[dict] = []                 # recordings waiting for a decoder (#39)
        self._decodes = self.bus.subscribe(["decode"], maxlen=500)
        self._recent_decodes: deque = deque(maxlen=500)      # (time, channel name)

    # ----------------------------------------------------------------- control
    @property
    def running(self) -> bool:
        return self._running

    @property
    def center(self) -> float:
        """Current tuned centre frequency (0 if not receiving). Does not consume anything."""
        return self._center

    @property
    def sample_rate(self) -> float:
        return self._fs

    def start(self) -> None:
        if self._running:
            return
        self.stop()                       # join threads left over from a run that ended by itself
        self._running = True
        self._q = queue.Queue(maxsize=24)
        self._dropped = 0
        self._dsp_load = 0.0
        self._tune_seq, self._tune_req, self._tune_failed = 0, None, None
        self._scan_plan, self._scan, self._scan_on = None, None, False
        self._scan_skip = set()
        self._scan_cmds.clear()
        self._scan_rebuild = False
        for d in (self._pre, self._pre_since, self._delay, self._wrong_tone, self._prio_seen):
            d.clear()
        self._look, self._resume_idx, self._stream_t = None, None, 0.0
        self._suspended, self._prio_sets = set(), set()
        self.audio = AudioManager(self._message)
        self._dirty.set()
        self._threads = [
            threading.Thread(target=self._reader_loop, name="sdr-reader", daemon=True),
            threading.Thread(target=self._dsp_loop, name="sdr-dsp", daemon=True),
        ]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        """Stop receiving and release the source and audio devices (idempotent)."""
        self._running = False
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(timeout=6)
        self._threads = []
        if self.audio:
            self.audio.close_all()
            self.audio = None
        self._source_ok = False
        self._scan_on = False
        for info in self._follow_chans.values():
            self.follow_ended.append((info["id"], "stopped"))
        self._follow_chans.clear()
        self._follow_cmds.clear()

    def channels_changed(self) -> None:
        self._dirty.set()

    def radio_changed(self) -> None:
        """Gain / PPM / centre-mode changed (source type changes need a restart)."""
        self._radio_dirty.set()
        self._dirty.set()

    def scan_step(self, step: int = 1) -> None:
        """Move the scanner to the next (+1) or previous (-1) set now."""
        self._scan_cmds.append(("step", int(step)))

    def scan_goto(self, index: int) -> None:
        """Move the scanner to set `index` (0-based) now."""
        self._scan_cmds.append(("goto", int(index)))

    def set_listen(self, cfg: Optional[ChannelConfig]) -> None:
        """Listen to a frequency without adding a channel (None stops). Holds the scanner meanwhile."""
        if cfg is not None:
            cfg.id = LISTEN_ID
        self._listen = cfg
        self._dirty.set()

    def follow_start(self, follow_id: str, cfg: ChannelConfig, hold: float = 2.0) -> None:
        """Receive `cfg` as a temporary channel until it has been quiet for `hold` s (trunking)."""
        cfg.id = FOLLOW_PREFIX + follow_id
        self._follow_cmds.append(("start", follow_id, cfg, max(0.2, min(float(hold), 60.0))))

    def follow_end(self, follow_id: str) -> None:
        self._follow_cmds.append(("end", follow_id))

    def following(self) -> list[dict]:
        """The follow channels being received now (any thread; a snapshot)."""
        for _ in range(5):                 # the DSP thread may change the dict while it is copied
            try:
                items = list(self._follow_chans.values())
                break
            except RuntimeError:
                continue
        else:
            items = []
        return [{"id": f["id"], "name": f["cfg"].name, "frequency": f["cfg"].frequency} for f in items]

    def _apply_follow_cmds(self) -> bool:
        changed = False
        while self._follow_cmds:
            cmd = self._follow_cmds.popleft()
            if cmd[0] == "start":
                _, fid, cfg, hold = cmd
                self._follow_chans[cfg.id] = {"cfg": cfg, "id": fid, "hold": hold,
                                              "last": time.time() + FOLLOW_GRACE_S}
                changed = True
            else:
                info = self._follow_chans.pop(FOLLOW_PREFIX + cmd[1], None)
                if info is not None:
                    self.follow_ended.append((info["id"], "ended"))
                    changed = True
        return changed

    def _expire_follows(self) -> bool:
        now = time.time()
        gone = []
        for cid, info in self._follow_chans.items():
            if cid in self._open_events:
                info["last"] = now
            elif now - info["last"] > info["hold"]:
                gone.append(cid)
        for cid in gone:
            info = self._follow_chans.pop(cid)
            self.follow_ended.append((info["id"], "quiet"))
        return bool(gone)

    @property
    def listening(self) -> bool:
        return self._listen is not None

    @property
    def scanning(self) -> bool:
        """True while the receiver steps between several scan sets."""
        return self._scan_on

    def start_search(self, settings) -> None:
        """Sweep settings.start_hz..stop_hz for activity (the receiver must be running)."""
        self._search_request = settings
        self._dirty.set()

    def stop_search(self) -> None:
        self._search_request = False
        self._dirty.set()

    @property
    def searching(self) -> bool:
        return self.search is not None

    def start_iq_recording(self, path: str) -> None:
        self._iq_request = path

    def stop_iq_recording(self) -> None:
        self._iq_request = ""

    def _settings(self) -> AppConfig:
        """Where the settings shared by every receiver are read (live, every block)."""
        return self.shared if self.shared is not None else self.config

    def _message(self, text: str) -> None:
        if self.name:
            text = f"{self.name}: {text}"
        stamp = datetime.now().strftime("%H:%M:%S")
        self._messages.append(f"[{stamp}] {text}")
        self.bus.publish("message", {"text": text})

    def poll(self) -> Snapshot:
        """Collect everything new since the last poll (GUI thread). Consumes events/rows/messages."""
        snap = Snapshot()
        with self._lock:
            rows = list(self._spectrum)
            self._spectrum.clear()
            snap.spectrum_rows = [r for _, r in rows]
            snap.spectrum_centers = [c for c, _ in rows]
            snap.channels = {k: ChannelStatus(**vars(v)) for k, v in self._status.items()}
            snap.events = list(self._events)
            self._events.clear()
        while self._messages:
            snap.messages.append(self._messages.popleft())
        snap.center, snap.sample_rate = self._center, self._fs
        snap.spectrum_lo = self._center - self._fs / 2
        snap.spectrum_hi = self._center + self._fs / 2
        snap.running = self._running
        snap.source_ok = self._source_ok
        snap.dsp_load = self._dsp_load
        snap.dropped = self._dropped
        snap.plan = self._plan
        snap.scan = self._scan_status()
        rec = self._iq_rec
        snap.iq_recording = str(rec.path) if rec else None
        return snap

    def status_snapshot(self) -> dict[str, ChannelStatus]:
        """Copies of the latest per-channel status without consuming anything (any thread)."""
        with self._lock:
            return {k: ChannelStatus(**vars(v)) for k, v in self._status.items()}

    def history_snapshot(self) -> list[tuple[str, float, Optional[float]]]:
        with self._history_lock:
            return list(self.history)

    def clear_history(self) -> None:
        with self._history_lock:
            self.history = deque((h for h in self.history if h[2] is None), maxlen=20000)

    def _scan_status(self) -> Optional[ScanStatus]:
        sp, ctl = self._scan_plan, self._scan
        if sp is None or not sp.sets:
            return None
        listen = self.config.scan.listen_time
        if not self._scan_on or ctl is None:
            return ScanStatus(sp.sets, 0, "single", 0.0)
        skipped = [i for i, s in enumerate(sp.sets) if s.center in self._scan_skip]
        state = "listening" if self._listen is not None else ("priority" if self._look else ctl.describe())
        return ScanStatus(sp.sets, ctl.index, state, sp.cycle_seconds(listen), skipped)

    # ----------------------------------------------------------------- planning
    def _initial_tuning(self) -> tuple[int, float]:
        """(retune sequence number, centre) to open the source at."""
        req = self._tune_req
        if req is not None:            # reopening after an error: stay on the requested set
            return req
        r = self.config.radio
        monitored = self.config.monitored_channels()
        if self.config.scan.enabled:
            sp = plan_scan(monitored, r.sample_rate)
            if len(sp.sets) > 1:
                return 0, sp.sets[0].center
        return 0, plan_center(monitored, r.sample_rate, r.auto_center or self.config.scan.enabled,
                              r.manual_center).center

    def _initial_center(self) -> float:
        return self._initial_tuning()[1]

    def _make_plan(self, fs: float, current_center: float, tunable: bool) -> Plan:
        r = self.config.radio
        monitored = self.config.monitored_channels()       # enabled and in the active list
        if not tunable:
            return plan_center(monitored, fs, fixed_center=current_center)
        if self.follow_tune and self._follow_chans:
            # Follow the calls: stay where they all fit, else tune to the newest one.
            follows = [f["cfg"] for f in self._follow_chans.values()]
            here = plan_center(follows, fs, fixed_center=current_center)
            if not here.out_of_band and not here.dc_conflict:
                return here
            newest = max(self._follow_chans.values(), key=lambda f: f["last"])["cfg"]
            return plan_center([newest], fs, True)
        # Scanning always places its tunings automatically, also when one tuning covers everything.
        return plan_center(monitored, fs, r.auto_center or self.config.scan.enabled, r.manual_center)

    def _request_tune(self, center: float) -> None:
        self._tune_seq += 1
        self._tune_req = (self._tune_seq, float(center))

    def _settle_samples(self, src: IQSource) -> int:
        """Samples to throw away after a retune (still from the old frequency, or settling)."""
        ms = self.config.scan.settle_ms
        seconds = ms / 1000.0 if ms > 0 else getattr(src, "retune_settle", 0.05)
        n = int(seconds * src.sample_rate)
        return -(-n // 256) * 256          # whole USB packets (librtlsdr reads multiples of 512 bytes)

    # ----------------------------------------------------------------- threads
    def _reader_loop(self) -> None:
        src: Optional[IQSource] = None
        cfg = self.config.radio
        applied = 0          # sequence number of the last retune request carried out
        discard = 0          # samples still to throw away after a retune
        pos = 0              # stream position of the next sample (a gap is left when the source reopens)
        try:
            while self._running:
                if src is None:
                    try:
                        src = (self.source_factory or make_source)(cfg)
                        applied, center = self._initial_tuning()
                        discard = 0
                        pos += 1 << 24
                        src.open(center)
                        self._source_tunable = src.tunable
                        self._center, self._fs = src.center, src.sample_rate
                        self._source_ok = True
                        self._message(f"{src.describe()} started: {src.center / 1e6:.4f} MHz, "
                                      f"{src.sample_rate / 1e6:.3f} MS/s")
                        for note in getattr(src, "notes", []):
                            self._message(note)
                    except SourceError as e:
                        self._source_ok = False
                        self._message(f"{e} - retrying in {RECONNECT_DELAY:.0f} s")
                        src = None
                        self._sleep(RECONNECT_DELAY)
                        continue
                    except Exception as e:
                        self._source_ok = False
                        self._message(f"Source error: {e}")
                        src = None
                        self._running = False
                        break

                if self._radio_dirty.is_set():
                    self._radio_dirty.clear()
                    try:
                        src.set_gain(cfg.agc, cfg.gain_db)
                        src.set_ppm(cfg.ppm)
                        src.set_bias_tee(cfg.bias_tee)
                    except Exception as e:
                        self._message(f"Could not apply radio settings: {e}")
                req = self._tune_req
                if req is not None and req[0] != applied:
                    seq, want = req
                    if src.tunable and abs(want - src.center) > 1:
                        try:
                            src.set_center(want)
                            self._center = src.center
                            discard = self._settle_samples(src)
                            if not self._scan_on:
                                self._message(f"Retuned to {src.center / 1e6:.4f} MHz")
                        except Exception as e:
                            self._tune_failed = (seq, want)
                            self._message(f"Retune to {want / 1e6:.4f} MHz failed: {e}")
                    applied = seq

                try:
                    if discard > 0:
                        # Samples in the USB / network buffers were taken before the retune.
                        got = len(src.read(min(discard, CHUNK_SAMPLES)))
                        discard -= max(1, got)
                        pos += got
                        continue
                    x = src.read(chunk_size(src.sample_rate))
                except EndOfStream:
                    self._message("IQ file playback finished")
                    self._running = False
                    break
                except SourceError as e:
                    self._source_ok = False
                    self._message(f"{e} - reconnecting")
                    src.close()
                    src = None
                    self._sleep(RECONNECT_DELAY)
                    continue
                chunk = Chunk(x, src.sample_rate, src.center, applied, pos)
                pos += len(x)
                try:
                    self._q.put_nowait(chunk)
                except queue.Full:
                    try:
                        self._q.get_nowait()
                    except queue.Empty:
                        pass
                    self._dropped += 1
                    try:
                        self._q.put_nowait(chunk)
                    except queue.Full:
                        pass
        finally:
            if src is not None:
                src.close()
            self._source_ok = False

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while self._running and time.monotonic() < end:
            time.sleep(0.05)

    def _dsp_loop(self) -> None:
        try:
            self._dsp_loop_inner()
        except Exception:
            self._message("DSP thread crashed:\n" + traceback.format_exc())
            self._running = False
        finally:
            self._close_all_events()
            self._finish_pending(force=True)
            rec, self._iq_rec = self._iq_rec, None
            if rec:
                rec.close()
            if self.plugins is not None:
                self.plugins.channels_now(set(), source=self)
            self._plug_end.clear()

    def _dsp_loop_inner(self) -> None:
        chz: Optional[Channelizer] = None
        bank: Optional[ChannelBank] = None
        open_events = self._open_events
        while self._running:
            try:
                chunk = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            self._apply_search_request(chunk)
            if (self._scan_on or self.search is not None) and chunk.seq != self._tune_seq:
                continue                       # read before the scanner's / search's latest retune
            t0 = time.perf_counter()

            self._handle_iq_request(chunk)
            if self._iq_rec is not None:
                if (self._iq_rec.center, self._iq_rec.sample_rate) != (chunk.center, chunk.fs):
                    self._message("IQ recording stopped (radio retuned)")
                    rec, self._iq_rec = self._iq_rec, None
                    rec.close()
                else:
                    self._iq_rec.write(chunk.samples)

            replan = False
            rebuild = bank is None
            if chz is None or chz.fs != chunk.fs or chz.center != chunk.center:
                # New tuning: every channel's DSP state starts over.
                now = time.time()
                for cid, ev in list(open_events.items()):
                    if cid not in self._suspended:          # kept open across a priority check
                        self._close_event(cid, ev.last_open if ev.holding else now)
                chz = Channelizer(chunk.fs, chunk.center)
                bank = None
                rebuild = True
                replan = not self._scan_on       # a scanner retune keeps its scan sets
            if self._dirty.is_set():
                self._dirty.clear()
                replan = rebuild = True
            if self._follow_cmds and self._apply_follow_cmds():
                rebuild = True
            if self._scan_rebuild:               # moved to another set (even one at the same tuning)
                self._scan_rebuild = False
                rebuild = True
            if rebuild:
                bank = self._rebuild(chz, bank, chunk, replan)
                if self._scan_on and chunk.seq != self._tune_seq:
                    continue                   # the scanner is moving to another set

            r = self.config.radio
            if r.dc_correction or r.iq_correction:
                chunk.samples = self._iqfix.process(chunk.samples, r.dc_correction, r.iq_correction)
            self._measure_step(chunk)
            nfft = self.spectrum_fft if self.spectrum_fft in SPECTRUM_FFT_SIZES else 2048
            row = spectrum_db(chunk.samples, nfft)
            with self._lock:
                self._spectrum.append((chunk.center, row))
            if self.search is not None and self._source_tunable:
                nxt = self.search.update(chunk.center, row, len(chunk.samples) / chunk.fs, time.time())
                if nxt is not None and abs(nxt - chunk.center) > 1:
                    self._request_tune(nxt)
                    continue                   # the next chunks come from the new tuning

            x = chunk.samples
            nb = self._settings().noise_blanker
            if nb > 0:
                x = self._nb.process(x, nb)
            iq_ids = self._feed_iq(chunk, x, bank)
            any_open, tone_wait = self._process_frames(chz, bank, x, chunk.pos, iq_ids)
            if self._scan_on:
                self._scan_after_chunk(chz, chunk, any_open, tone_wait)
            self._publish_status()
            self._finish_pending()
            if self._follow_chans and self._expire_follows():
                self._scan_rebuild = True

            dt = time.perf_counter() - t0
            load = dt / (len(chunk.samples) / chunk.fs)
            self._dsp_load = 0.9 * self._dsp_load + 0.1 * load

    def _handle_iq_request(self, chunk: Chunk) -> None:
        req = self._iq_request
        if req is None:
            return
        self._iq_request = None
        if self._iq_rec is not None:
            rec, self._iq_rec = self._iq_rec, None
            rec.close()
            self._message(f"IQ recording saved: {rec.path}")
        if req:
            try:
                self._iq_rec = IqRecorder(Path(req), chunk.fs, chunk.center)
                self._message(f"Recording IQ to {self._iq_rec.path}")
            except OSError as e:
                self._message(f"Cannot start IQ recording: {e}")

    def _rebuild(self, chz: Channelizer, old: Optional[ChannelBank], chunk: Chunk,
                 replan: bool = True) -> ChannelBank:
        tunable = self._source_tunable
        enabled = self.config.monitored_channels()
        self._all_monitored = self.config.monitored_channels(all_receivers=True)
        if self.search is not None:
            # Searching: the search decides the tuning; receive whatever channels it covers.
            self._scan_plan, self._scan, self._scan_on = None, None, False
            self._look, self._suspended = None, set()
            self._plan = classify(Plan(chunk.center, chunk.fs), enabled)
            bank = ChannelBank(chz, self._with_listen(enabled), old, self.config.spurs)
            self._apply_bank(bank, enabled)
            return bank
        if not replan and self._scan_on and self._scan_plan is not None and self._scan is not None:
            return self._rebuild_scan(chz, old, chunk, self._scan_plan, enabled, expect=self._scan.index)
        sp = plan_scan(enabled, chunk.fs) if tunable and self.config.scan.enabled else None
        if sp is not None and len(sp.sets) > 1:
            return self._rebuild_scan(chz, old, chunk, sp, enabled)
        self._scan_plan, self._scan, self._scan_on = sp, None, False
        self._look, self._suspended = None, set()
        plan = self._make_plan(chunk.fs, chunk.center, tunable)
        self._plan = plan
        if tunable and abs(plan.center - chunk.center) > 1:
            self._request_tune(plan.center)
        bank = ChannelBank(chz, self._with_listen(enabled), old, self.config.spurs)
        self._apply_bank(bank, enabled)
        return bank

    def _with_listen(self, chans: list) -> list:
        listen = self._listen
        extra = [listen] if listen is not None else []
        extra += [f["cfg"] for f in self._follow_chans.values()]
        return chans + extra if extra else chans

    def _rebuild_scan(self, chz: Channelizer, old: Optional[ChannelBank], chunk: Chunk,
                      sp: ScanPlan, enabled: list, expect: Optional[int] = None) -> ChannelBank:
        """Scanning: receive the scan set this chunk was tuned to, or move to one.

        `expect` is the set the scanner just moved to; otherwise the set is found by its centre.
        """
        idx = None
        if expect is not None and expect < len(sp.sets) \
                and abs(sp.sets[expect].center - chunk.center) <= CENTER_TOLERANCE_HZ:
            idx = expect
        if idx is None:
            idx = sp.index_of_center(chunk.center, CENTER_TOLERANCE_HZ)
        skip = {i for i, s in enumerate(sp.sets) if s.center in self._scan_skip}
        here = idx is not None and idx not in skip
        chans = []
        if here:
            ids = set(sp.sets[idx].channel_ids)
            chans = [c for c in enabled if c.id in ids]
        bank = ChannelBank(chz, self._with_listen(chans), old, self.config.spurs)
        self._apply_bank(bank, enabled, sp)        # statuses first, so a GUI poll never sees sets without them
        prio = {c.id for c in enabled if c.priority}
        self._prio_sets = {i for i, s in enumerate(sp.sets) if prio.intersection(s.channel_ids)}
        if here and idx == self._resume_idx:      # back from a priority check: resumed as they were
            self._suspended.clear()
            self._resume_idx = None
        ctl = self._scan
        if ctl is None:
            ctl = ScanController(self.config.scan, len(sp.sets), idx if here else 0)
        ctl.n, ctl.skip = len(sp.sets), skip
        by_id = {c.id: c for c in enabled}
        every, dwells = [], []
        for s in sp.sets:
            members = [by_id[i] for i in s.channel_ids if i in by_id]
            every.append(min((c.scan_every for c in members), default=1))
            own = [c.dwell_s for c in members if c.dwell_s >= 0]
            dwells.append(max(own) if own else None)
        ctl.set_weights(every, dwells)
        self._scan_plan, self._scan, self._scan_on = sp, ctl, True
        if not here:
            # Scanning just started or the sets changed: go to the set nearest the current tuning.
            order = sorted(range(len(sp.sets)), key=lambda i: abs(sp.sets[i].center - chunk.center))
            self._scan_hop(chz, next((i for i in order if i not in skip), order[0]), force=True)
            return bank
        if idx != ctl.index:
            ctl.enter(idx)
        self._plan = classify(Plan(chunk.center, chunk.fs), chans)
        return bank

    def _apply_bank(self, bank: ChannelBank, enabled: list, sp: Optional[ScanPlan] = None) -> None:
        """Close transmissions of channels the new bank no longer receives; publish statuses."""
        channels = list(self.config.channels)
        monitored_ids = {c.id for c in enabled}
        set_of = {cid: s.number for s in sp.sets for cid in s.channel_ids} if sp and len(sp.sets) > 1 else {}
        live = {r.cfg.id: r.key for r in bank.rows}
        now = time.time()
        for cid, ev in list(self._open_events.items()):
            if live.get(cid) != ev.key and cid not in self._suspended:   # removed, disabled, retuned...
                self._close_event(cid, ev.last_open if ev.holding else now)
        for d in (self._pre, self._pre_since, self._delay):      # state of channels no longer received
            for cid in [k for k in d if k not in live]:
                del d[cid]
        rejected = {c.id for c in bank.rejected}
        status = {}
        for ch in channels:
            if not ch.enabled:
                status[ch.id] = ChannelStatus(state="disabled")
            elif self.config.is_locked_out(ch):
                status[ch.id] = ChannelStatus(state="locked_out")
            elif ch.id not in monitored_ids:
                status[ch.id] = ChannelStatus(state="not_in_list")
            elif ch.id in rejected:
                status[ch.id] = ChannelStatus(state="out_of_band")
            elif ch.id in live:
                status[ch.id] = ChannelStatus(scan_set=set_of.get(ch.id, 0))
            else:                                   # in another scan set
                status[ch.id] = ChannelStatus(state="scanning", scan_set=set_of.get(ch.id, 0))
        listen = self._listen
        if listen is not None:
            status[LISTEN_ID] = ChannelStatus() if LISTEN_ID in live else ChannelStatus(state="out_of_band")
        for cid in list(self._follow_chans):
            if cid in live:
                status[cid] = ChannelStatus()
            elif self.follow_tune and self._source_tunable:
                status[cid] = ChannelStatus(state="out_of_band")     # retuning to it
            else:                                    # outside the band received now: can't follow it
                info = self._follow_chans.pop(cid)
                self.follow_ended.append((info["id"], "out_of_band"))
        with self._lock:
            self._status = status
        if self.audio:
            # Devices of every monitored channel stay open, so scanning does not reopen them.
            keep = {ch.audio_device for ch in enabled}
            if listen is not None:
                keep.add(listen.audio_device)
            keep.update(f["cfg"].audio_device for f in self._follow_chans.values())
            self.audio.close_unused(keep)

    # ----------------------------------------------------------------- scanning
    def _scan_after_chunk(self, chz: Channelizer, chunk: Chunk, any_open: bool, tone_wait: float) -> None:
        ctl, sp = self._scan, self._scan_plan
        if ctl is None or sp is None:
            return
        dt = len(chunk.samples) / chunk.fs
        self._stream_t += dt
        listening = self._listen is not None
        ctl.hold = self.scan_hold or listening or bool(self._follow_chans)   # listening / following pause it
        if self._look is not None and (listening or self._scan_cmds or self._tune_failed):
            self._abort_look(chz)
        failed = self._tune_failed
        if failed is not None and failed[0] == chunk.seq:
            # The retune to this set failed (e.g. outside the tuner's range): skip the set from now on.
            self._tune_failed = None
            self._scan_skip.add(failed[1])
            ctl.skip = {i for i, s in enumerate(sp.sets) if s.center in self._scan_skip}
            bad = sp.index_of_center(failed[1])
            where = f"Scan set {sp.sets[bad].number} ({sp.sets[bad].label()})" if bad is not None else \
                f"The scan set at {failed[1] / 1e6:.4f} MHz"
            self._message(f"{where} skipped: the receiver cannot tune there")
            self._scan_hop(chz, ctl.next_index(), force=True)
            return
        target = None
        while self._scan_cmds:
            kind, value = self._scan_cmds.popleft()
            target = ctl.next_index(value) if kind == "step" else value % ctl.n
        if target is not None:
            self._scan_hop(chz, target, force=True)
            return
        if self._look is not None:
            self._look_step(chz, dt, tone_wait)
            return
        if ctl.index in self._prio_sets:
            self._prio_seen[ctl.index] = self._stream_t
        if ctl.update(dt, any_open, tone_wait):
            self._scan_hop(chz, ctl.next_index(weighted=True))
        else:
            self._maybe_priority_look(chz)

    def _scan_hop(self, chz: Channelizer, index: int, force: bool = False) -> None:
        """Leave the current set: end its transmissions and ask the reader to retune."""
        ctl, sp = self._scan, self._scan_plan
        index %= len(sp.sets)
        if index == ctl.index and not force:
            ctl.enter(index)
            return
        now = time.time()
        for cid, ev in list(self._open_events.items()):
            self._close_event(cid, ev.last_open + chz.frame_seconds if ev.holding else now)
        self._look, self._suspended, self._resume_idx = None, set(), None
        ctl.enter(index)
        self._retune_to(index)

    def _retune_to(self, index: int) -> None:
        self._request_tune(self._scan_plan.sets[index].center)
        self._scan_rebuild = True
        with self._lock:
            for st in self._status.values():
                if st.state in ("idle", "active"):
                    st.state, st.open, st.carrier, st.tone, st.dcs = "scanning", False, False, None, None

    # Priority checks: while the scanner is elsewhere (even dwelling on a busy set), it looks at
    # the sets holding priority channels every `priority_interval` seconds. If a priority channel
    # is active there it stays; otherwise it goes back and carries on where it was, and the
    # transmissions it interrupted continue in the same recording (the check is a short gap).
    def _maybe_priority_look(self, chz: Channelizer) -> None:
        interval = self.config.scan.priority_interval
        ctl = self._scan
        if interval <= 0 or ctl.hold or not self._prio_sets:
            return
        due = [i for i in self._prio_sets if i != ctl.index and i not in ctl.skip
               and self._stream_t - self._prio_seen.setdefault(i, self._stream_t) >= interval]
        if not due:
            return
        target = min(due, key=lambda i: self._prio_seen[i])
        self._look = {"from": ctl.index, "t": 0.0,
                      "saved": (ctl.state, ctl.t, ctl.busy, ctl.quiet, ctl._pending_since)}
        for cid, ev in self._open_events.items():
            self._suspended.add(cid)
            if not ev.holding:
                ev.holding, ev.gap = True, 0
        ctl.enter(target)
        self._retune_to(target)

    def _look_step(self, chz: Channelizer, dt: float, tone_wait: float) -> None:
        look, ctl, sp = self._look, self._scan, self._scan_plan
        look["t"] += dt
        self._prio_seen[ctl.index] = self._stream_t
        prio = {c.id for c in self.config.channels if c.priority}
        with self._lock:
            active = any(st.open for cid, st in self._status.items()
                         if cid in prio and cid in sp.sets[ctl.index].channel_ids)
        if active:                                     # a priority channel is talking: stay here
            self._abort_look(chz)
            ctl.update(dt, True)
            return
        if look["t"] < PRIORITY_LOOK_S + (tone_wait if tone_wait > 0 else 0.0):
            return
        # Nothing there: go back and carry on where the scanner was.
        self._look = None
        back = look["from"]
        ctl.index = back
        ctl.state, ctl.t, ctl.busy, ctl.quiet, ctl._pending_since = look["saved"]
        gap = int(round(look["t"] * AUDIO_RATE))
        for cid in self._suspended:
            ev = self._open_events.get(cid)
            if ev is not None:
                ev.gap += gap
        self._resume_idx = back
        self._retune_to(back)

    def _abort_look(self, chz: Channelizer) -> None:
        """End a priority check without going back: the interrupted transmissions end."""
        for cid in list(self._suspended):
            ev = self._open_events.get(cid)
            if ev is not None:
                self._close_event(cid, ev.last_open + chz.frame_seconds)
        self._look, self._suspended, self._resume_idx = None, set(), None

    def _process_frames(self, chz: Channelizer, bank: ChannelBank, x: np.ndarray,
                        pos: int = -1, iq_ids: frozenset = frozenset()) -> tuple[bool, float]:
        rows = bank.rows
        cfgs = [r.cfg for r in rows]
        C = len(cfgs)
        pm = self.plugins
        # Plugins: which rows feed them (row, cfg, wants discriminator, wants audio), which they play.
        feeds: list[tuple[int, ChannelConfig, bool, bool]] = []
        replaced: list[int] = []
        if pm is not None:
            for i, c in enumerate(cfgs):
                if c.decoders and c.id != LISTEN_ID:
                    want_d, want_a = pm.needs(c)
                    if want_d or want_a:
                        feeds.append((i, c, want_d, want_a))
                    if pm.replaces_audio(c):
                        replaced.append(i)
        parts: dict[int, tuple[list, list]] = {i: ([], []) for i, *_ in feeds}
        shared = self._settings()
        rec_dir = shared.effective_recordings_dir()
        frame_dur = chz.frame_seconds
        hop = chz.hop_c
        open_events = self._open_events
        pre, pre_since, delay = self._pre, self._pre_since, self._delay
        prebuffer = shared.tone_prebuffer
        max_pre = int(PREBUFFER_MAX_S / frame_dur) + 1
        last = None
        devices = sorted({c.audio_device for c in cfgs})
        dev_rows = {k: np.array([i for i, c in enumerate(cfgs) if c.audio_device == k], dtype=np.int64)
                    for k in devices}
        now0 = time.time()
        muted = {cid for cid, until in list(self.mute_until.items()) if until > now0}
        duck = float(10 ** (shared.priority_duck_db / 20.0))
        master = 0.0 if shared.master_mute else float(shared.master_volume)
        any_open = False
        for frame_index, X in chz.frames(x):
            if C == 0:
                continue
            f = bank.process(X, frame_index)
            last = f
            any_open = any_open or any(f.open)
            now = time.time()
            out = f.audio                 # what each row plays this frame (rows may be swapped below)
            for i, _c, want_d, want_a in feeds:
                if want_d and f.disc is not None:
                    parts[i][0].append(f.disc[i].astype(np.float32))
                if want_a and f.raw is not None:
                    parts[i][1].append(f.raw[i].copy())
            if replaced:
                # A plugin plays these channels (e.g. decoded digital voice, or silence for its noise).
                out = f.audio.copy()
                for i in replaced:
                    a = pm.take_audio(cfgs[i].id, hop)
                    out[i] = a if a is not None and len(a) == hop else 0.0
            for i, cfg in enumerate(cfgs):
                if cfg.pre_roll > 0 and cfg.record:
                    ring = self._preroll.get(cfg.id)
                    want = int(cfg.pre_roll / frame_dur) + 2
                    if ring is None or ring.maxlen != want:
                        ring = self._preroll[cfg.id] = deque(ring or (), maxlen=want)
                    ring.append(f.pre[i].copy())
            for i, cfg in enumerate(cfgs):
                cid = cfg.id
                is_open = f.open[i]
                if f.pending[i]:
                    # Carrier on a tone-squelched channel, tone not accepted yet: keep its audio so the
                    # start of the transmission is not lost if the tone turns out to be right.
                    pre_since.setdefault(cid, now - frame_dur)
                    if prebuffer:
                        pre.setdefault(cid, deque(maxlen=max_pre)).append(f.pre[i].copy())
                early = None
                began = None
                if is_open:
                    began = pre_since.pop(cid, None)
                    early = pre.pop(cid, None)
                    if early and cid not in delay:
                        # Play the buffered start, then everything else as many frames later.
                        if out is f.audio:
                            out = f.audio.copy()
                        out[i] = f.pre[i]          # no fade-in between the buffered start and the rest
                        delay[cid] = deque(early)
                elif not f.pending[i]:
                    pre.pop(cid, None)
                    pre_since.pop(cid, None)
                if cid == LISTEN_ID:
                    continue                       # click-to-listen: heard, but not logged or recorded
                ev = open_events.get(cid)
                if is_open:
                    head = np.concatenate(early) if early else None
                    if ev is None:
                        rec = None
                        start = began if (began is not None and head is not None) else now - frame_dur
                        roll = list(self._preroll.get(cid, ()))
                        if roll:
                            roll = roll[:-1]                        # this frame is recorded below
                            if early:
                                roll = roll[:max(0, len(roll) - len(early))]   # the head covers these
                        if cfg.record:
                            try:
                                start_rec = start - len(roll) * frame_dur
                                rec = make_recorder(rec_dir, cfg.name, cfg.frequency, start_rec,
                                                    self.prefs.record_format)
                            except OSError as e:
                                self._message(f"Recording failed for {cfg.name}: {e}")
                        ev = _OpenEvent(rows[i].key, cfg.name, cfg.frequency, cfg.mode, start,
                                        float(f.rssi[i]), f.tones[i], f.dcs[i], rec)
                        ev.trigger = getattr(cfg, "record_trigger", "squelch")
                        if roll and rec is not None:
                            self._record(ev, np.concatenate(roll), cfg)
                        open_events[cid] = ev
                        with self._history_lock:
                            self.history.append((cid, ev.start, None))
                        self.bus.publish("open", {"channel_id": cid, "name": cfg.name,
                                                  "frequency": cfg.frequency, "mode": cfg.mode, "time": ev.start})
                        if head is not None:
                            self._record(ev, head, cfg)
                    elif ev.holding:
                        # The signal came back within the hold time: same transmission.
                        ev.holding = False
                        ev.post_left = 0
                        gap = ev.gap - (len(head) if head is not None else 0)
                        if gap > 0:
                            self._record(ev, np.zeros(gap, dtype=np.float32), cfg)
                        if head is not None:
                            self._record(ev, head, cfg)
                        ev.gap = 0
                    ev.last_open = now
                    ev.peak = max(ev.peak, float(f.rssi[i]))
                    if f.tones[i]:
                        ev.tone = f.tones[i]
                    if f.dcs[i]:
                        ev.dcs = f.dcs[i]
                    self._record(ev, out[i], cfg)
                elif ev is not None:
                    if not ev.holding:
                        ev.holding = True
                        ev.gap = 0
                        ev.post_left = int(cfg.post_roll * AUDIO_RATE)
                        ev.post_written = 0
                        self._record(ev, f.audio[i], cfg)       # the squelch fade-out
                    elif ev.post_left > 0:
                        self._record(ev, f.pre[i], cfg)         # post-roll: what followed, ungated
                        ev.post_left -= hop
                        ev.post_written += hop
                    else:
                        ev.gap += hop
                    if now - ev.last_open >= max(cfg.hold_time, cfg.post_roll):
                        self._close_event(cid, ev.last_open + frame_dur)

            if delay:
                # Delay lines: channels that started with buffered audio play it this many frames late.
                if out is f.audio:
                    out = f.audio.copy()
                for i, cfg in enumerate(cfgs):
                    q = delay.get(cfg.id)
                    if q is None:
                        continue
                    # A copy: out[i] is a view of this row, and the next line writes the delayed
                    # frame into that row; queueing the view would replay the same frames forever.
                    q.append(out[i].copy())
                    out[i] = q.popleft()
                    if not f.open[i] and not any(fr.any() for fr in q) and not out[i].any():
                        del delay[cfg.id]          # the transmission has played out

            # A soloed channel silences the others on every receiver, not just on its own dongle.
            any_solo = any(c.solo for c in cfgs) or any(c.solo for c in self._all_monitored)
            audible = [(f.open[i] or c.id in delay or i in replaced) and not c.mute and c.id not in muted
                       and (c.solo or not any_solo or c.id == LISTEN_ID) and c.volume > 0
                       for i, c in enumerate(cfgs)]
            for i, c in enumerate(cfgs):
                if audible[i] and c.id != LISTEN_ID:
                    self.replay.add(c.id, out[i], now)          # instant replay (#36)
            hub = self.streams
            if hub is not None and hub.streamers:              # streaming (#35)
                for s in hub.streamers:
                    sel = [i for i, c in enumerate(cfgs) if audible[i] and s.wants(c.id)]
                    mono = (np.sum([out[i] * c_vol for i, c_vol in ((i, cfgs[i].volume) for i in sel)], axis=0)
                            * master) if sel else np.zeros(hop, dtype=np.float32)
                    s.push(np.clip(mono, -1.0, 1.0), source=self.stream_source)
            # A priority channel on air on any receiver turns down the others' channels.
            priority_on = self.shared_audio.note_priority(
                self.name, any(audible[i] and cfgs[i].priority for i in range(C)), now)
            if self.audio and self.audio.enabled:
                gl = np.zeros(C, dtype=np.float32)
                gr = np.zeros(C, dtype=np.float32)
                local = master * float(self.shared_audio.gain)
                for i, c in enumerate(cfgs):
                    if audible[i]:
                        g = local * c.volume * (duck if priority_on and not c.priority else 1.0)
                        left, right = pan_gains(c.pan)
                        gl[i], gr[i] = g * left, g * right
                for key in devices:
                    idx = dev_rows[key]
                    a = out[idx]
                    mix = np.empty((a.shape[1], 2), dtype=np.float32)
                    mix[:, 0] = gl[idx] @ a
                    mix[:, 1] = gr[idx] @ a
                    rq = self._replay_play.get(key)
                    if rq:                                      # an instant replay playing here
                        r = self._take_replay(rq, mix.shape[0])
                        mix[:, 0] += r
                        mix[:, 1] += r
                    np.clip(mix, -1.0, 1.0, out=mix)
                    self.audio.write(key, mix)

        if pm is not None:
            self._feed_plugins(pm, chz, feeds, parts, last, pos, len(x), iq_ids)
        if last is not None:
            with self._lock:
                for i, cfg in enumerate(cfgs):
                    st = self._status.get(cfg.id)
                    if st is None:
                        continue
                    st.rssi_db, st.noise_db = float(last.rssi[i]), float(last.noise[i])
                    st.open, st.carrier, st.tone = last.open[i], last.carrier[i], last.tones[i]
                    st.dcs = last.dcs[i]
                    st.state = "active" if last.open[i] else "idle"
        return any_open, self._tone_wait(cfgs, last)

    def _feed_plugins(self, pm, chz: Channelizer, feeds: list, parts: dict, last, pos: int, n_in: int,
                      iq_ids: frozenset = frozenset()) -> None:
        """Hand this chunk of every channel with plugins attached to them (one block per channel)."""
        fed = {cfg.id for _i, cfg, _d, _a in feeds} | set(iq_ids)
        t_end = time.time()
        for i, cfg, _want_d, _want_a in feeds:
            disc_parts, audio_parts = parts[i]
            if not disc_parts and not audio_parts:
                continue
            disc = np.concatenate(disc_parts) if disc_parts else None
            audio = np.concatenate(audio_parts) if audio_parts else None
            n = len(disc) if disc is not None else len(audio)
            here = (id(chz), pos)
            continuous = pos >= 0 and self._plug_end.get(cfg.id) == here
            self._plug_end[cfg.id] = (id(chz), pos + n_in)
            rssi = float(last.rssi[i]) if last is not None else -150.0
            is_open = bool(last.open[i]) if last is not None else False
            carrier = bool(last.carrier[i]) if last is not None else False
            pm.feed(cfg, disc, audio, t_end - n / AUDIO_RATE, rssi, is_open, continuous, carrier, source=self)
        pm.channels_now(fed, source=self)
        for cid in [k for k in self._plug_end if k not in fed]:
            del self._plug_end[cid]

    def _feed_iq(self, chunk: Chunk, x: np.ndarray, bank: Optional[ChannelBank]) -> frozenset:
        """Give IQ plugins (plugin API 3) the IQ around their channels. Returns the ids fed."""
        pm = self.plugins
        if pm is None or bank is None:
            return frozenset()
        fed: set[str] = set()
        live: set[tuple[str, float]] = set()
        t0 = time.time() - len(x) / chunk.fs
        for r in bank.rows:
            cfg = r.cfg
            if not cfg.decoders or cfg.id == LISTEN_ID:
                continue
            rates = pm.iq_rates(cfg)
            if not rates:
                continue
            continuous = self._iq_end.get(cfg.id) == chunk.pos
            iq = {}
            for rate in rates:
                key = (cfg.id, rate)
                tap = self._iq_taps.get(key)
                if tap is None or tap.fs != chunk.fs or tap.center != chunk.center or \
                        (not tap.whole and tap.freq != cfg.frequency):
                    tap = self._iq_taps[key] = IqTap(chunk.fs, chunk.center, cfg.frequency, rate)
                    continuous = False
                iq[rate] = (tap.process(x), tap.rate, tap.freq)
                live.add(key)
            self._iq_end[cfg.id] = chunk.pos + len(x)
            st = self._status.get(cfg.id)
            rssi = st.rssi_db if st is not None else -150.0
            pm.feed_iq(cfg, iq, t0, rssi, bool(st and st.open), continuous, bool(st and st.carrier),
                       source=self)
            fed.add(cfg.id)
        for key in [k for k in self._iq_taps if k not in live]:
            del self._iq_taps[key]
        for cid in [k for k in self._iq_end if k not in fed]:
            del self._iq_end[cid]
        return frozenset(fed)

    def _apply_search_request(self, chunk: Chunk) -> None:
        req = self._search_request
        if req is None:
            return
        self._search_request = None
        if req is False:
            if self.search is not None:
                self.search = None
                self._message("Search stopped")
            return
        if not self._source_tunable:
            self._message("Search needs a tunable receiver (not an IQ file)")
            return
        self.search = SearchController(req, chunk.fs, self.config.spurs, self.config.channels)
        self._message(f"Searching {req.start_hz / 1e6:.3f}-{req.stop_hz / 1e6:.3f} MHz in "
                      f"{len(self.search.centers)} step(s)")
        self._request_tune(self.search.center)

    def measure_reference(self, freq_hz: float, seconds: float = 2.0) -> None:
        """Measure a reference carrier at freq_hz (calibration); the answer appears in measure_result."""
        self.measure_result = None
        self._measure = {"freq": float(freq_hz), "need": max(0.5, min(10.0, seconds)), "tap": None, "parts": []}

    def _measure_step(self, chunk: Chunk) -> None:
        m = self._measure
        if m is None:
            return
        freq = m["freq"]
        if abs(freq - chunk.center) > chunk.fs / 2 * 0.9:
            self._measure = None
            self.measure_result = {"freq": freq, "error": "The reference frequency is outside the current "
                                   "tuning. Add a channel near it (or listen there) and try again."}
            return
        if m["tap"] is None or m["tap"].center != chunk.center:
            # Wide enough for ±200 ppm (a cheap dongle can be off by 100+ ppm), at least 12 kHz.
            want = min(chunk.fs / 2, max(12_000.0, 2.5 * 200e-6 * freq))
            m["tap"], m["parts"] = IqTap(chunk.fs, chunk.center, freq, want), []
        m["parts"].append(m["tap"].process(chunk.samples))
        rate = m["tap"].rate
        if sum(len(p) for p in m["parts"]) / rate < m["need"]:
            return
        iq = np.concatenate(m["parts"])[int(0.1 * rate):]          # skip the filter's start-up
        self._measure = None
        got = measure_peak(iq, rate, min(0.42 * rate, max(500.0, 200e-6 * freq)))
        if got is None:
            self.measure_result = {"freq": freq, "error": "No steady carrier found near the reference "
                                   "frequency (a station with a constant carrier is needed)."}
            return
        off, snr = got
        self.measure_result = {"freq": freq, "offset_hz": off, "snr_db": snr, "ppm": off / freq * 1e6,
                               "current_ppm": self.config.radio.ppm,
                               "suggested_ppm": int(round(self.config.radio.ppm - off / freq * 1e6))}

    def _publish_status(self) -> None:
        """About once a second, the receiver's state on the event bus (web API, metrics)."""
        now = time.monotonic()
        if now - self._status_t < 1.0 or not self.bus.subscribers:
            return
        self._status_t = now
        with self._lock:
            chans = {cid: {"rssi_db": round(st.rssi_db, 1), "noise_db": round(st.noise_db, 1), "open": st.open,
                           "state": st.state, "tone": st.tone, "dcs": st.dcs} for cid, st in self._status.items()}
        self.bus.publish("status", {"running": self._running, "center": self._center,
                                    "sample_rate": self._fs, "dsp_load": round(self._dsp_load, 3),
                                    "channels": chans})

    def _tone_wait(self, cfgs: list, f) -> float:
        """How long the scanner should wait for tone-squelched carriers whose tone is not known yet.

        A carrier that turned out to have another tone/code (or none after the full wait) is
        remembered until the channel is seen without a carrier, so the scanner doesn't wait for
        the same wrong-tone transmission on every pass.
        """
        if f is None:
            return 0.0
        now = time.time()
        wrong = self._wrong_tone
        wait = 0.0
        for i, cfg in enumerate(cfgs):
            cid = cfg.id
            if not f.carrier[i] or f.open[i]:
                wrong.pop(cid, None)
                continue
            if not f.pending[i]:
                continue
            need = TONE_WAIT_DCS if cfg.dcs_code else TONE_WAIT_CTCSS
            since = self._pre_since.get(cid, now)
            if f.tone_state[i] == -1 or now - since >= need:
                wrong.setdefault(cid, now)
            marked = wrong.get(cid)
            if marked is not None and now - marked < WRONG_TONE_MEMORY_S:
                continue
            wait = max(wait, need)
        return wait

    def _record(self, ev: _OpenEvent, audio: np.ndarray, cfg) -> None:
        if ev.recorder is None:
            return
        try:
            ev.recorder.write(audio)
        except OSError as e:
            self._message(f"Recording stopped for {cfg.name}: {e}")
            ev.recorder.close()
            ev.recorder = None

    def _close_event(self, cid: str, end: float) -> None:
        ev = self._open_events.pop(cid, None)
        if ev is None:
            return
        end = max(ev.start, min(end, time.time()))
        path = ""
        if ev.recorder is not None:
            ev.recorder.close()
            path = str(ev.recorder.path)
            if ev.trigger == "tone" and not (ev.tone or ev.dcs):
                self._discard(path)                     # recorded only when a CTCSS/DCS tone was heard
                path = ""
            elif ev.trigger == "decoder":
                # Keep it only if a decoder on this channel published something (decoders lag a little).
                self._pending_close.append({"cid": cid, "ev": ev, "end": end, "path": path,
                                            "due": time.time() + 2.0})
                return
        self._emit_activity(cid, ev, end, path)

    def _emit_activity(self, cid: str, ev: "_OpenEvent", end: float, path: str) -> None:
        event = ActivityEvent(cid, ev.name, ev.frequency, ev.start, end, ev.peak, ev.tone, path, ev.mode, ev.dcs)
        with self._lock:
            self._events.append(event)
        self.bus.publish("activity", {"channel_id": cid, "name": ev.name, "frequency": ev.frequency,
                                      "mode": ev.mode, "start": ev.start, "end": end,
                                      "duration": round(end - ev.start, 2), "peak_db": round(ev.peak, 1),
                                      "tone": ev.tone, "dcs": ev.dcs, "recording": path, "time": end})
        with self._history_lock:
            for i in range(len(self.history) - 1, -1, -1):
                h = self.history[i]
                if h[0] == cid and h[2] is None:
                    self.history[i] = (cid, h[1], end)
                    break

    @staticmethod
    def _discard(path: str) -> None:
        try:
            Path(path).unlink()
        except OSError:
            pass

    def _finish_pending(self, force: bool = False) -> None:
        """Decoder-triggered recordings: keep the ones a decoder spoke during, delete the rest."""
        for _, p in self._decodes.drain():
            rec = p.get("record") or {}
            self._recent_decodes.append((p.get("time", time.time()), str(rec.get("channel", ""))))
        if not self._pending_close:
            return
        now = time.time()
        keep = []
        for item in self._pending_close:
            if item["due"] > now and not force:
                keep.append(item)
                continue
            ev = item["ev"]
            hit = any(name == ev.name and ev.start - 1 <= t <= item["end"] + 2.0 for t, name in self._recent_decodes)
            path = item["path"]
            if not hit:
                self._discard(path)
                path = ""
            self._emit_activity(item["cid"], ev, item["end"], path)
        self._pending_close = keep

    def _take_replay(self, q: deque, n: int) -> np.ndarray:
        out = np.zeros(n, dtype=np.float32)
        got = 0
        while got < n and q:
            a = q[0]
            k = min(n - got, len(a))
            out[got:got + k] = a[:k]
            got += k
            if k == len(a):
                q.popleft()
            else:
                q[0] = a[k:]
        return out

    def replay_now(self, channel_id: Optional[str] = None, seconds: float = 30.0) -> tuple[Optional[str], float]:
        """Play back the last `seconds` heard on a channel (None = the latest active one) on its
        output device. Returns (channel id, seconds queued)."""
        cid, audio = self.replay.take(channel_id, seconds)
        if cid is None or not len(audio):
            return None, 0.0
        cfg = self.config.channel(cid)
        key = cfg.audio_device if cfg is not None else ""
        if self._running and self.audio is not None and self.audio.enabled:
            q = self._replay_play.setdefault(key, deque())
            q.clear()
            q.append(audio * 0.9)
        else:
            from .audio import play_once
            play_once(audio, key)
        return cid, len(audio) / AUDIO_RATE

    def _close_all_events(self) -> None:
        now = time.time()
        for cid, ev in list(self._open_events.items()):
            self._close_event(cid, ev.last_open if ev.holding else now)
        with self._lock:
            for st in self._status.values():
                st.open = False
                st.state = "stopped" if st.state in ("idle", "active", "scanning") else st.state
