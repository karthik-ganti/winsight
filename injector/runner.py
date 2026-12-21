"""Session runner: baseline -> fault (ramp + hold) -> recovery, with ground-truth labels.

Usage:
    python -m injector list
    python -m injector run cpu_hog --intensity 0.8 --ramp 120 --hold 120
    python -m injector campaign --repeats 3 --seed 7
    python -m injector mark normal_heavy --duration 900 --note "video export"
    python -m injector cleanup

Every session appends one JSON line to data/labels/<machine_id>.jsonl. The
agent must be running in another terminal (checked via its heartbeat file).
"""
import argparse
import json
import multiprocessing as mp
import os
import random
import socket
import sys
import time
from pathlib import Path

import psutil

from .faults import REGISTRY, cleanup_work_dir, fault_entry

INJECTOR_VERSION = "0.5.0"  # 0.2: cpu_hog oversubscribes, memory_leak thrashes; 0.3: suspicious_sim; 0.4: browser faults; 0.5: network faults
DEFAULT_CAMPAIGN = ["cpu_hog", "memory_leak", "disk_io", "resource_leak",
                    "crash_loop", "heavy_workload", "suspicious_sim", "browser_miner_sim",
                    "browser_heavy", "none"]
# Network faults need a lab peer (--peer). packet_flood only on a home LAN (refused on cloud VMs).
NETWORK_CAMPAIGN = ["bot_upload", "bulk_upload", "scan_sim", "none", "heavy_workload", "cpu_hog", "disk_io"]
NEEDS_PEER = {"bot_upload", "bulk_upload", "scan_sim", "packet_flood"}


def keep_awake(on: bool) -> None:
    """Stop Windows from sleeping while sessions run (released when the process exits)."""
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
    ctypes.windll.kernel32.SetThreadExecutionState(flags)


def agent_status(raw_dir: Path, machine_id: str, max_age: float = 20.0) -> dict | None:
    hb = raw_dir / machine_id / "agent.heartbeat"
    try:
        info = json.loads(hb.read_text())
    except (OSError, ValueError):
        return None
    return info if time.time() - info["ts"] <= max_age else None


def kill_tree(pid: int) -> None:
    try:
        root = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    procs = root.children(recursive=True) + [root]
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=5)


def wait(seconds: float, label: str) -> None:
    end = time.time() + seconds
    while (left := end - time.time()) > 0:
        print(f"\r  {label}: {left:5.0f}s left ", end="", flush=True)
        time.sleep(min(1.0, left))
    print(f"\r  {label}: done{' ' * 12}")


