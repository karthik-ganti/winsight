"""Build the windowed ML dataset from raw agent telemetry and injector labels.

    python -m ml.dataset                    # all machines under data/raw
    python -m ml.dataset --window 60 --step 5

Outputs (data/processed/):
    timeline.parquet  one row per second: key signals, probe, degradation label, phase
    windows.parquet   one row per window end t: features + targets + grouping keys

Feature groups (column prefix) for the fusion ablation:
    m__  system metrics          (CPU, memory, disk, network counters)
    p__  process-level signals   (top processes, growth, starts/exits, foreground)
    e__  Windows event logs      (counts by level and by diagnostic event IDs)
    q__  responsiveness probe    (NOT used for prediction by default: it defines the label)

Targets:
    y_now        degraded at t
    y_fut_<H>    degradation at any second in (t, t+H]   for H in HORIZONS
    cause        root-cause class during a fault, 'normal' when calm, None in recovery
"""
import argparse
import json
import os
import sqlite3
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from agent.browser import browser_family, browser_role

warnings.filterwarnings("ignore", category=RuntimeWarning)

SYS_COLS = ["cpu_pct", "cpu_perf_pct", "proc_queue_len", "ctx_switches_ps", "interrupts_ps",
            "mem_pct", "mem_avail_mb", "commit_pct", "pages_ps", "page_faults_ps", "swap_pct",
            "disk_read_bps", "disk_write_bps", "disk_read_iops", "disk_write_iops",
            "disk_busy_pct", "disk_queue_len", "disk_sec_per_transfer",
            "net_sent_bps", "net_recv_bps"]
# Network (agent >= 0.8): protocol counters, packets on the network cards, interrupt/DPC CPU,
# connection counts, and the upload/download balance. Older recordings have none (NaN).
NET_COLS = ["tcp_est", "tcp_fail_ps", "tcp_reset_ps", "tcp_open_ps", "tcp_retx_ps", "tcp_seg_ps",
            "udp_rx_ps", "udp_noport_ps", "nic_rx_pps", "nic_tx_pps", "nic_drop_ps", "intr_pct", "dpc_pct",
            "n_conns", "n_syn_sent", "n_remote_ips", "up_ratio_log", "rx_bytes_per_pkt"]
# Per-program network: most remote addresses of one program in the last minute, most half-open
# connections, and the busiest network program (rate, in front or not, age).
NET_PROC_COLS = ["top_remote_ips_60s", "top_syn", "top_net_bps", "top_net_fg", "top_net_age_log"]
# disk_free_gb stays in the timeline (dashboard, disk-full rule) but is NOT a model
# feature: the disk_io injector's temp files change free space, a lab-only shortcut.
PROC_COLS = ["n_procs", "n_threads", "n_handles", "total_private_mb",
             "top1_cpu", "top1_share", "n_busy", "top_private_mb", "top_io_bps",
             "fg_is_top_cpu", "top_cpu_age_log",
             # browsers: CPU of all browser processes, busiest process is a tab, and whether the
             # busiest process is the foreground app or its child (a tab working while the user
             # looks at another app is the cryptojacking pattern)
             "browser_cpu_pct", "top_is_browser_tab", "top_cpu_fg_app"]
# user idle time is kept in the timeline for the dashboard but NOT used as a feature:
# in lab sessions it only reflects whether the operator was at the keyboard (a confounder).
# Memory measured against the machine's own RAM, so a leak looks the same on a 8 GB and a 16 GB
# PC, with a small or a large page file (absolute MB and commit-limit % do not transfer).
REL_SYS_COLS = ["commit_ram_pct", "avail_ram_pct"]
REL_PROC_COLS = ["top_private_ram_pct", "total_private_ram_pct"]
SYS_FEATS = SYS_COLS + REL_SYS_COLS + NET_COLS
# Absolute counts and sizes describe the machine more than its state (305 vs 243 processes,
# 146k vs 110k handles at rest on the two lab laptops). Their window LEVELS are left out of the
# models; their trend and deviation-from-normal features (__slope, __dev, __z) are kept.
MACHINE_LEVEL_COLS = ("n_procs", "n_threads", "n_handles", "total_private_mb", "top_private_mb",
                      "mem_avail_mb", "top_io_bps", "top1_cpu", "tcp_est", "n_conns")
