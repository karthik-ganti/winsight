"""WinPerf telemetry agent.

Usage:
    python -m agent                       # run until Ctrl+C
    python -m agent --duration 600        # run for 10 minutes
    python -m agent --machine-id laptop2 --out data/raw
"""
import argparse
import json
import logging
import os
import platform
import socket
import threading
import time
from pathlib import Path

import psutil

from .collectors import EventLogCollector, ProcessCollector, ResponsivenessProbe, SystemCollector
from .storage import Storage

AGENT_VERSION = "0.2.0"  # 0.2: resume probe
log = logging.getLogger("agent")


def default_machine_id() -> str:
    return socket.gethostname().lower()


class Loop(threading.Thread):
    """Calls collector.sample() on a fixed schedule and pushes rows to storage."""

    def __init__(self, name, collector, interval, storage, stop):
        super().__init__(name=name, daemon=True)
        self.collector, self.interval, self.storage, self.stop = collector, interval, storage, stop
        self.last: dict = {}
        self.overruns = 0

    def run(self):
        next_t = time.monotonic()
        while not self.stop.is_set():
            try:
                rows = self.collector.sample()
                for table, r in rows.items():
                    self.storage.put(table, r)
                    if r:
                        self.last[table] = r[-1]
            except Exception:
                log.exception("collector %s failed", self.name)
            next_t += self.interval
            delay = next_t - time.monotonic()
            if delay < 0:  # collector slower than its interval: skip ahead, don't pile up
                self.overruns += 1
                next_t = time.monotonic()
                delay = 0
            self.stop.wait(delay)
        self.collector.close()


def machine_meta(machine_id: str, run_id: str, cfg: dict) -> list[dict]:
    vm = psutil.virtual_memory()
    meta = {
        "machine_id": machine_id,
        "run_id": run_id,
        "agent_version": AGENT_VERSION,
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "cpu": platform.processor(),
        "cpu_logical": psutil.cpu_count(),
        "cpu_physical": psutil.cpu_count(logical=False),
        "ram_gb": round(vm.total / 1024 ** 3, 2),
        "boot_time": psutil.boot_time(),
        "start_ts": time.time(),
        "config": json.dumps(cfg),
    }
    return [{"key": k, "value": str(v)} for k, v in meta.items()]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="agent", description="WinPerf telemetry agent")
    ap.add_argument("--machine-id", default=default_machine_id())
    ap.add_argument("--out", default="data/raw", help="output directory")
    ap.add_argument("--duration", type=float, default=None, help="seconds to run (default: until Ctrl+C)")
    ap.add_argument("--system-interval", type=float, default=1.0)
    ap.add_argument("--process-interval", type=float, default=2.0)
    ap.add_argument("--event-interval", type=float, default=5.0)
    ap.add_argument("--probe-interval", type=float, default=2.0)
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--security-log", action="store_true", help="also read the Security log (needs admin)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    run_id = time.strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out) / args.machine_id
    db_path = out_dir / f"{run_id}.db"
    heartbeat = out_dir / "agent.heartbeat"
    storage = Storage(db_path)
    storage.put("meta", machine_meta(args.machine_id, run_id, vars(args)))

    channels = ("System", "Application") + (("Security",) if args.security_log else ())
    stop = threading.Event()
    events = EventLogCollector(channels)
    loops = [
        Loop("system", SystemCollector(), args.system_interval, storage, stop),
        Loop("processes", ProcessCollector(args.top_k), args.process_interval, storage, stop),
        Loop("events", events, args.event_interval, storage, stop),
        Loop("probe", ResponsivenessProbe(), args.probe_interval, storage, stop),
    ]
    for lp in loops:
        lp.start()

    log.info("agent %s started: machine=%s db=%s channels=%s",
             AGENT_VERSION, args.machine_id, db_path, events.channels)
    t0 = time.time()
    try:
        while not stop.is_set():
            stop.wait(5)
            _write_heartbeat(heartbeat, args.machine_id, run_id, db_path)
            if not args.quiet:
                _status(loops, storage, time.time() - t0)
            if args.duration and time.time() - t0 >= args.duration:
                break
    except KeyboardInterrupt:
        log.info("stopping (Ctrl+C)")
    finally:
        stop.set()
        for lp in loops:
            lp.join(timeout=15)
        storage.put("meta", [{"key": "end_ts", "value": str(time.time())},
                             {"key": "overruns", "value": json.dumps({lp.name: lp.overruns for lp in loops})}])
        storage.close()
        try:
            heartbeat.unlink()
        except OSError:
            pass
        log.info("stopped. rows written: %s", storage.rows_written)


def _write_heartbeat(path: Path, machine_id: str, run_id: str, db_path: Path) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"machine_id": machine_id, "run_id": run_id,
                               "db": str(db_path), "ts": time.time(), "pid": os.getpid()}))
    os.replace(tmp, path)


def _status(loops, storage, elapsed: float) -> None:
    by = {lp.name: lp for lp in loops}
    s = by["system"].last.get("system", {})
    p = by["probe"].last.get("probe", {})
    print(
        f"[{elapsed:6.0f}s] cpu={s.get('cpu_pct', 0):5.1f}% mem={s.get('mem_pct', 0):5.1f}% "
        f"diskq={s.get('disk_queue_len') or 0:4.1f} probe={p.get('compute_ms', 0):6.1f}ms/"
        f"{p.get('io_ms') or 0:6.1f}ms events={storage.rows_written['events']} "
        f"agent={s.get('agent_cpu_pct', 0):.2f}%cpu {s.get('agent_rss_mb', 0):.0f}MB",
        flush=True,
    )


if __name__ == "__main__":
    main()
