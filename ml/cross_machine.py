"""Cross-machine generalisation: train on some PCs, test on a PC the model has never seen.

    python -m ml.cross_machine                  # leave-one-machine-out over data/processed
    python -m ml.cross_machine --split-by run   # pipeline check with one machine (runs = pseudo-machines)

For every held-out machine it reports root-cause macro-F1 and early-warning quality, next to the
within-machine score (session-grouped CV on that machine alone), so the drop caused by moving to
new hardware is visible. Three feature sets are compared:

* with machine levels - every system/process/event feature, including window levels of absolute
                        counts and sizes ("11 GB private memory", "140k handles")
* relative            - only scale-free features: deviation from the machine's own recent normal
                        (__dev, __z), percentages / shares (incl. memory as % of RAM), events
* normalised          - all features except those absolute levels (their trend and deviation are
                        kept); this is the set the deployed models use

Writes reports/cross_machine.md and .json.
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import LabelEncoder

from .train_baselines import (ALARM_PERSIST, RCA_MIN_PROGRESS, SEED, _pos_weight, degradation_onsets,
                              ew_metrics, feature_cols, hybrid_windows, make_model, n_splits_for,
                              tune_threshold)

RELATIVE_HINTS = ("pct", "share")


def feature_sets(df: pd.DataFrame) -> dict[str, list[str]]:
    raw = feature_cols(df, ("m__", "p__", "e__"), machine_levels=True)
    rel = [c for c in raw if c.endswith(("__dev", "__z")) or c.startswith("e__")
           or any(h in c.split("__")[1] for h in RELATIVE_HINTS)]
    # "normalised" is what the deployed models use (absolute count/size levels left out).
    return {"with machine levels": raw, "relative": rel,
            "normalised": feature_cols(df, ("m__", "p__", "e__"))}


def rc_subset(win: pd.DataFrame) -> pd.DataFrame:
    fault = win.phase.isin(["ramp", "hold"]) & (win.fault_progress >= RCA_MIN_PROGRESS)
    return win[(fault | (win.cause == "normal")) & win.cause.notna()].reset_index(drop=True)


def root_cause_transfer(win: pd.DataFrame, cols: list[str], held: str) -> dict:
    d = rc_subset(win)
    tr, te = d[d.machine_id != held], d[d.machine_id == held]
    classes = sorted(set(tr.cause) & set(te.cause))
    tr, te = tr[tr.cause.isin(classes)], te[te.cause.isin(classes)]
    if len(classes) < 2 or te.empty:
        return {"skipped": "not enough shared classes"}
    enc = LabelEncoder().fit(classes)
    m = make_model("xgboost", len(classes)).fit(tr[cols].to_numpy(float), enc.transform(tr.cause))
    pred = m.predict_proba(te[cols].to_numpy(float)).argmax(1)
    yt = enc.transform(te.cause)
    per = f1_score(yt, pred, average=None, labels=range(len(classes)))
    return {"macro_f1": float(f1_score(yt, pred, average="macro")),
            "accuracy": float((pred == yt).mean()), "n_test": int(len(te)),
            "per_class_f1": {c: round(float(v), 3) for c, v in zip(classes, per)}}


def root_cause_within(win: pd.DataFrame, cols: list[str], machine: str) -> dict:
    d = rc_subset(win[win.machine_id == machine])
    if d.cause.nunique() < 2 or d.group.nunique() < 3:
        return {"skipped": "too few sessions"}
    enc = LabelEncoder().fit(d.cause)
    y = enc.transform(d.cause)
    g = d.group.to_numpy()
    X = d[cols].to_numpy(float)
    cv = StratifiedGroupKFold(n_splits=n_splits_for(y, g), shuffle=True, random_state=SEED)
    pred = np.zeros(len(y), dtype=int)
    for tr, te in cv.split(X, y, g):
        present = np.unique(y[tr])
        m = make_model("xgboost", len(present)).fit(X[tr], np.searchsorted(present, y[tr]))
        pred[te] = present[m.predict_proba(X[te]).argmax(1)]
    return {"macro_f1": float(f1_score(y, pred, average="macro")), "accuracy": float((pred == y).mean())}


def early_warning_transfer(win: pd.DataFrame, onsets: pd.DataFrame, cols: list[str], held: str,
                           horizon: int = 60) -> dict:
    d = win[win.y_now == 0].reset_index(drop=True)
    y = d[f"y_fut_{horizon}"].to_numpy()
    trm, tem = (d.machine_id != held).to_numpy(), (d.machine_id == held).to_numpy()
    if y[trm].sum() < 5 or y[tem].sum() < 1:
        return {"skipped": "not enough positives"}
    dtr, dte = d[trm].reset_index(drop=True), d[tem].reset_index(drop=True)
    Xtr, Xte = dtr[cols].to_numpy(float), dte[cols].to_numpy(float)
    # Alarm threshold chosen on the TRAINING machines only (out-of-fold), then applied unchanged.
    g = dtr.group.to_numpy()
    cv = StratifiedGroupKFold(n_splits=n_splits_for(y[trm], g), shuffle=True, random_state=SEED)
    oof = np.zeros(len(dtr))
    for a, b in cv.split(Xtr, y[trm], g):
        oof[b] = make_model("xgboost", 2, _pos_weight(y[trm][a])).fit(Xtr[a], y[trm][a]).predict_proba(Xtr[b])[:, 1]
    on_tr = onsets[onsets.machine_id != held]
    thr = tune_threshold(dtr, y[trm], oof, on_tr, horizon, persist=ALARM_PERSIST)
    m = make_model("xgboost", 2, _pos_weight(y[trm])).fit(Xtr, y[trm])
    p = m.predict_proba(Xte)[:, 1]
    on_te = onsets[onsets.machine_id == held]
    r = ew_metrics(dte, y[tem], p, thr, on_te, horizon, persist=ALARM_PERSIST)
    static = np.nan_to_num(np.nanmax(np.c_[dte.m__cpu_pct__last, dte.m__mem_pct__last, dte.m__disk_busy_pct__last], axis=1) / 100)
    rs = ew_metrics(dte, y[tem], static, 0.9, on_te, horizon, persist=ALARM_PERSIST)
    keep = ("pr_auc", "onsets_warned", "median_lead_s", "false_alarms_per_h", "alarm_time_share")
    return {"threshold": thr, "model": {k: r[k] for k in keep}, "static_rule": {k: rs[k] for k in keep},
            "pr_auc_check": float(average_precision_score(y[tem], p))}


def hybrid_on_machine(win: pd.DataFrame, tl: pd.DataFrame, onsets: pd.DataFrame, held: str,
                      horizon: int = 60) -> dict:
    """The hybrid detectors need no training: just run them on the held-out machine."""
    d = win[(win.y_now == 0) & (win.machine_id == held)].reset_index(drop=True)
    y = d[f"y_fut_{horizon}"].to_numpy()
    if not y.any():
        return {"skipped": "no positives"}
    alarm = hybrid_windows(d, tl[tl.machine_id == held])["alarm"].fillna(False).to_numpy(dtype=float)
    r = ew_metrics(d, y, alarm, 0.5, onsets[onsets.machine_id == held], horizon, persist=ALARM_PERSIST)
    return {k: r[k] for k in ("onsets_warned", "median_lead_s", "false_alarms_per_h", "alarm_time_share")}


def write_report(res: dict, path: Path) -> None:
    L = ["# Cross-machine generalisation", "",
         f"Generated {time.strftime('%Y-%m-%d %H:%M')}. Split unit: **{res['split_by']}**. "
         f"Machines: {', '.join(f'{m} ({n} sessions)' for m, n in res['machines'].items())}.", ""]
    if res["split_by"] == "run":
        L += ["_Pipeline check only: all data comes from one PC, split into pseudo-machines by agent run._", ""]
    L += ["## Root cause (XGBoost, macro-F1)", "",
          "| held-out | features | within-machine CV | trained on other machines | accuracy (transfer) |",
          "|---|---|---|---|---|"]
    for held, r in res["held_out"].items():
        for fs, v in r["root_cause"].items():
            t, w = v["transfer"], v["within"]
            L.append(f"| {held} | {fs} | {w.get('macro_f1', float('nan')):.3f} | "
                     f"{t.get('macro_f1', float('nan')):.3f} | {t.get('accuracy', float('nan')):.3f} |")
    L += ["", "Per-class F1 when transferring (normalised features, as deployed):", ""]
    for held, r in res["held_out"].items():
        pc = r["root_cause"]["normalised"]["transfer"].get("per_class_f1", {})
        L.append(f"* {held}: " + ", ".join(f"{c} {v:.2f}" for c, v in pc.items()))
    L += ["", f"## Early warning (H = 60 s, alarm held {ALARM_PERSIST} windows, threshold chosen on the "
          "training machines)", "",
          "| held-out | features | PR-AUC | onsets warned | median lead (s) | false alarms/h | time in alarm "
          "| static rule: warned / FA/h |", "|---|---|---|---|---|---|---|---|"]
    for held, r in res["held_out"].items():
        for fs, v in r["early_warning"].items():
            if "skipped" in v:
                L.append(f"| {held} | {fs} | _{v['skipped']}_ | | | | | |")
                continue
            m, s = v["model"], v["static_rule"]
            L.append(f"| {held} | {fs} | {m['pr_auc']:.3f} | {m['onsets_warned']} | "
                     f"{'-' if m['median_lead_s'] is None else round(m['median_lead_s'])} | "
                     f"{m['false_alarms_per_h']:.1f} | {m['alarm_time_share']:.1%} | "
                     f"{s['onsets_warned']} / {s['false_alarms_per_h']:.1f} |")
        h = r.get("hybrid", {})
        if h and "skipped" not in h:
            L.append(f"| {held} | **hybrid (no training)** | - | {h['onsets_warned']} | "
                     f"{'-' if h['median_lead_s'] is None else round(h['median_lead_s'])} | "
                     f"{h['false_alarms_per_h']:.1f} | {h['alarm_time_share']:.1%} | |")
    path.write_text("\n".join(L) + "\n", encoding="utf8")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/processed")
    ap.add_argument("--reports", default="reports")
    ap.add_argument("--split-by", choices=("machine", "run"), default="machine")
    args = ap.parse_args(argv)
    win = pd.read_parquet(Path(args.data) / "windows.parquet")
    tl = pd.read_parquet(Path(args.data) / "timeline.parquet")
    if args.split_by == "run":  # pseudo-machines for a single-PC pipeline check
        first = win.groupby("run_id").t.min().sort_values().index
        mapping = {r: ("runs-early" if i < len(first) - 1 else "runs-last") for i, r in enumerate(first)}
        win["machine_id"] = win.run_id.map(mapping)
        bounds = win.groupby("run_id").t.agg(["min", "max"])
        tl["machine_id"] = "unassigned"
        for r, (lo, hi) in bounds.iterrows():
            tl.loc[(tl.sec >= lo - 420) & (tl.sec <= hi + 5), "machine_id"] = mapping[r]
    tl["run_key"] = tl.groupby("machine_id").sec.transform(lambda s: (s.diff() != 1).cumsum())
    onsets = degradation_onsets(tl)
    machines = win.groupby("machine_id").session_id.nunique()
    res = {"split_by": args.split_by, "machines": machines.to_dict(), "held_out": {}}
    if len(machines) < 2:
        print("only one machine in the data - nothing to transfer to (use --split-by run for a check)")
        return
    sets = feature_sets(win)
    for held in machines.index:
        print(f"held-out {held} ...")
        r = {"root_cause": {}, "early_warning": {}}
        for fs, cols in sets.items():
            r["root_cause"][fs] = {"transfer": root_cause_transfer(win, cols, held),
                                   "within": root_cause_within(win, cols, held)}
            r["early_warning"][fs] = early_warning_transfer(win, onsets, cols, held)
        r["hybrid"] = hybrid_on_machine(win, tl, onsets, held)
        res["held_out"][held] = r
    Path(args.reports).mkdir(parents=True, exist_ok=True)
    Path(args.reports, "cross_machine.json").write_text(json.dumps(res, indent=2, default=str))
    write_report(res, Path(args.reports) / "cross_machine.md")
    print(Path(args.reports, "cross_machine.md").read_text(encoding="utf8"))


if __name__ == "__main__":
    main()