LEVEL_STATS = ("mean", "max", "min", "last", "std")
PROC_FEATS = PROC_COLS + REL_PROC_COLS + NET_PROC_COLS
PROBE_COLS = ["compute_ms", "io_ms", "alloc_ms", "spawn_ms", "resume_ms"]
HORIZONS = (30, 60, 120)

# Degradation rule (docs/DESIGN.md section 3): ratio to calm baseline AND an absolute
# increase a user would notice. Frozen once chosen, so evaluation stays honest.
DEGRADE_RATIO = 2.5
DEGRADE_ABS_MS = {"compute_ms": 15.0, "io_ms": 40.0, "alloc_ms": 15.0, "spawn_ms": 60.0, "resume_ms": 25.0}
PROBE_SMOOTH_S = {"compute_ms": 10, "io_ms": 10, "alloc_ms": 10, "spawn_ms": 30, "resume_ms": 45}
SUSTAIN_S, SUSTAIN_FRAC = 11, 0.6
# Exhaustion rule: commit charge >= 93% of the commit limit (RAM + page file).
# Pilot finding: on machines with a small page file, a leak hits the commit limit
# (allocation failures, "low on memory", event 2004) long before it causes paging
# slowdowns, so exhaustion is an incident type of its own.
EXHAUST_COMMIT_PCT = 93.0
# A window is used only if this share of its seconds has a system sample (drops sleep/hibernate gaps).
MIN_WINDOW_COVERAGE = 0.8
# Sleep/resume makes the probe slow without any real fault: slowdowns this close to a sampling
# gap (laptop asleep, agent paused) are not counted as incidents.
GAP_MIN_S, GAP_GUARD_BEFORE_S, GAP_GUARD_AFTER_S = 10, 30, 60

EVENT_IDS = {"crash": [1000, 1001, 1005], "hang": [1002], "exhaustion": [2004],
             "service_fail": [7031, 7034, 7023], "disk": [7, 11, 51, 129, 153]}


# --------------------------------------------------------------- loading ----
def load_run(db: Path) -> dict:
    from agent.storage import SCHEMA
    with sqlite3.connect(db) as conn:
        have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        t = {name: (pd.read_sql(f"SELECT * FROM {name}", conn) if name in have
                    else pd.DataFrame(columns=[c for c, _ in SCHEMA[name]]))  # older agent: no such table
             for name in ["system", "proc_summary", "processes", "proc_events", "events", "probe",
                          "network", "net_procs"]}
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    if "other_bps" not in t["processes"]:
        t["processes"]["other_bps"] = np.nan
    t["meta"] = meta
    for c in PROBE_COLS:  # runs from older agent versions lack newer probe columns
        if c not in t["probe"]:
            t["probe"][c] = np.nan
    return t


def per_second(df: pd.DataFrame, cols: list[str], index: np.ndarray, ffill: int | None) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(np.nan, index=index, columns=cols)
    g = df.assign(sec=np.floor(df.ts).astype(np.int64)).groupby("sec")[cols].mean()
    g = g.reindex(index)
    return g.ffill(limit=ffill) if ffill else g


# ------------------------------------------------------------- timeline ----
def _ram_mb(meta: dict) -> float:
    """Physical RAM of the recorded machine (agent meta), or of this machine (live agent)."""
    try:
        return float(meta["ram_gb"]) * 1024
    except (KeyError, TypeError, ValueError):
        import psutil
        return psutil.virtual_memory().total / 1024 ** 2


