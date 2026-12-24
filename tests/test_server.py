"""End-to-end tests for the cloud API: users, enrollment, signed agent calls,
incidents + alerts, and signed remote commands."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from protocol import load_public_key, sign_request_headers, verify_command
from server.app import create_app
from server.config import Settings


@pytest.fixture()
def env(tmp_path):
    settings = Settings(data_dir=tmp_path)
    settings.telegram_bot_token = "TEST"
    app = create_app(settings)
    sent = []
    app.state.alert_senders = {
        "telegram": lambda token, chat, text: (sent.append(("telegram", chat, text)) or (True, "ok")),
        "email": lambda s, to, subj, body: (sent.append(("email", to, subj)) or (True, "ok")),
    }
    return TestClient(app), sent


def register(client, email="karthik@example.com", pw="correct-horse"):
    r = client.post("/api/auth/register", json={"email": email, "password": pw, "name": "K"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def enroll(client, auth, name="Laptop"):
    code = client.post("/api/devices/enroll-code", json={"device_name": name}, headers=auth).json()["code"]
    r = client.post("/api/agent/enroll", json={"code": code, "hostname": "karthik", "os": "Windows 11"})
    assert r.status_code == 201, r.text
    return r.json()


def agent_post(client, dev, path, payload):
    body = json.dumps(payload).encode()
    headers = sign_request_headers(dev["device_id"], dev["device_secret"], "POST", path, body)
    headers["Content-Type"] = "application/json"
    return client.post(path, content=body, headers=headers)


HEARTBEAT = {"ts": 0, "cpu_pct": 12.0, "mem_pct": 70.0, "commit_pct": 80.0, "disk_busy_pct": 3.0,
             "risk": 0.05, "state": "ok", "top_processes": [{"pid": 1234, "name": "chrome.exe"}]}


def test_register_login_and_throttle(env):
    client, _ = env
    register(client)
    assert client.post("/api/auth/register", json={"email": "karthik@example.com",
                                                   "password": "another-pass"}).status_code == 409
    assert client.post("/api/auth/login", json={"email": "Karthik@Example.com",
                                                "password": "correct-horse"}).status_code == 200
    for _ in range(8):
        assert client.post("/api/auth/login", json={"email": "karthik@example.com",
                                                    "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "karthik@example.com",
                                                "password": "correct-horse"}).status_code == 429
    assert client.get("/api/me").status_code == 401


def test_enroll_code_single_use(env):
    client, _ = env
    auth = register(client)
    code = client.post("/api/devices/enroll-code", json={"device_name": "PC"}, headers=auth).json()["code"]
    assert client.post("/api/agent/enroll", json={"code": code}).status_code == 201
    assert client.post("/api/agent/enroll", json={"code": code}).status_code == 400


def test_heartbeat_requires_valid_signature(env):
    client, _ = env
    auth = register(client)
    dev = enroll(client, auth)
    assert agent_post(client, dev, "/api/agent/heartbeat", {**HEARTBEAT, "ts": time.time()}).status_code == 200

    forged = {**dev, "device_secret": "not-the-secret"}
    assert agent_post(client, forged, "/api/agent/heartbeat", HEARTBEAT).status_code == 401

    # Replay with an old timestamp is rejected.
    body = json.dumps(HEARTBEAT).encode()
    h = sign_request_headers(dev["device_id"], dev["device_secret"], "POST", "/api/agent/heartbeat", body)
    from protocol import request_signature
    old = str(int(time.time()) - 3600)
    h["X-Timestamp"], h["X-Signature"] = old, request_signature(
        dev["device_secret"], "POST", "/api/agent/heartbeat", old, body)
    assert client.post("/api/agent/heartbeat", content=body, headers=h).status_code == 401

    devices = client.get("/api/devices", headers=auth).json()
    assert devices[0]["online"] and devices[0]["status"]["top_processes"][0]["name"] == "chrome.exe"

    paused = {**HEARTBEAT, "ts": time.time(), "suspended": [{"pid": 4321, "name": "leaky.exe", "create_time": 9.5}]}
    assert agent_post(client, dev, "/api/agent/heartbeat", paused).status_code == 200
    status = client.get("/api/devices", headers=auth).json()[0]["status"]
    assert status["suspended"][0]["name"] == "leaky.exe"


def test_incident_alert_and_cooldown(env):
    client, sent = env
    auth = register(client)
    client.put("/api/me/alerts", json={"telegram_chat_id": "42", "email_alerts": False}, headers=auth)
    dev = enroll(client, auth)
    inc = {"agent_incident_id": "a1", "kind": "predicted", "started_at": time.time(), "risk": 0.91,
           "cause": "cpu_runaway", "confidence": 0.84, "summary": "CPU saturation expected",
           "explanation": [["m__cpu_pct__slope", 0.4]],
           "evidence": {"top_process": {"pid": 999, "name": "spin.exe"}},
           "recommendations": ["Suspend or lower the priority of spin.exe"]}
    r = agent_post(client, dev, "/api/agent/incidents", inc)
    assert r.status_code == 200 and r.json()["alerted"] == ["telegram"]
    assert sent[0][1] == "42" and "spin.exe" in sent[0][2] and "84%" in sent[0][2]

    # Updating the same incident does not alert again; a new one within cooldown does not either.
    assert agent_post(client, dev, "/api/agent/incidents", {**inc, "risk": 0.95}).json()["alerted"] == []
    assert agent_post(client, dev, "/api/agent/incidents",
                      {**inc, "agent_incident_id": "a2"}).json()["alerted"] == []
    listed = client.get("/api/incidents", headers=auth).json()
    assert len(listed) == 2
    # Acknowledgement survives agent updates.
    client.post(f"/api/incidents/{listed[-1]['id']}/ack", headers=auth)
    agent_post(client, dev, "/api/agent/incidents", {**inc, "risk": 0.97})
    assert client.get(f"/api/incidents/{listed[-1]['id']}", headers=auth).json()["status"] == "acknowledged"


def test_signed_command_round_trip(env):
    client, _ = env
    auth = register(client)
    dev = enroll(client, auth)
    did = dev["device_id"]
    target = {"action": "suspend", "pid": 999, "process_name": "spin.exe", "create_time": 1.5}

    assert client.post(f"/api/devices/{did}/commands", json=target, headers=auth).status_code == 400
    assert client.post(f"/api/devices/{did}/commands", json={**target, "pid": 4, "confirm": True},
                       headers=auth).status_code == 422  # System process never allowed
    r = client.post(f"/api/devices/{did}/commands", json={**target, "confirm": True}, headers=auth)
    assert r.status_code == 201
    cmd_id = r.json()["id"]

    hb = agent_post(client, dev, "/api/agent/heartbeat", {**HEARTBEAT, "ts": time.time()}).json()
    assert len(hb["commands"]) == 1
    c = hb["commands"][0]
    pub = load_public_key(dev["command_public_key"])
    assert verify_command(pub, c["payload"], c["signature"])
    tampered = {**c["payload"], "action": "terminate"}
    assert not verify_command(pub, tampered, c["signature"])

    # Delivered once only.
    assert agent_post(client, dev, "/api/agent/heartbeat", {**HEARTBEAT, "ts": time.time()}).json()["commands"] == []
    r = agent_post(client, dev, f"/api/agent/commands/{cmd_id}/result",
                   {"status": "succeeded", "detail": "suspended", "recovered": True})
    assert r.status_code == 200
    cmds = client.get(f"/api/devices/{did}/commands", headers=auth).json()
    assert cmds[0]["status"] == "succeeded" and cmds[0]["result"]["recovered"] is True


def test_users_are_isolated(env):
    client, _ = env
    a = register(client, "a@example.com")
    b = register(client, "b@example.com")
    dev = enroll(client, a)
    assert client.get(f"/api/devices/{dev['device_id']}", headers=b).status_code == 404
    assert client.post(f"/api/devices/{dev['device_id']}/commands",
                       json={"action": "suspend", "pid": 999, "process_name": "x", "confirm": True},
                       headers=b).status_code == 404
    assert client.get("/api/devices", headers=b).json() == []


def _browser_keys():
    """A fake browser's Web Push keys (P-256 public key + 16-byte auth secret)."""
    import base64
    import os

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    return {"p256dh": b64(pub), "auth": b64(os.urandom(16))}


