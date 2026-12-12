"""Hybrid early-warning detectors on synthetic per-second signals."""
import numpy as np
import pandas as pd

from ml import hybrid as hy


def _timeline(n=300, **cols):
    base = {"cpu_pct": 20.0, "proc_queue_len": 0.0, "disk_busy_pct": 5.0, "disk_sec_per_transfer": 0.001,
            "commit_pct": 60.0, "n_cpu": 16.0}
    df = pd.DataFrame({k: np.full(n, v, dtype=float) for k, v in base.items()},
                      index=pd.Index(np.arange(1000, 1000 + n), name="sec"))
    for k, v in cols.items():
        df[k] = v
    return df


def test_quiet_machine_never_alarms():
    rng = np.random.default_rng(0)
    tl = _timeline(cpu_pct=20 + rng.normal(0, 5, 300), commit_pct=60 + rng.normal(0, 0.3, 300))
    assert not hy.detect(tl).alarm.any()


def test_memory_trend_predicts_time_to_exhaustion():
    commit = np.r_[np.full(150, 70.0), 70.0 + 0.1 * np.arange(250)]  # +6 %/min after t=150
    det = hy.detect(_timeline(n=400, commit_pct=commit))
    first = det.index[det.memory_trend.to_numpy()][0] - 1000
    tte = det.time_to_exhaustion_s.iloc[first]
    # alarm once exhaustion (93 %) is <= 60 s away; the linear extrapolation is accurate
    true_left = (93.0 - commit[first]) / 0.1
    assert true_left <= 61 and abs(tte - true_left) < 5
    assert hy.reasons(det.iloc[first])[0].startswith("memory use is growing")


def test_cpu_saturation_needs_to_persist():
    blip = np.full(300, 20.0)
    blip[100:103] = 100.0  # 3 s spike: ignored
    assert not hy.detect(_timeline(cpu_pct=blip)).cpu_saturation.any()
    busy = np.full(300, 20.0)
    busy[100:] = 100.0
    det = hy.detect(_timeline(cpu_pct=busy))
    assert det.cpu_saturation.iloc[110] and not det.cpu_saturation.iloc[99]


def test_segments_do_not_leak_across_runs():
    a = _timeline(n=120, commit_pct=70.0 + 0.1 * np.arange(120))
    b = _timeline(n=120)
    b.index = b.index + 10_000  # a later agent run
    det = hy.detect(pd.concat([a, b]))
    assert not det.loc[b.index].memory_trend.any()
