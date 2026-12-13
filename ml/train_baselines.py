"""Baseline experiments: early-warning prediction and root-cause classification.

    python -m ml.train_baselines                 # deployed horizon 60 s, sweep 30/60/120 s
    python -m ml.train_baselines --horizon 120 --sweep ""

Besides accuracy it reports calibration (Brier, ECE, reliability diagram), split-conformal
coverage of the diagnosis, and a deletion test of SHAP explanation faithfulness.

All scores are out-of-fold with folds grouped by session, so no session is
ever in both train and test (overlapping windows would otherwise leak).

Writes reports/baselines.md, reports/baselines.json, reports/figures/*.png and
models/*.joblib (final models trained on all data, used by the explainer/agent).
"""
import argparse
import json
import time
import warnings
from pathlib import Path

import joblib
import matplotlib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score,
                             roc_auc_score, accuracy_score)
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import LabelEncoder, StandardScaler
from xgboost import XGBClassifier

from ml import dataset as ds

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

warnings.filterwarnings("ignore")
SEED = 42
FUSION = {"M": ("m__",), "M+P": ("m__", "p__"), "M+P+E": ("m__", "p__", "e__")}
RCA_MIN_PROGRESS = 0.5   # root cause is judged once the fault is at least half-way up its ramp
ABSTAIN_CONF = 0.6       # below this max-probability the diagnosis is "uncertain"
ALARM_PERSIST = 2        # deployed rule: warn only after this many consecutive high-risk windows


def is_machine_level(c: str) -> bool:
    """Window level (mean/max/...) of an absolute count or size, e.g. p__n_handles__mean."""
    parts = c.split("__")
    return len(parts) == 3 and parts[1] in ds.MACHINE_LEVEL_COLS and parts[2] in ds.LEVEL_STATS


def feature_cols(df: pd.DataFrame, prefixes: tuple[str, ...], machine_levels: bool = False) -> list[str]:
    return [c for c in df.columns if c.startswith(prefixes) and (machine_levels or not is_machine_level(c))]


def make_model(name: str, n_classes: int, pos_weight: float = 1.0):
    if name == "logreg":
        return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                             LogisticRegression(max_iter=2000, class_weight="balanced", C=0.5))
    if name == "random_forest":
        return make_pipeline(SimpleImputer(strategy="median"),
                             RandomForestClassifier(n_estimators=300, min_samples_leaf=3, n_jobs=-1,
                                                    class_weight="balanced_subsample",
                                                    random_state=SEED))
    if name == "xgboost":
        kw = dict(n_estimators=300, max_depth=5, learning_rate=0.05, subsample=0.8,
                  colsample_bytree=0.6, tree_method="hist", random_state=SEED, n_jobs=-1)
        if n_classes == 2:
            return XGBClassifier(objective="binary:logistic", scale_pos_weight=pos_weight, **kw)
        return XGBClassifier(objective="multi:softprob", **kw)
    raise ValueError(name)


def oof_predict(model_name, X, y, groups, n_classes, n_splits) -> np.ndarray:
    """Out-of-fold probabilities with session-grouped, stratified folds."""
    cv = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=SEED)
    proba = np.full((len(y), n_classes), np.nan)
    for tr, te in cv.split(X, y, groups):
        if len(np.unique(y[tr])) < n_classes:
            # a class missing in training folds: fit, then map columns back
            present = np.unique(y[tr])
            enc = {c: i for i, c in enumerate(present)}
            m = make_model(model_name, len(present), _pos_weight(y[tr]))
            m.fit(X[tr], np.vectorize(enc.get)(y[tr]))
            p = np.zeros((len(te), n_classes))
            p[:, present] = m.predict_proba(X[te])
        else:
            m = make_model(model_name, n_classes, _pos_weight(y[tr]))
            m.fit(X[tr], y[tr])
            p = m.predict_proba(X[te])
        proba[te] = p
    return proba


def _pos_weight(y) -> float:
    pos = (y == 1).sum()
    return float((len(y) - pos) / pos) if pos else 1.0


def n_splits_for(y, groups, cap=5) -> int:
    per_class = pd.Series(groups).groupby(y).nunique()
    return int(max(2, min(cap, per_class.min())))