def test_web_push_subscription_and_alert(env):
    client, sent = env
    auth = register(client)
    key = client.get("/api/push/key").json()["public_key"]
    assert len(key) == 87  # 65-byte uncompressed P-256 point, base64url
    sub = {"endpoint": "https://push.example.com/abc", "keys": _browser_keys()}
    assert client.post("/api/push/subscribe", json=sub).status_code == 401
    assert client.post("/api/push/subscribe", json={**sub, "endpoint": "http://insecure"},
                       headers=auth).status_code == 422
    assert client.post("/api/push/subscribe", json=sub, headers=auth).status_code == 201
    assert client.post("/api/push/subscribe", json=sub, headers=auth).status_code == 201  # idempotent

    pushed = []
    client.app.state.alert_senders["push"] = (
        lambda key_path, subject, info, payload: pushed.append((info, payload)) or (True, "sent", False))
    dev = enroll(client, auth)
    inc = {"agent_incident_id": "p1", "kind": "slowdown", "started_at": time.time(), "cause": "disk_bottleneck"}
    r = agent_post(client, dev, "/api/agent/incidents", inc)
    assert r.json()["alerted"] == ["push"]
    assert len(pushed) == 1 and pushed[0][0]["endpoint"] == sub["endpoint"]
    assert pushed[0][1]["url"].startswith("/#/incident/") and "Slowdown" in pushed[0][1]["title"]

    # A subscription the push service reports as gone (410) is removed.
    client.app.state.settings.alert_cooldown_s = 0
    client.app.state.alert_senders["push"] = lambda *a: (False, "410: gone", True)
    assert agent_post(client, dev, "/api/agent/incidents", {**inc, "agent_incident_id": "p2"}).json()["alerted"] == []
    client.app.state.alert_senders["push"] = lambda *a: pushed.append(a) or (True, "sent", False)
    agent_post(client, dev, "/api/agent/incidents", {**inc, "agent_incident_id": "p3"})
    assert len(pushed) == 1  # no subscriptions left

    assert client.post("/api/push/unsubscribe", json={"endpoint": sub["endpoint"]}, headers=auth).status_code == 200