def run_session(fault: str, intensity: float, ramp: float, hold: float,
                baseline: float, recovery: float, machine_id: str,
                labels_dir: Path, agent: dict | None, note: str = "") -> dict:
    spec = REGISTRY[fault]
    session_id = f"{machine_id}-{time.strftime('%Y%m%d-%H%M%S')}-{fault}"
    rec = {
        "session_id": session_id, "machine_id": machine_id,
        "fault": fault, "root_cause": spec.root_cause,
        "intensity": round(intensity, 3), "ramp_s": ramp, "hold_s": hold,
        "baseline_start": time.time(), "fault_start": None, "ramp_end": None,
        "fault_end": None, "recovery_end": None,
        "pids": [], "info": [], "aborted": False, "note": note,
        "agent_run_id": agent["run_id"] if agent else None,
        "injector_version": INJECTOR_VERSION,
    }
    print(f"\n=== {session_id}  intensity={intensity:.2f} ramp={ramp:.0f}s hold={hold:.0f}s")
    if fault in NEEDS_PEER and fault != "packet_flood" and not peer_reachable():
        print("  lab peer not reachable - session skipped (no label written)")
        return {**rec, "aborted": False, "skipped": True}
    stop, queue, proc = mp.Event(), mp.Queue(), None
    try:
        wait(baseline, "baseline")
        rec["fault_start"] = time.time()
        rec["ramp_end"] = rec["fault_start"] + ramp
        proc = mp.Process(target=fault_entry, args=(fault, ramp, hold, intensity, stop, queue))
        proc.start()
        end = time.time() + ramp + hold
        while proc.is_alive() and time.time() < end + 30:
            left = max(0.0, end - time.time())
            phase = "ramp" if time.time() < rec["ramp_end"] else "hold"
            print(f"\r  fault/{phase}: {left:5.0f}s left ", end="", flush=True)
            proc.join(timeout=1)
        print(f"\r  fault: done{' ' * 16}")
        if proc.is_alive():
            stop.set()
            proc.join(timeout=15)
        rec["fault_exitcode"] = proc.exitcode
        if proc.exitcode not in (0, None):  # the fault itself failed: its label would be wrong
            rec["failed"] = True
            print(f"  FAULT FAILED (exit code {proc.exitcode}) - session marked failed, excluded from the dataset")
    except KeyboardInterrupt:
        rec["aborted"] = True
        print("\n  aborted - cleaning up")
        stop.set()
        if proc is not None:
            proc.join(timeout=15)
    finally:
        if proc is not None:
            if proc.is_alive():
                kill_tree(proc.pid)
            if rec["fault_end"] is None and rec["fault_start"] is not None:
                rec["fault_end"] = time.time()
        while not queue.empty():
            item = queue.get_nowait()
            if "pid" in item:
                rec["pids"].append(item)
            else:
                rec["info"].append(item)
    if not rec["aborted"]:
        try:
            wait(recovery, "recovery")
        except KeyboardInterrupt:
            rec["aborted"] = True
    rec["recovery_end"] = time.time()
    _append_label(labels_dir, machine_id, rec)
    return rec


def peer_reachable(tries: int = 6) -> bool:
    import socket
    peer = os.environ.get("WINSIGHT_PEER")
    for _ in range(tries):
        try:
            socket.create_connection((peer, 9500), timeout=5).close()
            return True
        except OSError:
            time.sleep(10)
    return False


def mark_session(label: str, duration: float, machine_id: str, labels_dir: Path,
                 agent: dict | None, note: str) -> dict:
    """Label a period of real-world activity (e.g. a game or video export)."""
    session_id = f"{machine_id}-{time.strftime('%Y%m%d-%H%M%S')}-mark-{label}"
    start = time.time()
    print(f"\n=== {session_id}: do the activity now (Ctrl+C to end early)")
    aborted = False
    try:
        wait(duration, label)
    except KeyboardInterrupt:
        aborted = True  # ending early is fine for manual sessions
    end = time.time()
    rec = {
        "session_id": session_id, "machine_id": machine_id, "fault": f"mark:{label}",
        "root_cause": label, "intensity": None, "ramp_s": 0, "hold_s": end - start,
        "baseline_start": start, "fault_start": start, "ramp_end": start,
        "fault_end": end, "recovery_end": end, "pids": [], "info": [],
        "aborted": False, "ended_early": aborted, "note": note,
        "agent_run_id": agent["run_id"] if agent else None,
        "injector_version": INJECTOR_VERSION,
    }
    _append_label(labels_dir, machine_id, rec)
    return rec


