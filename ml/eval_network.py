"""Evaluation of the network watch (Level A) on the network lab sessions (Level B).

    python -m ml.eval_network                          # uses data/processed (run ml.dataset first)
    python -m ml.eval_network --real PATH [PATH ...]   # + unlabeled real-use recordings (false alarms)

1. Detectors (ml/netwatch.py rules) per session: detected?, seconds from fault start to detection,
   and false-alarm episodes per hour in calm periods and in the other faults' sessions.
2. Diagnosis: root-cause XGBoost out-of-fold (session-grouped) with and without the network
   features, per injected fault.
3. Deployed alarm = rule AND (for uploads) the model's diagnosis: suspicious uploads must be caught,
   legitimate uploads (bulk_upload) must not raise an alarm.
4. New machine: leave one lab VM out (trained on every other machine).
5. Real use: false-alarm episodes per hour of each rule on ordinary recordings.
6. Sensitivity of detection and false alarms to the main thresholds.
7. Which program the incident names, every 5 s of the upload and scan sessions, against the
   process the injector started (raw recordings in data/raw, labels in data/labels).

Writes reports/network_eval.md and .json.
"""
import argparse
import glob
import json
import sqlite3
import time
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, f1_score
from sklearn.preprocessing import LabelEncoder

from ml import dataset as ds
from ml import netwatch as nw
from ml.train_baselines import RCA_MIN_PROGRESS, feature_cols, make_model, n_splits_for, oof_predict

NET_FAULTS = {"bot_upload": "upload", "scan_sim": "scan", "packet_flood": "flood"}
PERSIST_S = 10  # live: 2 consecutive evaluations 5 s apart
NET_NAMES = set(ds.NET_COLS) | set(ds.NET_PROC_COLS)


def fault_of(session_id) -> str | None:
    return None if not isinstance(session_id, str) else session_id.rsplit("-", 1)[-1]


def segments(tl: pd.DataFrame):
    """Contiguous recordings (detector windows must not span runs or machines)."""
    for _, g in tl.groupby("machine_id", sort=False):
        g = g.sort_values("sec")
        cut = np.flatnonzero(np.diff(g.sec.to_numpy()) > 5) + 1
        for part in np.split(np.arange(len(g)), cut):
            yield g.iloc[part]


def run_detectors(tl: pd.DataFrame, p: nw.NetParams) -> pd.DataFrame:
    out = []
    for seg in segments(tl):
        d = nw.detect(seg.reset_index(drop=True), p)
        d.index = seg.index
        out.append(d)
    return pd.concat(out).reindex(tl.index)


def sustained(flag: pd.Series, tl: pd.DataFrame) -> pd.Series:
    out = []
    for seg in segments(tl.assign(_f=flag.astype(float))):
        out.append(seg._f.rolling(PERSIST_S, min_periods=PERSIST_S).min().fillna(0).astype(bool))
    return pd.concat(out).reindex(tl.index).fillna(False)


def episodes(flag: pd.Series) -> int:
    f = flag.to_numpy().astype(int)
    return int(((f[1:] == 1) & (f[:-1] == 0)).sum() + (f[0] == 1 if len(f) else 0))


