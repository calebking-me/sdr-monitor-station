"""Data and remote: activity database, metrics, lookups, web API + WebSocket, alerts out, headless."""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sdrscanner import lookups
from sdrscanner.config import AppConfig, ChannelConfig
from sdrscanner.datalog import DataLog
from sdrscanner.events import EventBus
from sdrscanner.metrics import Metrics
from sdrscanner.notify import AlertSettings, Notifier, Target, message_for, mqtt_packets
from sdrscanner.webapi import (
    ApiSettings, QueuedBackend, WebApi, validate_control, ws_accept_key, ws_frame,
)

TOKEN = "t0k3n-abcdefghijklmnop-123"


def _activity(bus, cid="c1", name="Fire", start=None, dur=4.0):
    start = start or time.time() - dur
    bus.publish("activity", {"channel_id": cid, "name": name, "frequency": 154.1e6, "mode": "FM", "start": start,
                             "end": start + dur, "duration": dur, "peak_db": -30.0, "tone": 100.0, "dcs": None,
                             "recording": ""})


# ---------------------------------------------------------------------------- data log + stats (#41, #42)
def test_datalog_writes_and_queries(tmp_path):
    bus = EventBus()
    db = DataLog(tmp_path / "x.sqlite")
    db.attach(bus)
    _activity(bus)
    _activity(bus, "c2", "EMS", dur=10)
    _activity(bus, "c1", "Fire", dur=2)
    bus.publish("decode", {"plugin": "dmr", "record": {"talkgroup": 9, "text": "hi"}})
    bus.publish("decode", {"plugin": "dmr", "record": {"talkgroup": 9}})
    bus.publish("position", {"plugin": "ais", "id": "366000001", "lat": 40.0, "lon": -70.0})
    db.flush()
    assert len(db.recent_activity()) == 3
    per = {r["channel_id"]: r for r in db.per_channel(0)}
    assert per["c1"]["count"] == 2 and per["c2"]["airtime"] == 10
    assert db.per_talkgroup(0) == [{"plugin": "dmr", "talkgroup": "9", "count": 2, "last": pytest.approx(
        db.per_talkgroup(0)[0]["last"])}]
    assert db.recent_decodes("dmr")[0]["record"]["talkgroup"] == 9
    grid, labels = db.heatmap(7)
    assert grid.shape == (7, 24) and grid.sum() == 3 and len(labels) == 7
    air, _ = db.heatmap(1, airtime=True)
    assert air.sum() == pytest.approx(16)
    db.close()
    # Reopening keeps the data (and works on an existing file).
    db2 = DataLog(tmp_path / "x.sqlite")
    assert len(db2.recent_activity(limit=10)) == 3
    db2.close()


def test_datalog_keeps_hostile_text_as_data(tmp_path):
    bus = EventBus()
    db = DataLog(tmp_path / "y.sqlite")
    db.attach(bus)
    _activity(bus, "c'; DROP TABLE activity; --", "x\"); --")
    bus.publish("decode", {"plugin": "p", "record": {"text": "A" * 100_000}})
    db.flush()
    assert db.recent_activity()[0]["channel_id"].startswith("c'; DROP")
    assert len(json.dumps(db.recent_decodes()[0]["record"])) < 5000 or db.recent_decodes()[0]["record"] == {}
    db.close()


def test_metrics_text_format():
    m = Metrics(lambda: {"running": 1, "channel_rssi_db": {"c1": -40.5}, "channel_open": {"c1": 1}})
    m.observe("activity", {"channel_id": "c1", "name": 'He said "hi"\n', "duration": 2.5})
    m.observe("decode", {"plugin": "pocsag"})
    text = m.render()
    assert 'sdrscanner_transmissions_total{channel="c1",name="He said \\"hi\\"\\n"} 1' in text
    assert "sdrscanner_airtime_seconds_total" in text and 'sdrscanner_decodes_total{plugin="pocsag"} 1' in text
    assert 'sdrscanner_channel_rssi_db{channel="c1"} -40.5' in text and "sdrscanner_running 1" in text