def test_send_push_encrypts_and_signs(tmp_path, monkeypatch):
    """Real pywebpush path (VAPID JWT + RFC 8291 encryption) with the HTTP call intercepted."""
    import requests

    from server.push import load_or_create_vapid, send_push
    key_path = tmp_path / "vapid.pem"
    load_or_create_vapid(key_path)
    captured = {}

    def fake_post(url, data=None, headers=None, timeout=None, **kw):
        captured.update(url=url, data=data, headers=headers)
        r = requests.Response()
        r.status_code = 201
        return r

    monkeypatch.setattr(requests, "post", fake_post)
    info = {"endpoint": "https://fcm.googleapis.com/fcm/send/xyz", "keys": _browser_keys()}
    ok, detail, gone = send_push(key_path, "mailto:admin@example.com", info, {"title": "t", "body": "secret"})
    assert ok and not gone, detail
    assert captured["url"] == info["endpoint"]
    assert captured["headers"]["authorization"].startswith("vapid t=")
    assert b"secret" not in captured["data"]  # payload is encrypted for the browser

    def gone_post(url, **kw):
        r = requests.Response()
        r.status_code = 410
        r._content = b"expired"
        return r

    monkeypatch.setattr(requests, "post", gone_post)
    ok, detail, gone = send_push(key_path, "mailto:admin@example.com", info, {"title": "t"})
    assert not ok and gone


def test_closed_registration_allows_only_first_account(tmp_path):
    settings = Settings(data_dir=tmp_path)
    settings.open_registration = False
    client = TestClient(create_app(settings))
    register(client)
    r = client.post("/api/auth/register", json={"email": "other@example.com", "password": "pw-12345678", "name": "X"})
    assert r.status_code == 403
    assert client.post("/api/auth/login", json={"email": "karthik@example.com",
                                                "password": "correct-horse"}).status_code == 200


