"""`sdrscanner --self-test`: verify an installation (or a frozen .exe) works.

Checks the DSP chain, audio library, librtlsdr loading, scanning, the
built-in decoder plugins, the Qt GUI and an end-to-end IQ playback run. No dongle or sound card is required; a missing
dongle is reported, not treated as a failure.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Callable

from . import __version__


def _dsp() -> str:
    import numpy as np
    from .config import ChannelConfig
    from .dsp import AUDIO_RATE, Channelizer, ChannelProcessor
    fs, off = 2_400_000, 300_000.0
    t = np.arange(fs) / fs
    x = (0.05 * np.exp(1j * 2 * np.pi * np.cumsum(off + 2500 * np.sin(2 * np.pi * 1000 * t)) / fs)).astype(np.complex64)
    chz = Channelizer(fs, 0)
    p = ChannelProcessor(chz, ChannelConfig(frequency=off, squelch_db=-60, deemphasis_us=0))
    out = [p.process(X, i, chz).audio for i, X in chz.frames(x)]
    y = np.concatenate(out)[AUDIO_RATE // 4:]
    Y = np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2
    f = np.fft.rfftfreq(len(y), 1 / AUDIO_RATE)
    near = np.abs(f - 1000) < 20
    sinad = 10 * np.log10(Y[near].sum() / Y[~near].sum())
    if sinad < 40:
        raise RuntimeError(f"FM demodulator SINAD too low: {sinad:.1f} dB")
    am_x = (0.05 * (1 + 0.6 * np.sin(2 * np.pi * 1000 * t)) * np.exp(2j * np.pi * -off * t)).astype(np.complex64)
    chz = Channelizer(fs, 0)
    p = ChannelProcessor(chz, ChannelConfig(frequency=-off, mode="AM", bandwidth=8000, squelch_db=-60))
    y = np.concatenate([p.process(X, i, chz).audio for i, X in chz.frames(am_x)])[AUDIO_RATE // 4:]
    level = float(np.std(y) * np.sqrt(2))
    if not 0.25 < level < 0.35:
        raise RuntimeError(f"AM demodulator level wrong: {level:.3f}")
    # SSB: an upper-sideband 1 kHz tone is just a carrier 1 kHz above the dial frequency.
    ssb_x = (0.05 * np.exp(2j * np.pi * (off + 1000.0) * t)).astype(np.complex64)
    chz = Channelizer(fs, 0)
    p = ChannelProcessor(chz, ChannelConfig(frequency=off, mode="USB", bandwidth=2_700, squelch_db=-60))
    y = np.concatenate([p.process(X, i, chz).audio for i, X in chz.frames(ssb_x)])[AUDIO_RATE // 4:]
    peak = float(np.fft.rfftfreq(len(y), 1 / AUDIO_RATE)[np.argmax(np.abs(np.fft.rfft(y * np.hanning(len(y)))))])
    if abs(peak - 1000.0) > 5:
        raise RuntimeError(f"SSB demodulator gave {peak:.0f} Hz for a 1 kHz tone")
    from .dsp import ChannelBank
    from .tools.gen_iq import dcs_waveform
    t = np.arange(int(fs * 1.6)) / fs
    dx = (0.05 * np.exp(1j * 2 * np.pi * np.cumsum(off + 2500 * dcs_waveform("023", False, t)) / fs)
          ).astype(np.complex64)
    chz = Channelizer(fs, 0)
    bank = ChannelBank(chz, [ChannelConfig(frequency=off, squelch_db=-60)])
    code = None
    for i, X in chz.frames(dx):
        code = bank.process(X, i).dcs[0] or code
    if code != "023N":
        raise RuntimeError(f"DCS decoder returned {code!r} for DCS 023")
    return (f"FM 1 kHz test tone SINAD {sinad:.1f} dB; AM level {level:.2f} (expected 0.30); "
            f"USB tone {peak:.0f} Hz; DCS 023 decoded")


def _audio() -> str:
    from .audio import audio_available, list_output_devices
    ok, err = audio_available()
    if not ok:
        raise RuntimeError(f"PortAudio not available: {err}")
    import sounddevice as sd
    return f"{sd.get_portaudio_version()[1]}; {len(list_output_devices())} output device(s)"


def _librtlsdr() -> str:
    from .native import librtlsdr_description
    from .sources import list_rtlsdr_devices
    desc = librtlsdr_description()
    devs = list_rtlsdr_devices()
    return f"{desc}; {len(devs)} dongle(s) attached" + (f": {', '.join(devs)}" if devs else "")


def _scanning() -> str:
    """Scanning between two sets 316 MHz apart with a simulated, tunable radio."""
    from .config import AppConfig, ChannelConfig
    from .engine import Engine
    from .tools.sim_source import SimTransmitter, SimulatedSource
    src = SimulatedSource([SimTransmitter(462.5625e6, -40, bursts=[(0.3, 10.0)])])
    cfg = AppConfig(channels=[ChannelConfig(name="A", frequency=146.52e6, squelch_db=-60),
                              ChannelConfig(name="B", frequency=462.5625e6, squelch_db=-60)])
    cfg.scan.enabled = True
    cfg.scan.listen_time = 0.2
    eng = Engine(cfg)
    eng.source_factory = lambda _cfg: src
    eng.start()
    visited, opened = set(), False
    try:
        deadline = time.time() + 8
        while time.time() < deadline and not opened:
            snap = eng.poll()
            if snap.scan is not None and snap.scan.state != "single":
                visited.add(snap.scan.index)
            st = snap.channels.get(cfg.channels[1].id)
            opened = bool(st and st.open)
            time.sleep(0.02)
    finally:
        eng.stop()
    if not opened or len(visited) < 2:
        raise RuntimeError(f"scanner did not stop on the active set (visited {sorted(visited)}, "
                           f"{len(src.retunes)} retunes)")
    return f"2 scan sets, {len(src.retunes)} retune(s), stopped on the active channel"


def _wait_for_plugins(pm, most: int, timeout: float = 30.0) -> None:
    """Wait until no plugin has more than `most` blocks waiting (its queue drops blocks when full)."""
    deadline = time.time() + timeout
    while any(lp.queue is not None and lp.queue.qsize() > most for lp in pm.enabled_plugins()):
        if time.time() > deadline:
            raise RuntimeError("the plugins did not keep up")
        time.sleep(0.002)


def _final(records: list[dict]) -> list[dict]:
    rows: dict = {}
    for i, r in enumerate(records):
        rows[r.get("_key", i)] = r                      # a row updated in place: keep its last version
    return list(rows.values())


def _runner(pm, lp):
    """The `run` function a plugin's self_test() decodes its test signal with."""
    import numpy as np
    from .config import ChannelConfig
    from .plugins.api import INPUT_DISCRIMINATOR
    count = [0]

    def run(samples, mode: str = "FM", settings: dict | None = None, rate: float | None = None,
            frequency: float | None = None, trunk_systems: dict | None = None) -> list[dict]:
        """Feed a test signal. IQ plugins get complex samples at `rate` (default: the plugin's iq_rate).
        trunk_systems: the user's trunking data while it runs (talkgroup lists, site lists and system
        configurations, as saved in a profile), for host.lookup()."""
        count[0] += 1
        if settings:
            pm.set_settings(lp.id, settings)
        old_lookup = pm.lookup_fn
        if trunk_systems is not None:
            from types import SimpleNamespace

            from .trunking import TrunkLibrary, make_lookup
            data = SimpleNamespace(trunk_systems=TrunkLibrary.from_dict(trunk_systems))
            pm.lookup_fn = make_lookup(lambda: data)
        try:
            return _feed(samples, mode, settings, rate, frequency)
        finally:
            pm.lookup_fn = old_lookup

    def _feed(samples, mode, settings, rate, frequency) -> list[dict]:
        from .plugins.api import INPUT_IQ
        freq = frequency or 150e6 + count[0] * 25e3
        cfg = ChannelConfig(name=f"Self-test {count[0]}", frequency=freq, mode=mode, decoders=[lp.id])
        t0 = time.time()
        if lp.cls.input == INPUT_IQ:
            x = np.asarray(samples, dtype=np.complex64)
            fs = float(rate or lp.cls.iq_rate or 2_400_000.0)
            step = max(1024, int(fs * 0.055))
            for i in range(0, len(x), step):
                pm.feed_iq(cfg, {float(lp.cls.iq_rate): (x[i:i + step], fs, freq)}, t0 + i / fs, -40.0, True)
                _wait_for_plugins(pm, 32)
        else:
            x = np.asarray(samples, dtype=np.float32)
            disc = lp.cls.input == INPUT_DISCRIMINATOR
            for i in range(0, len(x), 2640):
                b = x[i:i + 2640]
                pm.feed(cfg, b if disc else None, None if disc else b, t0 + i / 48_000, -40.0, True)
                _wait_for_plugins(pm, 32)
        pm.channels_now(set())              # the channel ends: the plugin finishes what it was decoding
        if not pm.wait_idle(lp.id):
            raise RuntimeError(f"{lp.name} did not finish")
        if settings:
            pm.set_settings(lp.id, {})
        problems = [m for m in pm.take_messages() if "error" in m.lower()]
        if problems:
            raise RuntimeError("; ".join(problems))
        return _final(pm.take_records(lp.id))
    return run