def detector_eval(tl: pd.DataFrame, p: nw.NetParams) -> dict:
    det = run_detectors(tl, p)
    flags = {k: sustained(det[k], tl) for k in nw.KINDS}
    tl = tl.assign(fault=tl.session_id.map(fault_of))
    res = {"per_fault": {}, "false_alarms": {}}
    for f, kind in NET_FAULTS.items():
        rows = []
        for sid, g in tl[tl.fault == f].groupby("session_id"):
            active = g[g.phase.isin(["ramp", "hold"])]
            if active.empty:
                continue
            hit = flags[kind].loc[active.index]
            first = active.sec[hit].min() if hit.any() else None
            rows.append({"session": sid, "detected": bool(hit.any()),
                         "delay_s": None if first is None else float(first - active.sec.min())})
        if rows:
            delays = [r["delay_s"] for r in rows if r["delay_s"] is not None]
            res["per_fault"][f] = {"sessions": len(rows), "detected": sum(r["detected"] for r in rows),
                                   "median_delay_s": float(np.median(delays)) if delays else None}
    # False alarms: calm time (baselines, "none" sessions) and other faults' sessions, network-era data only.
    has_net = tl.nic_rx_pps.notna()
    calm = has_net & ((tl.phase == "baseline") | ((tl.fault == "none") & tl.phase.isin(["ramp", "hold"])))
    other = has_net & tl.phase.isin(["ramp", "hold"]) & ~tl.fault.isin(list(NET_FAULTS) + ["none", "bulk_upload"])
    legit = has_net & tl.phase.isin(["ramp", "hold"]) & (tl.fault == "bulk_upload")
    for name, mask in (("calm", calm), ("other faults", other), ("legitimate upload", legit)):
        hours = mask.sum() / 3600
        res["false_alarms"][name] = {"hours": round(hours, 2), **{
            k: (round(episodes(flags[k][mask]) / hours, 2) if hours else None) for k in nw.KINDS}}
    return res


def rc_data(win: pd.DataFrame) -> pd.DataFrame:
    fault = win.phase.isin(["ramp", "hold"]) & (win.fault_progress >= RCA_MIN_PROGRESS)
    return win[(fault | (win.cause == "normal")) & win.cause.notna()].reset_index(drop=True)