# ------------------------------------------------------ early warning ------
def early_warning(win: pd.DataFrame, tl: pd.DataFrame, horizon: int, figdir: Path,
                  full: bool = True) -> dict:
    """full=False runs only the threshold rule and XGBoost[M+P+E] (for the horizon sweep)."""
    target = f"y_fut_{horizon}"
    # Only windows where the machine is NOT yet degraded: the task is to warn early,
    # not to detect a slowdown that is already happening.
    d = win[win.y_now == 0].reset_index(drop=True)
    y = d[target].to_numpy()
    groups = d.group.to_numpy()
    if y.sum() < 5 or len(np.unique(groups)) < 3:
        return {"skipped": f"not enough positives ({int(y.sum())}) or groups"}
    k = n_splits_for(y, groups)
    onsets = degradation_onsets(tl)
    results = {"n_windows": len(d), "positive_rate": float(y.mean()), "folds": k,
               "n_onsets": len(onsets), "models": {}}

    # Static-threshold baseline (what Perfmon/Zabbix-style alerting does).
    thr_score = np.nan_to_num(np.nanmax(np.c_[d["m__cpu_pct__last"], d["m__mem_pct__last"],
                                              d["m__disk_busy_pct__last"]], axis=1) / 100)
    results["models"]["threshold_90pct"] = ew_metrics(d, y, thr_score, 0.9, onsets, horizon)
    curves = {}

    for fs_name, prefixes in FUSION.items():
        X = d[feature_cols(d, prefixes)].to_numpy(dtype=float)
        for mname in ("logreg", "random_forest", "xgboost"):
            if fs_name != "M+P+E" and mname != "xgboost":
                continue  # fusion ablation is run with XGBoost only
            if not full and (fs_name != "M+P+E" or mname != "xgboost"):
                continue
            t0 = time.time()
            p = oof_predict(mname, X, y, groups, 2, k)[:, 1]
            r = ew_metrics(d, y, p, 0.5, onsets, horizon)
            r["train_s"] = round(time.time() - t0, 1)
            results["models"][f"{mname}[{fs_name}]"] = r
            if fs_name == "M+P+E" and mname in ("xgboost", "logreg"):
                curves[mname] = p
            if mname == "xgboost" and fs_name == "M+P+E":
                results["calibration"] = binary_calibration(y, p)
    # Deployed alarm rule: threshold tuned for <= 2 false alarms/h, and the alarm must hold for
    # ALARM_PERSIST consecutive windows (exactly what the live agent does).
    curves["threshold_90pct"] = thr_score
    k_p = ALARM_PERSIST
    results["deployed_rule"] = {"persist": k_p, "rows": {}}
    for name, sc in curves.items():
        thr = 0.9 if name == "threshold_90pct" else tune_threshold(d, y, sc, onsets, horizon, persist=k_p)
        label = name if name == "threshold_90pct" else f"{name}[M+P+E]"
        r = ew_metrics(d, y, sc, thr, onsets, horizon, persist=k_p)
        over = (r["false_alarms_per_h"] or 0) > 2.0 and name != "threshold_90pct"
        results["deployed_rule"]["rows"][f"{label} @ {thr:.2f}" + (" (budget not reachable)" if over else "")] = r
        if name == "xgboost":
            results["warn_threshold"] = thr
    if full:
        results["hybrid"] = hybrid_report(d, y, tl, onsets, horizon, k_p)
        hyb = results["hybrid"]["rows"]["hybrid: headroom + memory trend"]
        results["deployed_rule"]["rows"]["hybrid (headroom + memory trend)"] = hyb
        results["tradeoff"] = tradeoff_curves(d, y, curves, onsets, horizon, k_p,
                                              figdir / f"ew_tradeoff_h{horizon}.png", points={
                                                  "hybrid": hyb, "static 90% rule": results["deployed_rule"]["rows"]
                                                  .get("threshold_90pct @ 0.90")})
    return results


def hybrid_windows(d: pd.DataFrame, tl: pd.DataFrame, params=None) -> pd.DataFrame:
    """Hybrid detector outputs at each window's end second."""
    from . import hybrid as hy
    det = hy.detect(tl.set_index("sec", drop=False), params).reset_index(drop=True)
    det["machine_id"], det["_sec"] = tl.machine_id.to_numpy(), tl.sec.to_numpy()
    m = d[["machine_id", "t"]].merge(det, left_on=["machine_id", "t"], right_on=["machine_id", "_sec"], how="left")
    return m


def hybrid_report(d, y, tl, onsets, horizon, persist) -> dict:
    """Ablation, per-cause results and parameter sensitivity of the hybrid early warning."""
    from dataclasses import replace

    from . import hybrid as hy
    m = hybrid_windows(d, tl)
    f = lambda c: m[c].fillna(False).to_numpy(dtype=bool)  # noqa: E731
    ev = lambda a: ew_metrics(d, y, a.astype(float), 0.5, onsets, horizon, persist=persist)  # noqa: E731
    rows = {
        "CPU headroom only": ev(f("cpu_saturation")),
        "disk headroom only": ev(f("disk_saturation")),
        "memory trend only": ev(f("memory_trend")),
        "first design: queue/latency saturation + memory trend": ev(
            f("cpu_queue_saturation") | f("disk_latency_saturation") | f("memory_trend")),
        "hybrid: headroom + memory trend": ev(f("alarm")),
    }
    base = hy.HybridParams()
    sens = {}
    for name, kw in (("busy >= 85%", {"cpu_busy_pct": 85.0, "disk_busy_pct": 85.0}),
                     ("busy >= 95%", {"cpu_busy_pct": 95.0, "disk_busy_pct": 95.0}),
                     ("trend window 60 s", {"trend_s": 60}), ("trend window 120 s", {"trend_s": 120}),
                     ("trend R² >= 0.7", {"min_r2": 0.7}), ("trend R² >= 0.9", {"min_r2": 0.9}),
                     ("sustain 4 of 8 s", {"sustain_frac": 0.5}), ("sustain 7 of 8 s", {"sustain_frac": 0.875})):
        mm = hybrid_windows(d, tl, replace(base, **kw))
        sens[name] = ev(mm["alarm"].fillna(False).to_numpy(dtype=bool))
    return {"params": hy.params_dict(base), "rows": rows, "sensitivity": sens}


