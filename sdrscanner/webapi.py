"""REST + WebSocket remote control and a small web UI (#44, #45), plus /metrics (#42).

Standard library only. Off by default and configured in the per-user
preferences, never in profiles. When it runs:

* it listens on 127.0.0.1 unless the user explicitly allows other machines;
* every API call needs the access token (``Authorization: Bearer <token>``, or
  ``?token=`` for the WebSocket, which browsers can't give headers);
* the Host header must name this machine while bound to loopback (this stops
  DNS-rebinding pages from reaching it), and a cross-origin Origin is refused;
* bodies are small JSON, controls are checked against a fixed list, repeated
  bad tokens from one address are refused for a minute.

The host (the GUI window or headless mode) supplies a backend:
``snapshot() -> {"status": {...}, "channels": [...]}``, ``positions() -> [...]``
and ``submit(action, args)``, which queues a validated control for its own thread.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import math
import secrets
import select
import socket
import struct
import threading
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

MAX_BODY = 64 * 1024
MAX_WS_CLIENTS = 8
MAX_WS_FRAME = 64 * 1024
FAIL_LIMIT = 10                    # bad tokens per address per minute
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
CONTROL_ACTIONS = ("start", "stop", "channel", "listen", "stop_listen", "scan_step", "scan_hold", "replay",
                   "mute_all")


@dataclass
class ApiSettings:
    enabled: bool = False
    port: int = 8765
    allow_remote: bool = False       # listen on all interfaces instead of 127.0.0.1
    token: str = ""
    metrics_public: bool = False     # serve /metrics without the token (for a local Prometheus)

    @classmethod
    def from_dict(cls, d: Any) -> "ApiSettings":
        s = cls()
        if not isinstance(d, dict):
            return s
        s.enabled = d.get("enabled") is True
        s.allow_remote = d.get("allow_remote") is True
        s.metrics_public = d.get("metrics_public") is True
        try:
            port = int(d.get("port", s.port))
            s.port = port if 1024 <= port <= 65535 else 8765
        except (TypeError, ValueError):
            pass
        tok = d.get("token", "")
        s.token = tok if isinstance(tok, str) and 16 <= len(tok) <= 128 and tok.isascii() and tok.isprintable() \
            and " " not in tok else ""
        return s

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def host(self) -> str:
        return "0.0.0.0" if self.allow_remote else "127.0.0.1"


def new_token() -> str:
    return secrets.token_urlsafe(24)


def validate_control(body: Any) -> tuple[str, dict]:
    """Check a control request; returns (action, clean args) or raises ValueError."""
    if not isinstance(body, dict):
        raise ValueError("expected a JSON object")
    action = body.get("action")
    if action not in CONTROL_ACTIONS:
        raise ValueError(f"unknown action; one of {', '.join(CONTROL_ACTIONS)}")
    args: dict = {}
    if action in ("channel", "replay"):
        cid = body.get("id")
        if not isinstance(cid, str) or not 0 < len(cid) <= 32:
            raise ValueError("'id' (channel id) is required")
        args["id"] = cid
        if action == "channel":
            for key in ("enabled", "mute", "lockout", "solo", "record"):
                if key in body:
                    if not isinstance(body[key], bool):
                        raise ValueError(f"'{key}' must be true or false")
                    args[key] = body[key]
            if "volume" in body:
                v = body["volume"]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    raise ValueError("'volume' must be a number")
                args["volume"] = min(2.0, max(0.0, float(v)))
            if len(args) == 1:
                raise ValueError("nothing to change")
        else:
            args["seconds"] = _num(body.get("seconds", 30), 1, 600)
    elif action == "listen":
        args["frequency"] = _num(body.get("frequency"), 100e3, 6e9)
        mode = body.get("mode")
        if mode is not None:
            if mode not in ("FM", "AM", "USB", "LSB"):
                raise ValueError("'mode' must be FM, AM, USB or LSB")
            args["mode"] = mode
    elif action == "scan_step":
        args["step"] = -1 if body.get("step") == -1 else 1
    elif action in ("scan_hold", "mute_all"):
        if not isinstance(body.get("on"), bool):
            raise ValueError("'on' must be true or false")
        args["on"] = body["on"]
    return action, args


def _num(v, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"expected a number from {lo:g} to {hi:g}")
    return float(v)


# --------------------------------------------------------------------------- WebSocket framing
def ws_accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")


def ws_frame(payload: bytes, opcode: int = 1) -> bytes:
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + payload


def _recv_exact(sock, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            raise ConnectionError("closed")
        buf += part
    return buf


def ws_read_frame(sock) -> tuple[int, bytes]:
    """Read one client frame (must be masked; at most MAX_WS_FRAME). Returns (opcode, payload)."""
    b0, b1 = _recv_exact(sock, 2)
    opcode, masked, n = b0 & 0x0F, b1 & 0x80, b1 & 0x7F
    if not masked:
        raise ConnectionError("unmasked client frame")
    if n == 126:
        n = struct.unpack("!H", _recv_exact(sock, 2))[0]
    elif n == 127:
        n = struct.unpack("!Q", _recv_exact(sock, 8))[0]
    if n > MAX_WS_FRAME:
        raise ConnectionError("frame too large")
    mask = _recv_exact(sock, 4)
    data = bytearray(_recv_exact(sock, n))
    for i in range(n):
        data[i] ^= mask[i & 3]
    return opcode, bytes(data)


# --------------------------------------------------------------------------- server
class WebApi:
    def __init__(self, settings: ApiSettings, backend, bus=None, datalog=None, metrics=None):
        if not settings.token:
            raise ValueError("an access token is required")
        self.settings = settings
        self.backend = backend
        self.bus = bus
        self.datalog = datalog
        self.metrics = metrics
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._fails: dict[str, list[float]] = {}
        self._fails_lock = threading.Lock()
        self._ws_lock = threading.Lock()
        self.ws_clients = 0
        self.stopping = False

    @property
    def port(self) -> int:
        return self._server.server_address[1] if self._server else 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self) -> None:
        api = self

        class Handler(_Handler):
            pass
        Handler.api = api
        self.stopping = False
        self._server = _Server((self.settings.host, self.settings.port), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.25},
                                        name="webapi", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.stopping = True
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None

    # ---------------------------------------------------------------- auth helpers
    def blocked(self, addr: str) -> bool:
        now = time.time()
        with self._fails_lock:
            hits = [t for t in self._fails.get(addr, []) if now - t < 60]
            self._fails[addr] = hits
            return len(hits) >= FAIL_LIMIT

    def failed(self, addr: str) -> None:
        with self._fails_lock:
            self._fails.setdefault(addr, []).append(time.time())
            if len(self._fails) > 10_000:
                self._fails.clear()

    def token_ok(self, given: Optional[str]) -> bool:
        return bool(given) and hmac.compare_digest(given.encode("utf-8", "replace"),
                                                   self.settings.token.encode("utf-8"))


class _Server(ThreadingHTTPServer):
    """At most MAX_CONNECTIONS requests at once; more are closed straight away."""
    daemon_threads = True
    MAX_CONNECTIONS = 32

    def __init__(self, *a, **k):
        self._slots = threading.BoundedSemaphore(self.MAX_CONNECTIONS)
        super().__init__(*a, **k)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def _is_local_host(host: str) -> bool:
    host = host.strip().lower()
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else host
    elif host.count(":") == 1:
        host = host.split(":")[0]
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _Handler(BaseHTTPRequestHandler):
    api: WebApi
    server_version = "SDRScanner"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30                                      # idle / slow clients are dropped

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionError, TimeoutError, OSError):
            pass

    def log_message(self, fmt, *args) -> None:        # no access log (it would contain tokens in URLs)
        pass

    # ---------------------------------------------------------------- plumbing
    def _send(self, code: int, body: bytes, ctype: str = "application/json", extra: Optional[dict] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self' ws: wss:; "
                                                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, default=_json_default).encode("utf-8"))

    def _error(self, code: int, text: str) -> None:
        self._json(code, {"error": text})

    def _checks(self, need_token: bool = True) -> bool:
        api = self.api
        addr = self.client_address[0]
        if not api.settings.allow_remote and not _is_local_host(self.headers.get("Host", "")):
            self._error(421, "wrong host")
            return False
        origin = self.headers.get("Origin")
        if origin:
            o = urlsplit(origin)
            if o.netloc.lower() != self.headers.get("Host", "").lower():
                self._error(403, "cross-origin requests are not allowed")
                return False
        if not need_token:
            return True
        if api.blocked(addr):
            self._error(429, "too many failed attempts; try again in a minute")
            return False
        auth = self.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        if token is None and urlsplit(self.path).path == "/api/events":
            # Only the WebSocket may carry the token in its URL (browsers can't give it headers);
            # elsewhere it would end up in browser history and proxy logs.
            token = (parse_qs(urlsplit(self.path).query).get("token") or [None])[0]
        if not api.token_ok(token):
            api.failed(addr)
            self._error(401, "missing or wrong access token")
            return False
        return True

    def _query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}

    def _limit(self, q: dict, default: int = 100) -> int:
        try:
            return max(1, min(int(q.get("limit", default)), 1000))
        except ValueError:
            return default

    # ---------------------------------------------------------------- routes
    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        api = self.api
        path = urlsplit(self.path).path
        try:
            if path in ("/", "/index.html"):
                if self._checks(need_token=False):
                    self._send(200, WEB_UI.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/app.js":
                if self._checks(need_token=False):
                    self._send(200, WEB_JS.encode("utf-8"), "text/javascript; charset=utf-8")
                return
            if path == "/metrics":
                if not self._checks(need_token=not api.settings.metrics_public):
                    return
                text = api.metrics.render() if api.metrics else ""
                self._send(200, text.encode("utf-8"), "text/plain; version=0.0.4; charset=utf-8")
                return
            if not self._checks():
                return
            q = self._query()
            if path == "/api/status":
                self._json(200, api.backend.snapshot().get("status", {}))
            elif path == "/api/channels":
                self._json(200, api.backend.snapshot().get("channels", []))
            elif path == "/api/positions":
                self._json(200, api.backend.positions())
            elif path == "/api/activity":
                self._json(200, api.datalog.recent_activity(self._limit(q)) if api.datalog else [])
            elif path == "/api/decodes":
                plugin = q.get("plugin") or None
                self._json(200, api.datalog.recent_decodes(plugin, self._limit(q)) if api.datalog else [])
            elif path == "/api/stats":
                if api.datalog is None:
                    self._json(200, {})
                    return
                since = time.time() - 86400
                self._json(200, {"channels": api.datalog.per_channel(since),
                                 "talkgroups": api.datalog.per_talkgroup(since)})
            elif path == "/api/events":
                self._websocket()
            else:
                self._error(404, "not found")
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception:
            self._error(500, "internal error")

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if not self._checks():
            return
        if path != "/api/control":
            self._error(404, "not found")
            return
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._error(415, "send application/json")
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = -1
        if not 0 < n <= MAX_BODY:
            self._error(413, "body missing or too large")
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            action, args = validate_control(body)
        except (ValueError, UnicodeDecodeError) as e:
            self._error(400, str(e)[:200])
            return
        try:
            result = self.api.backend.submit(action, args)
        except ValueError as e:
            self._error(400, str(e)[:200])
            return
        self._json(200, {"ok": True, **(result or {})})

    # ---------------------------------------------------------------- WebSocket
    def _websocket(self) -> None:
        api = self.api
        key = self.headers.get("Sec-WebSocket-Key", "")
        if self.headers.get("Upgrade", "").lower() != "websocket" or not key:
            self._error(400, "WebSocket upgrade expected")
            return
        if api.bus is None:
            self._error(503, "no event source")
            return
        with api._ws_lock:
            if api.ws_clients >= MAX_WS_CLIENTS:
                self._error(503, "too many connections")
                return
            api.ws_clients += 1
        sub = api.bus.subscribe(["activity", "open", "decode", "alert", "position", "message", "status"],
                                maxlen=2000)
        try:
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", ws_accept_key(key))
            self.end_headers()
            self.wfile.flush()
            sock = self.connection
            while not api.stopping:
                ev = sub.get(timeout=0.25)
                batch = ([ev] if ev else []) + sub.drain()
                for topic, payload in batch:
                    msg = json.dumps({"topic": topic, **payload}, default=_json_default)
                    sock.sendall(ws_frame(msg.encode("utf-8")))
                r, _, _ = select.select([sock], [], [], 0)
                if r:
                    opcode, data = ws_read_frame(sock)
                    if opcode == 8:
                        sock.sendall(ws_frame(b"", 8))
                        break
                    if opcode == 9:
                        sock.sendall(ws_frame(data[:125], 10))
        except (OSError, ConnectionError, ValueError):
            pass
        finally:
            sub.close()
            api.bus.unsubscribe(sub)
            with api._ws_lock:
                api.ws_clients -= 1
            self.close_connection = True


def _json_default(o):
    if isinstance(o, (set, tuple)):
        return list(o)
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, float) and not math.isfinite(o):
        return None
    return str(o)


# --------------------------------------------------------------------------- the web page
WEB_UI = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SDR Scanner</title>
<style>
:root{--bg:#101418;--fg:#e6e6e6;--mut:#8a949e;--acc:#3fa7ff;--on:#3ecf6e;--line:#26303a}
@media (prefers-color-scheme: light){:root{--bg:#f6f7f9;--fg:#15191d;--mut:#5c6670;--acc:#0a66c2;--on:#1b8a42;
--line:#d7dce1}}
body{margin:0;background:var(--bg);color:var(--fg);font:14px system-ui,sans-serif}
header{display:flex;gap:12px;align-items:center;padding:10px 16px;border-bottom:1px solid var(--line);flex-wrap:wrap}
h1{font-size:16px;margin:0 auto 0 0}
main{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:16px;padding:16px}
@media (max-width:800px){main{grid-template-columns:1fr}}
table{width:100%;border-collapse:collapse}td,th{padding:4px 6px;border-bottom:1px solid var(--line);text-align:left}
th{color:var(--mut);font-weight:500}.open{color:var(--on);font-weight:600}
button,input{font:inherit;padding:4px 10px;border-radius:6px;border:1px solid var(--line);background:transparent;color:var(--fg)}
button:hover{border-color:var(--acc)}#log{height:60vh;overflow:auto;font:12px ui-monospace,monospace;white-space:pre-wrap}
.mut{color:var(--mut)}
</style></head><body>
<header><h1>SDR Scanner</h1><span id="state" class="mut">not connected</span>
<button id="run">Start / stop</button><input id="tok" type="password" placeholder="access token" size="28">
<button id="go">Connect</button></header>
<main><section><table><thead><tr><th>Channel</th><th>MHz</th><th>Level</th><th>State</th><th>On</th>
<th>Mute</th></tr></thead><tbody id="ch"></tbody></table></section>
<section><h2 class="mut" style="font-size:13px">Live events</h2><div id="log"></div></section></main>
<script src="app.js"></script></body></html>
"""

