"""Sanity-check labeled sessions against collected telemetry.

For every session in data/labels/<machine>.jsonl, compares the baseline phase
with the fault phase (last 50% of the fault window) for key signals, so you can
confirm each injector really produces the symptom it claims to.

    python -m ml.inspect_sessions --machine-id <id>
"""
import argparse
import json
import socket
import sqlite3
from pathlib import Path

import warnings

import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)

SIGNALS = {
    "system": ["cpu_pct", "mem_pct", "pages_ps", "disk_busy_pct", "disk_queue_len"],
    "proc_summary": ["n_handles", "n_threads"],
    "probe": ["compute_ms", "io_ms", "alloc_ms", "spawn_ms"],
}


def load_tables(raw_dir: Path) -> dict[str, pd.DataFrame]:
    frames: dict[str, list[pd.DataFrame]] = {t: [] for t in [*SIGNALS, "events"]}
    for db in sorted(raw_dir.glob("*.db")):
        with sqlite3.connect(db) as conn:
            for t in frames:
                frames[t].append(pd.read_sql(f"SELECT * FROM {t}", conn))
    return {t: pd.concat(f, ignore_index=True) if f else pd.DataFrame() for t, f in frames.items()}


def summarize(session: dict, tables: dict[str, pd.DataFrame]) -> dict:
    b0, f0, f1 = session["baseline_start"], session["fault_start"], session["fault_end"]
    late = f0 + 0.5 * (f1 - f0)  # second half of the fault window = full intensity
    row = {"session": session["session_id"].split("-", 1)[-1], "cause": session["root_cause"],
           "int": session["intensity"]}
    for table, cols in SIGNALS.items():
        df = tables[table]
        if df.empty:
            continue
        base = df[(df.ts >= b0) & (df.ts < f0)]
        hot = df[(df.ts >= late) & (df.ts <= f1)]
        for c in cols:
            row[c] = f"{base[c].median():.0f}->{hot[c].median():.0f}"
    ev = tables["events"]
    if not ev.empty:
        win = ev[(ev.ts >= f0) & (ev.ts <= f1 + 10)]
        row["events(err/warn)"] = int((win.level <= 3).sum())
        row["ev1000"] = int((win.event_id == 1000).sum())
    return row


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--machine-id", default=socket.gethostname().lower())
    ap.add_argument("--raw", default="data/raw")
    ap.add_argument("--labels", default="data/labels")
    args = ap.parse_args(argv)

    sessions = [json.loads(line) for line in
                open(Path(args.labels) / f"{args.machine_id}.jsonl", encoding="utf8")]
    tables = load_tables(Path(args.raw) / args.machine_id)
    out = pd.DataFrame([summarize(s, tables) for s in sessions if s["fault_start"]])
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(out.to_string(index=False))


if __name__ == "__main__":
    main()
