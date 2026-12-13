"""Instant replay (#36): the last minute or so of what each channel let through.

Only audio that was actually heard is kept (silence between transmissions isn't),
as 16-bit samples, so a minute of replay costs a few MB per busy channel. A
global budget evicts the oldest audio first.
"""

from __future__ import annotations

import threading
from collections import deque
from typing import Optional

import numpy as np

RATE = 48_000
BUDGET_BYTES = 64 * 1024 * 1024


class ReplayStore:
    def __init__(self, seconds: float = 60.0):
        self.seconds = float(seconds)
        self._ch: dict[str, deque] = {}          # channel id -> deque[(time of the block's end, int16 samples)]
        self._n: dict[str, int] = {}
        self._lock = threading.Lock()
        self._bytes = 0

    def add(self, cid: str, audio: np.ndarray, t_end: float) -> None:
        if self.seconds <= 0 or not len(audio):
            return
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        cap = int(self.seconds * RATE)
        with self._lock:
            q = self._ch.setdefault(cid, deque())
            q.append((t_end, pcm))
            self._n[cid] = self._n.get(cid, 0) + len(pcm)
            self._bytes += pcm.nbytes
            while self._n[cid] > cap and q:
                _, old = q.popleft()
                self._n[cid] -= len(old)
                self._bytes -= old.nbytes
            while self._bytes > BUDGET_BYTES:
                oldest = min((k for k in self._ch if self._ch[k]), key=lambda k: self._ch[k][0][0], default=None)
                if oldest is None:
                    break
                _, old = self._ch[oldest].popleft()
                self._n[oldest] -= len(old)
                self._bytes -= old.nbytes

    def latest_channel(self) -> Optional[str]:
        with self._lock:
            live = [(q[-1][0], k) for k, q in self._ch.items() if q]
        return max(live)[1] if live else None

    def take(self, cid: Optional[str], seconds: float) -> tuple[Optional[str], np.ndarray]:
        """(channel, float32 audio): the last `seconds` heard on a channel (None = the latest active one)."""
        cid = cid or self.latest_channel()
        if cid is None:
            return None, np.zeros(0, dtype=np.float32)
        want = int(max(0.0, seconds) * RATE)
        with self._lock:
            parts = list(self._ch.get(cid, ()))
        out, got = [], 0
        for _, pcm in reversed(parts):
            out.append(pcm)
            got += len(pcm)
            if got >= want:
                break
        if not out:
            return cid, np.zeros(0, dtype=np.float32)
        a = np.concatenate(out[::-1])[-want:] if want else np.concatenate(out[::-1])
        return cid, (a.astype(np.float32) / 32767.0)

    def forget(self, keep: set[str]) -> None:
        with self._lock:
            for k in [k for k in self._ch if k not in keep]:
                for _, pcm in self._ch.pop(k):
                    self._bytes -= pcm.nbytes
                self._n.pop(k, None)

    @property
    def nbytes(self) -> int:
        return self._bytes