def _append_label(labels_dir: Path, machine_id: str, rec: dict) -> None:
    labels_dir.mkdir(parents=True, exist_ok=True)
    with open(labels_dir / f"{machine_id}.jsonl", "a", encoding="utf8") as f:
        f.write(json.dumps(rec) + "\n")
    print(f"  label saved -> {labels_dir / (machine_id + '.jsonl')}"
          f"{'  (ABORTED)' if rec['aborted'] else ''}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="injector", description="WinPerf fault-injection lab")
    ap.add_argument("--machine-id", default=socket.gethostname().lower())
    ap.add_argument("--raw", default="data/raw", help="agent output dir (for heartbeat check)")
    ap.add_argument("--labels", default="data/labels")
    ap.add_argument("--no-agent-check", action="store_true", help="run even if the agent is not running")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list available faults")
    sub.add_parser("cleanup", help="delete leftover temporary files")
    pe = sub.add_parser("peer", help="run the lab peer for the network faults (on ANOTHER lab machine)")
    pe.add_argument("--allow-flood", action="store_true")
    ap.add_argument("--peer", default=None, help="lab peer address for the network faults (injector peer)")

    r = sub.add_parser("run", help="run one labeled session")
    r.add_argument("fault", choices=sorted(REGISTRY))
    r.add_argument("--intensity", type=float, default=0.8)
    r.add_argument("--ramp", type=float, default=120)
    r.add_argument("--hold", type=float, default=120)
    r.add_argument("--baseline", type=float, default=120)
    r.add_argument("--recovery", type=float, default=120)
    r.add_argument("--note", default="")

    c = sub.add_parser("campaign", help="run many randomized sessions back-to-back")
    c.add_argument("--faults", default=",".join(DEFAULT_CAMPAIGN))
    c.add_argument("--repeats", type=int, default=2)
    c.add_argument("--seed", type=int, default=None)
    c.add_argument("--intensity", default="0.5,1.0", help="min,max")
    c.add_argument("--ramp", default="60,240", help="min,max seconds")
    c.add_argument("--hold", default="60,180", help="min,max seconds")
    c.add_argument("--baseline", default="90,150", help="min,max seconds")
    c.add_argument("--recovery", default="90,150", help="min,max seconds")

    m = sub.add_parser("mark", help="label a real activity you perform (e.g. normal_heavy)")
    m.add_argument("label")
    m.add_argument("--duration", type=float, default=600)
    m.add_argument("--note", default="")

    args = ap.parse_args(argv)

    if args.cmd == "list":
        for spec in REGISTRY.values():
            print(f"{spec.name:15s} -> {spec.root_cause:16s} {spec.description}")
        return
    if args.cmd == "cleanup":
        print(f"removed {cleanup_work_dir()} file(s)")
        return
    if args.cmd == "peer":
        from .peer import main as peer_main
        return peer_main(["--allow-flood"] if args.allow_flood else [])
    if args.peer:
        import ipaddress
        ipaddress.ip_address(args.peer)
        os.environ["WINSIGHT_PEER"] = args.peer  # inherited by the fault processes
    wanted = [args.fault] if args.cmd == "run" else args.faults.split(",") if args.cmd == "campaign" else []
    if NEEDS_PEER & set(wanted) and not args.peer:
        sys.exit(f"{', '.join(sorted(NEEDS_PEER & set(wanted)))} need a lab peer: run 'python -m injector peer' "
                 "on another lab machine and pass --peer ADDRESS")

    agent = agent_status(Path(args.raw), args.machine_id)
    if agent is None and not args.no_agent_check:
        sys.exit(f"Agent is not running for machine '{args.machine_id}' "
                 f"(no fresh heartbeat in {args.raw}/{args.machine_id}). "
                 "Start it first:  python -m agent   (or pass --no-agent-check)")
    labels = Path(args.labels)
    keep_awake(True)

    if args.cmd == "run":
        run_session(args.fault, args.intensity, args.ramp, args.hold, args.baseline,
                    args.recovery, args.machine_id, labels, agent, args.note)
    elif args.cmd == "mark":
        mark_session(args.label, args.duration, args.machine_id, labels, agent, args.note)
    elif args.cmd == "campaign":
        rng = random.Random(args.seed)
        rng_of = lambda s: rng.uniform(*map(float, s.split(",")))  # noqa: E731
        plan = [f for f in args.faults.split(",") for _ in range(args.repeats)]
        unknown = set(plan) - set(REGISTRY)
        if unknown:
            sys.exit(f"unknown fault(s): {unknown}")
        rng.shuffle(plan)
        print(f"campaign: {len(plan)} sessions: {plan}")
        for i, f in enumerate(plan, 1):
            print(f"\n--- session {i}/{len(plan)}")
            rec = run_session(f, rng_of(args.intensity), round(rng_of(args.ramp)),
                              round(rng_of(args.hold)), round(rng_of(args.baseline)),
                              round(rng_of(args.recovery)), args.machine_id, labels, agent)
            if rec["aborted"]:
                print("campaign stopped.")
                break
            agent = agent_status(Path(args.raw), args.machine_id) or agent
    keep_awake(False)


if __name__ == "__main__":
    main()