def test_agent_download_hidden_served_or_linked(tmp_path):
    settings = Settings(data_dir=tmp_path)
    client = TestClient(create_app(settings))
    assert client.get("/api/config").json()["agent_download"] is None
    assert client.get("/download/agent").status_code == 404

    settings.agent_installer_path.parent.mkdir(parents=True)
    settings.agent_installer_path.write_bytes(b"MZ-installer")
    assert client.get("/api/config").json()["agent_download"] == "/download/agent"
    r = client.get("/download/agent")
    assert r.status_code == 200 and r.content == b"MZ-installer"
    assert "WinSight-Agent-Setup.exe" in r.headers["content-disposition"]
    assert client.head("/download/agent").status_code == 200   # download managers ask for the size first

    settings.agent_download_url = "https://example.com/WinSight-Agent-Setup.exe"
    assert client.get("/api/config").json()["agent_download"] == settings.agent_download_url


def test_tab_commands_need_a_tab_and_carry_the_site(env):
    client, _ = env
    auth = register(client)
    dev = enroll(client, auth)
    did = dev["device_id"]
    base = {"action": "close_tab", "pid": 501, "process_name": "chrome", "confirm": True}
    assert client.post(f"/api/devices/{did}/commands", json=base, headers=auth).status_code == 422
    r = client.post(f"/api/devices/{did}/commands", json={**base, "tab_id": 11, "site": "www.miner.test"},
                    headers=auth)
    assert r.status_code == 201 and r.json()["target"]["tab_id"] == 11
    c = agent_post(client, dev, "/api/agent/heartbeat", {**HEARTBEAT, "ts": time.time()}).json()["commands"][0]
    assert c["payload"]["target"]["site"] == "www.miner.test"
    assert verify_command(load_public_key(dev["command_public_key"]), c["payload"], c["signature"])
    # Heartbeats keep the tab names of browser processes.
    hb = {**HEARTBEAT, "ts": time.time(), "top_processes": [
        {"pid": 501, "name": "chrome", "role": "tab", "role_label": "Chrome tab",
         "tab_label": "www.miner.test (hidden tab)", "tabs": [{"site": "www.miner.test", "tab_id": 11}]}]}
    agent_post(client, dev, "/api/agent/heartbeat", hb)
    top = client.get(f"/api/devices/{did}", headers=auth).json()["status"]["top_processes"][0]
    assert top["tab_label"] == "www.miner.test (hidden tab)" and top["tabs"][0]["tab_id"] == 11


def test_heartbeat_keeps_plain_program_names(env):
    """Agent 0.8.1 sends friendly names, programs grouped, and whether WinSight may act on them."""
    client, _ = env
    auth = register(client)
    dev = enroll(client, auth)
    svc = {"pid": 5332, "name": "svchost.exe", "display_name": "Windows service: Windows Management Instrumentation",
           "category": "windows", "publisher": "Microsoft", "can_act": False,
           "note": "Part of Windows. It runs with administrator (SYSTEM) rights..."}
    hb = {**HEARTBEAT, "ts": time.time(), "top_processes": [svc],
          "programs": [{"pid": 10, "name": "chrome.exe", "display_name": "Google Chrome", "category": "browser",
                        "can_act": True, "count": 21, "total_cpu_pct": 14.2, "total_private_mb": 1736.0}, svc]}
    assert agent_post(client, dev, "/api/agent/heartbeat", hb).status_code == 200
    status = client.get("/api/devices", headers=auth).json()[0]["status"]
    assert status["top_processes"][0]["can_act"] is False and "administrator" in status["top_processes"][0]["note"]
    chrome, host = status["programs"]
    assert chrome["display_name"] == "Google Chrome" and chrome["count"] == 21 and chrome["total_cpu_pct"] == 14.2
    assert host["count"] == 1 and host["category"] == "windows"
    bad = {**hb, "programs": [{**svc, "category": "virus"}]}
    assert agent_post(client, dev, "/api/agent/heartbeat", bad).status_code == 422


