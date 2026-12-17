"""Transcription plugin (#38): speech-to-text of voice transmissions, with keyword alerts.

Each transmission (squelch open to closed) is transcribed on a worker thread by a
speech recogniser:

    Vosk             comes with the Windows program (from source: pip install vosk).
                     It needs a speech model: the settings' "Download model..." button
                     downloads one from alphacephei.com into this plugin's folder
                     (models/), or choose the folder of a model you already have.
    faster-whisper   optional, if installed (pip install faster-whisper; models
                     download on first use; runs on the CPU)

Nothing is sent anywhere: the only network use is downloading a model when the
user asks for it. Radio audio is narrowband and often noisy, so transcripts are a
search aid, not a record: words are missed and misheard, more so on weak signals.

It uses only the public plugin API, so it can be distributed on its own.
"""

from __future__ import annotations

import queue
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Callable, Optional

import numpy as np

from sdrscanner.plugins.api import INPUT_AUDIO, ChannelBlock, Plugin, Setting, word_wrap_setting

from .models import ModelMissing

RATE = 16_000                  # recognisers work at 16 kHz
MAX_UTTERANCE_S = 60.0
QUEUE_LEN = 32


def _whisper(model: str, language: str) -> Callable[[np.ndarray], str]:
    from faster_whisper import WhisperModel          # optional dependency
    m = WhisperModel(model or "base.en", device="cpu", compute_type="int8")

    def run(audio: np.ndarray) -> str:
        segments, _ = m.transcribe(audio, language=language or None, beam_size=1, vad_filter=True)
        return " ".join(s.text.strip() for s in segments).strip()
    return run


