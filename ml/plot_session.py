"""Plot one labeled session as an incident timeline (signals, probe, degradation, phases).

    python -m ml.plot_session                      # every session -> reports/sessions/
    python -m ml.plot_session --session <id-substring>
"""
import argparse
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

PHASE_COLORS = {"baseline": "#e8f1e8", "ramp": "#fdebd0", "hold": "#f8d7da", "recovery": "#e3ecf7"}
PANELS = [
    ("CPU / memory / disk busy (%)", ["cpu_pct", "mem_pct", "disk_busy_pct"]),
    ("Paging and disk queue", ["pages_ps", "disk_queue_len"]),
    ("Handles (k) / threads (k)", ["n_handles_k", "n_threads_k"]),
    ("Probe latency / baseline (x, log)", ["compute_ms_ratio", "io_ms_ratio", "alloc_ms_ratio",
                                           "spawn_ms_ratio", "resume_ms_ratio"]),
]


def plot(tl: pd.DataFrame, session_id: str, out: Path) -> None:
    s = tl[tl.session_id == session_id].copy()
    if s.empty:
        return
    s["n_handles_k"] = s.n_handles / 1000
    s["n_threads_k"] = s.n_threads / 1000
    s["x"] = s.sec - s.sec.iloc[0]
    fig, axes = plt.subplots(len(PANELS) + 1, 1, figsize=(11, 9), sharex=True,
                             gridspec_kw={"height_ratios": [3, 2, 2, 3, 0.6]})
    for ax, (title, cols) in zip(axes, PANELS):
        for c in cols:
            if c in s and s[c].notna().any():
                ax.plot(s.x, s[c].interpolate(limit=30), lw=1, label=c.replace("_ratio", ""))
        ax.set_ylabel(title, fontsize=8)
        ax.legend(fontsize=7, loc="upper left", ncol=4)
        _shade(ax, s)
    axes[3].set_yscale("log")
    axes[3].axhline(2.5, color="red", ls="--", lw=0.8)  # degradation ratio threshold
    axes[-1].fill_between(s.x, 0, s.degraded, step="post", color="crimson")
    axes[-1].set_yticks([])
    axes[-1].set_ylabel("degraded", fontsize=8)
    axes[-1].set_xlabel("seconds since session start")
    cause = s.cause[s.phase.isin(["ramp", "hold"])].dropna()
    fig.suptitle(f"{session_id}   root cause: {cause.iloc[0] if len(cause) else '-'}", fontsize=10)
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    plt.close(fig)


def _shade(ax, s: pd.DataFrame) -> None:
    for phase, color in PHASE_COLORS.items():
        x = s.x[s.phase == phase]
        if len(x):
            ax.axvspan(x.min(), x.max(), color=color, zorder=0)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/processed")
    ap.add_argument("--out", default="reports/sessions")
    ap.add_argument("--session", default=None, help="substring of session id")
    args = ap.parse_args(argv)
    tl = pd.read_parquet(Path(args.data) / "timeline.parquet")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ids = [s for s in tl.session_id.dropna().unique() if not args.session or args.session in s]
    for sid in ids:
        plot(tl, sid, out / f"{sid}.png")
    print(f"wrote {len(ids)} plot(s) to {out}")


if __name__ == "__main__":
    main()
