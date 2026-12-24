"""WinPerf telemetry agent.

Usage:
    python -m agent                       # run until Ctrl+C
    python -m agent --duration 600        # run for 10 minutes
    python -m agent --machine-id laptop2 --out data/raw
    python -m agent enroll --server URL --code CODE   # connect to a WinSight server
    python -m agent connect                          # the same, asking for the code
    python -m agent install | uninstall | status     # start hidden at every logon
    python -m agent browser setup | remove | status  # link the browser extension (tab names)

A custom --machine-id (also for enroll and install) replaces the PC's hostname in everything
the agent records or sends, so a borrowed PC never shows up under its owner's name.
"""
import argparse
import json
import logging
import os
import re
import socket
import threading
import time
from pathlib import Path

import psutil

from . import paths, sysinfo
from .collectors import (EventLogCollector, NetworkCollector, ProcessCollector, ResponsivenessProbe,
                         SystemCollector)
from .storage import Storage

AGENT_VERSION = "0.8.5"  # 0.2: resume probe; 0.3: live engine + cloud; 0.4: browser roles; 0.5: installer; 0.6: offline dashboard + outbox; 0.7: browser extension (tab names); 0.7.1: one math thread (-1 GB commit); 0.8: network watch; 0.8.1: plain program names, admin-rights notes, kept diagnosis; 0.8.2: worker-pool parent found; 0.8.3: keeps the peak program while the load fades; 0.8.4: common program names, whole-program actions, fresh summary; 0.8.5: new look for the PC app
log = logging.getLogger("agent")


def default_machine_id() -> str:
    return socket.gethostname().lower()


