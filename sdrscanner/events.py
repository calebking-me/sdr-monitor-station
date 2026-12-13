"""A small publish/subscribe bus for things that happen while receiving.

The engine and the plugin manager publish; loggers, the metrics endpoint, the
web API and "service" plugins subscribe. Publishing never blocks: every
subscription has its own bounded queue, and when a slow subscriber's queue is
full its oldest events are dropped (and counted).

Topics:
    activity   a transmission ended: an ActivityEvent-like dict
    open       a transmission started: {"channel_id", "name", "frequency", "time"}
    decode     a plugin published a record: {"plugin", "plugin_name", "record"}
    alert      a plugin or channel alert: {"source", "text", "time"}
    position   a decoder reported a position: {"plugin", "id", "lat", "lon", ...}
    message    a line for the Messages tab: {"text"}
    status     periodic receiver status: {"running", "center", "sample_rate", "channels": {...}}
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Iterable, Optional

TOPICS = ("activity", "open", "decode", "alert", "position", "message", "status")
DEFAULT_QUEUE = 2000


class Subscription:
    def __init__(self, bus: "EventBus", topics: Optional[Iterable[str]], maxlen: int):
        self.bus = bus
        self.topics = set(topics) if topics else None        # None = everything
        self._q: deque[tuple[str, dict]] = deque(maxlen=maxlen)
        self._cv = threading.Condition()
        self.dropped = 0
        self.closed = False

    def wants(self, topic: str) -> bool:
        return self.topics is None or topic in self.topics

    def _put(self, topic: str, payload: dict) -> None:
        with self._cv:
            if len(self._q) == self._q.maxlen:
                self.dropped += 1
            self._q.append((topic, payload))
            self._cv.notify()

    def get(self, timeout: Optional[float] = None) -> Optional[tuple[str, dict]]:
        """The next event, waiting up to `timeout` seconds (None = forever); None if there was none."""
        with self._cv:
            if not self._q and not self.closed:
                self._cv.wait(timeout)
            return self._q.popleft() if self._q else None

    def drain(self) -> list[tuple[str, dict]]:
        with self._cv:
            out = list(self._q)
            self._q.clear()
            return out

    def close(self) -> None:
        self.bus.unsubscribe(self)
        with self._cv:
            self.closed = True
            self._cv.notify_all()


class EventBus:
    def __init__(self):
        self._subs: list[Subscription] = []
        self._lock = threading.Lock()
        self.published = 0

    def subscribe(self, topics: Optional[Iterable[str]] = None, maxlen: int = DEFAULT_QUEUE) -> Subscription:
        sub = Subscription(self, topics, maxlen)
        with self._lock:
            self._subs.append(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        """Deliver to every interested subscriber (any thread; never blocks)."""
        if "time" not in payload:
            payload = dict(payload, time=time.time())
        self.published += 1
        with self._lock:
            subs = list(self._subs)
        for s in subs:
            if s.wants(topic):
                s._put(topic, payload)

    @property
    def subscribers(self) -> int:
        with self._lock:
            return len(self._subs)