# A plugin file as a user would write one (loaded from a folder, using numpy and the standard library).
_USER_PLUGIN = '''
import json

import numpy as np

from sdrscanner.plugins import Plugin


class SelfTestPlugin(Plugin):
    id = "selftest_file"
    name = "Self-test"
    columns = (("peak", "Peak"),)

    @classmethod
    def self_test(cls, run):
        rows = run(np.full(4800, 0.5, dtype=np.float32))
        peak = max(float(r["peak"]) for r in rows)
        if abs(peak - 0.5) > 0.01:
            raise RuntimeError(f"saw a peak of {peak} (expected 0.5)")
        return "loaded from a file and ran"

    def process(self, block):
        self.host.publish({"peak": json.dumps(round(float(np.max(np.abs(block.samples))), 2))})
'''


def _plugins() -> str:
    """Each plugin's own end-to-end check (Plugin.self_test), including one loaded from a file."""
    from .plugins.manager import PluginManager, PluginStore

    results = []
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "plugins"
        folder.mkdir()
        (folder / "selftest_file.py").write_text(_USER_PLUGIN, encoding="utf-8")
        pm = PluginManager(PluginStore(persist=False), user_dir=folder, recordings_dir=lambda: Path(tmp))
        pm.discover()
        try:
            if pm.problems or pm.get("selftest_file") is None:
                raise RuntimeError(f"loaded: {sorted(pm.loaded)}; problems: {pm.problems}")
            pm.set_enabled("selftest_file", True)              # a user's plugin starts off
            for lp in pm.plugins():
                if not lp.enabled:
                    raise RuntimeError(f"{lp.name} is off: {lp.error or 'not started'}")
                summary = lp.cls.self_test(_runner(pm, lp))
                if summary:
                    results.append(f"{lp.name}: {summary}")
        finally:
            pm.shutdown()
    if len(results) < 2:
        raise RuntimeError(f"too few plugins checked: {results}")
    return "; ".join(results)


