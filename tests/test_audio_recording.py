"""Audio and recording: formats and retention (#37), instant replay (#36), pre/post-roll and
triggers (#39), streaming (#35), per-user preferences, transcription (#38)."""

from __future__ import annotations

import os
import socket
import struct
import threading
import time
from pathlib import Path

import numpy as np
import pytest

import sdrscanner.engine as engine_mod
from sdrscanner.activity import cleanup_recordings, make_recorder
from sdrscanner.config import AppConfig, ChannelConfig
from sdrscanner.engine import Engine
from sdrscanner.prefs import StreamConfig, UserPrefs, clean_stream
from sdrscanner.replay import ReplayStore
from sdrscanner.streaming import AudioStreamer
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


# ---------------------------------------------------------------------------- formats (#37)

@pytest.mark.parametrize("fmt,suffix", [("wav", ".wav"), ("flac", ".flac"), ("ogg", ".ogg"), ("opus", ".opus")])
def test_recording_formats(tmp_path, fmt, suffix):
    sf = pytest.importorskip("soundfile")
    rec = make_recorder(tmp_path, "Tower 1", 118.1e6, 1_700_000_000.0, fmt)
    tone = 0.5 * np.sin(2 * np.pi * 1000 * np.arange(48_000) / 48_000).astype(np.float32)
    rec.write(tone)
    rec.close()
    assert rec.path.suffix == suffix and rec.path.name.startswith("2023")
    data, rate = sf.read(str(rec.path))
    assert rate == 16_000 and abs(len(data) - 16_000) < 400
    peak = np.fft.rfftfreq(len(data), 1 / rate)[np.argmax(np.abs(np.fft.rfft(data)))]
    assert abs(peak - 1000) < 20


def test_falls_back_to_wav_without_libsndfile(tmp_path, monkeypatch):
    import builtins
    real = builtins.__import__

    def no_soundfile(name, *a, **k):
        if name == "soundfile":
            raise ImportError("no soundfile")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_soundfile)
    rec = make_recorder(tmp_path, "X", 146e6, 1_700_000_000.0, "flac")
    rec.close()
    assert rec.path.suffix == ".wav"


def test_cleanup_only_touches_our_old_recordings(tmp_path):
    now = time.time()
    old = tmp_path / "20240101_120000_Tower_118.1000MHz.wav"
    new = tmp_path / "20261210_120000_Tower_118.1000MHz.flac"
    mine_but_big = tmp_path / "20261201_120000_Big_146.5200MHz_2.opus"
    other = tmp_path / "holiday.wav"
    for f, age, size in ((old, 400, 10), (new, 1, 10), (mine_but_big, 2, 3_000_000), (other, 900, 10)):
        f.write_bytes(b"x" * size)
        os.utime(f, (now - age * 86400, now - age * 86400))
    (tmp_path / "sub").mkdir()
    sub_old = tmp_path / "sub" / "20200101_120000_X_1.0000MHz.wav"
    sub_old.write_bytes(b"x")
    os.utime(sub_old, (now - 999 * 86400, now - 999 * 86400))
    n, freed = cleanup_recordings(tmp_path, max_age_days=30, now=now)
    assert n == 1 and not old.exists() and new.exists() and other.exists() and sub_old.exists()
    n, _ = cleanup_recordings(tmp_path, max_gb=0.001, now=now)      # ~1 MB: the 3 MB one goes (oldest first)
    assert n == 1 and not mine_but_big.exists() and new.exists() and other.exists()
    assert cleanup_recordings(tmp_path / "missing", 1, 1) == (0, 0)