WEB_JS = r"""'use strict';
let token = '';
try { token = sessionStorage.getItem('sdr-token') || ''; } catch (e) {}
const $ = (id) => document.getElementById(id);
const text = (s) => document.createTextNode(s == null ? '' : String(s));
async function api(path, body) {
  const opt = {headers: {'Authorization': 'Bearer ' + token}};
  if (body) { opt.method = 'POST'; opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  if (!r.ok) throw new Error((await r.json()).error || r.status);
  return r.json();
}
function cell(tr, v, cls) { const td = document.createElement('td'); td.appendChild(text(v)); if (cls) td.className = cls; tr.appendChild(td); return td; }
function toggle(tr, ch, key) {
  const td = document.createElement('td'); const b = document.createElement('input'); b.type = 'checkbox';
  b.checked = !!ch[key]; b.onchange = () => api('/api/control', {action: 'channel', id: ch.id, [key]: b.checked}).catch(show);
  td.appendChild(b); tr.appendChild(td);
}
async function refresh() {
  try {
    const st = await api('/api/status'); const chs = await api('/api/channels');
    $('state').textContent = st.running ? 'receiving ' + (st.center_hz / 1e6).toFixed(3) + ' MHz' : 'stopped';
    const body = $('ch'); body.replaceChildren();
    for (const c of chs) {
      const tr = document.createElement('tr');
      cell(tr, c.name); cell(tr, (c.frequency / 1e6).toFixed(4)); cell(tr, c.rssi_db == null ? '' : c.rssi_db.toFixed(0));
      cell(tr, c.state, c.open ? 'open' : ''); toggle(tr, c, 'enabled'); toggle(tr, c, 'mute'); body.appendChild(tr);
    }
  } catch (e) { show(e); }
}
function show(e) { $('state').textContent = String(e.message || e); }
function log(line) { const d = $('log'); d.appendChild(text(line + '\n')); while (d.childNodes.length > 500) d.removeChild(d.firstChild); d.scrollTop = d.scrollHeight; }
let ws = null;
function connect() {
  if (ws) ws.close();
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(proto + '//' + location.host + '/api/events?token=' + encodeURIComponent(token));
  ws.onmessage = (m) => {
    const e = JSON.parse(m.data); const t = new Date((e.time || 0) * 1000).toLocaleTimeString();
    if (e.topic === 'activity') log(t + '  ' + e.name + '  ' + (e.duration || 0).toFixed(1) + ' s');
    else if (e.topic === 'decode') log(t + '  [' + e.plugin + '] ' + JSON.stringify(e.record).slice(0, 200));
    else if (e.topic === 'alert') log(t + '  ALERT ' + e.source + ': ' + e.text);
    else if (e.topic === 'message') log(t + '  ' + e.text);
  };
  ws.onclose = () => { ws = null; };
}
$('go').onclick = () => { token = $('tok').value.trim(); try { sessionStorage.setItem('sdr-token', token); } catch (e) {} connect(); refresh(); };
$('run').onclick = async () => { try { const st = await api('/api/status'); await api('/api/control', {action: st.running ? 'stop' : 'start'}); setTimeout(refresh, 500); } catch (e) { show(e); } };
if (token) { connect(); refresh(); }
setInterval(() => { if (token) refresh(); }, 2000);
"""


