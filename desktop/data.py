"""Read-only access to the agent's local data, for the offline dashboard.

The agent writes everything the dashboard needs on this PC (see agent/main.py):
  <data>/<machine>/<run_id>.db      SQLite: system (1 s), processes (2 s), assessments (5 s)
  <data>/<machine>/incidents.jsonl  every incident update (cause, SHAP explanation, evidence)
  <data>/<machine>/agent.heartbeat  written every 5 s while the agent runs
  <data>/<machine>/suspended.json   processes paused by WinSight
Databases are opened read-only, so the dashboard can never disturb the recording.
"""
import json
import sqlite3
import time
from pathlib import Path

from agent.service import pick_programs, pick_talkers, pick_top

HEARTBEAT_FRESH_S = 30


class LocalData:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self._inc_cache: tuple[float, list[dict]] = (0.0, [])

    # ---------------------------------------------------------------- locate --
    def machine_dir(self) -> Path | None:
        """The machine folder the agent writes to (most recent heartbeat or database)."""
        if not self.data_dir.is_dir():
            return None
        dirs = [d for d in self.data_dir.iterdir() if d.is_dir() and any(d.glob("*.db"))]
        if not dirs:
            return None

        def last_activity(d: Path) -> float:
            files = [*d.glob("*.db"), d / "agent.heartbeat"]
            return max((f.stat().st_mtime for f in files if f.exists()), default=0.0)
        return max(dirs, key=last_activity)

    def databases(self, since: float = 0.0) -> list[Path]:
        """Run databases with data after `since`, oldest first (the agent starts one per run)."""
        d = self.machine_dir()
        if d is None:
            return []
        dbs = sorted(d.glob("*.db"), key=lambda p: p.stat().st_mtime)
        return [p for p in dbs if p.stat().st_mtime >= since] or dbs[-1:]

    def heartbeat(self) -> dict:
        d = self.machine_dir()
        try:
            hb = json.loads((d / "agent.heartbeat").read_text())
        except (OSError, ValueError, TypeError):
            return {"running": False}
        hb["running"] = time.time() - hb.get("ts", 0) < HEARTBEAT_FRESH_S
        return hb

    @staticmethod
    def _query(db: Path, sql: str, args: tuple = ()) -> list[dict]:
        try:
            con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=2)
        except sqlite3.Error:
            return []
        try:
            con.row_factory = sqlite3.Row
            return [dict(r) for r in con.execute(sql, args)]
        except sqlite3.Error:  # table not created yet in a brand-new run
            return []
        finally:
            con.close()

    # --------------------------------------------------------------- status --
    def status(self) -> dict:
        hb = self.heartbeat()
        dbs = self.databases()
        db = dbs[-1] if dbs else None
        out = {"agent": {"running": hb.get("running", False), "machine_id": hb.get("machine_id"),
                         "last_seen": hb.get("ts"), "pid": hb.get("pid")},
               "system": None, "assessment": None, "top_processes": [], "data_dir": str(self.data_dir)}
        if db is None:
            return out
        sysrow = self._query(db, "SELECT * FROM system ORDER BY ts DESC LIMIT 1")
        if sysrow:
            s = sysrow[0]
            lim = s.get("mem_commit_limit_mb")
            out["system"] = {
                "ts": s["ts"], "cpu_pct": s.get("cpu_pct"), "mem_pct": s.get("mem_pct"),
                "commit_pct": 100 * s["mem_committed_mb"] / lim if lim and s.get("mem_committed_mb") else None,
                "disk_busy_pct": s.get("disk_busy_pct"), "disk_free_gb": s.get("disk_free_gb"),
                "net_kbps": ((s.get("net_sent_bps") or 0) + (s.get("net_recv_bps") or 0)) / 1024,
                "net_sent_bps": s.get("net_sent_bps"), "net_recv_bps": s.get("net_recv_bps"),
                "agent_cpu_pct": s.get("agent_cpu_pct"), "agent_rss_mb": s.get("agent_rss_mb")}
        a = self._query(db, "SELECT * FROM assessments ORDER BY ts DESC LIMIT 1")
        out["assessment"] = a[0] if a else None
        procs = self._query(db, "SELECT * FROM processes WHERE ts = (SELECT MAX(ts) FROM processes)")
        out["top_processes"] = pick_top(procs, n=8)
        out["programs"] = pick_programs(procs)
        net = self._query(db, "SELECT * FROM net_procs WHERE ts = (SELECT MAX(ts) FROM net_procs)")
        out["top_network"] = pick_talkers(net, procs)
        meta = dict((r["key"], r["value"]) for r in self._query(db, "SELECT key, value FROM meta"))
        out["agent"].update(version=meta.get("agent_version"), os=meta.get("os"),
                            ram_gb=meta.get("ram_gb"), started=meta.get("start_ts"))
        return out

    # -------------------------------------------------------------- history --
    def history(self, minutes: float = 60, points: int = 360) -> dict:
        """CPU / memory / disk / risk over the last `minutes`, thinned to about `points` samples."""
        since = time.time() - minutes * 60
        sys_rows, risk_rows = [], []
        for db in self.databases(since):
            sys_rows += self._query(db, "SELECT ts, cpu_pct, mem_pct, disk_busy_pct FROM system "
                                        "WHERE ts >= ? ORDER BY ts", (since,))
            risk_rows += self._query(db, "SELECT ts, risk, state FROM assessments WHERE ts >= ? "
                                         "ORDER BY ts", (since,))
        step = max(1, len(sys_rows) // points)
        return {"since": since, "now": time.time(), "system": sys_rows[::step],
                "risk": risk_rows[::max(1, len(risk_rows) // points)],
                "incidents": [{**{k: i.get(k) for k in ("agent_incident_id", "kind", "status", "started_at", "ended_at",
                                                     "cause", "uncertain")},
                               # enough evidence to name the cause ("High CPU use: chrome.exe")
                               "evidence": {k: v for k, v in (i.get("evidence") or {}).items()
                                            if k in ("attribution", "top_process")}}
                              for i in self.incidents(200) if (i.get("ended_at") or time.time()) >= since]}

    # ------------------------------------------------------------ incidents --
    def incidents(self, limit: int = 100) -> list[dict]:
        """Latest state of each incident, newest first."""
        d = self.machine_dir()
        f = d / "incidents.jsonl" if d else None
        if f is None or not f.exists():
            return []
        mtime = f.stat().st_mtime
        if self._inc_cache[0] != mtime:
            latest: dict[str, dict] = {}
            with open(f, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue  # a line being written right now
                    latest[rec.get("agent_incident_id")] = rec
            self._inc_cache = (mtime, sorted(latest.values(), key=lambda r: -(r.get("started_at") or 0)))
        return [self._mark_interrupted(i) for i in self._inc_cache[1][:limit]]

    def _current_incident(self) -> tuple[str | None, float]:
        """(incident the running agent is tracking now, time of its latest assessment)."""
        dbs = self.databases()
        if not dbs or not self.heartbeat().get("running"):
            return None, 0.0
        row = self._query(dbs[-1], "SELECT ts, incident_id FROM assessments ORDER BY ts DESC LIMIT 1")
        return (row[0]["incident_id"], row[0]["ts"]) if row else (None, 0.0)

    def _mark_interrupted(self, inc: dict) -> dict:
        """An incident is only written when it opens, changes or resolves. If the agent stopped
        (PC shut down, agent ended) while one was open, its last record still says "open": show
        it as interrupted, ending at its last recorded check, instead of ongoing forever."""
        if inc.get("status") != "open":
            return inc
        current, last_ts = self._current_incident()
        if last_ts and (inc.get("agent_incident_id") == current or (inc.get("started_at") or 0) > last_ts - 30):
            return inc  # still tracked (or opened so recently the assessment is not stored yet)
        timeline = (inc.get("evidence") or {}).get("timeline") or []
        return {**inc, "status": "interrupted",
                "ended_at": max([t.get("ts") or 0 for t in timeline] + [inc.get("started_at") or 0])}

    def incident(self, incident_id: str) -> dict | None:
        self.incidents(0)  # refresh the cache
        inc = next((i for i in self._inc_cache[1] if i.get("agent_incident_id") == incident_id), None)
        return self._mark_interrupted(inc) if inc else None