def test_network_incident_and_heartbeat_counts(env):
    client, sent = env
    auth = register(client)
    client.put("/api/me/alerts", json={"telegram_chat_id": "42", "email_alerts": False}, headers=auth)
    dev = enroll(client, auth)
    hb = {**HEARTBEAT, "ts": time.time(), "net_sent_bps": 3.5e6, "net_recv_bps": 2e4,
          "top_network": [{"pid": 77, "name": "svc_x.pyw", "net_bps": 3.4e6, "remote_ips_60s": 1, "connections": 1}]}
    assert agent_post(client, dev, "/api/agent/heartbeat", hb).status_code == 200
    status = client.get("/api/devices", headers=auth).json()[0]["status"]
    assert status["net_sent_bps"] == 3.5e6 and status["top_network"][0]["name"] == "svc_x.pyw"
    inc = {"agent_incident_id": "n1", "kind": "network", "started_at": time.time(), "cause": "suspicious_upload",
           "confidence": 0.9, "summary": "Unusual network activity", "evidence": {"network": {"kinds": ["upload"]}}}
    r = agent_post(client, dev, "/api/agent/incidents", inc)
    assert r.status_code == 200 and r.json()["alerted"] == ["telegram"]
    assert "Unusual network activity" in sent[-1][2]


# ------------------------------------------------------------ Android app --
FCM_TOKEN = "fGx1-phone_token:APA91b" + "x" * 100


def test_app_push_register_deliver_and_forget(env):
    client, sent = env
    auth = register(client)
    assert client.post("/api/push/fcm/register", json={"token": FCM_TOKEN}).status_code == 401
    assert client.post("/api/push/fcm/register", json={"token": "bad token!"}, headers=auth).status_code == 422
    assert client.post("/api/push/fcm/register", json={"token": FCM_TOKEN}, headers=auth).status_code == 201
    assert client.post("/api/push/fcm/register", json={"token": FCM_TOKEN}, headers=auth).status_code == 201

    pushed = []
    client.app.state.fcm_sender = lambda tok, title, body, data: pushed.append((tok, title, body, data)) or (True, "sent", False)
    dev = enroll(client, auth)
    inc = {"agent_incident_id": "a1", "kind": "slowdown", "started_at": time.time(), "cause": "cpu_runaway",
           "confidence": 0.93, "summary": "chrome.exe uses 95% CPU",
           "evidence": {"top_process": {"name": "secret-tool.exe", "pid": 9}}}
    r = agent_post(client, dev, "/api/agent/incidents", inc)
    assert r.json()["alerted"] == ["app"]
    tok, title, body, data = pushed[0]
    assert tok == FCM_TOKEN and title == "Slowdown detected on Laptop"
    assert body == "Likely cause: Runaway CPU process · 93% confident"
    assert data["incident_id"] == r.json()["id"]
    assert "secret-tool" not in title + body and "chrome" not in title + body  # headline only

    # A token Google reports as unregistered is removed.
    client.app.state.settings.alert_cooldown_s = 0
    client.app.state.fcm_sender = lambda *a: (False, "404: UNREGISTERED", True)
    assert agent_post(client, dev, "/api/agent/incidents", {**inc, "agent_incident_id": "a2"}).json()["alerted"] == []
    client.app.state.fcm_sender = lambda *a: pushed.append(a) or (True, "sent", False)
    agent_post(client, dev, "/api/agent/incidents", {**inc, "agent_incident_id": "a3"})
    assert len(pushed) == 1
    assert client.post("/api/push/fcm/unregister", json={"token": FCM_TOKEN}, headers=auth).status_code == 200