def local_addresses() -> list[str]:
    """This machine's addresses (to show the URL when other machines are allowed)."""
    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            a = info[4][0]
            if a not in out and not a.startswith("127."):
                out.append(a)
    except OSError:
        pass
    return out


class QueuedBackend:
    """Thread-safe backend: the host refreshes `set_snapshot` from its own thread and applies the
    controls it takes from `take()` there, so the web server never touches the GUI or engine state."""

    def __init__(self, positions=None):
        self._lock = threading.Lock()
        self._snap: dict = {"status": {}, "channels": []}
        self._queue: list[tuple[str, dict]] = []
        self._positions = positions
        self.known_ids: set[str] = set()

    def set_snapshot(self, snap: dict) -> None:
        with self._lock:
            self._snap = snap
            self.known_ids = {c.get("id") for c in snap.get("channels", [])}

    def snapshot(self) -> dict:
        with self._lock:
            return self._snap

    def positions(self) -> list:
        return self._positions() if self._positions else []

    def submit(self, action: str, args: dict) -> dict:
        if "id" in args and args["id"] not in self.known_ids:
            raise ValueError("no such channel")
        with self._lock:
            if len(self._queue) >= 100:
                raise ValueError("busy; try again")
            self._queue.append((action, args))
        return {"queued": action}

    def take(self) -> list[tuple[str, dict]]:
        with self._lock:
            out, self._queue = self._queue, []
            return out


