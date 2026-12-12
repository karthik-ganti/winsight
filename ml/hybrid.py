"""Hybrid early warning: explainable detectors for sudden and gradual slowdowns.

Why: with the deployed alarm rule (2 consecutive windows, <= 2 false alarms/h) no learned
early-warning model beat a static resource rule, and the learned models did not transfer
between agent runs (docs/DESIGN.md). Slowdowns come in two kinds that need different tools:

* SUDDEN  - CPU or disk with no headroom left. Little warning exists; alarm as soon as the
            resource is saturated (sustained), before queues build up.
* GRADUAL - memory heading for commit exhaustion. The trend is visible a minute or more
            ahead; extrapolate it and warn with an estimated time to impact.

Root-cause classification, SHAP explanations and uncertainty stay with the ML models.
(A filter that downgrades alarms the root-cause model attributes to legitimate heavy work
was tested and had no effect on the current data, so it is not part of the deployed rule.)

All thresholds are set from first principles (documented below) and not tuned on the
evaluation data; `sensitivity` in the report shows how results move around them.
Operates on the per-second timeline built by ml.dataset.build_timeline (same code live).
"""
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd


@dataclass
class HybridParams:
    # SUDDEN: a resource with no headroom left. Sustained >= 90% busy is the earliest reliable
    # precursor of CPU and disk slowdowns; a first version that waited for the consequence
    # (ready-thread queue >= 1 per core, disk requests 3x slower than normal) fired only
    # 3-13 s before the slowdown (reported in the ablation). Queue and latency are kept as
    # explanatory evidence.
    cpu_busy_pct: float = 90.0
    disk_busy_pct: float = 90.0
    # Saturation must persist: at least `sustain_frac` of the last `sustain_s` seconds.
    sustain_s: int = 8
    sustain_frac: float = 0.6
    # GRADUAL: linear fit of commit % over the last `trend_s` seconds; warn when the
    # extrapolated time to the exhaustion level is within the horizon and the growth is steady.
    trend_s: int = 90
    min_r2: float = 0.8
    min_slope_pct_per_min: float = 1.0    # ignore drifts slower than 1 % of the limit per minute
    exhaust_pct: float = 93.0             # same level as the "exhaustion" incident label
    horizon_s: int = 60
    baseline_s: int = 240                 # "recent normal" for disk latency (evidence only)
    disk_latency_floor_s: float = 0.002


def _sustained(flag: pd.Series, p: HybridParams) -> pd.Series:
    return flag.astype(float).rolling(p.sustain_s, min_periods=1).mean() >= p.sustain_frac


def _segment(tl: pd.DataFrame, p: HybridParams) -> pd.DataFrame:
    """Detectors on one contiguous per-second segment."""
    out = pd.DataFrame(index=tl.index)
    n_cpu = tl["n_cpu"] if "n_cpu" in tl else pd.Series(1.0, index=tl.index)
    out["queue_per_cpu"] = tl.proc_queue_len / n_cpu.clip(lower=1)
    out["cpu_saturation"] = _sustained((tl.cpu_pct >= p.cpu_busy_pct).fillna(False), p)

    lat = tl.disk_sec_per_transfer
    base = lat.rolling(p.baseline_s, min_periods=30).median().shift(60)
    base = base.fillna(lat.expanding(min_periods=10).median()).clip(lower=p.disk_latency_floor_s)
    out["disk_latency_x"] = lat / base
    out["disk_saturation"] = _sustained((tl.disk_busy_pct >= p.disk_busy_pct).fillna(False), p)
    # First design (kept for the ablation only): wait for the consequence of saturation.
    out["cpu_queue_saturation"] = _sustained(((out.queue_per_cpu >= 1.0) & (tl.cpu_pct >= p.cpu_busy_pct))
                                             .fillna(False), p)
    out["disk_latency_saturation"] = _sustained(((out.disk_latency_x >= 3.0) & (tl.disk_busy_pct >= p.disk_busy_pct))
                                                .fillna(False), p)

    # Rolling least-squares slope of commit % (per second) and its R^2, fully vectorised.
    y = tl.commit_pct
    t = pd.Series(np.arange(len(tl), dtype=float), index=tl.index)
    w = p.trend_s
    r = lambda s: s.rolling(w, min_periods=int(w * 0.8))  # noqa: E731
    cov = r(t * y).mean() - r(t).mean() * r(y).mean()
    var_t = r(t * t).mean() - r(t).mean() ** 2
    var_y = r(y * y).mean() - r(y).mean() ** 2
    slope = cov / var_t
    r2 = (cov ** 2) / (var_t * var_y).replace(0, np.nan)
    tte = (p.exhaust_pct - y) / slope.where(slope > 0)
    out["commit_slope_pct_per_min"] = slope * 60
    out["commit_r2"] = r2
    out["time_to_exhaustion_s"] = tte.where(tte >= 0)
    out["memory_trend"] = ((slope * 60 >= p.min_slope_pct_per_min) & (r2 >= p.min_r2)
                           & (tte <= p.horizon_s) & (tte >= 0)).fillna(False)

    out["alarm"] = out.cpu_saturation | out.disk_saturation | out.memory_trend
    return out


def detect(tl: pd.DataFrame, params: HybridParams | None = None) -> pd.DataFrame:
    """Per-second detector outputs for a timeline (handles several machines / agent runs)."""
    p = params or HybridParams()
    if tl.empty:
        return pd.DataFrame()
    sec = tl.index.to_series() if "sec" not in tl.columns else tl["sec"]
    mach = tl["machine_id"] if "machine_id" in tl.columns else pd.Series("m", index=tl.index)
    seg = (mach != mach.shift()) | (sec.diff() != 1)
    parts = [_segment(g, p) for _, g in tl.groupby(seg.cumsum(), sort=False)]
    return pd.concat(parts)


def reasons(row: pd.Series) -> list[str]:
    """Plain-language reasons for an alarm (shown to the user)."""
    out = []
    if row.get("cpu_saturation"):
        q = row.get("queue_per_cpu")
        out.append("the CPU has no headroom left (busy over 90% for several seconds"
                   + (f", {q:.1f} programs waiting per core)" if q is not None and q == q and q >= 0.5 else ")"))
    if row.get("disk_saturation"):
        x = row.get("disk_latency_x")
        out.append("the disk is busy over 90% of the time"
                   + (f" and requests are {x:.0f}x slower than normal" if x is not None and x == x and x >= 2 else ""))
    if row.get("memory_trend"):
        out.append(f"memory use is growing {row.get('commit_slope_pct_per_min', float('nan')):.1f}% per minute "
                   f"and will run out in about {row.get('time_to_exhaustion_s', float('nan')):.0f} s")
    return out


def params_dict(p: HybridParams | None = None) -> dict:
    return asdict(p or HybridParams())