def tradeoff_curves(d, y, curves: dict, onsets, horizon, persist, path: Path, points: dict | None = None) -> dict:
    """Event-level operating curves: share of onsets warned vs false alarms per hour."""
    out = {}
    fig, ax = plt.subplots(figsize=(6.5, 4.5))
    colors = {"threshold_90pct": "#999999", "logreg": "#d98b2b", "xgboost": "#3b6fb6"}
    for name, sc in curves.items():
        pts = []
        grid = np.linspace(0.3, 1.0, 29) if name == "threshold_90pct" else np.r_[np.arange(0.05, 0.95, 0.05),
                                                                              0.95, 0.97, 0.98, 0.99, 0.995]
        for thr in grid:
            m = ew_metrics(d, y, sc, thr, onsets, horizon, persist=persist)
            w, n = map(int, m["onsets_warned"].split("/"))
            pts.append((m["false_alarms_per_h"] or 0.0, w / max(n, 1), float(thr), m["median_lead_s"]))
        pts.sort()
        out[name] = pts
        label = "static threshold (CPU/mem/disk)" if name == "threshold_90pct" else f"{name} [M+P+E]"
        ax.plot([p[0] for p in pts], [p[1] for p in pts], marker=".", color=colors.get(name), label=label)
    for (label, r), mk in zip((points or {}).items(), ("*", "s")):
        if not r:
            continue
        w, n = map(int, r["onsets_warned"].split("/"))
        ax.plot([r["false_alarms_per_h"] or 0], [w / max(n, 1)], marker=mk, ms=13 if mk == "*" else 7,
                ls="none", color="#2a9d5c" if mk == "*" else "#555555", label=f"{label} (fixed rule)")
    ax.axvline(2.0, ls="--", color="grey", lw=1)
    ax.text(2.05, 0.02, "budget 2/h", color="grey", fontsize=8)
    ax.set_xlim(0, 15)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel("false alarms per hour of healthy operation")
    ax.set_ylabel("share of slowdown onsets warned in advance")
    ax.set_title(f"Early warning operating curves (H={horizon}s, alarm held {persist} windows)")
    ax.legend(loc="lower right", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return out


def tune_threshold(d, y, p, onsets, horizon, max_false_per_h: float = 2.0, persist: int = 1) -> float:
    """Highest-F1 alarm threshold whose false-alarm rate stays within budget (on OOF scores).

    Note: tuned on the same OOF scores it is reported on, so the tuned row is slightly
    optimistic; the untuned 0.5 row is the honest comparison.
    """
    scored = []
    for thr in np.r_[np.arange(0.2, 0.96, 0.05), 0.97, 0.98, 0.99]:
        m = ew_metrics(d, y, p, thr, onsets, horizon, persist=persist)
        w, n = map(int, m["onsets_warned"].split("/"))
        # within budget first; then most onsets warned, then window-level F1
        scored.append(((m["false_alarms_per_h"] or 0) <= max_false_per_h, w / max(n, 1), m["f1"],
                       float(round(thr, 3))))
    within = [s for s in scored if s[0]]
    if within:
        return max(within, key=lambda s: (s[1], s[2]))[3]
    return max(scored, key=lambda s: s[2])[3]  # nothing in budget: best F1


def degradation_onsets(tl: pd.DataFrame, quiet: int = 60) -> pd.DataFrame:
    """Starts of degradation episodes preceded by >= `quiet` s of normal operation."""
    rows = []
    for (m, r), g in tl.groupby(["machine_id", "run_key"]):
        d = g.degraded.to_numpy()
        sec = g.sec.to_numpy()
        for i in np.flatnonzero((d[1:] == 1) & (d[:-1] == 0)) + 1:
            if i >= quiet and d[i - quiet:i].sum() == 0:
                rows.append({"machine_id": m, "run_key": r, "onset": sec[i],
                             "cause": g.cause.iloc[i]})
    return pd.DataFrame(rows)


def persist_alarm(d: pd.DataFrame, alarm: np.ndarray, k: int) -> np.ndarray:
    """Alarm only where it has held for k consecutive windows of the same run (no gaps)."""
    if k <= 1:
        return alarm
    order = np.lexsort((d.t.to_numpy(), d.run_id.astype(str).to_numpy()))
    a, t, r = alarm[order], d.t.to_numpy()[order], d.run_id.astype(str).to_numpy()[order]
    step = float(np.median(np.diff(t))) if len(t) > 1 else 5.0
    step = step if step > 0 else 5.0
    held = a.copy()
    for j in range(1, k):
        prev = np.zeros(len(a), dtype=bool)
        prev[j:] = a[:-j] & (r[j:] == r[:-j]) & np.isclose(t[j:] - t[:-j], j * step)
        held &= prev
    out = np.empty_like(held)
    out[order] = held
    return out


def ew_metrics(d, y, score, thr, onsets, horizon, persist: int = 1) -> dict:
    alarm = persist_alarm(d, np.asarray(score) >= thr, persist)
    out = {
        "pr_auc": float(average_precision_score(y, score)),
        "roc_auc": float(roc_auc_score(y, score)) if 0 < y.sum() < len(y) else None,
        "f1": float(f1_score(y, alarm)),
        "precision": float((y[alarm] == 1).mean()) if alarm.any() else 0.0,
        "recall": float(alarm[y == 1].mean()) if (y == 1).any() else 0.0,
    }
    # Event-level: did an alarm fire within `horizon` s before each onset? lead time = how early.
    leads, warned = [], 0
    by_cause: dict = {}
    t_arr = d.t.to_numpy()
    mach = d.machine_id.to_numpy()
    for o in onsets.itertuples():
        m = (mach == o.machine_id) & (t_arr >= o.onset - horizon) & (t_arr < o.onset) & alarm
        bc = by_cause.setdefault(str(o.cause), {"n": 0, "warned": 0, "leads": []})
        bc["n"] += 1
        if m.any():
            warned += 1
            leads.append(o.onset - t_arr[m].min())
            bc["warned"] += 1
            bc["leads"].append(float(o.onset - t_arr[m].min()))
    out["onsets_warned"] = f"{warned}/{len(onsets)}"
    out["by_cause"] = {c: {"warned": f"{v['warned']}/{v['n']}",
                           "median_lead_s": float(np.median(v["leads"])) if v["leads"] else None}
                       for c, v in sorted(by_cause.items())}
    out["median_lead_s"] = float(np.median(leads)) if leads else None
    # False alarm episodes per hour of healthy time (rising edges of the alarm while y=0).
    d = d.assign(alarm=alarm, y=y).sort_values(["run_id", "t"])
    edges = d.alarm & ~d.groupby("run_id").alarm.shift(fill_value=False)
    healthy_h = (d.y == 0).sum() * (d.t.diff().median() or 5) / 3600
    out["false_alarms_per_h"] = float((edges & (d.y == 0)).sum() / healthy_h) if healthy_h else None
    # Episodes alone flatter an alarm that stays on: also report the share of healthy time in alarm.
    out["alarm_time_share"] = float(d.alarm[d.y == 0].mean()) if (d.y == 0).any() else None
    return out


# -------------------------------------------------------- root cause -------
def root_cause(win: pd.DataFrame, figdir: Path) -> dict:
    fault = win.phase.isin(["ramp", "hold"]) & (win.fault_progress >= RCA_MIN_PROGRESS)
    calm = win.cause == "normal"
    d = win[(fault | calm) & win.cause.notna()].reset_index(drop=True)
    enc = LabelEncoder().fit(d.cause)
    y = enc.transform(d.cause)
    groups = d.group.to_numpy()
    if len(enc.classes_) < 2 or len(np.unique(groups)) < 3:
        return {"skipped": "not enough classes/sessions yet"}
    k = n_splits_for(y, groups)
    results = {"classes": list(enc.classes_), "n_windows": len(d), "folds": k,
               "class_counts": d.cause.value_counts().to_dict(), "models": {}}
    best = None
    for fs_name, prefixes in FUSION.items():
        X = d[feature_cols(d, prefixes)].to_numpy(dtype=float)
        for mname in ("logreg", "random_forest", "xgboost"):
            if fs_name != "M+P+E" and mname != "xgboost":
                continue
            p = oof_predict(mname, X, y, groups, len(enc.classes_), k)
            pred = p.argmax(1)
            conf = p.max(1)
            keep = conf >= ABSTAIN_CONF
            results["models"][f"{mname}[{fs_name}]"] = {
                "macro_f1": float(f1_score(y, pred, average="macro")),
                "accuracy": float(accuracy_score(y, pred)),
                "coverage_at_conf": float(keep.mean()),
                "accuracy_when_confident": float(accuracy_score(y[keep], pred[keep])) if keep.any() else None,
            }
            if mname == "xgboost" and fs_name == "M+P+E":
                best = pred
                results["by_fault"] = by_fault(d, enc.inverse_transform(pred))
                results["conformal"] = conformal_report(p, y, groups)
                results["calibration"] = multiclass_calibration(p, y, figdir / "rca_reliability_xgb.png")
    if best is not None:
        plot_confusion(y, best, enc.classes_, figdir / "rca_confusion_xgb.png")
        X = d[feature_cols(d, FUSION["M+P+E"])]
        results["faithfulness"] = deletion_test(X, y, groups, k, enc.classes_, figdir / "rca_deletion_test.png")
    return results


def by_fault(d: pd.DataFrame, pred: np.ndarray) -> dict:
    """Out-of-fold diagnosis per injected fault (several faults can share one cause label,
    e.g. suspicious_sim and browser_miner_sim are both 'suspicious')."""
    fault = d.session_id.astype(str).str.rsplit("-", n=1).str[-1].where(d.cause != "normal", "(baseline)")
    out = {}
    for f, idx in d.groupby(fault).groups.items():
        sub, pr = d.loc[idx], pd.Series(pred, index=d.index)[idx]
        wrong = pr[pr != sub.cause].value_counts()
        out[str(f)] = {"label": str(sub.cause.iloc[0]), "windows": int(len(sub)),
                       "sessions": int(sub.session_id.nunique()),
                       "correct": float((pr == sub.cause).mean()),
                       "most_confused_with": (str(wrong.index[0]) if len(wrong) else None)}
    return out


# --------------------------------------------------- calibration -----------
def _ece(conf: np.ndarray, correct: np.ndarray, bins: int = 10) -> tuple[float, list]:
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(conf, edges[1:-1]), 0, bins - 1)
    ece, rows = 0.0, []
    for b in range(bins):
        m = idx == b
        if m.any():
            gap = abs(conf[m].mean() - correct[m].mean())
            ece += m.mean() * gap
            rows.append((float(conf[m].mean()), float(correct[m].mean()), int(m.sum())))
    return float(ece), rows