def build_timeline(run: dict) -> pd.DataFrame:
    sysdf = run["system"].copy()
    if sysdf.empty:
        return pd.DataFrame()
    sysdf["commit_pct"] = 100 * sysdf.mem_committed_mb / sysdf.mem_commit_limit_mb
    sec = np.arange(int(sysdf.ts.min()), int(sysdf.ts.max()) + 1)

    tl = per_second(sysdf, SYS_COLS + ["mem_committed_mb", "disk_free_gb", "fg_pid", "user_idle_s"],
                    sec, ffill=3)
    tl = tl.join(per_second(run["proc_summary"],
                            ["n_procs", "n_threads", "n_handles", "total_private_mb"], sec, ffill=4))
    net = run.get("network")
    derived = ("up_ratio_log", "rx_bytes_per_pkt")
    net_cols = [c for c in NET_COLS if c not in derived] + ["top_remote_ips_60s", "top_syn"]
    tl = tl.join(per_second(net if net is not None else pd.DataFrame(), net_cols, sec, ffill=3))
    # Upload/download balance (log ratio) and average size of received packets (floods: small).
    tl["up_ratio_log"] = np.log1p(tl.net_sent_bps) - np.log1p(tl.net_recv_bps)
    tl["rx_bytes_per_pkt"] = (tl.net_recv_bps / tl.nic_rx_pps.where(tl.nic_rx_pps >= 20)).clip(upper=65536)
    tl = tl.join(process_aggregates(run["processes"], tl, sec, run.get("proc_events"), run.get("net_procs")))
    tl["user_idle_log"] = np.log1p(tl.user_idle_s)
    tl = tl.join(per_second(run["probe"], PROBE_COLS, sec, ffill=None))
    tl = tl.join(per_second_counts(run, sec))
    # Logical CPUs (for the run-queue-per-core saturation rule of the hybrid early warning).
    n_cpu = (run.get("meta") or {}).get("cpu_logical")
    try:
        tl["n_cpu"] = float(n_cpu) if n_cpu else float(os.cpu_count() or 1)
    except (TypeError, ValueError):
        tl["n_cpu"] = float(os.cpu_count() or 1)
    ram_mb = _ram_mb(run.get("meta") or {})
    tl["commit_ram_pct"] = 100 * tl.mem_committed_mb / ram_mb
    tl["avail_ram_pct"] = 100 * tl.mem_avail_mb / ram_mb
    tl["top_private_ram_pct"] = 100 * tl.top_private_mb / ram_mb
    tl["total_private_ram_pct"] = 100 * tl.total_private_mb / ram_mb
    tl.index.name = "sec"
    return tl


# Per-second count series (used by the temporal deep models as the E / churn signals).
COUNT_COLS = ["ev_error", "ev_warning", "ev_crash", "proc_starts", "proc_starts_temp"]


def per_second_counts(run: dict, sec: np.ndarray) -> pd.DataFrame:
    out = pd.DataFrame(0.0, index=sec, columns=COUNT_COLS)

    def add(col, ts):
        if len(ts):
            s = pd.Series(1.0, index=np.floor(np.asarray(ts, dtype=float)).astype(np.int64))
            c = s.groupby(level=0).sum()
            out[col] = c.reindex(sec, fill_value=0.0).to_numpy()

    ev = run["events"]
    if not ev.empty:
        ev = ev.dropna(subset=["ts"])
        add("ev_error", ev.ts[ev.level <= 2])
        add("ev_warning", ev.ts[ev.level == 3])
        add("ev_crash", ev.ts[ev.event_id.isin(EVENT_IDS["crash"])])
    pe = run["proc_events"]
    if not pe.empty:
        st = pe[pe.kind == "start"]
        add("proc_starts", st.ts)
        tmp = (st.exe.fillna("") + " " + st.cmdline.fillna("")).str.contains(
            r"\\Temp\\|\\AppData\\Local\\Temp", case=False, regex=True)
        add("proc_starts_temp", st.ts[tmp])
    return out


def process_roles(procs: pd.DataFrame, events: pd.DataFrame | None) -> pd.Series:
    """Browser role of every process row: recorded by agent >= 0.4, otherwise derived from the
    command line logged when the process started (unknown for processes older than the run)."""
    role = procs["role"] if "role" in procs else pd.Series(None, index=procs.index, dtype=object)
    if events is not None and not events.empty and role.isna().any():
        st = events[(events.kind == "start") & events.cmdline.notna()]
        known = {(int(r.pid), round(r.create_time or 0)): browser_role(r.name, r.cmdline)
                 for r in st.itertuples()}
        guess = [known.get((int(p), round(c))) if pd.notna(c) else None
                 for p, c in zip(procs.pid, procs.create_time)]
        role = role.where(role.notna(), pd.Series(guess, index=procs.index, dtype=object))
    return role