def test_fcm_sender_signs_and_posts(tmp_path, monkeypatch):
    """Real service-account flow (RS256 JWT -> OAuth token -> FCM v1) with HTTP intercepted."""
    import jwt as pyjwt
    import requests
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from server.fcm import FcmSender, load_sender
    assert load_sender(tmp_path / "missing.json") is None
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    path = tmp_path / "sa.json"
    path.write_text(json.dumps({"project_id": "winsight-test", "client_email": "push@winsight-test.iam",
                                "private_key": pem, "token_uri": "https://oauth2.googleapis.com/token"}))
    calls = []

    def fake_post(url, data=None, json=None, headers=None, timeout=None):
        calls.append((url, data, json, headers))
        r = requests.Response()
        if "oauth2" in url:
            claims = pyjwt.decode(data["assertion"], key.public_key(), algorithms=["RS256"],
                                  audience="https://oauth2.googleapis.com/token")
            assert claims["iss"] == "push@winsight-test.iam" and "firebase.messaging" in claims["scope"]
            r.status_code, r._content = 200, b'{"access_token": "ya29.abc", "expires_in": 3600}'
        elif json["message"]["token"] == "gone-token":
            r.status_code, r._content = 404, b'{"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}'
        else:
            r.status_code, r._content = 200, b'{"name": "projects/winsight-test/messages/1"}'
        return r

    monkeypatch.setattr(requests, "post", fake_post)
    sender = load_sender(path)
    assert isinstance(sender, FcmSender)
    ok, _, gone = sender("live-token", "T", "B", {"incident_id": "i1"})
    assert ok and not gone
    url, _, msg, headers = calls[-1]
    assert url.endswith("/projects/winsight-test/messages:send") and headers["Authorization"] == "Bearer ya29.abc"
    assert msg["message"]["android"]["notification"]["tag"] == "i1"
    ok, _, gone = sender("gone-token", "T", "B", {"incident_id": "i2"})
    assert not ok and gone
    assert sum("oauth2" in c[0] for c in calls) == 1  # access token is cached


def test_remember_me_gives_a_longer_session(env):
    import jwt as pyjwt
    client, _ = env
    register(client)
    body = {"email": "karthik@example.com", "password": "correct-horse"}
    short = client.post("/api/auth/login", json=body).json()["access_token"]
    long = client.post("/api/auth/login", json={**body, "remember": True}).json()["access_token"]
    life = lambda t: (lambda c: c["exp"] - c["iat"])(pyjwt.decode(t, options={"verify_signature": False}))
    assert life(short) == 12 * 3600 and life(long) == 30 * 86400


def test_app_download_hidden_then_served(tmp_path):
    settings = Settings(data_dir=tmp_path)
    client = TestClient(create_app(settings))
    cfg = client.get("/api/config").json()
    assert cfg["app_download"] is None and cfg["app_push"] is False
    assert client.get("/download/app").status_code == 404
    settings.app_apk_path.parent.mkdir(parents=True)
    settings.app_apk_path.write_bytes(b"PK-apk")
    assert client.get("/api/config").json()["app_download"] == "/download/app"
    r = client.get("/download/app")
    assert r.status_code == 200 and r.content == b"PK-apk"
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert client.get("/api/app/latest").status_code == 404  # no version file yet
    settings.app_apk_path.with_suffix(".apk.json").write_text('{"version": "1.0.2", "build": 3}')
    assert client.get("/api/app/latest").json() == {"version": "1.0.2", "build": 3, "url": "/download/app"}


def test_heartbeat_keeps_a_paused_program_as_one_row(tmp_path):
    from server.schemas import HeartbeatIn
    hb = HeartbeatIn.model_validate({"ts": 1.0, "state": "ok", "risk": 0.1, "suspended": [
        {"pid": 16800, "name": "python.exe", "display_name": "Python", "about": "A Python script",
         "count": 43, "tree": True, "can_act": True}]})
    row = hb.suspended[0].model_dump(exclude_none=True)
    assert row["count"] == 43 and row["tree"] is True and row["about"] == "A Python script"


def test_app_headline_for_an_uncertain_diagnosis():
    from types import SimpleNamespace as NS

    from server.notify import app_headline
    inc = NS(kind="slowdown", cause="cpu_runaway", confidence=0.97, uncertain=True)
    assert app_headline(NS(name="Laptop"), inc) == ("Slowdown detected on Laptop",
                                                    "Most likely: Runaway CPU process (97%), not certain")


def test_browsers_check_the_dashboard_for_updates(tmp_path):
    """Every dashboard file tells browsers to ask for a newer copy each time; without a rule they
    kept an old app.js for hours after an update. Unchanged files get a short 304."""
    client = TestClient(create_app(Settings(data_dir=tmp_path)))
    for path in ["/", "/static/app.js", "/static/style.css", "/sw.js", "/manifest.webmanifest"]:
        r = client.get(path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path
    etag = client.get("/static/app.js").headers["etag"]
    again = client.get("/static/app.js", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
