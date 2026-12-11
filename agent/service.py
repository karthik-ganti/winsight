"""Background loops for live inference and the cloud connection."""
import json
import logging
import queue
import threading
import time
from pathlib import Path

from .live import Engine

log = logging.getLogger("agent.service")
INCIDENT_FIELDS = ("agent_incident_id", "kind", "status", "started_at", "ended_at", "risk", "cause",
                   "confidence", "uncertain", "summary", "explanation", "evidence", "recommendations")


class LiveLoop(threading.Thread):
    """Scores the live window every `interval` s and maintains incidents."""

    def __init__(self, engine: Engine, storage, stop: threading.Event, incident_log: Path,
                 interval: float = 5.0, on_incident=None):
        super().__init__(name="live", daemon=True)
        self.engine, self.storage, self.stop, self.interval = engine, storage, stop, interval
        self.incident_log = Path(incident_log)
        self.on_incident = on_incident
        self.last: dict = {}

    def run(self) -> None:
        while not self.stop.wait(self.interval):
            try:
                a = self.engine.assess()
                if a is None:
                    continue
                inc, changed = self.engine.update_incident(a)
                self.last = a
                self.storage.put("assessments", [{
                    "ts": a["ts"], "risk": a["risk"], "state": a["state"], "cause": a["cause"],
                    "confidence": a["confidence"], "uncertain": int(a["uncertain"]),
                    "slow": int(a["slow"]), "exhausted": int(a["exhausted"]),
                    "incident_id": inc["agent_incident_id"] if inc else None}])
                if inc is not None and changed:
                    payload = {k: inc.get(k) for k in INCIDENT_FIELDS}
                    payload["evidence"] = {**(inc.get("evidence") or {}), "timeline": inc.get("timeline", [])}
                    with open(self.incident_log, "a", encoding="utf8") as f:
                        f.write(json.dumps(payload, default=str) + "\n")
                    log.info("incident %s: %s", inc["status"], inc.get("summary"))
                    if self.on_incident:
                        self.on_incident(payload)
            except Exception:
                log.exception("live assessment failed")


class CloudLoop(threading.Thread):
    """Heartbeats, incident uploads (with retry) and remote command execution."""

    def __init__(self, client, live: LiveLoop | None, executor, stop: threading.Event,
                 agent_version: str, interval: float = 15.0):
        super().__init__(name="cloud", daemon=True)
        self.client, self.live, self.executor, self.stop = client, live, executor, stop
        self.agent_version, self.interval = agent_version, interval
        self.outbox: queue.Queue = queue.Queue(maxsize=500)
        self.connected = False

    def submit_incident(self, payload: dict) -> None:
        try:
            self.outbox.put_nowait(payload)
        except queue.Full:
            pass

    def run(self) -> None:
        while not self.stop.is_set():
            self._flush_incidents()
            a = self.live.last if self.live else {}
            hb = {"ts": time.time(), "agent_version": self.agent_version,
                  "cpu_pct": a.get("cpu_pct"), "mem_pct": a.get("mem_pct"),
                  "commit_pct": a.get("commit_pct"), "disk_busy_pct": a.get("disk_busy_pct"),
                  "risk": a.get("risk"), "state": a.get("state", "ok"),
                  "top_processes": a.get("top_processes", [])[:8]}
            try:
                commands = self.client.heartbeat(hb)
                if not self.connected:
                    log.info("connected to %s", self.client.server)
                self.connected = True
                for cmd in commands:
                    threading.Thread(target=self._run_command, args=(cmd,), daemon=True).start()
            except Exception as exc:
                if self.connected:
                    log.warning("cloud unreachable: %s", exc)
                self.connected = False
            self.stop.wait(self.interval)

    def _flush_incidents(self) -> None:
        pending = []
        while not self.outbox.empty():
            pending.append(self.outbox.get_nowait())
        for i, p in enumerate(pending):
            try:
                self.client.incident(p)
            except Exception:
                for rest in pending[i:]:  # keep order; retry next round
                    self.submit_incident(rest)
                return

    def _run_command(self, cmd: dict) -> None:
        cid = (cmd.get("payload") or {}).get("id")
        result = self.executor.handle(cmd) if self.executor else {"status": "rejected",
                                                                  "detail": "actions disabled"}
        log.info("command %s -> %s (%s)", cid, result["status"], result.get("detail"))
        try:
            self.client.command_result(cid, result)
        except Exception as exc:
            log.warning("could not report command result: %s", exc)