def _vosk(model: str, language: str) -> Callable[[np.ndarray], str]:
    """model: the "Vosk model" setting (a model folder; blank: the newest downloaded model)."""
    import json
    from vosk import KaldiRecognizer, Model, SetLogLevel     # comes with the Windows program
    from .models import path_for_vosk, resolve_model
    folder = resolve_model(model)                            # ModelMissing says what to do
    SetLogLevel(-1)                                          # no progress chatter on the console
    m = Model(path_for_vosk(folder))

    def run(audio: np.ndarray) -> str:
        rec = KaldiRecognizer(m, RATE)
        rec.AcceptWaveform((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        return str(json.loads(rec.FinalResult()).get("text", "")).strip()
    run.model_name = folder.name
    return run


ENGINES = {"whisper": _whisper, "vosk": _vosk}
ENGINE_NAMES = {"whisper": "faster-whisper", "vosk": "Vosk"}


def vosk_status() -> str:
    """"" when Vosk's library loads, else why not."""
    try:
        import vosk
        vosk.SetLogLevel(-1)
    except Exception as e:             # ImportError, or OSError when its library can't be loaded
        return f"{type(e).__name__}: {e}"
    return ""


def _download_model(parent, value: str):
    """The settings' "Download model..." button (GUI thread): the downloaded model's folder, or None."""
    from .download import choose_model           # Qt: only when the button is pressed
    return choose_model(parent, value)


class TranscribePlugin(Plugin):
    id = "transcribe"
    name = "Transcription"
    description = ("Speech-to-text of voice transmissions, searchable in its tab, with alerts on spoken "
                   "keywords. Uses Vosk, which comes with the program: download a speech model in its settings.")
    version = "1.1"
    author = "SDR Scanner"
    api_version = 4                          # a folder setting with a button
    input = INPUT_AUDIO
    modes = ("FM", "AM", "USB", "LSB")
    # Downloads a speech model when asked (Download model...) and keeps it in its folder or the user's.
    permissions = ("network", "files")
    columns = (("time", "Time"), ("channel", "Channel"), ("seconds", "Seconds"), ("text", "Transcript"))
    settings = (
        Setting("engine", "Recogniser", "choice", "auto",
                choices=(("auto", "Automatic (faster-whisper if installed, else Vosk)"),
                         ("vosk", "Vosk (comes with the program)"),
                         ("whisper", "faster-whisper (install it yourself)"))),
        Setting("vosk_model", "Vosk model", "folder", "",
                help="Download model... gets one from alphacephei.com into the plugin's folder; or choose the "
                     "folder of a Vosk model you already have (Browse...). Blank: the model downloaded last.",
                button=("Download model…", _download_model)),
        Setting("model", "faster-whisper model", "text", "base.en",
                help="A model name (tiny.en, base.en, small.en...) or folder, if you installed faster-whisper"),
        Setting("language", "Language (faster-whisper)", "text", "", help="e.g. en; blank: detect"),
        Setting("min_seconds", "Shortest transmission to transcribe (s)", "float", 1.0, minimum=0.2, maximum=30),
        Setting("keywords", "Alert on these words", "text", "",
                help="Comma-separated words or phrases (not case-sensitive), e.g. mayday, fire, Main Street"),
        word_wrap_setting(True),
    )
    # Tests replace this: (engine name, model, language) -> recogniser
    engine_factory: Optional[Callable] = None
    synchronous = False          # transcribe on the plugin's own thread (self-test, tests)

    def __init__(self, host):
        super().__init__(host)
        self._buf: dict[str, list[np.ndarray]] = {}
        self._meta: dict[str, tuple[str, float]] = {}
        self._q: queue.Queue = queue.Queue(maxsize=QUEUE_LEN)
        self._worker: Optional[threading.Thread] = None
        self._recognise: Optional[Callable[[np.ndarray], str]] = None
        self._failed = False
        self._keys = uuid.uuid4().hex[:8]
        self._n = 0
        self._read_settings()

    def _read_settings(self) -> None:
        self._min = float(self.host.setting("min_seconds"))
        words = [w.strip().lower() for w in re.split(r"[,;]", str(self.host.setting("keywords"))) if w.strip()]
        self._keywords = [re.compile(r"\b" + re.escape(w) + r"\b") for w in words]

    def settings_changed(self) -> None:
        self._read_settings()
        self._recognise, self._failed = None, False            # reload with the new engine / model

    def start(self) -> None:
        self._worker = threading.Thread(target=self._work, name="transcribe", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        for cid in list(self._buf):
            self._finish(cid)
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        if self._worker is not None:
            self._worker.join(timeout=30)

    def process(self, block: ChannelBlock) -> None:
        cid = block.channel_id
        if block.squelch_open:
            a = np.asarray(block.samples, dtype=np.float32)[::3]          # 48 -> 16 kHz (band-limited)
            buf = self._buf.setdefault(cid, [])
            if not buf:
                self._meta[cid] = (block.channel_name, block.time)
            buf.append(a)
            if sum(len(x) for x in buf) >= MAX_UTTERANCE_S * RATE:
                self._finish(cid)
        elif cid in self._buf:
            self._finish(cid)

    def channel_removed(self, channel_id: str) -> None:
        self._finish(channel_id)

    def _finish(self, cid: str) -> None:
        parts = self._buf.pop(cid, None)
        name, t0 = self._meta.pop(cid, ("", time.time()))
        if not parts:
            return
        audio = np.concatenate(parts)
        if len(audio) < self._min * RATE:
            return
        if self.synchronous:
            self._transcribe(name, t0, audio)
            return
        try:
            self._q.put_nowait((name, t0, audio))
        except queue.Full:
            self.host.message("transcription is falling behind; a transmission was skipped")

    # ------------------------------------------------------------------ worker thread
    def _load(self) -> Optional[Callable[[np.ndarray], str]]:
        if self._recognise is not None or self._failed:
            return self._recognise
        choice = str(self.host.setting("engine"))
        lang = str(self.host.setting("language")).strip()
        order = ["whisper", "vosk"] if choice == "auto" else [choice]
        errors, no_model = [], ""
        for name in order:
            model = str(self.host.setting("vosk_model" if name == "vosk" else "model")).strip()
            try:
                factory = type(self).engine_factory
                self._recognise = factory(name, model, lang) if factory else ENGINES[name](model, lang)
                used = getattr(self._recognise, "model_name", "")
                self.host.message(f"transcribing with {ENGINE_NAMES[name]}" + (f" ({used})" if used else ""))
                return self._recognise
            except ImportError:
                errors.append(f"{ENGINE_NAMES[name]} is not installed")
            except ModelMissing as e:
                no_model = str(e)
            except Exception as e:
                errors.append(f"{ENGINE_NAMES[name]}: {type(e).__name__}: {e}")
        self._failed = True
        if no_model:                         # Vosk is there: only its model is missing
            self.host.message(f"transcription needs a speech model: {no_model}")
        else:
            self.host.message("no speech recogniser available (" + "; ".join(errors) + "). Vosk comes with the "
                              "Windows program; running from source, install it with 'pip install vosk' (or "
                              "faster-whisper), then change any setting to try again.")
        return None

    def _work(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            self._transcribe(*item)

    def _transcribe(self, name: str, t0: float, audio: np.ndarray) -> None:
        rec = self._load()
        if rec is None:
            return
        peak = float(np.max(np.abs(audio))) or 1.0
        try:
            text = rec((audio / peak * 0.7).astype(np.float32))
        except Exception as e:
            self.host.message(f"transcription failed: {type(e).__name__}: {e}")
            return
        if not text:
            return
        self._n += 1
        hit = [k.pattern for k in self._keywords if k.search(text.lower())]
        self.host.publish({"_key": f"{self._keys}-{self._n}", "time": datetime.fromtimestamp(t0).strftime("%H:%M:%S"),
                           "channel": name, "seconds": round(len(audio) / RATE, 1), "text": text,
                           "alert": bool(hit)})
        if hit:
            self.host.alert(f"{name}: \"{text[:120]}\"")

    @classmethod
    def self_test(cls, run):
        """Checks the plugin's own plumbing with a stand-in recogniser (not the speech recognition)."""
        heard = []

        def stub(name, model, lang):
            def recognise(audio):
                heard.append(len(audio))
                return "mayday mayday test"
            return recognise
        saved = (cls.engine_factory, cls.synchronous)
        cls.engine_factory, cls.synchronous = stub, True
        try:
            t = np.arange(int(48_000 * 2.0)) / 48_000
            rows = run((0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), settings={"keywords": "mayday"})
        finally:
            cls.engine_factory, cls.synchronous = saved
        if not rows or rows[0].get("text") != "mayday mayday test" or not rows[0].get("alert"):
            raise RuntimeError(f"transcript not published: {rows}")
        if not heard or abs(heard[0] - 32_000) > 3_000:
            raise RuntimeError(f"expected ~2 s at 16 kHz, recogniser got {heard}")
        # Vosk is built into the program (Windows and Linux builds): its library must load there.
        status = vosk_status()
        if status and getattr(sys, "frozen", False) and sys.platform != "darwin":
            raise RuntimeError(f"Vosk doesn't load in this build: {status}")
        return ("plumbing checked with a stand-in recogniser; " +
                ("Vosk loads (download a model in the plugin's settings to transcribe)" if not status
                 else f"Vosk not available: {status}"))
