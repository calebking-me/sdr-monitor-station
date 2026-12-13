"""Alerts out (#46): send selected events to MQTT, a webhook, Telegram or e-mail.

Configured in the per-user preferences (`UserPrefs.alerts`), never in profiles,
and off until the user adds a target. What is sent: plugin alerts (keyword hits,
emergency flags...), decoder records containing one of the user's keywords, and
activity on the channels they picked. Sending happens on one worker thread with
a per-target rate limit, so a busy channel can't flood a phone or a server.

Transport rules: webhooks need https (plain http only to this machine or a
private LAN address, e.g. Home Assistant); e-mail uses TLS (SSL on 465,
STARTTLS otherwise) except to this machine; MQTT may use TLS.
"""

from __future__ import annotations

import ipaddress
import json
import queue
import smtplib
import socket
import ssl
import struct
import threading
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from email.message import EmailMessage
from typing import Any, Callable, Optional
from urllib.parse import quote, urlsplit

TARGET_KINDS = ("webhook", "mqtt", "telegram", "email")
MAX_TARGETS = 8
MAX_KEYWORDS = 50
MAX_TEXT = 1000
TIMEOUT = 10.0
USER_AGENT = "SDRScanner-alerts"


def _s(d: dict, key: str, default: str = "", n: int = 200) -> str:
    v = d.get(key, default)
    v = v if isinstance(v, str) else default
    return "".join(c for c in v if c.isprintable())[:n]


def _port(d: dict, key: str, default: int) -> int:
    try:
        p = int(d.get(key, default))
        return p if 1 <= p <= 65535 else default
    except (TypeError, ValueError):
        return default


@dataclass
class Target:
    kind: str = "webhook"
    enabled: bool = True
    name: str = ""
    url: str = ""                 # webhook
    host: str = ""                # mqtt / email server
    port: int = 0
    tls: bool = True              # mqtt (email always uses TLS unless local)
    topic: str = "sdrscanner/alerts"
    user: str = ""
    password: str = ""
    token: str = ""               # telegram bot token
    chat_id: str = ""             # telegram
    sender: str = ""              # email from
    to: str = ""                  # email to (comma separated)

    @classmethod
    def from_dict(cls, d: Any) -> Optional["Target"]:
        if not isinstance(d, dict) or d.get("kind") not in TARGET_KINDS:
            return None
        t = cls(kind=d["kind"])
        t.enabled = d.get("enabled", True) is not False
        t.name = _s(d, "name", "", 40)
        t.url = _s(d, "url", "", 500)
        t.host = "".join(c for c in _s(d, "host", "", 253) if c.isalnum() or c in ".-:[]")
        t.port = _port(d, "port", {"mqtt": 8883 if d.get("tls", True) else 1883, "email": 587}.get(t.kind, 0))
        t.tls = d.get("tls", True) is not False
        t.topic = "".join(c for c in _s(d, "topic", t.topic, 200) if c not in "+#\x00") or "sdrscanner/alerts"
        t.user = _s(d, "user", "", 100)
        t.password = _s(d, "password", "", 200)
        t.token = "".join(c for c in _s(d, "token", "", 100) if c.isalnum() or c in ":_-")
        t.chat_id = "".join(c for c in _s(d, "chat_id", "", 40) if c.isalnum() or c in "-_@")
        t.sender = _s(d, "sender", "", 200)
        t.to = _s(d, "to", "", 500)
        return t

    def problem(self) -> Optional[str]:
        """Why this target can't be used as configured (None if fine)."""
        if self.kind == "webhook":
            u = urlsplit(self.url)
            if u.scheme == "https" and u.hostname:
                return None
            if u.scheme == "http" and u.hostname and _private(u.hostname):
                return None
            return "webhooks need an https:// address (http:// only on this machine or the local network)"
        if self.kind == "mqtt":
            return None if self.host else "MQTT needs a broker address"
        if self.kind == "telegram":
            return None if self.token and self.chat_id else "Telegram needs a bot token and a chat id"
        if self.kind == "email":
            if not (self.host and self.sender and self.to):
                return "e-mail needs a server, a sender and a recipient"
            return None
        return "unknown kind"