def binary_calibration(y: np.ndarray, p: np.ndarray) -> dict:
    ece, _ = _ece(p, y.astype(float))
    return {"brier": float(np.mean((p - y) ** 2)), "ece": ece}


def multiclass_calibration(p: np.ndarray, y: np.ndarray, path: Path) -> dict:
    """Top-label expected calibration error and a reliability diagram."""
    conf, pred = p.max(1), p.argmax(1)
    ece, rows = _ece(conf, (pred == y).astype(float))
    fig, ax = plt.subplots(figsize=(5, 5))
    ax.plot([0, 1], [0, 1], ls="--", color="grey", lw=1, label="perfect calibration")
    ax.plot([r[0] for r in rows], [r[1] for r in rows], marker="o", color="#3b6fb6", label="XGBoost [M+P+E]")
    ax.set_xlabel("predicted confidence")
    ax.set_ylabel("observed accuracy")
    ax.set_title(f"Root cause reliability (ECE = {ece:.3f})")
    ax.legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return {"ece": ece, "mean_confidence": float(conf.mean()), "accuracy": float((pred == y).mean())}


# ------------------------------------------- explanation faithfulness ------
def deletion_test(X: pd.DataFrame, y: np.ndarray, groups: np.ndarray, n_splits: int, classes,
                  path: Path, ks=(1, 3, 5, 10, 20), per_fold: int = 300) -> dict:
    """Do SHAP's top features really drive the prediction?

    For held-out windows (session-grouped folds), replace the k features with the largest
    positive SHAP contribution to the predicted class by their value in *normal* training
    windows (median), and measure how much the predicted-class probability drops. Compare
    with replacing k random features. A faithful explanation gives a much larger drop.
    """
    import xgboost as xgb
    rng = np.random.default_rng(SEED)
    cv = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=SEED)
    normal_k = list(classes).index("normal") if "normal" in classes else None
    drops = {"shap": {k: [] for k in ks}, "random": {k: [] for k in ks}}
    Xv = X.to_numpy(dtype=float)
    for tr, te in cv.split(Xv, y, groups):
        if len(np.unique(y[tr])) < len(classes):
            continue
        m = make_model("xgboost", len(classes)).fit(Xv[tr], y[tr])
        ref_rows = Xv[tr][y[tr] == normal_k] if normal_k is not None else Xv[tr]
        ref = np.nanmedian(ref_rows, axis=0)
        sel = te if len(te) <= per_fold else rng.choice(te, per_fold, replace=False)
        sel = sel[y[sel] != normal_k] if normal_k is not None else sel  # explain fault windows
        if len(sel) == 0:
            continue
        Xs = Xv[sel]
        p0 = m.predict_proba(Xs)
        pred = p0.argmax(1)
        contrib = m.get_booster().predict(xgb.DMatrix(Xs), pred_contribs=True)[:, :, :-1]
        c_pred = contrib[np.arange(len(sel)), pred]  # (n, f) contributions toward predicted class
        order = np.argsort(-c_pred, axis=1)
        base = p0[np.arange(len(sel)), pred]
        for k in ks:
            for kind in ("shap", "random"):
                Xm = Xs.copy()
                for i in range(len(sel)):
                    cols = order[i, :k] if kind == "shap" else rng.choice(Xs.shape[1], k, replace=False)
                    Xm[i, cols] = ref[cols]
                p1 = m.predict_proba(Xm)[np.arange(len(sel)), pred]
                drops[kind][k].extend((base - p1).tolist())
    out = {kind: {k: float(np.mean(v)) if v else None for k, v in d.items()} for kind, d in drops.items()}
    out["n_windows"] = len(drops["shap"][ks[0]])
    if out["n_windows"]:
        fig, ax = plt.subplots(figsize=(6, 4))
        for kind, color in (("shap", "#3b6fb6"), ("random", "#999999")):
            ax.plot(ks, [out[kind][k] for k in ks], marker="o", color=color,
                    label="top-k SHAP features" if kind == "shap" else "k random features")
        ax.set_xlabel("features replaced by normal-state values (k)")
        ax.set_ylabel("mean drop in predicted-class probability")
        ax.set_title("Explanation faithfulness (deletion test)")
        ax.legend()
        fig.tight_layout()
        fig.savefig(path, dpi=130)
        plt.close(fig)
    return out


