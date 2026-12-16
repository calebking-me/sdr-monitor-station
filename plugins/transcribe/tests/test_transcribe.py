"""Speech-to-text: with a stand-in recogniser, and without any recogniser installed."""

from __future__ import annotations

import numpy as np

from sdrscanner.plugins.testing import FakeHost, feed
from transcribe import TranscribePlugin


def test_transcription_with_a_stand_in_recogniser():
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
