"""Background loops for live inference and the cloud connection."""
import json
import logging
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from agent.browser import role_label
from agent.browser_link import LINK
from agent.programs import enrich as program_fields, group_programs

if TYPE_CHECKING:  # the ML engine is optional (pandas, xgboost); never import it just for typing
    from .live import Engine

log = logging.getLogger("agent.service")
INCIDENT_FIELDS = ("agent_incident_id", "kind", "status", "started_at", "ended_at", "risk", "cause",
                   "confidence", "uncertain", "summary", "explanation", "evidence", "recommendations")


class LiveLoop(threading.Thread):
    """Scores the live window every `interval` s and maintains incidents."""

    def __init__(self, engine: "Engine", storage, stop: threading.Event, incident_log: Path,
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


class LatestSnapshot:
    """Storage wrapper that remembers the newest system row and process sample.

    Lets the heartbeat show live metrics and a process list (for remote actions) even when
    no trained models are installed and the live engine is not running.
    """

    def __init__(self, storage):
        self.storage = storage
        self.system: dict = {}
        self.processes: list[dict] = []
        self.net_procs: list[dict] = []
        self._ts = None

    def put(self, table: str, rows: list[dict]) -> None:
        self.storage.put(table, rows)
        if table == "system" and rows:
            self.system = rows[-1]
        elif table == "processes" and rows:
            ts = rows[-1].get("ts")
            self.processes = [r for r in rows if r.get("ts") == ts]
        elif table == "net_procs":
            self.net_procs = rows  # one sample (latest) per put

    def __getattr__(self, name):
        return getattr(self.storage, name)

    def summary(self) -> dict:
        s = self.system
        lim = s.get("mem_commit_limit_mb")
        commit = (100 * s["mem_committed_mb"] / lim) if lim and s.get("mem_committed_mb") is not None else None
        return {"cpu_pct": s.get("cpu_pct"), "mem_pct": s.get("mem_pct"), "commit_pct": commit,
                "disk_busy_pct": s.get("disk_busy_pct"), "top_processes": pick_top(self.processes),
                "programs": pick_programs(self.processes),
                "net_sent_bps": s.get("net_sent_bps"), "net_recv_bps": s.get("net_recv_bps"),
                "top_network": pick_talkers(self.net_procs, self.processes)}


def pick_talkers(net_procs: list[dict], procs: list[dict], n: int = 5) -> list[dict]:
    """Programs with remote connections, busiest network traffic first (counts only, no addresses)."""
    rate = {r.get("pid"): r.get("other_bps") for r in procs}
    out = [{"pid": int(r["pid"]), "name": str(r.get("name") or "?"), "net_bps": rate.get(r["pid"]),
            "remote_ips_60s": int(r.get("remote_ips_60s") or 0), "connections": int(r.get("n_conn") or 0),
            "half_open": int(r.get("n_syn") or 0)}
           for r in net_procs if (r.get("remote_ips_60s") or r.get("n_syn"))]
    return sorted(out, key=lambda t: (-(t["net_bps"] or 0), -t["remote_ips_60s"]))[:n]


def _proc(r: dict) -> dict:
    label = role_label(r.get("name"), r.get("role"))
    return {"pid": int(r["pid"]), "name": str(r.get("name") or "?"), "exe": r.get("exe"),
            "create_time": r.get("create_time"), "cpu_pct": r.get("cpu_pct"),
            "private_mb": r.get("private_mb"), "handles": r.get("num_handles"),
            **({"role": r.get("role"), "role_label": label} if label else {})}


def pick_top(rows: list[dict], n: int = 6) -> list[dict]:
    """Busiest processes by CPU *and* by memory (a memory hog may use almost no CPU), with plain
    program names and whether WinSight may act on them (agent/programs.py)."""
    def key(field):
        return lambda r: -(r.get(field) or 0)
    chosen, seen = [], set()
    for r in sorted(rows, key=key("cpu_pct"))[:n] + sorted(rows, key=key("private_mb"))[:n]:
        if r.get("pid") in seen:
            continue
        seen.add(r.get("pid"))
        chosen.append(_proc(r))
    program_fields(chosen)
    for c in chosen:
        c.pop("exe", None)
    return LINK.enrich(sorted(chosen, key=lambda r: -(r.get("cpu_pct") or 0)))


def pick_programs(rows: list[dict], n: int = 8) -> list[dict]:
    """The busiest programs (all processes of one program together), e.g. "Google Chrome, 21
    processes, CPU 14%". Each entry keeps its busiest process's pid for actions."""
    procs = [_proc(r) for r in rows if r.get("pid") is not None]
    program_fields(procs)
    return LINK.enrich(group_programs(procs, n))


class CloudLoop(threading.Thread):
    """Heartbeats, incident uploads (with retry) and remote command execution."""

    OUTBOX_MAX = 500

    def __init__(self, client, live: LiveLoop | None, executor, stop: threading.Event,
                 agent_version: str, interval: float = 15.0, snapshot: LatestSnapshot | None = None,
                 outbox_file: Path | None = None):
        super().__init__(name="cloud", daemon=True)
        self.client, self.live, self.executor, self.stop = client, live, executor, stop
        self.snapshot = snapshot
        self.agent_version, self.interval = agent_version, interval
        # Incident updates not yet uploaded; kept on disk so an offline period survives a restart.
        self.outbox_file = Path(outbox_file) if outbox_file else None
        self._lock = threading.Lock()
        self.outbox: list[dict] = self._load_outbox()
        self.connected = False

    def submit_incident(self, payload: dict) -> None:
        with self._lock:
            self.outbox.append(payload)
            del self.outbox[:-self.OUTBOX_MAX]
            self._save_outbox()

    def _load_outbox(self) -> list[dict]:
        if not self.outbox_file or not self.outbox_file.exists():
            return []
        try:
            return json.loads(self.outbox_file.read_text(encoding="utf-8"))[-self.OUTBOX_MAX:]
        except (OSError, ValueError):
            return []

    def _save_outbox(self) -> None:
        if not self.outbox_file:
            return
        try:
            tmp = self.outbox_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.outbox), encoding="utf-8")
            tmp.replace(self.outbox_file)
        except OSError as exc:
            log.warning("could not save incident outbox: %s", exc)

    def run(self) -> None:
        while not self.stop.is_set():
            self._flush_incidents()
            hb = self.heartbeat_payload()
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

    def heartbeat_payload(self) -> dict:
        a = (self.live.last if self.live else None) or {}
        snap = self.snapshot.summary() if self.snapshot else {}
        get = lambda k: a.get(k) if a.get(k) is not None else snap.get(k)  # noqa: E731
        hb = {"ts": time.time(), "agent_version": self.agent_version,
              "cpu_pct": get("cpu_pct"), "mem_pct": get("mem_pct"), "commit_pct": get("commit_pct"),
              "disk_busy_pct": get("disk_busy_pct"), "risk": a.get("risk"), "state": a.get("state", "ok"),
              "top_processes": (snap.get("top_processes") or a.get("top_processes") or [])[:12],
              "programs": (snap.get("programs") or [])[:10],
              "net_sent_bps": snap.get("net_sent_bps"), "net_recv_bps": snap.get("net_recv_bps"),
              "top_network": snap.get("top_network") or [],
              "suspended": self.executor.suspended_list() if self.executor else []}
        return hb

    def _flush_incidents(self) -> None:
        with self._lock:
            pending = list(self.outbox)
        if not pending:
            return
        # Only the latest state of each incident is sent: one that opened and resolved while
        # offline arrives once as resolved instead of raising a stale alert.
        latest: dict = {}
        for p in pending:
            key = p.get("agent_incident_id")
            latest.pop(key, None)
            latest[key] = p
        sent = set()
        for key, p in latest.items():
            try:
                self.client.incident(p)
            except Exception:
                break  # still offline: keep the rest (in order) for the next round
            sent.add(key)
        with self._lock:
            n = len(pending)  # updates submitted meanwhile (after the snapshot) are kept
            self.outbox = [p for p in self.outbox[:n] if p.get("agent_incident_id") not in sent] \
                + self.outbox[n:]
            self._save_outbox()

    def _run_command(self, cmd: dict) -> None:
        cid = (cmd.get("payload") or {}).get("id")
        result = self.executor.handle(cmd) if self.executor else {"status": "rejected",
                                                                  "detail": "actions disabled"}
        log.info("command %s -> %s (%s)", cid, result["status"], result.get("detail"))
        try:
            self.client.command_result(cid, result)
        except Exception as exc:
            log.warning("could not report command result: %s", exc)