def machine_id_arg(value: str) -> str:
    """argparse type: the id becomes a folder name and a dashboard label."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", value):
        raise argparse.ArgumentTypeError("use 1-40 letters, digits, '-' or '_'")
    return value


def reported_hostname(machine_id: str | None = None) -> str:
    """Hostname to record or send: the real one, unless a custom machine id hides it."""
    if machine_id and machine_id.lower() != default_machine_id():
        return machine_id
    return socket.gethostname()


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
        "hostname": reported_hostname(machine_id),
        "os": sysinfo.os_description(),
        "cpu": sysinfo.cpu_name(),
        "cpu_logical": psutil.cpu_count(),
        "cpu_physical": psutil.cpu_count(logical=False),
        "ram_gb": round(vm.total / 1024 ** 3, 2),
        "boot_time": psutil.boot_time(),
        "start_ts": time.time(),
        "config": json.dumps(cfg),
    }
    return [{"key": k, "value": str(v)} for k, v in meta.items()]


def _single_instance() -> bool:
    """Only one installed agent per user session (named mutex, released when the process ends)."""
    import win32api
    import win32event
    import winerror
    global _MUTEX
    _MUTEX = win32event.CreateMutex(None, False, "Local\\WinSightAgent")
    return win32api.GetLastError() != winerror.ERROR_ALREADY_EXISTS


def enroll_main(argv) -> int:
    from .cloud import enroll
    ap = argparse.ArgumentParser(prog="agent enroll", description="Connect this PC to a WinSight server")
    ap.add_argument("--server", required=True, help="e.g. https://winsight.example.com")
    ap.add_argument("--code", required=True, help="enrollment code from the dashboard")
    ap.add_argument("--config", default=str(paths.default_cloud_config()))
    ap.add_argument("--machine-id", type=machine_id_arg, default=None,
                    help="name shown on the dashboard instead of this PC's hostname")
    ap.add_argument("--result-file", default=None, help=argparse.SUPPRESS)  # read by the installer
    args = ap.parse_args(argv)
    try:
        cfg = enroll(args.server, args.code, Path(args.config), AGENT_VERSION,
                     hostname=reported_hostname(args.machine_id))
    except Exception as exc:  # noqa: BLE001 - every failure becomes a message for the user
        msg = enroll_error_text(exc)
        _write_result(args.result_file, msg)
        print(msg)
        return 1
    _write_result(args.result_file, "ok")
    print(f"enrolled as device {cfg['device_id']}; settings saved to {args.config}")
    return 0


def enroll_error_text(exc: Exception) -> str:
    import requests
    text = str(exc)
    if "Invalid or expired" in text:
        return ("The enrollment code is wrong, already used or expired (codes are valid for a short "
                "time). Create a new one on the dashboard: Devices > Add device.")
    if isinstance(exc, requests.exceptions.SSLError):
        return "Could not make a secure connection to the server (certificate problem)."
    if isinstance(exc, requests.RequestException):
        return "Could not reach the server. Check the address and the internet connection."
    return f"Enrollment failed: {text[:300]}"


def _write_result(path: str | None, text: str) -> None:
    if path:
        Path(path).write_text(text, encoding="utf-8")


def connect_main(argv) -> int:
    """Interactive enrollment for the Start menu shortcut, then restart the installed agent."""
    ap = argparse.ArgumentParser(prog="winsight connect")
    ap.add_argument("--server", default=None)
    args = ap.parse_args(argv)
    print("Connect this PC to your WinSight dashboard.\n"
          "On the dashboard open Devices > Add device to get an enrollment code.\n")
    server = args.server or input("Server address (e.g. https://winsight.example.com): ").strip()
    while True:
        code = input("Enrollment code (empty to cancel): ").strip()
        if not code:
            return 1
        if enroll_main(["--server", server, "--code", code]) == 0:
            break
    if paths.FROZEN:
        _restart_installed_agent()
        print("The agent was restarted and now reports to the dashboard.")
    input("Press Enter to close.")
    return 0


def _restart_installed_agent() -> None:
    import subprocess
    subprocess.run(["taskkill", "/F", "/IM", "WinSightAgent.exe"], capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    link = (Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            / "Startup" / "WinSight Agent.lnk")
    if link.exists():  # same arguments as at logon (e.g. --no-actions)
        os.startfile(link)


def main(argv=None) -> None:
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["enroll"]:
        return enroll_main(argv[1:])
    if argv[:1] == ["connect"]:
        return connect_main(argv[1:])
    if argv[:1] == ["browser"]:
        from .browser_setup import browser_main
        return browser_main(argv[1:])
    if argv[:1] and argv[0] in ("install", "uninstall", "status"):
        from .autostart import autostart_main
        return autostart_main(argv)
    ap = argparse.ArgumentParser(prog="agent", description="WinSight telemetry agent")
    ap.add_argument("--machine-id", type=machine_id_arg, default=default_machine_id())
    ap.add_argument("--out", default=str(paths.default_out()), help="output directory")
    ap.add_argument("--duration", type=float, default=None, help="seconds to run (default: until Ctrl+C)")
    ap.add_argument("--system-interval", type=float, default=1.0)
    ap.add_argument("--process-interval", type=float, default=2.0)
    ap.add_argument("--event-interval", type=float, default=5.0)
    ap.add_argument("--probe-interval", type=float, default=2.0)
    ap.add_argument("--network-interval", type=float, default=2.0)
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--security-log", action="store_true", help="also read the Security log (needs admin)")
    ap.add_argument("--quiet", action="store_true", default=paths.FROZEN)
    ap.add_argument("--models", default=str(paths.default_models()), help="trained models for live inference")
    ap.add_argument("--no-live", action="store_true", help="collect only, no live inference")
    ap.add_argument("--cloud-config", default=str(paths.default_cloud_config()))
    ap.add_argument("--no-actions", action="store_true", help="never execute remote actions")
    ap.add_argument("--retention-hours", type=float, default=paths.DEFAULT_RETENTION_HOURS,
                    help="delete telemetry older than this (0 = keep everything, for data collection)")
    ap.add_argument("--log-file", default=paths.default_log_file(),
                    help="log to this file (rotated) instead of the console")
    args = ap.parse_args(argv)
    if paths.FROZEN and not _single_instance():
        return  # the installed agent is already running (logon start + manual start)

    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    if args.log_file:
        from logging.handlers import RotatingFileHandler
        Path(args.log_file).parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format=fmt, handlers=[
            RotatingFileHandler(args.log_file, maxBytes=5_000_000, backupCount=2, encoding="utf-8")])
    else:
        logging.basicConfig(level=logging.INFO, format=fmt)

    run_id = time.strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out) / args.machine_id
    db_path = out_dir / f"{run_id}.db"
    heartbeat = out_dir / "agent.heartbeat"
    storage = Storage(db_path)
    storage.put("meta", machine_meta(args.machine_id, run_id, vars(args)))

    stop = threading.Event()
    live_loop, extra = None, []
    # Live inference and the cloud link are optional: a data-collection machine needs only
    # psutil + pywin32, so their heavier dependencies are imported only when actually used.
    if not args.no_live:
        if not any(Path(args.models).glob("*.joblib")):
            log.warning("no trained models in %s - running in collect-only mode", args.models)
        else:
            try:
                from .live import Engine, LiveBuffer, TeeStorage
            except ImportError as exc:
                log.warning("live inference unavailable (%s) - running in collect-only mode", exc)
            else:
                buffer = LiveBuffer()
                engine = Engine(Path(args.models), buffer)
                if engine.ready:
                    storage = TeeStorage(storage, buffer)
                    from .service import LiveLoop
                    live_loop = LiveLoop(engine, storage, stop, out_dir / "incidents.jsonl")
                    extra.append(live_loop)
                else:
                    log.warning("incomplete models in %s - running in collect-only mode", args.models)
    client = None
    if Path(args.cloud_config).exists():
        from .cloud import CloudClient
        client = CloudClient.from_file(Path(args.cloud_config))
    if client is not None:
        from .actions import ActionExecutor
        from .service import CloudLoop, LatestSnapshot
        storage = snapshot = LatestSnapshot(storage)
        executor = None
        if not args.no_actions:
            probe = (lambda: {k: live_loop.last.get(k) for k in ("risk", "state", "cpu_pct", "mem_pct")}
                     ) if live_loop else None
            executor = ActionExecutor(client.device_id, client.public_key,
                                      out_dir / "command_nonces.json", recovery_probe=probe)
        cloud = CloudLoop(client, live_loop, executor, stop, AGENT_VERSION, snapshot=snapshot,
                          outbox_file=out_dir / "outbox.json")
        if live_loop:
            live_loop.on_incident = cloud.submit_incident
        extra.append(cloud)

    # Tabs behind browser processes, when the WinSight browser extension is linked (cheap otherwise).
    from .browser_link import BrowserLoop
    extra.append(BrowserLoop(stop, storage=storage))

    channels = ("System", "Application") + (("Security",) if args.security_log else ())
    events = EventLogCollector(channels)
    loops = [
        Loop("system", SystemCollector(), args.system_interval, storage, stop),
        Loop("processes", ProcessCollector(args.top_k), args.process_interval, storage, stop),
        Loop("events", events, args.event_interval, storage, stop),
        Loop("probe", ResponsivenessProbe(), args.probe_interval, storage, stop),
        Loop("network", NetworkCollector(), args.network_interval, storage, stop),
    ]
    for lp in loops + extra:
        lp.start()

    log.info("agent %s started: machine=%s db=%s channels=%s live=%s cloud=%s",
             AGENT_VERSION, args.machine_id, db_path, events.channels,
             live_loop is not None, client.server if client else None)
    t0 = time.time()
    next_housekeeping = t0 + 60
    try:
        while not stop.is_set():
            stop.wait(5)
            try:  # nothing in this bookkeeping may stop the agent (it ran unattended at logon)
                _write_heartbeat(heartbeat, args.machine_id, run_id, db_path)
                if args.retention_hours and time.time() >= next_housekeeping:
                    next_housekeeping = time.time() + 3600
                    _housekeeping(storage, out_dir, db_path, args.retention_hours * 3600)
                if not args.quiet:
                    _status(loops, storage, time.time() - t0, live_loop)
            except Exception:  # noqa: BLE001
                log.exception("main loop step failed; continuing")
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


def _housekeeping(storage, out_dir: Path, current_db: Path, keep_s: float) -> None:
    """Bounded disk use: prune old rows in the current DB, delete old run DBs."""
    cutoff = time.time() - keep_s
    storage.prune(cutoff)
    for f in out_dir.glob("*.db"):
        if f == current_db:
            continue
        try:
            if f.stat().st_mtime < cutoff:
                for g in (f, f.with_name(f.name + "-wal"), f.with_name(f.name + "-shm")):
                    g.unlink(missing_ok=True)
                log.info("retention: deleted %s", f.name)
        except OSError as exc:
            log.warning("retention: could not delete %s: %s", f.name, exc)


def _write_heartbeat(path: Path, machine_id: str, run_id: str, db_path: Path) -> None:
    """Atomic replace. On Windows it fails while another program (the dashboard reading it, an
    antivirus scan) has the file open; then retry briefly and otherwise skip this round."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"machine_id": machine_id, "run_id": run_id,
                               "db": str(db_path), "ts": time.time(), "pid": os.getpid()}))
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.1 * (attempt + 1))
    log.debug("heartbeat file busy; skipped this round")


def _status(loops, storage, elapsed: float, live_loop=None) -> None:
    by = {lp.name: lp for lp in loops}
    s = by["system"].last.get("system", {})
    p = by["probe"].last.get("probe", {})
    print(
        f"[{elapsed:6.0f}s] cpu={s.get('cpu_pct', 0):5.1f}% mem={s.get('mem_pct', 0):5.1f}% "
        f"diskq={s.get('disk_queue_len') or 0:4.1f} probe={p.get('compute_ms', 0):6.1f}ms/"
        f"{p.get('io_ms') or 0:6.1f}ms events={storage.rows_written['events']} "
        f"agent={s.get('agent_cpu_pct', 0):.2f}%cpu {s.get('agent_rss_mb', 0):.0f}MB"
        + (f" | risk={live_loop.last.get('risk', 0):.2f} state={live_loop.last.get('state', '-')} "
           f"cause={live_loop.last.get('cause', '-')}" if live_loop and live_loop.last else ""),
        flush=True,
    )


if __name__ == "__main__":
    main()
