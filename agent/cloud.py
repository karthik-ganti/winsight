"""Cloud connection: enrollment, signed heartbeats/incidents, command results.

The agent only makes outbound HTTPS requests; it never listens on a port.
Enroll once:   python -m agent enroll --server https://your-server --code ABCD2345
"""
import json
import logging
import platform
import socket
from pathlib import Path

import requests

from protocol import sign_request_headers

log = logging.getLogger("agent.cloud")
DEFAULT_CONFIG = Path("data") / "agent_cloud.json"


def enroll(server: str, code: str, config_path: Path = DEFAULT_CONFIG, agent_version: str = "",
           hostname: str | None = None) -> dict:
    r = requests.post(f"{server.rstrip('/')}/api/agent/enroll", timeout=15, json={
        "code": code, "hostname": hostname or socket.gethostname(),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "agent_version": agent_version})
    if r.status_code != 201:
        raise RuntimeError(f"enrollment failed ({r.status_code}): {r.text[:200]}")
    cfg = {"server": server.rstrip("/"), **r.json()}
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(cfg, indent=2))
    return cfg


class CloudClient:
    def __init__(self, cfg: dict, timeout: float = 10.0):
        self.server, self.device_id, self.secret = cfg["server"], cfg["device_id"], cfg["device_secret"]
        self.public_key = cfg["command_public_key"]
        self.timeout = timeout
        self.session = requests.Session()

    @classmethod
    def from_file(cls, path: Path = DEFAULT_CONFIG) -> "CloudClient | None":
        path = Path(path)
        return cls(json.loads(path.read_text())) if path.exists() else None

    def _post(self, path: str, payload: dict) -> dict:
        body = json.dumps(payload, default=_json_default).encode()
        headers = sign_request_headers(self.device_id, self.secret, "POST", path, body)
        headers["Content-Type"] = "application/json"
        r = self.session.post(self.server + path, data=body, headers=headers, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def heartbeat(self, payload: dict) -> list[dict]:
        return self._post("/api/agent/heartbeat", payload).get("commands", [])

    def incident(self, payload: dict) -> dict:
        return self._post("/api/agent/incidents", payload)

    def command_result(self, command_id: str, result: dict) -> None:
        self._post(f"/api/agent/commands/{command_id}/result", result)


def _json_default(o):
    try:
        return float(o)
    except (TypeError, ValueError):
        return str(o)