# ---------------------------------------------------------------------------- lookups (#43)
def test_offline_lookups():
    assert lookups.icao_country("A12345") == "United States"
    assert lookups.icao_country("400ABC") == "United Kingdom"
    assert lookups.icao_country("zz") is None
    assert lookups.mmsi_info("366123456") == {"type": "Ship", "country": "United States"}
    assert lookups.mmsi_info("002320001")["type"] == "Coast station"
    assert lookups.mmsi_info("970123456")["type"].startswith("AIS-SART")
    assert lookups.mmsi_info("12345") == {}
    assert lookups.callsign_country("W1AW") == "United States"
    assert lookups.callsign_country("KH6XYZ") == "Hawaii"
    assert lookups.callsign_country("G4ABC/P") == "United Kingdom"
    assert lookups.callsign_country("EA8/G4ABC") == "Spain"
    assert lookups.callsign_country("VK2ABC") == "Australia"
    assert lookups.web_url("aircraft", "A12345").endswith("icao=a12345")
    assert lookups.web_url("aircraft", "A1234<script>") is None
    assert lookups.web_url("ship", "36612345x") is None
    assert lookups.web_url("callsign", "W1AW") == "https://www.qrz.com/db/W1AW"


# ---------------------------------------------------------------------------- web API (#44, #45)
def test_control_validation():
    assert validate_control({"action": "start"}) == ("start", {})
    assert validate_control({"action": "channel", "id": "a", "mute": True, "volume": 9}) == \
        ("channel", {"id": "a", "mute": True, "volume": 2.0})
    for bad in ({"action": "rm -rf"}, {"action": "channel", "id": "a"}, {"action": "channel", "id": "a", "mute": 1},
                {"action": "listen", "frequency": float("nan")}, {"action": "listen", "frequency": 1e12},
                {"action": "listen", "frequency": 1e8, "mode": "DMR"}, [], {"action": "scan_hold"}):
        with pytest.raises(ValueError):
            validate_control(bad)


def test_api_settings_cleaning():
    s = ApiSettings.from_dict({"enabled": "yes", "port": 80, "token": "short", "allow_remote": 1})
    assert not s.enabled and s.port == 8765 and s.token == "" and not s.allow_remote and s.host == "127.0.0.1"
    with pytest.raises(ValueError):
        WebApi(ApiSettings(enabled=True, port=0), QueuedBackend())


@pytest.fixture
def server(tmp_path):
    bus = EventBus()
    backend = QueuedBackend(positions=lambda: [{"id": "x", "lat": 1.0, "lon": 2.0}])
    backend.set_snapshot({"status": {"running": False}, "channels": [{"id": "c1", "name": "Fire"}]})
    db = DataLog(tmp_path / "a.sqlite")
    db.attach(bus)
    m = Metrics()
    m.attach(bus)
    api = WebApi(ApiSettings(enabled=True, port=0, token=TOKEN), backend, bus, db, m)
    api.start()
    yield api, bus, backend, db
    api.stop()
    m.close()
    db.close()