def build_snapshot(engine, config, extra_engines=()) -> dict:
    """Status + channels for the API (call from the thread that owns `config`). Channels received by an
    extra receiver (another dongle) report that receiver's state."""
    st = engine.status_snapshot()
    for e in extra_engines:
        for cid, s in e.status_snapshot().items():
            if s.state not in ("not_in_list", "disabled", "locked_out") or cid not in st:
                st[cid] = s
    chans = []
    for ch in config.visible_channels():
        s = st.get(ch.id)
        chans.append({"id": ch.id, "name": ch.name, "frequency": ch.frequency, "mode": ch.mode,
                      "enabled": ch.enabled, "mute": ch.mute, "solo": ch.solo, "record": ch.record,
                      "volume": ch.volume, "lockout": config.is_locked_out(ch),
                      "rssi_db": round(s.rssi_db, 1) if s else None, "open": bool(s and s.open),
                      "state": s.state if s else "stopped", "tone": s.tone if s else None})
    return {"status": {"running": engine.running, "center_hz": engine.center, "sample_rate": engine.sample_rate,
                       "listening": engine.listening, "scanning": engine.scanning, "searching": engine.searching,
                       "time": time.time(),
                       "receivers": [{"number": n + 1, "running": e.running, "center_hz": e.center,
                                      "sample_rate": e.sample_rate} for n, e in enumerate([engine, *extra_engines])]},
            "channels": chans}


def gauges_from(snapshot_fn):
    """Metrics gauges taken from a backend snapshot (no engine access from the server thread)."""
    def g() -> dict:
        snap = snapshot_fn()
        st = snap.get("status", {})
        return {"running": 1 if st.get("running") else 0, "center_hz": st.get("center_hz") or 0,
                "channel_rssi_db": {c["id"]: c["rssi_db"] for c in snap.get("channels", [])
                                    if c.get("rssi_db") is not None},
                "channel_open": {c["id"]: 1 if c.get("open") else 0 for c in snap.get("channels", [])}}
    return g