def _gui_and_playback() -> str:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")
    from PySide6.QtWidgets import QApplication
    from .gui.main_window import MainWindow
    from .gui.view import ViewSettings
    from .tools.gen_iq import SynthChannel, generate, make_profile

    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        fs, center = 2_400_000.0, 460e6
        chans = [SynthChannel("A", -200_000, -40, bursts=[(0.2, 1.6)]),
                 SynthChannel("B", 250_000, -45, ctcss=100.0, bursts=[(0.3, 1.8)])]
        data, chans = generate(str(Path(tmp) / "selftest"), 2.2, center, fs, channels=chans)
        cfg = make_profile(data, chans, center, fs)
        cfg.radio.file_loop = False
        win = MainWindow(cfg, view=ViewSettings(), persist_view=False)   # never touch user settings
        win._autosave = False
        win.show()
        win.toggle_running()
        deadline = time.time() + 20
        while time.time() < deadline and (win.engine.running or len(win.events) < 2):
            app.processEvents()
            time.sleep(0.02)
        app.processEvents()
        win._tick()
        names = sorted({e.channel_name for e in win.events})
        tones = sorted({e.tone for e in win.events if e.tone})
        win.engine.stop()
        win.close()
    if names != ["A", "B"] or tones != [100.0]:
        raise RuntimeError(f"unexpected playback result: channels={names} tones={tones}")
    return f"GUI started ({app.platformName()}), IQ playback detected channels {names}, CTCSS {tones}"


def run(report_path: str | None = None) -> int:
    lines = [f"SDR Scanner {__version__} self-test",
             f"Python {sys.version.split()[0]} on {sys.platform}, frozen={bool(getattr(sys, 'frozen', False))}"]
    failed = 0
    checks: list[tuple[str, Callable[[], str], bool]] = [
        ("DSP", _dsp, True),
        ("Audio (PortAudio)", _audio, True),
        ("librtlsdr", _librtlsdr, True),
        ("Scanning", _scanning, True),
        ("Plugins", _plugins, True),
        ("GUI + IQ playback", _gui_and_playback, True),
    ]
    for name, fn, required in checks:
        try:
            lines.append(f"PASS  {name}: {fn()}")
        except Exception as e:
            failed += required
            lines.append(f"FAIL  {name}: {e}")
            lines.extend("      " + ln for ln in traceback.format_exc().rstrip().splitlines()[-6:])
    lines.append("RESULT: " + ("OK" if not failed else f"{failed} check(s) failed"))
    text = "\n".join(lines) + "\n"
    if report_path:
        Path(report_path).write_text(text, encoding="utf-8")
    if sys.stdout is not None:
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except Exception:
            pass
    return 1 if failed else 0