def diagnosis_eval(win: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    d = rc_data(win)
    enc = LabelEncoder().fit(d.cause)
    y, groups = enc.transform(d.cause), d.group.to_numpy()
    k = n_splits_for(y, groups)
    full = feature_cols(d, ("m__", "p__", "e__"))
    without = [c for c in full if c.split("__")[1] not in NET_NAMES]
    out, preds = {"classes": list(enc.classes_), "folds": k, "n_features": {"with network": len(full),
                                                                            "without network": len(without)}}, {}
    for name, cols in (("with network", full), ("without network", without)):
        p = oof_predict("xgboost", d[cols].to_numpy(float), y, groups, len(enc.classes_), k)
        pred = enc.inverse_transform(p.argmax(1))
        preds[name] = pred
        per = {}
        fault = d.session_id.map(fault_of).where(d.cause != "normal", "(baseline)")
        for f in ["bot_upload", "bulk_upload", "scan_sim", "packet_flood", "suspicious_sim", "heavy_workload",
                  "(baseline)"]:
            m = (fault == f).to_numpy()
            if m.any():
                wrong = pd.Series(pred[m])[pred[m] != d.cause[m].to_numpy()].value_counts()
                per[f] = {"windows": int(m.sum()), "correct": round(float((pred[m] == d.cause[m]).mean()), 3),
                          "most_confused_with": str(wrong.index[0]) if len(wrong) else None}
        out[name] = {"macro_f1": round(float(f1_score(d.cause, pred, average="macro")), 3),
                     "accuracy": round(float(accuracy_score(d.cause, pred)), 3), "per_fault": per}
    d = d.assign(pred=preds["with network"])
    return out, d


def gated_eval(tl: pd.DataFrame, d: pd.DataFrame, p: nw.NetParams) -> dict:
    """Deployed alarm on the evaluation windows (every 5 s): upload rule + model says suspicious_upload;
    scan / flood rules alone."""
    det = run_detectors(tl, p)
    flags = {k: sustained(det[k], tl) for k in nw.KINDS}
    key = pd.Series(tl.index, index=pd.MultiIndex.from_arrays([tl.machine_id, tl.sec]))
    idx = key.reindex(pd.MultiIndex.from_arrays([d.machine_id, d.t])).to_numpy()
    ok = ~pd.isna(idx)
    d = d[ok].copy()
    idx = idx[ok].astype(int)
    for k in nw.KINDS:
        d[k] = flags[k].loc[idx].to_numpy()
    d["alarm"] = (d.upload & d.pred.isin(nw.NETWORK_CAUSES)) | d.scan | d.flood
    d["fault"] = d.session_id.map(fault_of)
    out = {}
    for f in ["bot_upload", "scan_sim", "packet_flood", "bulk_upload", "none", "heavy_workload",
              "suspicious_sim", "disk_io", "cpu_hog"]:
        g = d[(d.fault == f) & d.phase.isin(["ramp", "hold"])]
        if g.empty or g.nic_rx_pps_known.sum() == 0:
            continue
        s = g.groupby("session_id").alarm.any()
        out[f] = {"sessions": int(len(s)), "sessions_with_alarm": int(s.sum()),
                  "upload_rule_sessions": int(g.groupby("session_id").upload.any().sum())}
    return out


def transfer_eval(win: pd.DataFrame) -> dict:
    d = rc_data(win)
    net_machines = sorted(d[d.session_id.map(fault_of).isin(NET_FAULTS)].machine_id.unique())
    cols = feature_cols(d, ("m__", "p__", "e__"))
    out = {}
    for held in net_machines:
        tr, te = d[d.machine_id != held], d[d.machine_id == held]
        if not set(nw.NETWORK_CAUSES) & set(tr.cause):
            out[held] = {"skipped": "no network sessions on the other machines"}
            continue
        enc = LabelEncoder().fit(tr.cause)
        te = te[te.cause.isin(enc.classes_)]
        m = make_model("xgboost", len(enc.classes_)).fit(tr[cols].to_numpy(float), enc.transform(tr.cause))
        pred = enc.inverse_transform(m.predict_proba(te[cols].to_numpy(float)).argmax(1))
        fault = te.session_id.map(fault_of).where(te.cause != "normal", "(baseline)")
        per = {}
        for f in ["bot_upload", "bulk_upload", "scan_sim", "(baseline)"]:
            msk = (fault == f).to_numpy()
            if msk.any():
                per[f] = round(float((pred[msk] == te.cause.to_numpy()[msk]).mean()), 3)
        out[held] = {"macro_f1_all_classes": round(float(f1_score(te.cause, pred, average="macro")), 3),
                     "per_fault_correct": per}
    return out


def real_use_eval(paths: list[str], p: nw.NetParams) -> dict:
    out = {}
    for path in paths:
        for db in sorted(Path(path).rglob("*.db")):
            run = ds.load_run(db)
            tl = ds.build_timeline(run)
            if tl.empty or tl.nic_rx_pps.notna().sum() < 600:
                continue
            det = nw.detect(tl, p)
            hours = tl.nic_rx_pps.notna().sum() / 3600
            fl = {k: det[k].astype(float).rolling(PERSIST_S, min_periods=PERSIST_S).min().fillna(0).astype(bool)
                  for k in nw.KINDS}
            out[db.stem] = {"hours": round(hours, 2), "user_active_share": round(float((tl.user_idle_s < 60).mean()), 2),
                            **{k: episodes(fl[k]) for k in nw.KINDS},
                            "max_upload_mb_s": round(float(det.up_bps.max() / 1e6), 2) if det.up_bps.notna().any() else None,
                            "max_remote_ips": float(tl.top_remote_ips_60s.max()),
                            "max_rx_pps": round(float(tl.nic_rx_pps.max()))}
    return out


ATTR_FAULTS = {"bot_upload": "upload", "bulk_upload": "upload", "scan_sim": "scan"}


def attribution_eval(machines: list[str], raw="data/raw", labels="data/labels") -> dict:
    """Is the program the incident points at the one the injector started? Every 5 s from one
    minute into the fault. Scans: the named program (nw.lead_talker). Uploads: the busiest
    program by measured traffic (first version), and the deployed ranked list (nw.upload_candidates)."""
    res = {}
    for m in machines:
        sess = [json.loads(l) for l in open(Path(labels) / f"{m}.jsonl", encoding="utf-8")]
        for db in sorted(glob.glob(str(Path(raw) / m / "*.db"))):
            c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            procs = pd.read_sql("select ts, pid, name, other_bps from processes", c)
            netp = pd.read_sql("select * from net_procs", c)
            c.close()
            for s in sess:
                kind = ATTR_FAULTS.get(s["fault"])
                if not kind or s.get("failed") or s.get("aborted"):
                    continue
                pids = {x["pid"] for x in s.get("pids") or []}
                r = res.setdefault(s["fault"], {"kind": kind, "steps": 0, "busiest_right": 0, "named_right": 0,
                                                "first_right": 0, "in_list": 0, "list_len": 0})
                for t in np.arange(s["fault_start"] + 60, s["fault_end"], 5.0):
                    w = lambda df: df[(df.ts > t - 60) & (df.ts <= t)]
                    tlk = nw.talkers(w(procs), w(netp))
                    if not tlk:
                        continue
                    r["steps"] += 1
                    names = {x["name"] for x in tlk if x["pid"] in pids}
                    busiest = max(tlk, key=lambda x: (x["net_bps"] or 0, x["remote_ips_60s"]))
                    r["busiest_right"] += busiest["pid"] in pids
                    lead = nw.lead_talker(tlk, kind)
                    r["named_right"] += bool(lead and lead["pid"] in pids)
                    cands = nw.upload_candidates(tlk)
                    r["first_right"] += bool(cands and cands[0] in names)
                    r["in_list"] += bool(names & set(cands))
                    r["list_len"] += len(cands)
    return res


def sensitivity(tl: pd.DataFrame) -> list[dict]:
    base = nw.NetParams()
    grid = [("upload_bps", [250_000, 500_000, 1_000_000, 2_000_000]), ("scan_ips", [15, 30, 60]),
            ("scan_fail_ps", [0.5, 1.0, 3.0]), ("flood_pps", [1500, 3000, 6000])]
    rows = []
    for field, values in grid:
        for v in values:
            r = detector_eval(tl, replace(base, **{field: v}))
            rows.append({"param": field, "value": v,
                         "detected": {f: f"{x['detected']}/{x['sessions']}" for f, x in r["per_fault"].items()},
                         "false_alarms_per_h": {n: {k: x[k] for k in nw.KINDS} for n, x in r["false_alarms"].items()}})
    return rows


def write_report(res: dict, path: Path) -> None:
    L = ["# Network watch: evaluation", "", f"Generated {res['generated']}. Lab: {', '.join(res['machines'])}.",
         "Network faults are harmless imitations run against a lab peer (injector/peer.py); see the notes.", ""]
    de = res["detectors"]
    L += ["## 1. Detectors (rules)", "", "| fault | rule | sessions detected | median time to detect |", "|---|---|---|---|"]
    for f, kind in NET_FAULTS.items():
        x = de["per_fault"].get(f)
        if x:
            delay = "-" if x["median_delay_s"] is None else f"{x['median_delay_s']:.0f} s"
            L.append(f"| {f} | {kind} | {x['detected']}/{x['sessions']} | {delay} |")
    L += ["", "False-alarm episodes per hour (a flag lasting >= 10 s):", "",
          "| period | hours | upload | scan | flood |", "|---|---|---|---|---|"]
    for n, x in de["false_alarms"].items():
        L.append(f"| {n} | {x['hours']} | {x['upload']} | {x['scan']} | {x['flood']} |")
    L += ["", "The upload rule is meant to fire on legitimate uploads too: whether that becomes an alarm is "
          "decided by the diagnosis (section 3).", ""]
    dg = res["diagnosis"]
    L += ["## 2. Diagnosis with and without network signals", "",
          f"XGBoost, out-of-fold, folds grouped by session ({dg['folds']} folds). Features: "
          f"{dg['n_features']['with network']} with network signals, {dg['n_features']['without network']} without.", "",
          "| feature set | macro-F1 (all causes) | accuracy |", "|---|---|---|"]
    for n in ("with network", "without network"):
        L.append(f"| {n} | {dg[n]['macro_f1']} | {dg[n]['accuracy']} |")
    L += ["", "| injected fault | windows | correct with network | correct without | most confused with (with network) |",
          "|---|---|---|---|---|"]
    for f, x in dg["with network"]["per_fault"].items():
        y = dg["without network"]["per_fault"].get(f, {})
        L.append(f"| {f} | {x['windows']} | {x['correct']:.0%} | {y.get('correct', 0):.0%} | {x['most_confused_with'] or '-'} |")
    L += ["", "## 3. Deployed alarm (rule + diagnosis)", "",
          "An upload raises an alarm only when the model also diagnoses a suspicious upload; scans and floods "
          "raise one by the rule alone. Sessions with at least one alarm during the fault (out-of-fold "
          "diagnosis, 10 s persistence, only the windows of section 2, which skip the start of each fault):", "",
          "| injected fault | sessions | with an alarm | upload rule fired |", "|---|---|---|---|"]
    for f, x in res["gated"].items():
        L.append(f"| {f} | {x['sessions']} | {x['sessions_with_alarm']} | {x['upload_rule_sessions']} |")
    L += ["", "This table understates false alarms on legitimate uploads: replaying the lab recordings through the "
          "live agent (every 5 s, all windows) with a 10 s persistence alarmed on 6 of 12 backups, because the "
          "start of an upload looks suspicious to the model. The agent therefore requires the diagnosis to agree "
          "for one minute (agent/live.py UPLOAD_CONFIRM). Replay of the deployed agent: 0 of 12 backups, every "
          "hidden upload caught (11 network incidents, median 115 s after the upload started; 1 reported as the "
          "slowdown it also caused) (docs/DESIGN.md).", ""]
    L += ["## 4. A machine the model has never seen", ""]
    for m, x in res["transfer"].items():
        if "skipped" in x:
            L.append(f"- {m}: {x['skipped']}")
        else:
            L.append(f"- held out **{m}**: macro-F1 {x['macro_f1_all_classes']}; correct per fault: " +
                     ", ".join(f"{k} {v:.0%}" for k, v in x["per_fault_correct"].items()))
    if res.get("real_use"):
        L += ["", "## 5. Real use (unlabeled recordings): rule flags", "",
              "| recording | hours | user active | upload | scan | flood | max upload MB/s | max addresses/min | max packets/s |",
              "|---|---|---|---|---|---|---|---|---|"]
        for k, x in res["real_use"].items():
            L.append(f"| {k} | {x['hours']} | {x['user_active_share']:.0%} | {x['upload']} | {x['scan']} | {x['flood']} | "
                     f"{x['max_upload_mb_s']} | {x['max_remote_ips']:.0f} | {x['max_rx_pps']} |")
    L += ["", "## 6. Threshold sensitivity", "", "| parameter | value | detected | false alarms per hour (calm: upload/scan/flood) |",
          "|---|---|---|---|"]
    for r in res["sensitivity"]:
        fa = r["false_alarms_per_h"].get("calm", {})
        L.append(f"| {r['param']} | {r['value']} | {', '.join(f'{k} {v}' for k, v in r['detected'].items())} | "
                 f"{fa.get('upload')}/{fa.get('scan')}/{fa.get('flood')} |")
    if res.get("attribution"):
        L += ["", "## 7. Which program the incident points at", "",
              "Every 5 s from one minute into each fault, against the process the injector started. A scan names "
              "one program (from the connection table). An upload lists up to three programs that held a "
              "connection all minute, the one with the most measured traffic first, and names none: *busiest* "
              "shows how often naming that first program would have been right.", "",
              "| fault | checks | scan: program named right | upload: busiest right | upload: uploader in the list | list length |",
              "|---|---|---|---|---|---|"]
        for f, x in res["attribution"].items():
            n = x["steps"] or 1
            if x["kind"] == "scan":
                L.append(f"| {f} | {x['steps']} | {x['named_right'] / n:.0%} | - | - | - |")
            else:
                L.append(f"| {f} | {x['steps']} | - | {x['first_right'] / n:.0%} | {x['in_list'] / n:.0%} | "
                         f"{x['list_len'] / n:.1f} |")
        L += ["", "Windows' per-program 'other I/O' counter is no measure of network traffic: it missed most of the "
              "lab uploads and counts device I/O (a svchost showed 60-144% of the PC's whole upload), so an "
              "upload incident never names one program or offers to end it."]
    L += ["", "## Notes and limits", "", *[f"- {n}" for n in res["notes"]], ""]
    path.write_text("\n".join(L), encoding="utf-8")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--processed", default="data/processed")
    ap.add_argument("--real", nargs="*", default=[])
    ap.add_argument("--out", default="reports")
    args = ap.parse_args(argv)
    pdir = Path(args.processed)
    tl = pd.read_parquet(pdir / "timeline.parquet")
    win = pd.read_parquet(pdir / "windows.parquet")
    win["nic_rx_pps_known"] = win["m__nic_rx_pps__mean"].notna() if "m__nic_rx_pps__mean" in win else False
    p = nw.NetParams()
    net_sessions = tl[tl.session_id.map(fault_of).isin(list(NET_FAULTS) + ["bulk_upload"])]
    res = {"generated": time.strftime("%Y-%m-%d %H:%M"), "params": asdict(p),
           "machines": sorted(net_sessions.machine_id.unique().tolist())}
    print("detectors ...")
    res["detectors"] = detector_eval(tl, p)
    print("diagnosis ...")
    res["diagnosis"], d = diagnosis_eval(win)
    print("deployed alarm ...")
    d["nic_rx_pps_known"] = d["m__nic_rx_pps__mean"].notna()
    res["gated"] = gated_eval(tl, d, p)
    print("new machine ...")
    res["transfer"] = transfer_eval(win)
    print("real use ...")
    res["real_use"] = real_use_eval(args.real, p) if args.real else {}
    print("sensitivity ...")
    res["sensitivity"] = sensitivity(tl)
    print("attribution ...")
    res["attribution"] = attribution_eval(res["machines"])
    res["notes"] = [
        "Lab traffic never left the lab: uploads went to the lab peer, the scan probed the peer and unused "
        "addresses of the lab's own subnet, and no flood was ever sent from or to a cloud machine "
        "(AWS forbids flood tests, even against your own instances).",
        "packet_flood needs a second machine on a home network; it is implemented (injector packet_flood, "
        "injector peer --allow-flood) but its sessions are only included when recorded.",
        "Lab uploads and scans come from two Windows Server VMs (the account's vCPU limit allowed two); the "
        "older recordings of the other machines have no network signals and contribute the other causes.",
        "Per-program network traffic is estimated from Windows' per-process 'other I/O' counter, counted only "
        "for programs holding connections to remote addresses (no administrator rights or packet capture). "
        "That counter misses much socket traffic and includes device I/O (section 7): a loopback test counted "
        "1 MB of a 30 MB single send and 4 MB of 30 MB sent in 64 KB pieces, but all of it in 1 MB pieces.",
        "Only counts are recorded; remote addresses are kept in memory for one minute to count them and are "
        "never stored or sent.",
    ]
    out = Path(args.out)
    (out / "network_eval.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    write_report(res, out / "network_eval.md")
    print(f"wrote {out / 'network_eval.md'}")


if __name__ == "__main__":
    main()