def process_aggregates(procs: pd.DataFrame, tl: pd.DataFrame, sec: np.ndarray,
                       events: pd.DataFrame | None = None, net_procs: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per-sample summaries of the top-K process table, forward-filled to 1 s."""
    cols = ["top1_cpu", "top1_share", "n_busy", "top_private_mb", "top_io_bps",
            "fg_is_top_cpu", "top_cpu_age_log", "browser_cpu_pct", "top_is_browser_tab", "top_cpu_fg_app",
            "top_net_bps", "top_net_fg", "top_net_age_log"]
    if procs.empty:
        return pd.DataFrame(np.nan, index=sec, columns=cols)
    # Programs seen talking to remote peers (network collector) during the recording: only their
    # "other I/O" is taken as network traffic (drivers' device I/O is counted there too).
    talkers = set()
    if net_procs is not None and not net_procs.empty:
        talkers = set(net_procs[(net_procs.n_remote_ips > 0) | (net_procs.remote_ips_60s > 0)].pid.astype(int))
    if "other_bps" not in procs:
        procs = procs.assign(other_bps=np.nan)
    procs = procs.assign(sec=np.floor(procs.ts).astype(np.int64),
                         io=procs.read_bps + procs.write_bps,
                         role=process_roles(procs, events),
                         family=procs.name.map(browser_family))
    rows = []
    for s, g in procs.groupby("sec"):
        top = g.loc[g.cpu_pct.idxmax()]
        sys_cpu = tl.cpu_pct.get(s, np.nan)
        fg = tl.fg_pid.get(s, np.nan)
        age = s - top.create_time if pd.notna(top.create_time) else np.nan
        net = g[g.pid.isin(talkers) & g.other_bps.notna()] if talkers else g.iloc[:0]
        if len(net):
            nt = net.loc[net.other_bps.idxmax()]
            nage = s - nt.create_time if pd.notna(nt.create_time) else np.nan
            net_feats = {"top_net_bps": float(nt.other_bps),
                         "top_net_fg": (float(int(fg) in (int(nt.pid), int(nt.ppid) if pd.notna(nt.ppid) else -1))
                                        if pd.notna(fg) else np.nan),
                         "top_net_age_log": np.log1p(max(nage, 0)) if pd.notna(nage) else np.nan}
        else:
            net_feats = {"top_net_bps": 0.0 if talkers else np.nan, "top_net_fg": np.nan, "top_net_age_log": np.nan}
        rows.append({**net_feats,
            "browser_cpu_pct": float(g.cpu_pct[g.family.notna()].sum()),
            "top_is_browser_tab": float(top.role == "tab"),
            # busiest process is the foreground app or its child (a browser tab's parent is the
            # browser window process)
            "top_cpu_fg_app": (float(int(fg) in (int(top.pid), int(top.ppid) if pd.notna(top.ppid) else -1))
                               if pd.notna(fg) else np.nan),
            "sec": s,
            "top1_cpu": top.cpu_pct,
            "top1_share": top.cpu_pct / max(sys_cpu, 1.0) if pd.notna(sys_cpu) else np.nan,
            "n_busy": int((g.cpu_pct > 5).sum()),
            "top_private_mb": g.private_mb.max(),
            "top_io_bps": g.io.max(),
            "fg_is_top_cpu": float(pd.notna(fg) and int(fg) == int(top.pid)),
            "top_cpu_age_log": np.log1p(max(age, 0)) if pd.notna(age) else np.nan,
        })
    return pd.DataFrame(rows).set_index("sec").reindex(sec).ffill(limit=4)


# ---------------------------------------------------------------- labels ----
def is_legacy(s: dict) -> bool:
    """Injector 0.1 cpu_hog / memory_leak were too weak to degrade the machine
    (see DESIGN.md pilot findings); their sessions are left out of the dataset."""
    return s.get("injector_version") == "0.1.0" and s["fault"] in ("cpu_hog", "memory_leak")


def attach_sessions(tl: pd.DataFrame, sessions: list[dict]) -> pd.DataFrame:
    sec = tl.index.to_numpy()
    phase = np.full(len(sec), "unlabeled", dtype=object)
    session = np.full(len(sec), None, dtype=object)
    cause = np.full(len(sec), None, dtype=object)
    progress = np.full(len(sec), np.nan)
    for s in sessions:
        if s.get("fault_start") is None:
            continue
        b0, f0, r0, f1, r1 = (s["baseline_start"], s["fault_start"], s["ramp_end"],
                              s["fault_end"], s["recovery_end"])
        in_s = (sec >= b0) & (sec < r1)
        if not in_s.any():
            continue
        if is_legacy(s) or s.get("failed"):  # failed fault (e.g. peer refused): label would be wrong
            phase[in_s] = "excluded"
            continue
        session[in_s] = s["session_id"]
        base, ramp = in_s & (sec < f0), in_s & (sec >= f0) & (sec < min(r0, f1))
        hold, rec = in_s & (sec >= min(r0, f1)) & (sec < f1), in_s & (sec >= f1)
        phase[base], phase[ramp], phase[hold], phase[rec] = "baseline", "ramp", "hold", "recovery"
        cause[base] = "normal"
        cause[ramp | hold] = s["root_cause"]
        rlen = max(r0 - f0, 1.0)
        progress[ramp | hold] = np.clip((sec[ramp | hold] - f0) / rlen, 0, 1)
    tl = tl.copy()
    tl["phase"], tl["session_id"], tl["cause"], tl["fault_progress"] = phase, session, cause, progress
    return tl


def probe_baseline(tl: pd.DataFrame) -> dict[str, float]:
    calm = (tl.phase == "baseline") | ((tl.cause == "normal") & tl.phase.isin(["ramp", "hold"]))
    ref = tl[calm] if calm.sum() >= 60 else tl
    out = {}
    for c in PROBE_COLS:
        v = ref[c].dropna()
        out[c] = float(v.median()) if len(v) >= 10 else float(tl[c].median())
    return out


def label_degradation(tl: pd.DataFrame, base: dict[str, float]) -> pd.DataFrame:
    tl = tl.copy()
    raw = np.zeros(len(tl), dtype=bool)
    for c in PROBE_COLS:
        sm = tl[c].rolling(PROBE_SMOOTH_S[c], min_periods=1).median()
        if not np.isfinite(base[c]) or base[c] <= 0:
            tl[f"{c}_ratio"] = np.nan
            continue
        tl[f"{c}_ratio"] = sm / base[c]
        bad = (sm >= DEGRADE_RATIO * base[c]) & (sm - base[c] >= DEGRADE_ABS_MS[c])
        raw |= bad.fillna(False).to_numpy()
    def sustain(flags: np.ndarray) -> np.ndarray:
        return (pd.Series(flags.astype(float), index=tl.index).rolling(
            SUSTAIN_S, center=True, min_periods=1).mean() >= SUSTAIN_FRAC).to_numpy()

    slow = sustain(raw)
    missing = tl.cpu_pct.isna().to_numpy()
    if missing.any():
        guard = np.zeros(len(tl), dtype=bool)
        edges = np.flatnonzero(np.diff(np.r_[0, missing.astype(int), 0]))
        for a, b in zip(edges[::2], edges[1::2]):          # missing seconds [a, b)
            if b - a >= GAP_MIN_S:
                guard[max(0, a - GAP_GUARD_BEFORE_S):min(len(tl), b + GAP_GUARD_AFTER_S)] = True
        slow &= ~guard
    tl["slow"] = slow.astype(int)
    tl["exhausted"] = sustain((tl.commit_pct >= EXHAUST_COMMIT_PCT).fillna(False).to_numpy()).astype(int)
    # "degraded" = any incident (slowdown or exhaustion); it drives all prediction targets.
    tl["degraded"] = (tl.slow | tl.exhausted).astype(int)
    d = tl.degraded.to_numpy()
    for h in HORIZONS:
        # any degraded second in (t, t+h]
        fut = pd.Series(d[::-1]).rolling(h, min_periods=1).max().to_numpy()[::-1]
        fut = np.append(fut[1:], 0)
        tl[f"y_fut_{h}"] = fut.astype(int)
    # seconds until the next degraded second (inf if none) - used for lead-time analysis
    nxt = np.full(len(d), np.inf)
    upcoming = np.inf
    for i in range(len(d) - 1, -1, -1):
        nxt[i] = upcoming - i if np.isfinite(upcoming) else np.inf
        if d[i]:
            upcoming = i
    tl["time_to_degraded"] = nxt
    return tl


# -------------------------------------------------------------- windows ----
def window_stats(arr: np.ndarray, names: list[str], prefix: str) -> dict[str, np.ndarray]:
    """arr: (N, W, C) -> mean/std/max/min/last/slope per column."""
    w = arr.shape[1]
    x = np.arange(w) - (w - 1) / 2
    out = {}
    mean = np.nanmean(arr, axis=1)
    slope = np.nansum((arr - mean[:, None, :]) * x[None, :, None], axis=1) / np.sum(x ** 2)
    last = arr[:, -5:, :]
    stats = {"mean": mean, "std": np.nanstd(arr, axis=1), "max": np.nanmax(arr, axis=1),
             "min": np.nanmin(arr, axis=1), "last": np.nanmean(last, axis=1), "slope": slope}
    for i, n in enumerate(names):
        for s, v in stats.items():
            out[f"{prefix}{n}__{s}"] = v[:, i]
    return out


def per_process_growth(procs: pd.DataFrame, ends: np.ndarray, window: int) -> dict[str, np.ndarray]:
    """Largest per-process growth rates in each window (leaks show up here first)."""
    keys = ["max_private_growth", "max_handle_growth", "max_thread_growth", "max_cpu_mean"]
    out = {k: np.zeros(len(ends)) for k in keys}
    if procs.empty:
        return {f"p__{k}": v for k, v in out.items()}
    procs = procs.sort_values("ts")
    ts = procs.ts.to_numpy()
    for i, t in enumerate(ends):
        lo, hi = np.searchsorted(ts, t - window), np.searchsorted(ts, t + 1)
        g = procs.iloc[lo:hi]
        if g.empty:
            continue
        agg = g.groupby(["pid", "create_time"], dropna=False).agg(
            t0=("ts", "first"), t1=("ts", "last"),
            m0=("private_mb", "first"), m1=("private_mb", "last"),
            h0=("num_handles", "first"), h1=("num_handles", "last"),
            th0=("num_threads", "first"), th1=("num_threads", "last"),
            cpu=("cpu_pct", "mean"))
        span = agg.t1 - agg.t0
        ok = span >= window / 3
        if ok.any():
            a, sp = agg[ok], span[ok]
            out["max_private_growth"][i] = ((a.m1 - a.m0) / sp).max()
            out["max_handle_growth"][i] = ((a.h1 - a.h0) / sp).max()
            out["max_thread_growth"][i] = ((a.th1 - a.th0) / sp).max()
        out["max_cpu_mean"][i] = agg.cpu.max()
    return {f"p__{k}": v for k, v in out.items()}


def event_counts(events: pd.DataFrame, pevents: pd.DataFrame, ends: np.ndarray,
                 window: int) -> dict[str, np.ndarray]:
    def count(ts_sorted: np.ndarray) -> np.ndarray:
        return (np.searchsorted(ts_sorted, ends, side="right")
                - np.searchsorted(ts_sorted, ends - window, side="right"))

    out = {}
    ev = events.dropna(subset=["ts"]) if not events.empty else events
    sel = {
        "total": ev,
        "critical": ev[ev.level == 1] if not ev.empty else ev,
        "error": ev[ev.level == 2] if not ev.empty else ev,
        "warning": ev[ev.level == 3] if not ev.empty else ev,
    }
    for name, ids in EVENT_IDS.items():
        sel[name] = ev[ev.event_id.isin(ids)] if not ev.empty else ev
    for name, df in sel.items():
        out[f"e__{name}"] = count(np.sort(df.ts.to_numpy())) if len(df) else np.zeros(len(ends))

    # Process churn: starts/exits, repeated restarts of one image, starts from temp folders.
    starts = pevents[pevents.kind == "start"] if not pevents.empty else pevents
    out["p__starts"] = count(np.sort(starts.ts.to_numpy())) if len(starts) else np.zeros(len(ends))
    exits = pevents[pevents.kind == "exit"] if not pevents.empty else pevents
    out["p__exits"] = count(np.sort(exits.ts.to_numpy())) if len(exits) else np.zeros(len(ends))
    in_temp = (starts.exe.fillna("") + " " + starts.cmdline.fillna("")).str.contains(
        r"\\Temp\\|\\AppData\\Local\\Temp", case=False, regex=True) if len(starts) else None
    tmp = starts[in_temp] if len(starts) else starts
    out["p__starts_from_temp"] = count(np.sort(tmp.ts.to_numpy())) if len(tmp) else np.zeros(len(ends))
    rep = np.zeros(len(ends))
    if len(starts):
        sts = starts.sort_values("ts")
        t_arr = sts.ts.to_numpy()
        for i, t in enumerate(ends):
            lo, hi = np.searchsorted(t_arr, t - window), np.searchsorted(t_arr, t, side="right")
            if hi > lo:
                rep[i] = sts.name.iloc[lo:hi].value_counts().iloc[0]
    out["p__max_restarts_same_image"] = rep
    return out


def window_features(tl: pd.DataFrame, run: dict, idx: np.ndarray, window: int) -> pd.DataFrame:
    """Features for windows ending at timeline rows `idx`. Shared by training and the live agent."""
    ends = tl.index.to_numpy()[idx]

    def stack(cols):
        v = tl[cols].to_numpy(dtype=float)
        return sliding_window_view(v, window, axis=0)[idx - (window - 1)].transpose(0, 2, 1)

    feats = {}
    feats.update(window_stats(stack(SYS_FEATS), SYS_FEATS, "m__"))
    feats.update(window_stats(stack(PROC_FEATS), PROC_FEATS, "p__"))
    feats.update(window_stats(stack(PROBE_COLS), PROBE_COLS, "q__"))
    feats.update(deviation_features(tl, idx, window))
    feats.update(per_process_growth(run["processes"], ends, window))
    feats.update(event_counts(run["events"], run["proc_events"], ends, window))
    return pd.DataFrame(feats)


DEV_BASELINE_S = 240  # "normal for this machine right now" = median of the 4 minutes before the window


def deviation_features(tl: pd.DataFrame, idx: np.ndarray, window: int) -> dict[str, np.ndarray]:
    """How far the current level is from this machine's own recent normal.

    Absolute levels (e.g. 140k handles) differ between machines and drift with
    whatever the user has open; the change relative to the preceding minutes is
    what a fault produces, and it transfers across machines.
    """
    out = {}
    for prefix, cols in (("m__", SYS_FEATS), ("p__", PROC_FEATS)):
        v = tl[cols]
        base = v.rolling(DEV_BASELINE_S, min_periods=30).median().shift(window)
        spread = (v.rolling(DEV_BASELINE_S, min_periods=30).quantile(0.9)
                  - v.rolling(DEV_BASELINE_S, min_periods=30).quantile(0.1)).shift(window)
        cur = v.rolling(5, min_periods=1).mean()
        dev = (cur - base).to_numpy()[idx]
        z = ((cur - base) / (spread + 1e-6 + 0.05 * base.abs())).to_numpy()[idx]
        for i, c in enumerate(cols):
            out[f"{prefix}{c}__dev"] = dev[:, i]
            out[f"{prefix}{c}__z"] = np.clip(z[:, i], -50, 50)
    return out


def build_windows(tl: pd.DataFrame, run: dict, window: int, step: int) -> pd.DataFrame:
    if len(tl) < window + 1:
        return pd.DataFrame()
    sec = tl.index.to_numpy()
    idx = np.arange(window - 1, len(tl), step)
    ends = sec[idx]
    at = tl.iloc[idx]
    df = window_features(tl, run, idx, window)
    covered = tl.cpu_pct.notna().rolling(window, min_periods=1).sum().to_numpy()[idx] / window
    keep = (at.phase != "excluded").to_numpy() & (covered >= MIN_WINDOW_COVERAGE)
    df.insert(0, "t", ends)
    meta = {
        "machine_id": run["meta"].get("machine_id"), "run_id": run["meta"].get("run_id"),
        "session_id": at.session_id.to_numpy(), "phase": at.phase.to_numpy(),
        "cause": at.cause.to_numpy(), "fault_progress": at.fault_progress.to_numpy(),
        "y_now": at.degraded.to_numpy(), "time_to_degraded": at.time_to_degraded.to_numpy(),
    }
    for h in HORIZONS:
        meta[f"y_fut_{h}"] = at[f"y_fut_{h}"].to_numpy()
    for k, v in reversed(list(meta.items())):
        df.insert(1, k, v)
    # Grouping key for splits: the session, or 10-minute blocks of unlabeled time.
    blk = (ends // 600).astype(str)
    df.insert(1, "group", np.where(pd.isna(df.session_id), f"{df.run_id.iloc[0]}-u" + blk,
                                   df.session_id.astype(str)))
    return df[keep].reset_index(drop=True)


# ------------------------------------------------------------------ main ----
def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="data/raw")
    ap.add_argument("--labels", default="data/labels")
    ap.add_argument("--out", default="data/processed")
    ap.add_argument("--window", type=int, default=60)
    ap.add_argument("--step", type=int, default=5)
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    timelines, windows, baselines = [], [], {}
    for mdir in sorted(p for p in Path(args.raw).iterdir() if p.is_dir()):
        machine = mdir.name
        lab_path = Path(args.labels) / f"{machine}.jsonl"
        sessions = ([json.loads(l) for l in open(lab_path, encoding="utf8")]
                    if lab_path.exists() else [])
        runs = [(db, load_run(db)) for db in sorted(mdir.glob("*.db"))]
        tls = []
        for db, run in runs:
            tl = build_timeline(run)
            if not tl.empty:
                tls.append((run, attach_sessions(tl, sessions)))
        if not tls:
            continue
        base = probe_baseline(pd.concat([t for _, t in tls]))
        baselines[machine] = base
        for run, tl in tls:
            tl = label_degradation(tl, base)
            tl.insert(0, "machine_id", machine)
            timelines.append(tl.reset_index())
            windows.append(build_windows(tl, run, args.window, args.step))
        print(f"{machine}: {len(runs)} run(s), {len(sessions)} session(s), probe baseline "
              + ", ".join(f"{k}={v:.1f}" for k, v in base.items()))

    tl_all = pd.concat(timelines, ignore_index=True)
    win_all = pd.concat([w for w in windows if not w.empty], ignore_index=True)
    tl_all.to_parquet(out / "timeline.parquet", index=False)
    win_all.to_parquet(out / "windows.parquet", index=False)
    (out / "probe_baseline.json").write_text(json.dumps(baselines, indent=2))

    n_feat = sum(c.split("__")[0] in ("m", "p", "e", "q") and "__" in c for c in win_all.columns)
    print(f"\ntimeline: {len(tl_all)} s   windows: {len(win_all)}   features: {n_feat}")
    print(f"degraded seconds: {tl_all.degraded.mean():.1%}")
    print("windows per cause:\n" + win_all.cause.fillna("(none)").value_counts().to_string())
    print("\ndegraded share by cause (fault phases):")
    fp = tl_all[tl_all.phase.isin(["ramp", "hold"])]
    print(fp.groupby("cause")[["slow", "exhausted", "degraded"]].mean().map("{:.0%}".format).to_string())


if __name__ == "__main__":
    main()
