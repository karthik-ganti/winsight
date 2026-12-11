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