def _private(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        a = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return host.lower().endswith((".local", ".lan", ".home.arpa"))
    return a.is_loopback or a.is_private or a.is_link_local


@dataclass
class AlertSettings:
    enabled: bool = False
    send_alerts: bool = True                 # plugin alerts
    keywords: list[str] = field(default_factory=list)       # decoder records containing any of these
    channels: list[str] = field(default_factory=list)       # activity on these channel ids
    min_interval_s: float = 10.0             # per target
    targets: list[Target] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: Any) -> "AlertSettings":
        s = cls()
        if not isinstance(d, dict):
            return s
        s.enabled = d.get("enabled") is True
        s.send_alerts = d.get("send_alerts", True) is not False
        kw = d.get("keywords", [])
        s.keywords = [k.strip()[:60] for k in kw if isinstance(k, str) and k.strip()][:MAX_KEYWORDS] \
            if isinstance(kw, list) else []
        ch = d.get("channels", [])
        s.channels = [c[:32] for c in ch if isinstance(c, str)][:256] if isinstance(ch, list) else []
        try:
            s.min_interval_s = min(3600.0, max(1.0, float(d.get("min_interval_s", 10.0))))
        except (TypeError, ValueError):
            pass
        tg = d.get("targets", [])
        s.targets = [t for t in (Target.from_dict(x) for x in (tg if isinstance(tg, list) else [])[:MAX_TARGETS])
                     if t is not None]
        return s

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- what to send
def message_for(settings: AlertSettings, topic: str, p: dict) -> Optional[dict]:
    """The alert to send for a bus event, or None. {'title', 'text', 'event'}"""
    if topic == "alert" and settings.send_alerts:
        return {"title": f"{p.get('source', 'Alert')}", "text": str(p.get("text", ""))[:MAX_TEXT], "event": p}
    if topic == "decode" and settings.keywords:
        flat = json.dumps(p.get("record", {}), default=str)
        low = flat.lower()
        for kw in settings.keywords:
            if kw.lower() in low:
                return {"title": f"{p.get('plugin_name') or p.get('plugin')}: '{kw}'", "text": flat[:MAX_TEXT],
                        "event": p}
    if topic == "activity" and p.get("channel_id") in settings.channels:
        return {"title": f"Activity on {p.get('name')}",
                "text": f"{p.get('name')} ({(p.get('frequency') or 0) / 1e6:.4f} MHz) active for "
                        f"{p.get('duration', 0):.1f} s", "event": p}
    return None


