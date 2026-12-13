"""Temporal deep models (LSTM, TCN) on raw per-second sequences.

    python -m ml.train_temporal                 # both tasks, LSTM + TCN, fusion ablation
    python -m ml.train_temporal --quick         # fewer epochs, M+P+E only

Fair comparison with ml.train_baselines: the SAME samples (window end times),
labels and session-grouped folds (same seed), and the same metrics. Only the
input changes: instead of hand-made window statistics, the network sees the
last 60 s of normalised signals and learns its own temporal patterns.
"""
import argparse
import json
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import LabelEncoder
from torch import nn

from . import dataset as ds
from .train_baselines import (ALARM_PERSIST, RCA_MIN_PROGRESS, SEED, degradation_onsets, ew_metrics,
                              n_splits_for, tune_threshold)

warnings.filterwarnings("ignore")
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
LOG_COLS = {"ctx_switches_ps", "interrupts_ps", "pages_ps", "page_faults_ps", "disk_read_bps",
            "disk_write_bps", "disk_read_iops", "disk_write_iops", "net_sent_bps", "net_recv_bps",
            "disk_queue_len", "disk_sec_per_transfer", "n_handles", "n_threads", "total_private_mb",
            "top_private_mb", "top_io_bps", "proc_queue_len", "mem_avail_mb"}
GROUPS = {"M": ds.SYS_FEATS, "P": ds.PROC_FEATS + ["proc_starts", "proc_starts_temp"],
          "E": ["ev_error", "ev_warning", "ev_crash"]}
FUSION = {"M": ["M"], "M+P": ["M", "P"], "M+P+E": ["M", "P", "E"]}


# ------------------------------------------------------------------ data ---
def build_sequences(win: pd.DataFrame, tl: pd.DataFrame, cols: list[str], window: int) -> np.ndarray:
    """(N, window, C) array of the `window` seconds ending at each sample's t."""
    X = np.full((len(win), window, len(cols)), np.nan, dtype=np.float32)
    for m, g in tl.groupby("machine_id"):
        g = g.sort_values("sec")
        sec = g.sec.to_numpy()
        vals = g[cols].to_numpy(dtype=np.float32, copy=True)  # writable under pandas copy-on-write
        for c, name in enumerate(cols):
            if name in LOG_COLS:
                vals[:, c] = np.sign(vals[:, c]) * np.log1p(np.abs(vals[:, c]))
        pos = {s: i for i, s in enumerate(sec)}
        rows = np.flatnonzero(win.machine_id.to_numpy() == m)
        for r in rows:
            i = pos.get(int(win.t.iloc[r]))
            if i is None or i < window - 1 or sec[i] - sec[i - window + 1] != window - 1:
                continue  # window would cross a gap between agent runs
            X[r] = vals[i - window + 1:i + 1]
    return X


def normalise(train: np.ndarray, *others: np.ndarray):
    flat = train.reshape(-1, train.shape[-1])
    mu, sd = np.nanmean(flat, 0), np.nanstd(flat, 0) + 1e-6
    out = [np.nan_to_num((a - mu) / sd, nan=0.0, posinf=5, neginf=-5).clip(-10, 10) for a in (train, *others)]
    return out


# ---------------------------------------------------------------- models ---
class LSTMNet(nn.Module):
    def __init__(self, n_in, n_out, hidden=64):
        super().__init__()
        self.lstm = nn.LSTM(n_in, hidden, num_layers=2, batch_first=True, dropout=0.2)
        self.head = nn.Sequential(nn.LayerNorm(hidden), nn.Linear(hidden, n_out))

    def forward(self, x):
        out, _ = self.lstm(x)
        return self.head(out[:, -1])


class TCNBlock(nn.Module):
    def __init__(self, c_in, c_out, dilation):
        super().__init__()
        self.pad = 2 * dilation  # causal: only look back
        self.conv1 = nn.Conv1d(c_in, c_out, 3, dilation=dilation)
        self.conv2 = nn.Conv1d(c_out, c_out, 3, dilation=dilation)
        self.drop = nn.Dropout(0.15)
        self.skip = nn.Conv1d(c_in, c_out, 1) if c_in != c_out else nn.Identity()

    def forward(self, x):
        y = self.drop(torch.relu(self.conv1(nn.functional.pad(x, (self.pad, 0)))))
        y = self.drop(torch.relu(self.conv2(nn.functional.pad(y, (self.pad, 0)))))
        return torch.relu(y + self.skip(x))


class TCNNet(nn.Module):
    def __init__(self, n_in, n_out, ch=48):
        super().__init__()
        self.blocks = nn.Sequential(*[TCNBlock(n_in if i == 0 else ch, ch, d) for i, d in enumerate((1, 2, 4, 8))])
        self.head = nn.Linear(2 * ch, n_out)

    def forward(self, x):
        h = self.blocks(x.transpose(1, 2))  # (B, C, T)
        return self.head(torch.cat([h[:, :, -1], h.mean(-1)], dim=1))