def conformal_report(p: np.ndarray, y: np.ndarray, groups: np.ndarray, alpha: float = 0.1,
                     reps: int = 20) -> dict:
    """Split-conformal prediction sets for the diagnosis (see ml/conformal.py).

    For each method the threshold is calibrated on half of the sessions and evaluated on
    the other half, repeated over `reps` random session splits, so the reported coverage
    is honest and stable. A diagnosis is 'certain' only when the set holds exactly one
    class; otherwise the system says 'uncertain' and lists the candidates.
    """
    from . import conformal as cp
    sess = np.unique(groups)
    rng = np.random.default_rng(SEED)
    out = {"alpha": alpha, "reps": reps, "methods": {}}
    for method in ("lac", "aps"):
        rows = []
        for _ in range(reps):
            cal_s = set(rng.choice(sess, size=len(sess) // 2, replace=False))
            cal = np.array([g in cal_s for g in groups])
            q = cp.calibrate(cp.scores(p[cal], y[cal], method), alpha)
            st = cp.sets(p[~cal], q, method)
            yt = y[~cal]
            size = st.sum(1)
            single = size == 1
            rows.append([st[np.arange(len(yt)), yt].mean(), size.mean(), single.mean(), (size == 0).mean(),
                         (p[~cal][single].argmax(1) == yt[single]).mean() if single.any() else np.nan])
        r = np.nanmean(np.array(rows, dtype=float), axis=0)
        out["methods"][method] = {
            "qhat": round(cp.calibrate(cp.scores(p, y, method), alpha), 4),  # deployed: all OOF scores
            "test_coverage": float(r[0]), "avg_set_size": float(r[1]), "singleton_rate": float(r[2]),
            "empty_rate": float(r[3]), "singleton_accuracy": float(r[4]),
            "coverage_sd": float(np.std([x[0] for x in rows]))}
    # Deploy LAC: with a very confident model APS sets become huge (almost every diagnosis
    # "uncertain"). An empty LAC set means no cause passes the threshold - the window is unlike
    # the calibration data - and the agent reports it as uncertain with the top-2 causes.
    out["method"] = "lac"
    out.update({k: out["methods"]["lac"][k] for k in ("qhat", "test_coverage", "avg_set_size",
                                                       "singleton_rate", "singleton_accuracy")})
    return out


def plot_confusion(y, pred, classes, path: Path) -> None:
    cm = confusion_matrix(y, pred, labels=range(len(classes)), normalize="true")
    fig, ax = plt.subplots(figsize=(7, 6))
    im = ax.imshow(cm, cmap="Blues", vmin=0, vmax=1)
    ax.set_xticks(range(len(classes)), classes, rotation=45, ha="right")
    ax.set_yticks(range(len(classes)), classes)
    for i in range(len(classes)):
        for j in range(len(classes)):
            ax.text(j, i, f"{cm[i, j]:.2f}", ha="center", va="center",
                    color="white" if cm[i, j] > 0.5 else "black", fontsize=8)
    ax.set_xlabel("predicted")
    ax.set_ylabel("true")
    ax.set_title("Root cause - XGBoost [M+P+E], out-of-fold (session-grouped)")
    fig.colorbar(im, ax=ax, fraction=0.046)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


# ---------------------------------------------- final models + SHAP --------
def fit_final_and_explain(win: pd.DataFrame, horizon: int, figdir: Path, modeldir: Path) -> dict:
    import shap
    out = {}
    cols = feature_cols(win, FUSION["M+P+E"])
    # Early warning
    d = win[win.y_now == 0]
    y = d[f"y_fut_{horizon}"].to_numpy()
    if 0 < y.sum() < len(y):
        m = make_model("xgboost", 2, _pos_weight(y)).fit(d[cols], y)
        joblib.dump({"model": m, "features": cols, "horizon": horizon},
                    modeldir / f"early_warning_h{horizon}.joblib")
        out["early_warning_top"] = shap_bar(shap, m, d[cols], figdir / f"shap_early_warning_h{horizon}.png",
                                            f"Early warning (H={horizon}s) - mean |SHAP|")
    # Root cause
    fault = win.phase.isin(["ramp", "hold"]) & (win.fault_progress >= RCA_MIN_PROGRESS)
    d = win[(fault | (win.cause == "normal")) & win.cause.notna()]
    if d.cause.nunique() >= 2:
        enc = LabelEncoder().fit(d.cause)
        m = make_model("xgboost", len(enc.classes_)).fit(d[cols], enc.transform(d.cause))
        joblib.dump({"model": m, "features": cols, "classes": list(enc.classes_)},
                    modeldir / "root_cause.joblib")
        out["root_cause_top"] = shap_bar(shap, m, d[cols], figdir / "shap_root_cause.png",
                                         "Root cause - mean |SHAP| (all classes)")
    return out


def shap_bar(shap, model, X: pd.DataFrame, path: Path, title: str, top: int = 20) -> list:
    sample = X.sample(min(len(X), 1500), random_state=SEED)
    sv = shap.TreeExplainer(model).shap_values(sample)
    sv = np.abs(np.asarray(sv))
    imp = sv.mean(axis=0) if sv.ndim == 2 else sv.mean(axis=0).mean(axis=-1)  # (n, f) or (n, f, c)
    order = np.argsort(imp)[::-1][:top]
    names = [X.columns[i] for i in order]
    fig, ax = plt.subplots(figsize=(8, 6))
    ax.barh(range(len(order))[::-1], imp[order], color="#3b6fb6")
    ax.set_yticks(range(len(order))[::-1], names, fontsize=8)
    ax.set_title(title)
    ax.set_xlabel("mean |SHAP value|")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return [(n, round(float(imp[i]), 4)) for n, i in zip(names, order)]


# ------------------------------------------------------------- report ------
def write_report(res: dict, path: Path) -> None:
    L = ["# Baseline results", "",
         f"Generated {time.strftime('%Y-%m-%d %H:%M')}. Out-of-fold, folds grouped by session.", ""]
    ds = res["dataset"]
    L += [f"Dataset: {ds['windows']} windows, {ds['sessions']} sessions, machines: {ds['machines']}", ""]
    ew = res["early_warning"]
    L += [f"## Early warning (horizon {res['horizon']} s)", ""]
    if "skipped" in ew:
        L += [f"_Skipped: {ew['skipped']}_", ""]
    else:
        L += [f"{ew['n_windows']} non-degraded windows, {ew['positive_rate']:.1%} positive, "
              f"{ew['n_onsets']} degradation onsets, {ew['folds']} folds.", "",
              "| model [features] | PR-AUC | ROC-AUC | F1 | precision | recall | onsets warned | median lead (s) | false alarms/h |",
              "|---|---|---|---|---|---|---|---|---|"]
        for name, r in ew["models"].items():
            L.append(f"| {name} | {r['pr_auc']:.3f} | {_f(r['roc_auc'])} | {r['f1']:.3f} | "
                     f"{r['precision']:.3f} | {r['recall']:.3f} | {r['onsets_warned']} | "
                     f"{_f(r['median_lead_s'], 0)} | {_f(r['false_alarms_per_h'], 1)} |")
        L.append("")
        picks = [k for k in ew["models"] if k == "threshold_90pct" or k.startswith(("logreg", "xgboost[M+P+E]"))]
        causes = sorted({c for k in picks for c in ew["models"][k].get("by_cause", {})})
        if causes:
            L += ["**Onsets warned by root cause** (warned/total, median lead in s):", "",
                  "| cause | " + " | ".join(picks) + " |", "|---|" + "---|" * len(picks)]
            for c in causes:
                cells = []
                for k in picks:
                    b = ew["models"][k].get("by_cause", {}).get(c)
                    cells.append("-" if b is None else f"{b['warned']} ({_f(b['median_lead_s'], 0)})")
                L.append(f"| {c} | " + " | ".join(cells) + " |")
            L.append("")
        dep = ew.get("deployed_rule")
        if dep:
            L += [f"**Deployed alarm rule** (as in the live agent): alarm only after {dep['persist']} consecutive "
                  "high-risk windows; model thresholds tuned to warn as many onsets as possible within "
                  "2 false alarms/h (tuned on the same out-of-fold scores, so slightly optimistic).", "",
                  "| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm "
                  "| precision | recall |",
                  "|---|---|---|---|---|---|---|"]
            for name, r in dep["rows"].items():
                L.append(f"| {name} | {r['onsets_warned']} | {_f(r['median_lead_s'], 0)} | "
                         f"{_f(r['false_alarms_per_h'], 1)} | {r['alarm_time_share']:.1%} | "
                         f"{r['precision']:.3f} | {r['recall']:.3f} |")
            L += ["", f"![tradeoff](figures/ew_tradeoff_h{res['horizon']}.png)", ""]
        hy = ew.get("hybrid")
        if hy:
            L += ["### Hybrid early warning (explainable detectors, no training)", "",
                  "Sudden faults: CPU or disk busy >= 90% for most of the last 8 s. Gradual faults: linear "
                  "trend of commit charge over 90 s extrapolated to the exhaustion level (93%), alarm when "
                  "it would be reached within 60 s and growth is steady (R² >= 0.8). Same 2-window alarm "
                  "rule and metrics as above. See `ml/hybrid.py`.", "",
                  "| variant | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |",
                  "|---|---|---|---|---|"]
            for name, r in hy["rows"].items():
                L.append(f"| {name} | {r['onsets_warned']} | {_f(r['median_lead_s'], 0)} | "
                         f"{_f(r['false_alarms_per_h'], 1)} | {r['alarm_time_share']:.1%} |")
            hyb = hy["rows"]["hybrid: headroom + memory trend"]
            st = ew["deployed_rule"]["rows"].get("threshold_90pct @ 0.90")
            causes = sorted(set(hyb["by_cause"]) | set((st or {}).get("by_cause", {})))
            L += ["", "Per cause (warned/total, median lead s):", "", "| cause | hybrid | static 90% rule |",
                  "|---|---|---|"]
            for c in causes:
                a, b = hyb["by_cause"].get(c), (st or {}).get("by_cause", {}).get(c)
                L.append(f"| {c} | {a['warned']} ({_f(a['median_lead_s'], 0)}) | " if a else f"| {c} | - | ")
                L[-1] += f"{b['warned']} ({_f(b['median_lead_s'], 0)}) |" if b else "- |"
            L += ["", "Sensitivity to the fixed parameters (one change at a time):", "",
                  "| change | onsets warned | median lead (s) | false alarms/h |", "|---|---|---|---|",
                  f"| (defaults) | {hyb['onsets_warned']} | {_f(hyb['median_lead_s'], 0)} | "
                  f"{_f(hyb['false_alarms_per_h'], 1)} |"]
            for name, r in hy["sensitivity"].items():
                L.append(f"| {name} | {r['onsets_warned']} | {_f(r['median_lead_s'], 0)} | "
                         f"{_f(r['false_alarms_per_h'], 1)} |")
            L.append("")
        cal = ew.get("calibration")
        if cal:
            L += [f"Calibration of XGBoost [M+P+E] risk scores: Brier {cal['brier']:.3f}, "
                  f"ECE {cal['ece']:.3f}.", ""]
    sweep = res.get("horizon_sweep")
    if sweep:
        L += ["### Prediction horizon sweep", "",
              "| horizon (s) | model | PR-AUC | positive rate | onsets warned | median lead (s) | false alarms/h |",
              "|---|---|---|---|---|---|---|"]
        for h, r in sweep.items():
            if "skipped" in r:
                L.append(f"| {h} | - | _{r['skipped']}_ | | | | |")
                continue
            for name, m in r["models"].items():
                if name.startswith(("threshold", "xgboost[M+P+E]")):
                    L.append(f"| {h} | {name} | {m['pr_auc']:.3f} | {r['positive_rate']:.1%} | "
                             f"{m['onsets_warned']} | {_f(m['median_lead_s'], 0)} | "
                             f"{_f(m['false_alarms_per_h'], 1)} |")
        L.append("")
    rc = res["root_cause"]
    L += ["## Root-cause classification", ""]
    if "skipped" in rc:
        L += [f"_Skipped: {rc['skipped']}_", ""]
    else:
        L += [f"Classes: {', '.join(rc['classes'])}. {rc['n_windows']} windows, {rc['folds']} folds.", "",
              f"| model [features] | macro-F1 | accuracy | coverage (conf >= {ABSTAIN_CONF}) | accuracy when confident |",
              "|---|---|---|---|---|"]
        for name, r in rc["models"].items():
            L.append(f"| {name} | {r['macro_f1']:.3f} | {r['accuracy']:.3f} | "
                     f"{r['coverage_at_conf']:.1%} | {_f(r['accuracy_when_confident'])} |")
        bf = rc.get("by_fault")
        if bf:
            L += ["", "**Diagnosis per injected fault** (XGBoost [M+P+E], out-of-fold):", "",
                  "| injected fault | expected cause | sessions | windows | diagnosed correctly | most confused with |",
                  "|---|---|---|---|---|---|"]
            for f, r in sorted(bf.items()):
                L.append(f"| {f} | {r['label']} | {r['sessions']} | {r['windows']} | {r['correct']:.1%} | "
                         f"{r['most_confused_with'] or '-'} |")
        cf = rc.get("conformal")
        if cf and "methods" in cf:
            L += ["", f"**Confidence-aware diagnosis (split conformal, alpha = {cf['alpha']}, "
                  f"{cf['reps']} random session splits):**", "",
                  "| method | coverage (target " + f"{1 - cf['alpha']:.0%}" + ") | avg set size | single-cause rate "
                  "| empty sets | accuracy when single |", "|---|---|---|---|---|---|"]
            for m, r in cf["methods"].items():
                L.append(f"| {m.upper()}{' (deployed)' if m == cf['method'] else ''} | "
                         f"{r['test_coverage']:.1%} ± {r['coverage_sd']:.1%} | {r['avg_set_size']:.2f} | "
                         f"{r['singleton_rate']:.1%} | {r['empty_rate']:.1%} | {_f(r['singleton_accuracy'])} |")
            L += ["", "Deployed method: LAC. When the set holds more than one cause, or none (no cause "
                  "passes the threshold, i.e. the situation is unlike the calibration data), the diagnosis "
                  "is reported as *uncertain* together with the candidate causes (top two if the set is "
                  "empty). APS is shown for comparison: with this very confident model its sets grow to "
                  "almost all classes, which would make nearly every diagnosis uncertain."]
        cal = rc.get("calibration")
        if cal:
            L += ["", f"**Calibration:** top-label ECE {cal['ece']:.3f} (mean confidence "
                  f"{cal['mean_confidence']:.3f} vs accuracy {cal['accuracy']:.3f})."]
        fa = rc.get("faithfulness")
        if fa and fa.get("n_windows"):
            ks = list(fa["shap"].keys())
            L += ["", f"**Explanation faithfulness (deletion test, {fa['n_windows']} held-out fault windows):** "
                  "mean drop in the predicted-class probability when the top-k SHAP features are reset "
                  "to normal-state values, versus k random features.", "",
                  "| k | " + " | ".join(str(k) for k in ks) + " |",
                  "|---|" + "---|" * len(ks),
                  "| top-k SHAP | " + " | ".join(_f(fa["shap"][k]) for k in ks) + " |",
                  "| random k | " + " | ".join(_f(fa["random"][k]) for k in ks) + " |",
                  "", "![deletion](figures/rca_deletion_test.png)"]
        L += ["", "![confusion](figures/rca_confusion_xgb.png)", "",
              "![reliability](figures/rca_reliability_xgb.png)", ""]
    ex = res.get("explanations", {})
    for key, title in (("early_warning_top", "Top early-warning features (SHAP)"),
                       ("root_cause_top", "Top root-cause features (SHAP)")):
        if key in ex:
            L += [f"## {title}", ""] + [f"{i + 1}. `{n}` ({v})" for i, (n, v) in enumerate(ex[key][:10])] + [""]
    path.write_text("\n".join(L), encoding="utf8")


def export_live_meta(res: dict, data_dir: Path, modeldir: Path) -> None:
    """Settings the live agent must use so it behaves as evaluated here."""
    ew, rc = res["early_warning"], res["root_cause"]
    meta = {"generated": time.strftime("%Y-%m-%d %H:%M"), "horizon": res["horizon"],
            "warn_risk": ew.get("warn_threshold", 0.5), "alarm_persist": ALARM_PERSIST,
            "early_warning": "hybrid" if ew.get("hybrid") else "ml",
            "hybrid_params": (ew.get("hybrid") or {}).get("params"),
            "abstain_conf": ABSTAIN_CONF}
    if rc.get("conformal"):
        meta["conformal_qhat"] = rc["conformal"]["qhat"]
        meta["conformal_method"] = rc["conformal"].get("method", "lac")
    base_file = data_dir / "probe_baseline.json"
    if base_file.exists():  # fallback only; the agent learns its own baseline online
        bases = json.loads(base_file.read_text())
        meta["probe_baseline"] = next(iter(bases.values()), None)
    (modeldir / "live_meta.json").write_text(json.dumps(meta, indent=2))


def _f(v, nd=3):
    return "-" if v is None else f"{v:.{nd}f}"


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/processed")
    ap.add_argument("--reports", default="reports")
    ap.add_argument("--models", default="models")
    ap.add_argument("--horizon", type=int, default=60, help="horizon of the deployed model")
    ap.add_argument("--sweep", default="30,60,120", help="horizons for the sweep table ('' = none)")
    args = ap.parse_args(argv)

    win = pd.read_parquet(Path(args.data) / "windows.parquet")
    tl = pd.read_parquet(Path(args.data) / "timeline.parquet")
    tl["run_key"] = tl.groupby("machine_id").sec.transform(lambda s: (s.diff() != 1).cumsum())
    figdir = Path(args.reports) / "figures"
    figdir.mkdir(parents=True, exist_ok=True)
    modeldir = Path(args.models)
    modeldir.mkdir(parents=True, exist_ok=True)

    res = {"horizon": args.horizon,
           "dataset": {"windows": len(win), "sessions": int(win.session_id.nunique()),
                       "machines": sorted(win.machine_id.unique().tolist())}}
    print("early warning ...")
    res["early_warning"] = early_warning(win, tl, args.horizon, figdir)
    sweep = [int(h) for h in args.sweep.split(",") if h.strip()]
    if sweep:
        res["horizon_sweep"] = {}
        for h in sweep:
            if f"y_fut_{h}" not in win:
                continue
            print(f"  horizon {h} s ...")
            res["horizon_sweep"][h] = (res["early_warning"] if h == args.horizon
                                       else early_warning(win, tl, h, figdir, full=False))
    print("root cause ...")
    res["root_cause"] = root_cause(win, figdir)
    print("final models + SHAP ...")
    res["explanations"] = fit_final_and_explain(win, args.horizon, figdir, modeldir)

    export_live_meta(res, Path(args.data), modeldir)
    Path(args.reports, "baselines.json").write_text(json.dumps(res, indent=2, default=str))
    write_report(res, Path(args.reports) / "baselines.md")
    print(Path(args.reports, "baselines.md").read_text(encoding="utf8"))


if __name__ == "__main__":
    main()
