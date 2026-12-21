"""SQLite storage for agent telemetry.

One database file per agent run: data/raw/<machine_id>/<run_id>.db
All timestamps are Unix epoch seconds (UTC, float).
A single writer thread owns the connection; collectors push rows via put().
"""
import queue
import sqlite3
import threading
from pathlib import Path

SCHEMA: dict[str, list[tuple[str, str]]] = {
    "meta": [("key", "TEXT PRIMARY KEY"), ("value", "TEXT")],
    # System-wide counters, every system_interval seconds.
    "system": [
        ("ts", "REAL"),
        ("cpu_pct", "REAL"), ("cpu_perf_pct", "REAL"), ("proc_queue_len", "REAL"),
        ("ctx_switches_ps", "REAL"), ("interrupts_ps", "REAL"),
        ("mem_pct", "REAL"), ("mem_avail_mb", "REAL"),
        ("mem_committed_mb", "REAL"), ("mem_commit_limit_mb", "REAL"),
        ("pages_ps", "REAL"), ("page_faults_ps", "REAL"), ("swap_pct", "REAL"),
        ("disk_read_bps", "REAL"), ("disk_write_bps", "REAL"),
        ("disk_read_iops", "REAL"), ("disk_write_iops", "REAL"),
        ("disk_busy_pct", "REAL"), ("disk_queue_len", "REAL"),
        ("disk_sec_per_transfer", "REAL"), ("disk_free_gb", "REAL"),
        ("net_sent_bps", "REAL"), ("net_recv_bps", "REAL"),
        ("fg_pid", "INTEGER"), ("user_idle_s", "REAL"),
        ("agent_cpu_pct", "REAL"), ("agent_rss_mb", "REAL"),
    ],
    # Aggregate process statistics, every process_interval seconds.
    "proc_summary": [
        ("ts", "REAL"), ("n_procs", "INTEGER"), ("n_threads", "INTEGER"),
        ("n_handles", "INTEGER"), ("total_private_mb", "REAL"),
        ("n_new", "INTEGER"), ("n_exited", "INTEGER"),
    ],
    # Top-K processes by CPU, private memory, I/O and handles (union).
    "processes": [
        ("ts", "REAL"), ("pid", "INTEGER"), ("ppid", "INTEGER"),
        ("name", "TEXT"), ("exe", "TEXT"), ("create_time", "REAL"),
        ("cpu_pct", "REAL"), ("rss_mb", "REAL"), ("private_mb", "REAL"),
        ("num_threads", "INTEGER"), ("num_handles", "INTEGER"),
        ("read_bps", "REAL"), ("write_bps", "REAL"), ("role", "TEXT"),
        # "other" I/O (neither file read nor write): mostly network traffic of the process
        ("other_bps", "REAL"),
    ],
    # Process start / exit events (for the incident timeline and suspicious-activity cues).
    "proc_events": [
        ("ts", "REAL"), ("kind", "TEXT"), ("pid", "INTEGER"), ("ppid", "INTEGER"),
        ("name", "TEXT"), ("exe", "TEXT"), ("cmdline", "TEXT"), ("create_time", "REAL"),
    ],
    # Network: protocol counters, packets on the network cards, connection counts (no addresses).
    "network": [
        ("ts", "REAL"), ("tcp_est", "REAL"), ("tcp_fail_ps", "REAL"), ("tcp_reset_ps", "REAL"),
        ("tcp_open_ps", "REAL"), ("tcp_retx_ps", "REAL"), ("tcp_seg_ps", "REAL"),
        ("udp_rx_ps", "REAL"), ("udp_noport_ps", "REAL"), ("nic_rx_pps", "REAL"), ("nic_tx_pps", "REAL"),
        ("nic_drop_ps", "REAL"), ("intr_pct", "REAL"), ("dpc_pct", "REAL"),
        ("n_conns", "INTEGER"), ("n_syn_sent", "INTEGER"), ("n_remote_ips", "INTEGER"),
        ("top_remote_ips_60s", "INTEGER"), ("top_syn", "INTEGER"),
    ],
    # Programs with the most remote addresses / half-open connections (counts only, no addresses).
    "net_procs": [
        ("ts", "REAL"), ("pid", "INTEGER"), ("name", "TEXT"), ("n_conn", "INTEGER"), ("n_est", "INTEGER"),
        ("n_syn", "INTEGER"), ("n_remote_ips", "INTEGER"), ("remote_ips_60s", "INTEGER"),
    ],
    # Windows event log records.
    "events": [
        ("ts", "REAL"), ("channel", "TEXT"), ("record_id", "INTEGER"),
        ("provider", "TEXT"), ("event_id", "INTEGER"), ("level", "INTEGER"),
        ("task", "INTEGER"), ("pid", "INTEGER"), ("message", "TEXT"),
    ],
    # Browser tab processes using noticeable CPU or memory (only with the browser extension linked).
    "browser_tabs": [
        ("ts", "REAL"), ("pid", "INTEGER"), ("browser", "TEXT"), ("tab_id", "INTEGER"), ("site", "TEXT"),
        ("frame", "TEXT"), ("visible", "INTEGER"), ("audible", "INTEGER"), ("cpu_pct", "REAL"),
        ("private_mb", "REAL"),
    ],
    # Live engine output (one row per evaluation) - lets the live system be evaluated offline.
    "assessments": [
        ("ts", "REAL"), ("risk", "REAL"), ("state", "TEXT"), ("cause", "TEXT"),
        ("confidence", "REAL"), ("uncertain", "INTEGER"), ("slow", "INTEGER"), ("exhausted", "INTEGER"),
        ("incident_id", "TEXT"),
    ],
    # Responsiveness probe: ground-truth signal for "the machine feels slow".
    "probe": [
        ("ts", "REAL"), ("compute_ms", "REAL"), ("io_ms", "REAL"),
        ("alloc_ms", "REAL"), ("spawn_ms", "REAL"), ("resume_ms", "REAL"),
    ],
}