# --------------------------------------------------------------------------- transports
def send_webhook(t: Target, msg: dict) -> None:
    body = json.dumps({"title": msg["title"], "text": msg["text"], "event": msg["event"]}, default=str).encode()
    req = urllib.request.Request(t.url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with _opener().open(req, timeout=TIMEOUT) as r:
        r.read(1024)


def send_telegram(t: Target, msg: dict) -> None:
    url = f"https://api.telegram.org/bot{quote(t.token, safe=':')}/sendMessage"
    body = json.dumps({"chat_id": t.chat_id, "text": f"{msg['title']}\n{msg['text']}"[:4000],
                       "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with _opener().open(req, timeout=TIMEOUT) as r:
        r.read(1024)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):           # never follow a redirect to somewhere else
        return None


def _opener():
    return urllib.request.build_opener(_NoRedirect())


def send_email(t: Target, msg: dict) -> None:
    m = EmailMessage()
    m["Subject"] = msg["title"][:150]
    m["From"] = t.sender
    m["To"] = t.to
    m.set_content(msg["text"])
    ctx = ssl.create_default_context()
    local = _private(t.host) and t.host.lower() in ("localhost", "127.0.0.1", "::1")
    if t.port == 465:
        server = smtplib.SMTP_SSL(t.host, t.port, timeout=TIMEOUT, context=ctx)
    else:
        server = smtplib.SMTP(t.host, t.port, timeout=TIMEOUT)
    try:
        if t.port != 465:
            server.ehlo()
            if server.has_extn("starttls"):
                server.starttls(context=ctx)
                server.ehlo()
            elif not local:
                raise OSError("the mail server does not offer STARTTLS; refusing to send the password in clear")
        if t.user:
            server.login(t.user, t.password)
        server.send_message(m)
    finally:
        try:
            server.quit()
        except (OSError, smtplib.SMTPException):
            pass


def _mqtt_str(s: str) -> bytes:
    b = s.encode("utf-8")[:65535]
    return struct.pack("!H", len(b)) + b


def _mqtt_len(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def mqtt_packets(t: Target, payload: bytes, client_id: str) -> tuple[bytes, bytes, bytes]:
    """CONNECT, PUBLISH (QoS 0) and DISCONNECT packets for MQTT 3.1.1."""
    flags = 0x02                                    # clean session
    tail = _mqtt_str(client_id)
    if t.user:
        flags |= 0x80
        tail += _mqtt_str(t.user)
        if t.password:
            flags |= 0x40
            tail += _mqtt_str(t.password)
    var = _mqtt_str("MQTT") + bytes([4, flags]) + struct.pack("!H", 30)
    connect = bytes([0x10]) + _mqtt_len(len(var) + len(tail)) + var + tail
    body = _mqtt_str(t.topic) + payload
    publish = bytes([0x30]) + _mqtt_len(len(body)) + body
    return connect, publish, b"\xe0\x00"


def send_mqtt(t: Target, msg: dict) -> None:
    payload = json.dumps({"title": msg["title"], "text": msg["text"], "event": msg["event"]}, default=str).encode()
    connect, publish, disconnect = mqtt_packets(t, payload, f"sdrscanner-{int(time.time()) % 100000}")
    raw = socket.create_connection((t.host, t.port), timeout=TIMEOUT)
    sock = ssl.create_default_context().wrap_socket(raw, server_hostname=t.host) if t.tls else raw
    try:
        sock.sendall(connect)
        ack = sock.recv(4)
        if len(ack) < 4 or ack[0] != 0x20 or ack[3] != 0:
            raise OSError(f"MQTT broker refused the connection (code {ack[3] if len(ack) == 4 else '?'})")
        sock.sendall(publish)
        sock.sendall(disconnect)
    finally:
        sock.close()


SENDERS: dict[str, Callable[[Target, dict], None]] = {
    "webhook": send_webhook, "telegram": send_telegram, "email": send_email, "mqtt": send_mqtt}


# --------------------------------------------------------------------------- the service
class Notifier:
    """Subscribes to the bus and sends matching events to the configured targets."""

    def __init__(self, report: Callable[[str], None] = lambda text: None, senders: Optional[dict] = None):
        self.settings = AlertSettings()
        self.report = report
        self.senders = senders or SENDERS
        self._q: queue.Queue = queue.Queue(maxsize=200)
        self._sub = None
        self._threads: list[threading.Thread] = []
        self._last: dict[int, float] = {}
        self.sent = 0
        self.skipped = 0
        self.failed = 0

    def configure(self, raw: Any) -> list[str]:
        """Apply prefs.alerts; returns problems with the targets (shown to the user)."""
        self.settings = AlertSettings.from_dict(raw)
        return [f"{t.name or t.kind}: {p}" for t in self.settings.targets if (p := t.problem())]

    def attach(self, bus) -> None:
        if self._sub is not None:
            return
        self._sub = bus.subscribe(["alert", "decode", "activity"], maxlen=1000)
        self._threads = [threading.Thread(target=self._match_loop, name="alerts-match", daemon=True),
                         threading.Thread(target=self._send_loop, name="alerts-send", daemon=True)]
        for th in self._threads:
            th.start()

    def close(self) -> None:
        if self._sub is not None:
            self._sub.close()
            self._sub = None
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass

    def _match_loop(self) -> None:
        sub = self._sub
        while sub is not None and not sub.closed:
            ev = sub.get(timeout=0.5)
            if ev is None or not self.settings.enabled:
                continue
            msg = message_for(self.settings, *ev)
            if msg is None:
                continue
            try:
                self._q.put_nowait(msg)
            except queue.Full:
                self.skipped += 1

    def _send_loop(self) -> None:
        while True:
            msg = self._q.get()
            if msg is None:
                return
            self.deliver(msg)

    def deliver(self, msg: dict) -> None:
        now = time.monotonic()
        for i, t in enumerate(self.settings.targets):
            if not t.enabled or t.problem():
                continue
            if now - self._last.get(i, -1e9) < self.settings.min_interval_s:
                self.skipped += 1
                continue
            self._last[i] = now
            try:
                self.senders[t.kind](t, msg)
                self.sent += 1
            except Exception as e:                   # network trouble must never stop the program
                self.failed += 1
                self.report(f"Alert to {t.name or t.kind} failed: {type(e).__name__}: {str(e)[:150]}")

    def test(self, index: int) -> Optional[str]:
        """Send a test message to target `index` now; returns an error text or None."""
        try:
            t = self.settings.targets[index]
        except IndexError:
            return "no such target"
        if (p := t.problem()):
            return p
        try:
            self.senders[t.kind](t, {"title": "SDR Scanner test", "text": "Alerts are working.",
                                     "event": {"topic": "test", "time": time.time()}})
        except Exception as e:
            return f"{type(e).__name__}: {str(e)[:200]}"
        return None