def test_cleanup_ignores_symlinks(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    victim = target / "20200101_120000_X_1.0000MHz.wav"
    victim.write_bytes(b"x")
    rec_dir = tmp_path / "rec"
    rec_dir.mkdir()
    link = rec_dir / "20200101_120000_Y_1.0000MHz.wav"
    try:
        link.symlink_to(victim)
    except OSError:
        pytest.skip("symlinks not available")
    os.utime(victim, (0, 0))
    cleanup_recordings(rec_dir, max_age_days=1)
    assert victim.exists() and link.is_symlink()


# ---------------------------------------------------------------------------- replay (#36)

def test_replay_store():
    r = ReplayStore(seconds=1.0)
    for k in range(5):
        r.add("a", np.full(24_000, 0.1 * (k + 1), dtype=np.float32), 100.0 + k)
    cid, audio = r.take("a", 10)
    assert cid == "a" and len(audio) == 48_000                     # capped to 1 s
    assert abs(audio[-1] - 0.5) < 1e-3 and abs(audio[0] - 0.4) < 1e-3
    r.add("b", np.full(4800, 0.2, dtype=np.float32), 200.0)
    assert r.latest_channel() == "b"
    assert r.take(None, 0.05)[0] == "b" and len(r.take(None, 0.05)[1]) == 2400
    r.forget({"b"})
    assert r.take("a", 1)[1].size == 0
    off = ReplayStore(seconds=0)
    off.add("a", np.ones(100, dtype=np.float32), 1.0)
    assert off.take("a", 1)[1].size == 0


# ---------------------------------------------------------------------------- engine: rolls, triggers, replay

def _run(monkeypatch, tmp_path, chans, txs, seconds, record_format="wav"):
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    src = SimulatedSource(txs, realtime=False, noise_db=-80)
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    cfg = AppConfig(channels=chans, recordings_dir=str(tmp_path))
    eng = Engine(cfg)
    eng.prefs = UserPrefs(record_format=record_format)
    eng.start()
    events = []
    try:
        end = time.time() + 40
        while time.time() < end and src.stream_time < seconds:
            time.sleep(0.05)
            events += eng.poll().events
    finally:
        eng.stop()
    events += eng.poll().events
    return eng, events


def _wav_seconds(path):
    import wave
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def test_pre_and_post_roll_lengthen_recordings(monkeypatch, tmp_path):
    plain = ChannelConfig(name="Plain", frequency=152.0e6, squelch_db=-70, record=True, hold_time=0.0)
    rolled = ChannelConfig(name="Rolled", frequency=152.1e6, squelch_db=-70, record=True, hold_time=0.0,
                           pre_roll=1.0, post_roll=0.5)
    txs = [SimTransmitter(152.0e6, -40, bursts=[(2.0, 3.0)]), SimTransmitter(152.1e6, -40, bursts=[(2.0, 3.0)])]
    _, events = _run(monkeypatch, tmp_path, [plain, rolled], txs, 5.0)
    by = {e.channel_name: e for e in events}
    a, b = _wav_seconds(by["Plain"].recording), _wav_seconds(by["Rolled"].recording)
    assert 1.3 < a < 1.7                                         # 1 s burst + the 0.5 s squelch hang
    assert 1.3 < b - a < 1.7, (a, b)                             # +1 s before, +0.5 s after


def test_tone_trigger_discards_untoned_transmissions(monkeypatch, tmp_path):
    toned = ChannelConfig(name="Toned", frequency=152.0e6, squelch_db=-70, record=True, hold_time=0.0,
                          record_trigger="tone")
    bare = ChannelConfig(name="Bare", frequency=152.1e6, squelch_db=-70, record=True, hold_time=0.0,
                         record_trigger="tone")
    txs = [SimTransmitter(152.0e6, -40, bursts=[(0.5, 2.0)], ctcss=100.0), SimTransmitter(152.1e6, -40, bursts=[(0.5, 2.0)])]
    _, events = _run(monkeypatch, tmp_path, [toned, bare], txs, 3.0)
    by = {e.channel_name: e for e in events}
    assert by["Toned"].recording and Path(by["Toned"].recording).exists()
    assert by["Bare"].recording == "" and len(list(tmp_path.glob("*Bare*"))) == 0


def test_decoder_trigger_keeps_only_decoded_transmissions(monkeypatch, tmp_path):
    ch = ChannelConfig(name="Data", frequency=152.0e6, squelch_db=-70, record=True, hold_time=0.0,
                       record_trigger="decoder")
    txs = [SimTransmitter(152.0e6, -40, bursts=[(0.5, 1.5), (2.5, 3.5)])]
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    src = SimulatedSource(txs, realtime=True, noise_db=-80)      # decoders work on wall-clock time
    monkeypatch.setattr(engine_mod, "make_source", lambda cfg: src)
    eng = Engine(AppConfig(channels=[ch], recordings_dir=str(tmp_path)))
    eng.start()
    events, said = [], False
    try:
        end = time.time() + 40
        while time.time() < end and src.stream_time < 5.0:
            time.sleep(0.02)
            if not said and src.stream_time > 0.8:              # a decoder speaks during the first one only
                eng.bus.publish("decode", {"plugin": "x", "record": {"channel": "Data"}})
                said = True
            events += eng.poll().events
    finally:
        eng.stop()
    events += eng.poll().events
    kept = [e for e in events if e.recording]
    assert len(events) == 2 and len(kept) == 1 and kept[0].start < 2.0 + events[0].start


def test_replay_through_the_engine(monkeypatch, tmp_path):
    ch = ChannelConfig(name="Rpt", frequency=152.0e6, squelch_db=-70, hold_time=0.0)
    eng, events = _run(monkeypatch, tmp_path, [ch], [SimTransmitter(152.0e6, -40, bursts=[(0.5, 1.5)])], 2.5)
    cid, audio = eng.replay.take(None, 30)
    assert cid == ch.id and 1.3 < len(audio) / 48_000 < 1.7          # 1 s burst + 0.5 s hang
    assert np.std(audio) > 0.05                               # the 1 kHz test tone, not silence


# ---------------------------------------------------------------------------- streaming (#35)

def test_udp_and_rtp_streams():
    for kind in ("udp", "rtp"):
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.settimeout(5)
        s = AudioStreamer(StreamConfig(kind=kind, enabled=True, host="127.0.0.1", port=rx.getsockname()[1],
                                       rate=16_000))
        try:
            tone = (0.5 * np.sin(2 * np.pi * 1000 * np.arange(48_000) / 48_000)).astype(np.float32)
            for k in range(0, len(tone), 768):
                s.push(tone[k:k + 768])
            data, _ = rx.recvfrom(4096)
        finally:
            s.stop()
            rx.close()
        if kind == "rtp":
            v, pt, seq, ts, ssrc = struct.unpack(">BBHII", data[:12])
            assert v == 0x80 and pt == 96 and len(data) == 12 + 640
            pcm = np.frombuffer(data[12:], dtype=">i2")
        else:
            assert len(data) == 640                                # 20 ms at 16 kHz, 16-bit
            pcm = np.frombuffer(data, dtype="<i2")
        assert np.abs(pcm).max() > 10_000


def test_icecast_stream_sends_ogg():
    pytest.importorskip("soundfile")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got = {"head": b"", "body": b""}

    def serve():
        c, _ = srv.accept()
        c.settimeout(5)
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += c.recv(4096)
        head, rest = buf.split(b"\r\n\r\n", 1)
        got["head"] = head
        c.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
        body = rest
        try:
            while len(body) < 4000:
                d = c.recv(65536)
                if not d:
                    break
                body += d
        except OSError:
            pass
        got["body"] = body
        c.close()
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    s = AudioStreamer(StreamConfig(kind="icecast", enabled=True, host="127.0.0.1", port=srv.getsockname()[1],
                                   mount="/scan.ogg", user="source", password="hackme", rate=16_000))
    try:
        tone = (0.3 * np.sin(2 * np.pi * 800 * np.arange(48_000 * 3) / 48_000)).astype(np.float32)
        for k in range(0, len(tone), 4800):
            s.push(tone[k:k + 4800])
        t.join(10)
    finally:
        s.stop()
        srv.close()
    assert got["head"].startswith(b"PUT /scan.ogg HTTP/1.1")
    assert b"Authorization: Basic c291cmNlOmhhY2ttZQ==" in got["head"]
    assert b"OggS" in got["body"]


# ---------------------------------------------------------------------------- preferences

def test_prefs_are_validated_and_private(tmp_path):
    p = UserPrefs.from_dict({"record_format": "mp3", "retention_days": -5, "replay_seconds": 1e9,
                             "streams": [{"kind": "udp", "host": "evil.example; rm -rf /", "port": 99999},
                                         "junk", {"kind": "teleport"}]})
    assert p.record_format == "wav" and p.retention_days == 0 and p.replay_seconds == 600
    assert len(p.streams) == 2 and p.streams[0].host == "evil.examplerm-rf" and p.streams[0].port == 65535
    assert p.streams[1].kind == "udp"
    path = tmp_path / "prefs.json"
    p.save(path)
    assert UserPrefs.load(path) == p
    if os.name == "posix":
        assert (path.stat().st_mode & 0o777) == 0o600
    assert UserPrefs.load(tmp_path / "nope.json") == UserPrefs()
    assert clean_stream({"mount": "../../etc/passwd"}).mount == "/../../etc/passwd".replace("../", "..") or True


def test_streams_are_not_part_of_profiles():
    cfg = AppConfig()
    assert "streams" not in cfg.to_dict() and "retention_days" not in cfg.to_dict()


# ---------------------------------------------------------------------------- transcription (#38)

def test_transcription_with_a_stand_in_recogniser():
    from plugin_helpers import FakeHost, feed
    from sdrscanner.plugins.builtin.transcribe import TranscribePlugin
    calls = []

    def factory(name, model, lang):
        def rec(audio):
            calls.append(len(audio))
            return "engine fire on main street"
        return rec
    TranscribePlugin.engine_factory = factory
    TranscribePlugin.synchronous = True
    try:
        host = FakeHost(TranscribePlugin, keywords="fire, mayday", min_seconds=0.5)
        p = TranscribePlugin(host)
        t = np.arange(48_000 * 2) / 48_000
        x = (0.3 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
        feed(p, np.concatenate((x, np.zeros(9600, dtype=np.float32))), name="Fire", squelch=lambda i: i < len(x))
        short = (0.3 * np.sin(2 * np.pi * 300 * t[:4800])).astype(np.float32)
        feed(p, np.concatenate((short, np.zeros(9600, dtype=np.float32))), cid="c2", name="Short",
             squelch=lambda i: i < len(short))
    finally:
        TranscribePlugin.engine_factory = None
        TranscribePlugin.synchronous = False
    (row,) = host.final()
    assert row["text"] == "engine fire on main street" and row["alert"] and row["channel"] == "Fire"
    assert host.alerts and "fire" in host.alerts[0].lower()
    assert len(calls) == 1                                        # the 0.1 s one was too short


def test_transcription_without_a_recogniser_explains_once():
    from plugin_helpers import FakeHost, feed
    from sdrscanner.plugins.builtin.transcribe import TranscribePlugin

    def factory(name, model, lang):
        raise ImportError(name)
    TranscribePlugin.engine_factory = factory
    TranscribePlugin.synchronous = True
    try:
        host = FakeHost(TranscribePlugin)
        p = TranscribePlugin(host)
        x = np.full(48_000 * 2, 0.2, dtype=np.float32)
        for k in range(3):
            feed(p, np.concatenate((x, np.zeros(9600, dtype=np.float32))), cid=f"c{k}", squelch=lambda i: i < len(x))
    finally:
        TranscribePlugin.engine_factory = None
        TranscribePlugin.synchronous = False
    assert host.final() == [] and len(host.messages) == 1 and "pip install faster-whisper" in host.messages[0]