ARCHS = {"lstm": LSTMNet, "tcn": TCNNet}


def train_net(arch, Xtr, ytr, n_classes, epochs, class_weight=None, seed=SEED):
    torch.manual_seed(seed)
    n_out = 1 if n_classes == 2 else n_classes
    net = ARCHS[arch](Xtr.shape[-1], n_out).to(DEVICE)
    opt = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-3)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)
    if n_classes == 2:
        pos = max(ytr.sum(), 1)
        loss_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor((len(ytr) - pos) / pos, device=DEVICE))
    else:
        loss_fn = nn.CrossEntropyLoss(weight=None if class_weight is None
                                      else torch.tensor(class_weight, dtype=torch.float32, device=DEVICE))
    X = torch.tensor(Xtr, dtype=torch.float32)
    y = torch.tensor(ytr, dtype=torch.float32 if n_classes == 2 else torch.long)
    g = torch.Generator().manual_seed(seed)
    for _ in range(epochs):
        net.train()
        for idx in torch.randperm(len(X), generator=g).split(128):
            xb, yb = X[idx].to(DEVICE), y[idx].to(DEVICE)
            out = net(xb)
            loss = loss_fn(out.squeeze(-1), yb) if n_classes == 2 else loss_fn(out, yb)
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            opt.step()
        sched.step()
    return net


@torch.no_grad()
def predict(net, X, n_classes):
    net.eval()
    outs = []
    for xb in torch.tensor(X, dtype=torch.float32).split(512):
        o = net(xb.to(DEVICE))
        outs.append((torch.sigmoid(o.squeeze(-1)) if n_classes == 2 else torch.softmax(o, -1)).cpu().numpy())
    p = np.concatenate(outs)
    return np.c_[1 - p, p] if n_classes == 2 else p


def oof(arch, X, y, groups, n_classes, k, epochs):
    cv = StratifiedGroupKFold(n_splits=k, shuffle=True, random_state=SEED)
    proba = np.zeros((len(y), n_classes))
    for tr, te in cv.split(np.zeros(len(y)), y, groups):
        Xtr, Xte = normalise(X[tr], X[te])
        cw = None
        if n_classes > 2:
            counts = np.bincount(y[tr], minlength=n_classes).astype(float)
            cw = np.where(counts > 0, len(y[tr]) / (n_classes * np.maximum(counts, 1)), 0.0)
        net = train_net(arch, Xtr, y[tr], n_classes, epochs, cw)
        proba[te] = predict(net, Xte, n_classes)
    return proba


# ----------------------------------------------------------- experiments ---
def run(win, tl, window, epochs, fusion_sets, archs):
    res = {"device": DEVICE, "epochs": epochs, "early_warning": {}, "root_cause": {}}
    tl = tl.copy()
    tl["run_key"] = tl.groupby("machine_id").sec.transform(lambda s: (s.diff() != 1).cumsum())
    onsets = degradation_onsets(tl)

    # Early warning: same filter as baselines.
    d = win[win.y_now == 0].reset_index(drop=True)
    y = d["y_fut_60"].to_numpy()
    groups = d.group.to_numpy()
    k = n_splits_for(y, groups)
    for fs in fusion_sets:
        cols = sum((GROUPS[g] for g in FUSION[fs]), [])
        X = build_sequences(d, tl, cols, window)
        ok = ~np.isnan(X).all(axis=(1, 2))
        for arch in archs:
            t0 = time.time()
            p = oof(arch, X[ok], y[ok], groups[ok], 2, k, epochs)[:, 1]
            r = ew_metrics(d[ok].reset_index(drop=True), y[ok], p, 0.5, onsets, 60)
            r["train_s"] = round(time.time() - t0, 1)
            r["n"] = int(ok.sum())
            res["early_warning"][f"{arch}[{fs}]"] = r
            if fs == "M+P+E":  # same deployed alarm rule and budget tuning as the baselines
                dd = d[ok].reset_index(drop=True)
                thr = tune_threshold(dd, y[ok], p, onsets, 60, persist=ALARM_PERSIST)
                r_dep = ew_metrics(dd, y[ok], p, thr, onsets, 60, persist=ALARM_PERSIST)
                tag = " (budget not reachable)" if (r_dep["false_alarms_per_h"] or 0) > 2.0 else ""
                res.setdefault("deployed_rule", {})[f"{arch}[{fs}] @ {thr:.2f}{tag}"] = r_dep
            print(f"  early warning {arch}[{fs}]: PR-AUC {r['pr_auc']:.3f}  lead {r['median_lead_s']}  "
                  f"FA/h {r['false_alarms_per_h']:.1f}  ({r['train_s']} s)")

    # Root cause: same filter as baselines.
    fault = win.phase.isin(["ramp", "hold"]) & (win.fault_progress >= RCA_MIN_PROGRESS)
    d = win[(fault | (win.cause == "normal")) & win.cause.notna()].reset_index(drop=True)
    enc = LabelEncoder().fit(d.cause)
    y = enc.transform(d.cause)
    groups = d.group.to_numpy()
    k = n_splits_for(y, groups)
    for fs in fusion_sets:
        cols = sum((GROUPS[g] for g in FUSION[fs]), [])
        X = build_sequences(d, tl, cols, window)
        ok = ~np.isnan(X).all(axis=(1, 2))
        for arch in archs:
            t0 = time.time()
            p = oof(arch, X[ok], y[ok], groups[ok], len(enc.classes_), k, epochs)
            pred = p.argmax(1)
            r = {"macro_f1": float(f1_score(y[ok], pred, average="macro")),
                 "accuracy": float(accuracy_score(y[ok], pred)), "train_s": round(time.time() - t0, 1)}
            res["root_cause"][f"{arch}[{fs}]"] = r
            print(f"  root cause {arch}[{fs}]: macro-F1 {r['macro_f1']:.3f}  acc {r['accuracy']:.3f}")
    res["classes"] = list(enc.classes_)
    return res


