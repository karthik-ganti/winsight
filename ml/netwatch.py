"""Network watch: transparent rules for network abuse, shared by the live agent and the evaluation.

Network attacks often do NOT slow the PC (an upload of stolen files, a worm scanning the
network), so the slowdown-driven incident logic would never see them. These detectors open a
"network" incident on their own; the root-cause model then names the cause.

    upload  the PC keeps sending much more than it receives (default: >= 0.5 MB/s for a minute).
            Backups and cloud sync do this too, so the live agent raises an upload alarm only when
            the root-cause model also sees the pattern of a suspicious upload.
    scan    one program contacts many different addresses and its connections keep failing or
            staying half-open, or connections fail at a very high rate (a port sweep)
    flood   many small packets arrive (default: >= 3000 per second, <= 400 bytes on average) while the
            PC sends far fewer (a fast upload also brings back thousands of tiny acknowledgements:
            19,500 per second during a 6.8 MB/s lab upload)

All thresholds are absolute and documented here; the evaluation reports how sensitive the
results are to them (ml/eval_network.py).
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

KINDS = ("upload", "scan", "flood")
# Root-cause classes of the network faults (injector), and the incident they open.
NETWORK_CAUSES = ("suspicious_upload", "network_scan", "network_flood")


@dataclass
class NetParams:
    upload_bps: float = 500_000     # sustained upload rate (0.5 MB/s = 4 Mbit/s)
    upload_s: int = 60              # ... averaged over this many seconds
    upload_frac: float = 0.7        # ... with this share of the seconds above half the rate
    upload_ratio: float = 2.0       # ... and at least this many times the download rate
    scan_ips: int = 30              # one program, different remote addresses in 60 s
    scan_fail_ps: float = 1.0       # ... with failed connections per second (30 s mean)
    scan_syn: int = 8               # ... or this many half-open connections (SYN sent, no answer)
    sweep_fail_ps: float = 20.0     # failed connections per second alone (sweep of one host's ports)
    flood_pps: float = 3000.0       # received packets per second (20 s mean)
    flood_pkt_bytes: float = 400.0  # ... with this average size or less (downloads: ~1400 B)
    flood_rx_tx: float = 3.0        # ... and at least this many times the packets sent (not upload ACKs)
    flood_noport_ps: float = 500.0  # or UDP datagrams to closed ports per second
    flood_s: int = 20


def _col(tl: pd.DataFrame, c: str) -> pd.Series:
    return tl[c].astype(float) if c in tl else pd.Series(np.nan, index=tl.index)


def detect(tl: pd.DataFrame, p: NetParams | None = None) -> pd.DataFrame:
    """Per-second detector flags and the values behind them (NaN-safe: no network data = no flag)."""
    p = p or NetParams()
    sent, recv = _col(tl, "net_sent_bps"), _col(tl, "net_recv_bps")
    up = sent.rolling(p.upload_s, min_periods=p.upload_s // 2).mean()
    down = recv.rolling(p.upload_s, min_periods=p.upload_s // 2).mean()
    frac = (sent >= p.upload_bps / 2).astype(float).rolling(p.upload_s, min_periods=p.upload_s // 2).mean()
    upload = (up >= p.upload_bps) & (frac >= p.upload_frac) & (up >= p.upload_ratio * down)

    ips = _col(tl, "top_remote_ips_60s")
    fail = _col(tl, "tcp_fail_ps").rolling(30, min_periods=10).mean()
    syn = _col(tl, "top_syn").rolling(10, min_periods=1).max()
    scan = ((ips >= p.scan_ips) & ((fail >= p.scan_fail_ps) | (syn >= p.scan_syn))) | (fail >= p.sweep_fail_ps)

    pps = _col(tl, "nic_rx_pps").rolling(p.flood_s, min_periods=p.flood_s // 2).mean()
    bpp = recv.rolling(p.flood_s, min_periods=p.flood_s // 2).mean() / pps.where(pps > 0)
    noport = _col(tl, "udp_noport_ps").rolling(p.flood_s, min_periods=p.flood_s // 2).mean()
    tx = _col(tl, "nic_tx_pps").rolling(p.flood_s, min_periods=p.flood_s // 2).mean()
    one_way = tx.isna() | (pps >= p.flood_rx_tx * tx)
    flood = ((pps >= p.flood_pps) & (bpp <= p.flood_pkt_bytes) & one_way) | (noport >= p.flood_noport_ps)

    cpu_net = _col(tl, "intr_pct").rolling(p.flood_s, min_periods=1).mean() \
        + _col(tl, "dpc_pct").rolling(p.flood_s, min_periods=1).mean()
    idle = _col(tl, "user_idle_s")
    return pd.DataFrame({
        "upload": upload.fillna(False).astype(bool), "scan": scan.fillna(False).astype(bool),
        "flood": flood.fillna(False).astype(bool),
        "up_bps": up, "down_bps": down, "remote_ips": ips, "fail_ps": fail, "syn": syn,
        "rx_pps": pps, "rx_bytes_per_pkt": bpp, "noport_ps": noport, "net_cpu_pct": cpu_net,
        "user_idle_s": idle,
    }, index=tl.index)


def kinds(row) -> list[str]:
    return [k for k in KINDS if bool(row.get(k))]


def reasons(row) -> list[str]:
    """Plain-language reasons for the flags of one detector row."""
    out = []
    idle = row.get("user_idle_s")
    away = " while nobody was using the PC" if idle is not None and np.isfinite(idle) and idle >= 120 else ""
    if row.get("upload"):
        down = row.get("down_bps") or 0
        times = f", {row['up_bps'] / max(down, 1):.0f}x more than it received" if down > 0 else ""
        out.append(f"the PC sent {row['up_bps'] / 1e6:.1f} MB/s out for the last minute{times}{away}")
    if row.get("scan"):
        parts = []
        if np.isfinite(row.get("remote_ips") or np.nan) and row["remote_ips"] >= 1:
            parts.append(f"one program contacted {int(row['remote_ips'])} different addresses in a minute")
        if np.isfinite(row.get("fail_ps") or np.nan) and row["fail_ps"] >= 0.5:
            parts.append(f"{row['fail_ps']:.0f} connections per second failed")
        if np.isfinite(row.get("syn") or np.nan) and row["syn"] >= 1:
            parts.append(f"{int(row['syn'])} connection attempts got no answer")
        out.append(", ".join(parts) + " (scan-like behaviour)")
    if row.get("flood"):
        cpu = row.get("net_cpu_pct")
        size = row.get("rx_bytes_per_pkt")
        s = f"{row['rx_pps']:,.0f} network packets per second are arriving"
        if size is not None and np.isfinite(size):
            s += f", {size:.0f} bytes each on average"
        if cpu is not None and np.isfinite(cpu) and cpu >= 2:
            s += f"; Windows spends {cpu:.0f}% of the CPU handling them"
        out.append(s)
    return out


def talkers(procs: pd.DataFrame, net_procs: pd.DataFrame, window: float = 60, n: int = 5) -> list[dict]:
    """Programs that talk to the network most in the last `window` seconds: network rate (their
    "other I/O", only for programs with remote connections), remote addresses, half-open connections."""
    if net_procs is None or net_procs.empty:
        return []
    t1 = net_procs.ts.max()
    np_ = net_procs[net_procs.ts >= t1 - window]
    g = np_.groupby("pid").agg(name=("name", "last"), remote_ips_60s=("remote_ips_60s", "max"),
                               n_syn=("n_syn", "max"), n_est=("n_est", "max"), n_conn=("n_conn", "max"),
                               held=("n_est", lambda s: float((s > 0).mean())))
    rate = pd.Series(dtype=float)
    if procs is not None and not procs.empty and "other_bps" in procs:
        pr = procs[procs.ts >= t1 - window]
        rate = pr.groupby("pid").other_bps.mean()
    g["net_bps"] = rate.reindex(g.index)
    g = g[(g.remote_ips_60s > 0) | (g.n_syn > 0)]
    g = g.sort_values(["net_bps", "remote_ips_60s", "n_syn"], ascending=False, na_position="last")
    out = []
    for pid, r in g.head(n).iterrows():
        out.append({"pid": int(pid), "name": str(r["name"]), "net_bps": _f(r.net_bps),
                    "remote_ips_60s": int(r.remote_ips_60s), "half_open": int(r.n_syn),
                    "connections": int(r.n_conn), "held": round(float(r.held), 2)})
    return out


# Never blame the agent itself (it talks to the WinSight server).
OWN_NAMES = {"winsightagent.exe"}


def _not_own(tlk: list[dict], own_pid: int | None) -> list[dict]:
    return [t for t in tlk if t["pid"] != own_pid and str(t["name"]).lower() not in OWN_NAMES]


def lead_talker(tlk: list[dict], kind: str | None, own_pid: int | None = None) -> dict | None:
    """The program behind a detector, when it can be known.

    scan    the program with the most remote addresses / half-open connections: counted from the
            connection table, exact.
    flood   none: the packets come from another machine.
    upload  none. Windows' per-program "other I/O" is no measure of network traffic: it missed a
            lab bot's 2.5 MB/s upload (0.8 KB/s counted; loopback test: 1 MB of a 30 MB send) and
            counts device I/O (a svchost showed 60-144 % of the PC's whole upload). Uploads list
            candidates instead (upload_candidates); naming one would offer to end the wrong program.
    """
    tlk = _not_own(tlk, own_pid)
    if not tlk or kind in ("flood", "upload"):
        return None
    if kind == "scan":
        return max(tlk, key=lambda t: (t["remote_ips_60s"], t["half_open"]))
    return max(tlk, key=lambda t: (t["net_bps"] or 0, t["remote_ips_60s"]))


def upload_candidates(tlk: list[dict], own_pid: int | None = None, n: int = 3) -> list[str]:
    """Programs that held a connection to another computer for most of the last minute, the one
    with the most measured traffic first (lab: first is the uploader 82-85 % of the time)."""
    c = [t for t in _not_own(tlk, own_pid) if t.get("held", 1) >= 0.5 and t.get("connections")]
    c.sort(key=lambda t: (-(t["net_bps"] or 0), -(t.get("held") or 0)))
    names = []
    for t in c:
        if t["name"] not in names:
            names.append(t["name"])
    return names[:n]


def _f(v):
    try:
        v = float(v)
        return None if np.isnan(v) else round(v, 1)
    except (TypeError, ValueError):
        return None