PRUNE = "__prune__"


class Storage:
    def __init__(self, path: Path, flush_interval: float = 1.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._q: queue.Queue = queue.Queue()
        self._flush_interval = flush_interval
        self._stop = threading.Event()
        self.rows_written: dict[str, int] = {t: 0 for t in SCHEMA}
        self._thread = threading.Thread(target=self._run, name="storage", daemon=True)
        self._thread.start()

    def put(self, table: str, rows: list[dict]) -> None:
        if rows:
            self._q.put((table, rows))

    def prune(self, before_ts: float) -> None:
        """Delete rows older than `before_ts` (bounded disk use for always-on installs).

        SQLite reuses the freed pages, so the file stops growing once it reaches the
        retention size.
        """
        self._q.put((PRUNE, before_ts))

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    # -- writer thread -------------------------------------------------------
    @staticmethod
    def _add(batch: dict, table: str, rows) -> None:
        if table == PRUNE:
            batch.setdefault(PRUNE, []).append(rows)  # rows = cutoff timestamp
        else:
            batch.setdefault(table, []).extend(rows)

    def _run(self) -> None:
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        for table, cols in SCHEMA.items():
            conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(f'{c} {t}' for c, t in cols)})")
            have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            for c, t in cols:  # database from an older agent version: add new columns
                if c not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {c} {t}")
            if cols[0][0] == "ts":
                conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_ts ON {table}(ts)")
        conn.commit()

        while not (self._stop.is_set() and self._q.empty()):
            batch: dict[str, list[dict]] = {}
            try:
                table, rows = self._q.get(timeout=self._flush_interval)
                self._add(batch, table, rows)
                while True:  # drain whatever else is queued
                    table, rows = self._q.get_nowait()
                    self._add(batch, table, rows)
            except queue.Empty:
                pass
            cutoff = batch.pop(PRUNE, None)
            if cutoff:
                for t, cols in SCHEMA.items():
                    if cols[0][0] == "ts":
                        conn.execute(f"DELETE FROM {t} WHERE ts < ?", (max(cutoff),))
                conn.commit()
            for table, rows in batch.items():
                cols = [c for c, _ in SCHEMA[table]]
                verb = "INSERT OR REPLACE" if table == "meta" else "INSERT"
                sql = f"{verb} INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
                conn.executemany(sql, [tuple(r.get(c) for c in cols) for r in rows])
                self.rows_written[table] += len(rows)
            if batch:
                conn.commit()
        conn.close()