def _req(api, method, path, body=None, token=TOKEN, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", api.port, timeout=5)
    h = dict(headers or {})
    if token:
        h["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.status, r.read(), dict(r.getheaders())
    c.close()
    return out


def test_api_auth_and_endpoints(server):
    api, bus, backend, db = server
    code, body, hdr = _req(api, "GET", "/", token=None)
    assert code == 200 and b"SDR Scanner" in body and "default-src 'self'" in hdr["Content-Security-Policy"]
    assert _req(api, "GET", "/api/status", token=None)[0] == 401
    assert _req(api, "GET", "/api/status", token="wrong-token-wrong-token")[0] == 401
    code, body, _ = _req(api, "GET", "/api/channels")
    assert code == 200 and json.loads(body)[0]["name"] == "Fire"
    assert json.loads(_req(api, "GET", "/api/positions")[1])[0]["id"] == "x"
    _activity(bus)
    db.flush()
    assert json.loads(_req(api, "GET", "/api/activity?limit=5")[1])[0]["name"] == "Fire"
    assert json.loads(_req(api, "GET", "/api/stats")[1])["channels"][0]["count"] == 1
    assert _req(api, "GET", "/metrics", token=None)[0] == 401
    code, body, _ = _req(api, "GET", "/metrics")
    assert code == 200 and b"sdrscanner_transmissions_total" in body
    assert _req(api, "GET", "/nope")[0] == 404


def test_api_control_queue(server):
    api, _, backend, _ = server
    code, body, _ = _req(api, "POST", "/api/control", {"action": "channel", "id": "c1", "mute": True})
    assert code == 200 and json.loads(body)["ok"]
    assert backend.take() == [("channel", {"id": "c1", "mute": True})]
    assert _req(api, "POST", "/api/control", {"action": "channel", "id": "zz", "mute": True})[0] == 400
    assert _req(api, "POST", "/api/control", {"action": "explode"})[0] == 400
    assert _req(api, "POST", "/api/control", {"action": "start"}, headers={"Content-Type": "text/plain"})[0] == 415
    assert _req(api, "POST", "/api/control", None, headers={"Content-Type": "application/json"})[0] == 413
    assert _req(api, "POST", "/api/control", {"action": "start"}, token=None)[0] == 401


def test_api_rejects_rebinding_and_cross_origin(server):
    api = server[0]
    assert _req(api, "GET", "/api/status", headers={"Host": "evil.example:80"})[0] == 421
    assert _req(api, "GET", "/", token=None, headers={"Host": "attacker.test"})[0] == 421
    code = _req(api, "POST", "/api/control", {"action": "start"},
                headers={"Origin": "http://evil.example", "Host": f"127.0.0.1:{api.port}"})[0]
    assert code == 403
    assert _req(api, "GET", "/api/status", headers={"Host": f"localhost:{api.port}"})[0] == 200


def test_api_blocks_token_guessing(server):
    api = server[0]
    for _ in range(10):
        assert _req(api, "GET", "/api/status", token="guess-guess-guess-guess")[0] == 401
    assert _req(api, "GET", "/api/status")[0] == 429          # even the right token, for a minute


def _ws_connect(api, token=TOKEN):
    s = socket.create_connection(("127.0.0.1", api.port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall((f"GET /api/events?token={token} HTTP/1.1\r\nHost: 127.0.0.1:{api.port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        head += s.recv(1)
    return s, key, head.decode()


def _ws_read(s):
    b0, b1 = s.recv(2)
    n = b1 & 0x7F
    if n == 126:
        n = struct.unpack("!H", s.recv(2))[0]
    data = b""
    while len(data) < n:
        data += s.recv(n - len(data))
    return b0 & 0x0F, data


def test_websocket_streams_events(server):
    api, bus, _, _ = server
    s, key, head = _ws_connect(api)
    assert head.startswith("HTTP/1.1 101") and ws_accept_key(key) in head
    time.sleep(0.2)
    bus.publish("alert", {"source": "POCSAG", "text": "FIRE"})
    op, data = _ws_read(s)
    msg = json.loads(data)
    assert op == 1 and msg["topic"] == "alert" and msg["text"] == "FIRE"
    # A masked close from the client is answered and the slot is released.
    mask = os.urandom(4)
    s.sendall(bytes([0x88, 0x80]) + mask)
    assert _ws_read(s)[0] == 8
    s.close()
    deadline = time.time() + 3
    while api.ws_clients and time.time() < deadline:
        time.sleep(0.05)
    assert api.ws_clients == 0
    s2, _, head2 = _ws_connect(api, token="nope-nope-nope-nope")
    assert head2.startswith("HTTP/1.1 401")
    s2.close()


def test_ws_frame_lengths():
    assert ws_frame(b"x" * 10)[:2] == bytes([0x81, 10])
    assert ws_frame(b"x" * 300)[1] == 126
    assert ws_frame(b"x" * 70000)[1] == 127


# ---------------------------------------------------------------------------- alerts out (#46)
def test_alert_matching():
    s = AlertSettings.from_dict({"enabled": True, "keywords": ["MAYDAY", 5], "channels": ["c1"]})
    assert s.keywords == ["MAYDAY"]
    assert message_for(s, "alert", {"source": "DMR", "text": "Emergency"})["title"] == "DMR"
    assert message_for(s, "decode", {"plugin": "pocsag", "record": {"text": "mayday mayday"}}) is not None
    assert message_for(s, "decode", {"plugin": "pocsag", "record": {"text": "routine"}}) is None
    assert "Fire" in message_for(s, "activity", {"channel_id": "c1", "name": "Fire", "frequency": 1e8,
                                                 "duration": 2})["text"]
    assert message_for(s, "activity", {"channel_id": "c2"}) is None


def test_target_rules():
    assert Target.from_dict({"kind": "webhook", "url": "http://example.com/x"}).problem()
    assert Target.from_dict({"kind": "webhook", "url": "http://192.168.1.10:8123/api/webhook/x"}).problem() is None
    assert Target.from_dict({"kind": "webhook", "url": "https://example.com/x"}).problem() is None
    assert Target.from_dict({"kind": "webhook", "url": "file:///etc/passwd"}).problem()
    assert Target.from_dict({"kind": "telegram", "token": "1:abc"}).problem()
    assert Target.from_dict({"kind": "shell"}) is None
    t = Target.from_dict({"kind": "mqtt", "host": "broker; rm", "topic": "a/#/+"})
    assert t.host == "brokerrm" and t.topic == "a//"


def test_mqtt_packet_layout():
    t = Target(kind="mqtt", host="h", topic="sdr/a", user="u", password="p")
    connect, publish, disc = mqtt_packets(t, b"{}", "cid")
    assert connect[0] == 0x10 and b"MQTT\x04" in connect and connect[connect.index(b"MQTT") + 5] == 0xC2
    assert publish[0] == 0x30 and publish[1] == len(publish) - 2 and publish.endswith(b"sdr/a{}")
    assert disc == b"\xe0\x00"


def test_notifier_rate_limits_and_reports_failures():
    sent, errors = [], []

    def ok(t, msg):
        sent.append((t.name, msg["title"]))

    def bad(t, msg):
        raise OSError("down")
    n = Notifier(errors.append, senders={"webhook": ok, "telegram": bad, "mqtt": ok, "email": ok})
    n.configure({"enabled": True, "min_interval_s": 60, "targets": [
        {"kind": "webhook", "name": "hook", "url": "https://example.org/h"},
        {"kind": "telegram", "name": "tg", "token": "1:a", "chat_id": "5"}]})
    bus = EventBus()
    n.attach(bus)
    bus.publish("alert", {"source": "X", "text": "one"})
    bus.publish("alert", {"source": "X", "text": "two"})
    deadline = time.time() + 3
    while (n.sent + n.failed + n.skipped) < 4 and time.time() < deadline:
        time.sleep(0.05)
    n.close()
    assert sent == [("hook", "X")] and n.failed == 1 and n.skipped >= 2
    assert errors and "down" in errors[0]


def test_webhook_really_posts_to_a_local_server():
    got = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    n = Notifier()
    n.configure({"targets": [{"kind": "webhook", "url": f"http://127.0.0.1:{srv.server_port}/hook"}]})
    assert n.test(0) is None
    srv.server_close()
    assert got and got[0]["title"] == "SDR Scanner test"


# ---------------------------------------------------------------------------- services + headless (#45)
def test_services_apply_remote_controls(tmp_path):
    from sdrscanner.engine import Engine
    from sdrscanner.prefs import UserPrefs
    from sdrscanner.services import Services, apply_to_engine
    cfg = AppConfig()
    cfg.channels.append(ChannelConfig(name="Fire", frequency=154.1e6))
    eng = Engine(cfg)
    svc = Services(eng, lambda: cfg, apply=lambda a, k: apply_to_engine(eng, cfg, a, k), report=lambda t: None)
    prefs = UserPrefs()
    prefs.api = {"enabled": True, "port": 0}
    assert svc.configure(prefs) and len(prefs.api["token"]) >= 16       # a token was made
    svc.tick()
    cid = cfg.channels[0].id
    assert svc.backend.snapshot()["channels"][0]["id"] == cid
    code, _, _ = _req(svc.api, "POST", "/api/control", {"action": "channel", "id": cid, "mute": True,
                                                       "lockout": True}, token=prefs.api["token"])
    assert code == 200
    svc.tick()
    assert cfg.channels[0].mute and cfg.channels[0].lockout
    svc.close()


def test_headless_runs_and_serves(tmp_path, monkeypatch):
    """Headless mode on a generated IQ file: web API up, activity logged, clean shutdown."""
    from sdrscanner import headless
    from sdrscanner.tools import gen_iq
    monkeypatch.setenv("SDRSCANNER_CONFIG_DIR", str(tmp_path / "cfg"))
    import sdrscanner.config as config_mod
    monkeypatch.setattr(config_mod, "user_config_dir", lambda: tmp_path / "cfg")
    import sdrscanner.prefs as prefs_mod
    monkeypatch.setattr(prefs_mod, "user_config_dir", lambda: tmp_path / "cfg")
    monkeypatch.setattr(headless, "last_profile_path", lambda: tmp_path / "cfg" / "last.json")
    base = tmp_path / "test"
    gen_iq.main([str(base), "--seconds", "3", "--rate", "1.024"])
    profile = next(tmp_path.glob("*.json"), None)
    from sdrscanner.plugins.manager import PluginManager, PluginStore
    pm = PluginManager(PluginStore(persist=False))
    out = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a))))
    import sdrscanner.engine as engine_mod

    class _Audio:
        def __init__(self, *a):
            self.enabled = False

        def write(self, *a):
            pass

        def close_unused(self, keep):
            pass

        def close_all(self):
            pass
    monkeypatch.setattr(engine_mod, "AudioManager", _Audio)
    iq = next(tmp_path.glob("*.sigmf-meta"))
    rc = headless.run(str(profile) if profile else None, port=None, iq=str(iq), seconds=2.5, plugins=pm)
    assert rc == 0
    text = "\n".join(out)
    assert "Web UI: http://127.0.0.1:" in text and "Access token:" in text
    assert (tmp_path / "cfg" / "prefs.json").exists()          # the token was saved for next time