def write_report(res: dict, baselines: dict | None, path: Path) -> None:
    L = ["# Temporal deep models vs. feature-based baselines", "",
         f"Generated {time.strftime('%Y-%m-%d %H:%M')} on {res['device']}, {res['epochs']} epochs. "
         "Same samples, labels and session-grouped folds as `baselines.md`.", "",
         "## Early warning (horizon 60 s)", "",
         "| model [signals] | PR-AUC | ROC-AUC | F1 | onsets warned | median lead (s) | false alarms/h | train s |",
         "|---|---|---|---|---|---|---|---|"]
    rows = dict(res["early_warning"])
    if baselines and "models" in baselines.get("early_warning", {}):
        for k, r in baselines["early_warning"]["models"].items():
            if k == "threshold_90pct" or k.startswith("xgboost[M+P+E]"):
                rows[f"{k} (baseline)"] = r
    for name, r in rows.items():
        L.append(f"| {name} | {r['pr_auc']:.3f} | {r['roc_auc'] or 0:.3f} | {r['f1']:.3f} | {r['onsets_warned']} | "
                 f"{'-' if r['median_lead_s'] is None else round(r['median_lead_s'])} | "
                 f"{r['false_alarms_per_h']:.1f} | {r.get('train_s', '-')} |")
    dep = dict(res.get("deployed_rule", {}))
    if baselines and baselines.get("early_warning", {}).get("deployed_rule"):
        dep.update({f"{k} (baseline)": v for k, v in baselines["early_warning"]["deployed_rule"]["rows"].items()})
    if dep:
        L += ["", f"**Deployed alarm rule** ({ALARM_PERSIST} consecutive high-risk windows, threshold tuned for "
              "<= 2 false alarms/h):", "",
              "| model @ threshold | onsets warned | median lead (s) | false alarms/h | healthy time in alarm |",
              "|---|---|---|---|---|"]
        for name, r in dep.items():
            share = r.get("alarm_time_share")
            L.append(f"| {name} | {r['onsets_warned']} | "
                     f"{'-' if r['median_lead_s'] is None else round(r['median_lead_s'])} | "
                     f"{r['false_alarms_per_h']:.1f} | {'-' if share is None else f'{share:.1%}'} |")
    L += ["", "## Root cause", "", "| model [signals] | macro-F1 | accuracy |", "|---|---|---|"]
    rows = dict(res["root_cause"])
    if baselines and "models" in baselines.get("root_cause", {}):
        k = "xgboost[M+P+E]"
        if k in baselines["root_cause"]["models"]:
            rows[f"{k} (baseline)"] = baselines["root_cause"]["models"][k]
    for name, r in rows.items():
        L.append(f"| {name} | {r['macro_f1']:.3f} | {r['accuracy']:.3f} |")
    path.write_text("\n".join(L) + "\n", encoding="utf8")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/processed")
    ap.add_argument("--reports", default="reports")
    ap.add_argument("--window", type=int, default=60)
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args(argv)
    win = pd.read_parquet(Path(args.data) / "windows.parquet")
    tl = pd.read_parquet(Path(args.data) / "timeline.parquet")
    fusion = ["M+P+E"] if args.quick else list(FUSION)
    epochs = 5 if args.quick else args.epochs
    print(f"device={DEVICE}  windows={len(win)}")
    res = run(win, tl, args.window, epochs, fusion, list(ARCHS))
    Path(args.reports).mkdir(parents=True, exist_ok=True)
    base_file = Path(args.reports) / "baselines.json"
    baselines = json.loads(base_file.read_text()) if base_file.exists() else None
    Path(args.reports, "temporal.json").write_text(json.dumps(res, indent=2, default=str))
    write_report(res, baselines, Path(args.reports) / "temporal.md")
    print(Path(args.reports, "temporal.md").read_text(encoding="utf8"))


if __name__ == "__main__":
    main()
