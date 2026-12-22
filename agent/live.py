"""Live inference: early warning, root cause, explanation and incident lifecycle.

Collectors feed rows into LiveBuffer (last few minutes, in memory). Every few
seconds the Engine rebuilds the latest 60 s window with the SAME feature code
used for training (ml.dataset), scores it, and maintains incidents:

    healthy --(risk >= warn for 2 evals)--> predicted --(degraded)--> slowdown/exhaustion
       ^                                                                    |
       +----------------------- 60 s healthy --------------------------------+
"""
import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from agent import attribution as attr_mod
from agent.browser import browser_family, role_label
from agent.browser_link import LINK
from agent import programs
from ml import dataset as ds
from ml import netwatch as nw

log = logging.getLogger("agent.live")

FEATURE_NAMES = {
    "cpu_pct": "CPU usage", "cpu_perf_pct": "CPU clock (performance %)", "proc_queue_len": "CPU run queue",
    "ctx_switches_ps": "context switches/s", "interrupts_ps": "interrupts/s", "mem_pct": "memory in use",
    "mem_avail_mb": "available memory", "commit_pct": "commit charge", "pages_ps": "hard paging",
    "page_faults_ps": "page faults/s", "swap_pct": "page file use", "disk_read_bps": "disk reads",
    "disk_write_bps": "disk writes", "disk_read_iops": "disk read ops", "disk_write_iops": "disk write ops",
    "disk_busy_pct": "disk busy time", "disk_queue_len": "disk queue", "disk_sec_per_transfer": "disk latency",
    "net_sent_bps": "network upload", "net_recv_bps": "network download", "n_procs": "process count",
    "n_threads": "thread count", "n_handles": "handle count", "total_private_mb": "total private memory",
    "top1_cpu": "busiest process CPU", "top1_share": "CPU concentration in one process",
    "n_busy": "number of busy processes", "top_private_mb": "largest process memory",
    "top_io_bps": "busiest process I/O", "fg_is_top_cpu": "busiest process is in the foreground",
    "top_cpu_age_log": "age of busiest process",
    "browser_cpu_pct": "browser CPU use", "top_is_browser_tab": "busiest process is a browser tab",
    "top_cpu_fg_app": "busiest process belongs to the app in front",
    "commit_ram_pct": "committed memory (% of RAM)", "avail_ram_pct": "free memory (% of RAM)",
    "top_private_ram_pct": "largest process memory (% of RAM)",
    "total_private_ram_pct": "all processes' memory (% of RAM)", "max_private_growth": "fastest process memory growth",
    "max_handle_growth": "fastest process handle growth", "max_thread_growth": "fastest process thread growth",
    "max_cpu_mean": "highest average process CPU", "starts": "process starts", "exits": "process exits",
    "starts_from_temp": "programs started from temp folders",
    "max_restarts_same_image": "repeated restarts of one program", "total": "event log records",
    "critical": "critical events", "error": "error events", "warning": "warning events",
    "crash": "application crash events", "hang": "application hang events",
    "exhaustion": "resource exhaustion events", "service_fail": "service failure events",
    "disk": "disk error events",
    "tcp_est": "open TCP connections", "tcp_fail_ps": "failed connections/s", "tcp_reset_ps": "reset connections/s",
    "tcp_open_ps": "new outgoing connections/s", "tcp_retx_ps": "TCP retransmissions/s", "tcp_seg_ps": "TCP segments/s",
    "udp_rx_ps": "UDP datagrams received/s", "udp_noport_ps": "UDP datagrams to closed ports/s",
    "nic_rx_pps": "packets received/s", "nic_tx_pps": "packets sent/s", "nic_drop_ps": "dropped packets/s",
    "intr_pct": "CPU time in interrupts", "dpc_pct": "CPU time in DPCs (drivers)", "n_conns": "connections",
    "n_syn_sent": "unanswered connection attempts", "n_remote_ips": "remote addresses",
    "up_ratio_log": "upload vs download balance", "rx_bytes_per_pkt": "average received packet size",
    "top_remote_ips_60s": "most addresses contacted by one program", "top_syn": "most unanswered attempts of one program",
    "top_net_bps": "busiest network program's traffic", "top_net_fg": "busiest network program is in front",
    "top_net_age_log": "age of busiest network program",
}
STAT_NAMES = {"mean": "average", "std": "variability", "max": "peak", "min": "minimum",
              "last": "current", "slope": "trend"}

RECOMMENDATIONS = {
    "cpu_runaway": ["{proc} is using most of the CPU. If it is stuck or you don't need it now, "
                    "suspend it or lower its priority.",
                    "End it only if no unsaved work depends on it."],
    "memory_leak": ["{proc} keeps growing in memory. Save your work in it and restart it.",
                    "Close applications you are not using; if this repeats, update the application "
                    "or enlarge the page file."],
    "disk_bottleneck": ["{proc} is saturating the disk. Pause it (updates, backups, indexing, copies) "
                        "or let it finish before starting other work."],
    "resource_leak": ["{proc} is leaking handles/threads. Restart it at a convenient time.",
                      "If it keeps happening, update the program or report it to the vendor."],
    "app_crash": ["{proc} is crashing repeatedly (Application Error, event 1000).",
                  "Update or repair the application; check Event Viewer > Application for details."],
    "normal_heavy": ["The load comes from work you started ({proc}). This is expected; close other "
                     "applications if you need the machine to stay responsive."],
    "suspicious": ["{proc} was launched from a temporary folder, runs hidden and uses CPU continuously.",
                   "If you did not start it, suspend it, check its file location and signature, and run "
                   "a Microsoft Defender scan."],
    "normal": ["No specific cause identified; keep monitoring."],
    # network causes (ml/netwatch.py detectors + root-cause model)
    "suspicious_upload": ["{proc} has been sending data out continuously ({rate}). If you did not start an "
                          "upload or a backup, this is how stolen files leave a PC.",
                          "If you don't recognise it, disconnect from the internet, end it (Take action), check "
                          "where its file is and run a Microsoft Defender full scan. If it was malware, change "
                          "important passwords from another device."],
    "network_scan": ["{proc} is trying to reach many different computers ({ips} addresses in one minute) and most "
                     "attempts fail: the pattern of a worm or a network scanner.",
                     "Unless you are running a network tool on purpose, end it (Take action), check its file "
                     "location and run a Microsoft Defender full scan."],
    "network_flood": ["This PC is receiving a flood of small network packets ({pps} per second){cpu_text}. They come "
                      "from another device, not from a program on this PC.",
                      "Disconnect from this network (or switch Wi-Fi) until it stops. On your own network, restart "
                      "the router and find the device that sends the traffic."],
    # cause "suspicious" whose busiest process is a browser tab whose site the extension named
    "suspicious_tab_known": ["The {site} tab in {browser} keeps using the CPU while you are not looking at it, "
                             "the pattern of in-browser crypto-mining or a runaway script.",
                             "Close that tab, or discard it to free its memory (Take action > Close tab). "
                             "If it comes back, avoid the site and check your browser extensions."],
    # cause "suspicious" whose busiest process is a browser tab (cryptojacking-like page)
    "suspicious_tab": ["A {label} keeps using the CPU while you are working in another window, "
                       "the pattern of in-browser crypto-mining or a runaway script.",
                       "Ending this tab process closes only the tab(s) it hosts; the browser then shows "
                       "'page crashed' on exactly those tabs. Close that site and check your extensions."],
}
# Plain cause names (same wording as the dashboards and the app)
CAUSE_TEXT = {"cpu_runaway": "runaway CPU process", "memory_leak": "memory leak / exhaustion",
              "disk_bottleneck": "disk bottleneck", "resource_leak": "handle / thread leak",
              "app_crash": "application crashes", "normal_heavy": "legitimate heavy workload",
              "suspicious": "suspicious activity", "suspicious_upload": "suspicious upload",
              "network_scan": "network scan", "network_flood": "packet flood", "normal": "no known fault"}
NET_CAUSE_BY_KIND = {"upload": "suspicious_upload", "scan": "network_scan", "flood": "network_flood"}
KIND_BY_CAUSE = {"memory_leak": "exhaustion", "suspicious": "suspicious", "app_crash": "failure",
                 "resource_leak": "failure"}


def humanize(feature: str) -> str:
    parts = feature.split("__")
    if len(parts) == 3:
        return f"{FEATURE_NAMES.get(parts[1], parts[1])} ({STAT_NAMES.get(parts[2], parts[2])})"
    if len(parts) == 2:
        return FEATURE_NAMES.get(parts[1], parts[1])
    return feature


class LiveBuffer:
    """Keeps the last `keep_s` seconds of every telemetry table in memory."""

    TABLES = ("system", "proc_summary", "processes", "proc_events", "events", "probe", "network", "net_procs")

    def __init__(self, keep_s: int = 420):  # window (60) + deviation baseline (240) + margin
        self.keep_s = keep_s
        self._rows = {t: deque() for t in self.TABLES}
        self._lock = threading.Lock()

    def put(self, table: str, rows: list[dict]) -> None:
        if table not in self._rows or not rows:
            return
        with self._lock:
            q = self._rows[table]
            q.extend(rows)
            # Relative to the newest row (= now when live), so recorded sessions can be replayed.
            cutoff = (q[-1].get("ts") or time.time()) - self.keep_s
            while q and (q[0].get("ts") or 0) < cutoff:
                q.popleft()

    def frames(self) -> dict:
        with self._lock:
            out = {t: pd.DataFrame(list(q)) for t, q in self._rows.items()}
        for t, cols in ds_columns().items():
            for c in cols:
                if c not in out[t]:
                    out[t][c] = np.nan
        return out


def ds_columns() -> dict[str, list[str]]:
    from agent.storage import SCHEMA
    return {t: [c for c, _ in SCHEMA[t]] for t in LiveBuffer.TABLES}


class TeeStorage:
    """Drop-in for Storage: writes rows to disk and to the live buffer."""

    def __init__(self, storage, buffer: LiveBuffer):
        self.storage, self.buffer = storage, buffer

    def put(self, table: str, rows: list[dict]) -> None:
        self.storage.put(table, rows)
        self.buffer.put(table, rows)

    def __getattr__(self, name):
        return getattr(self.storage, name)


UPLOAD_CONFIRM = 12  # evaluations (5 s apart) of "upload + suspicious upload" before an alarm


class Engine:
    def __init__(self, model_dir: Path, buffer: LiveBuffer, window: int = 60,
                 warn_risk: float = 0.7, abstain_conf: float = 0.6):
        self.buffer, self.window = buffer, window
        self.warn_risk, self.abstain_conf = warn_risk, abstain_conf
        model_dir = Path(model_dir)
        ew = sorted(model_dir.glob("early_warning_h*.joblib"))
        self.ew = joblib.load(ew[0]) if ew else None
        rc = model_dir / "root_cause.joblib"
        self.rc = joblib.load(rc) if rc.exists() else None
        meta = model_dir / "live_meta.json"
        self.meta = json.loads(meta.read_text()) if meta.exists() else {}
        self.warn_risk = self.meta.get("warn_risk", warn_risk)
        self.abstain_conf = self.meta.get("abstain_conf", abstain_conf)
        self.probe_baseline = self.meta.get("probe_baseline")
        # Per-machine baseline learned online from healthy periods (probe speed differs per PC).
        self._probe_hist = {c: deque(maxlen=1500) for c in ds.PROBE_COLS}
        self._explainers: dict[str, object] = {}
        self.incident: dict | None = None
        self._high_streak = 0
        self._net_streak = 0
        self._upload_streak = 0
        self._healthy_since: float | None = None
        self._switch: tuple[str | None, int] = (None, 0)  # another cause seen n times in a row
        self.last: dict = {}

    @property
    def ready(self) -> bool:
        return self.ew is not None and self.rc is not None

    # ------------------------------------------------------------- scoring --
    def net_alarm(self, net_kinds: list[str], cause: str) -> tuple[bool, bool]:
        """(alarm, upload confirmed). Scans and floods are abnormal by themselves. An upload alone is
        no alarm (backups, cloud sync): the model's top cause must be a suspicious upload for
        UPLOAD_CONFIRM evaluations in a row (one minute, the upload rule's own window). Lab replay:
        2 evaluations alarmed on 6 of 12 legitimate backups, a minute on none, and every hidden
        upload was still caught (median 125 s instead of 75 s)."""
        up = bool("upload" in (net_kinds or []) and cause in nw.NETWORK_CAUSES)
        self._upload_streak = self._upload_streak + 1 if up else 0
        confirmed = self._upload_streak >= UPLOAD_CONFIRM
        return bool(set(net_kinds or []) & {"scan", "flood"}) or confirmed, confirmed

    def assess(self) -> dict | None:
        run = self.buffer.frames()
        run["meta"] = {}
        if run["system"].empty:
            return None
        tl = ds.build_timeline(run)
        if len(tl) < self.window + 1:
            return None
        tl = ds.label_degradation(tl, self.baseline(tl))
        idx = np.array([len(tl) - 1])
        feats = ds.window_features(tl, run, idx, self.window)
        last = tl.iloc[-1]
        a = {
            "ts": time.time(),
            "cpu_pct": _f(last.get("cpu_pct")), "mem_pct": _f(last.get("mem_pct")),
            "commit_pct": _f(last.get("commit_pct")), "disk_busy_pct": _f(last.get("disk_busy_pct")),
            "slow": bool(tl.slow.iloc[-5:].max()), "exhausted": bool(tl.exhausted.iloc[-5:].max()),
        }
        X_ew = feats.reindex(columns=self.ew["features"])
        a["risk"] = float(self.ew["model"].predict_proba(X_ew)[0, 1])
        X_rc = feats.reindex(columns=self.rc["features"])
        proba = self.rc["model"].predict_proba(X_rc)[0]
        k = int(np.argmax(proba))
        a["cause"] = self.rc["classes"][k]
        a["confidence"] = float(proba[k])
        qhat = self.meta.get("conformal_qhat")
        if qhat is not None:  # conformal set: every cause the model cannot rule out
            from ml.conformal import sets as conformal_sets
            member = conformal_sets(proba, qhat, self.meta.get("conformal_method", "lac"))[0]
            cands = [c for c, m in zip(self.rc["classes"], member) if m]
            if not cands:  # no cause passes the threshold: unlike anything calibrated -> show top two
                cands = [self.rc["classes"][i] for i in np.argsort(-proba)[:2]]
                a["uncertain"] = True
            else:
                a["uncertain"] = len(cands) != 1
            a["candidates"] = cands
        else:
            a["uncertain"] = a["confidence"] < self.abstain_conf
        a["cause_probs"] = {c: round(float(p), 3) for c, p in zip(self.rc["classes"], proba)}
        # Early warning: the hybrid detectors (default, see ml/hybrid.py) or the ML risk threshold.
        a["early_alarm"], a["warning_reasons"], a["time_to_impact_s"] = a["risk"] >= self.warn_risk, [], None
        if self.meta.get("early_warning") == "hybrid":
            row = self.hybrid_row(tl)
            if row is not None:
                from ml import hybrid as hy
                a["early_alarm"] = bool(row.get("alarm"))
                a["warning_reasons"] = hy.reasons(row)
                a["warning_kinds"] = [k for k in ("cpu_saturation", "disk_saturation", "memory_trend") if row.get(k)]
                if row.get("memory_trend"):
                    a["time_to_impact_s"] = _f(row.get("time_to_exhaustion_s"))
        # Network watch: uploads, scans and floods often do not slow the PC (ml/netwatch.py).
        nrow = nw.detect(tl).iloc[-1]
        a["net_kinds"], a["net_reasons"] = nw.kinds(nrow), nw.reasons(nrow)
        a["net"] = {k: _f(nrow.get(k)) for k in ("up_bps", "down_bps", "rx_pps", "remote_ips", "fail_ps",
                                                  "net_cpu_pct")}
        a["net_alarm"], a["upload_confirmed"] = self.net_alarm(a["net_kinds"], a["cause"])
        a["state"] = ("incident" if a["slow"] or a["exhausted"]
                      else "warning" if a["early_alarm"] or a["net_alarm"] else "ok")
        a["_X_rc"], a["_k"], a["_X_ew"] = X_rc, k, X_ew
        a["top_processes"] = top_processes(run["processes"])
        a["evidence"] = evidence_for(a["cause"], run, a["top_processes"])
        a["net_talkers"] = nw.talkers(run["processes"], run["net_procs"])
        a["resource"] = attr_mod.bottleneck(tl, network=a["net_alarm"])
        if a["net_alarm"] or a["cause"] in nw.NETWORK_CAUSES:
            network_evidence(a, run["processes"])
        a["_procs"] = run["processes"]
        if a["state"] == "ok":
            recent = tl.iloc[-5:]
            for c in ds.PROBE_COLS:
                self._probe_hist[c].extend(recent[c].dropna().tolist())
        self.last = a
        return a

    def hybrid_row(self, tl: pd.DataFrame):
        from ml import hybrid as hy
        known = hy.HybridParams.__dataclass_fields__
        params = hy.HybridParams(**{k: v for k, v in (self.meta.get("hybrid_params") or {}).items() if k in known})
        det = hy.detect(tl, params)
        return None if det.empty else det.iloc[-1]

    def baseline(self, tl: pd.DataFrame) -> dict:
        out = {}
        for c in ds.PROBE_COLS:
            hist = self._probe_hist[c]
            if len(hist) >= 60:
                out[c] = float(np.median(hist))
            elif self.probe_baseline and self.probe_baseline.get(c):
                out[c] = float(self.probe_baseline[c])
            else:
                out[c] = float(tl[c].median()) if tl[c].notna().any() else np.nan
        return out

    def explain(self, a: dict, top: int = 6, k: int | None = None) -> list:
        """Top SHAP factors for the diagnosed cause (signed, human-readable)."""
        vals = self._contribs(self.rc["model"], a["_X_rc"], a["_k"] if k is None else k)
        cols = self.rc["features"]
        order = np.argsort(-np.abs(vals))[:top]
        xrow = a["_X_rc"].iloc[0]
        return [{"feature": cols[i], "label": humanize(cols[i]), "shap": round(float(vals[i]), 4),
                 "value": _f(xrow.iloc[i])} for i in order]

    def _contribs(self, model, X: pd.DataFrame, k: int) -> np.ndarray:
        """Exact TreeSHAP values of one row for class k.

        XGBoost models use the booster's built-in TreeSHAP (identical to shap.TreeExplainer,
        without importing the shap package, which costs ~55 MB in the agent). Other models
        fall back to shap.
        """
        if hasattr(model, "get_booster"):
            import xgboost as xgb
            c = model.get_booster().predict(xgb.DMatrix(X), pred_contribs=True)
            return c[0, k, :-1] if c.ndim == 3 else c[0, :-1]  # last column is the bias term
        import shap
        key = id(model)
        if key not in self._explainers:
            self._explainers[key] = shap.TreeExplainer(model)
        sv = np.asarray(self._explainers[key].shap_values(X))
        return sv[0, :, k] if sv.ndim == 3 else sv[0]

    # ----------------------------------------------------------- incidents --
    def diagnosis(self, inc: dict, a: dict) -> dict:
        """The diagnosis the open incident shows. The first known fault stays for the whole incident:
        when the load stops the model sees "normal" (recovery, not the cause), and a different fault
        replaces it only when the model is at least as confident or says so 3 times in a row."""
        new = {"cause": a["cause"], "confidence": a["confidence"], "uncertain": a["uncertain"],
               "evidence": a["evidence"], "candidates": a.get("candidates"), "cause_probs": a["cause_probs"],
               "k": a.get("_k"), "fresh": True}
        old = inc.get("_diag")
        if old is not None and new["cause"] == old["cause"] and fading(old["evidence"], new["evidence"]):
            # same fault while the load fades: keep the program found at the peak, not whichever
            # process happens to be busiest on the way down
            new["evidence"] = {**new["evidence"], **{k: old["evidence"][k] for k in ("top_process", "process_group")
                                                     if k in old["evidence"]}}
            if "process_group" not in old["evidence"]:
                new["evidence"].pop("process_group", None)
        if old is None or old["cause"] == "normal" or new["cause"] == old["cause"]:
            self._switch = (None, 0)
            inc["_diag"] = new
            return new
        old = {**old, "fresh": False}
        if new["cause"] == "normal":
            return old
        cand, n = self._switch
        n = n + 1 if cand == new["cause"] else 1
        self._switch = (new["cause"], n)
        if new["confidence"] >= old["confidence"] or n >= 3:
            self._switch = (None, 0)
            inc["_diag"] = new
            return new
        return old

    def update_incident(self, a: dict) -> tuple[dict | None, bool]:
        """Advance the incident state machine. Returns (incident, changed)."""
        now = a["ts"]
        self._high_streak = self._high_streak + 1 if a.get("early_alarm", a["risk"] >= self.warn_risk) else 0
        self._net_streak = self._net_streak + 1 if a.get("net_alarm") else 0
        # scans / floods: 2 evaluations in a row; an upload is already confirmed over a minute
        net_active = self._net_streak >= (1 if a.get("upload_confirmed") else 2)
        active = (a["slow"] or a["exhausted"] or net_active
                  or self._high_streak >= int(self.meta.get("alarm_persist", 2)))
        if active:
            self._healthy_since = None
            kind = ("exhaustion" if a["exhausted"] else "slowdown" if a["slow"]
                    else "network" if net_active else "predicted")
            if a["cause"] == "suspicious" and not a["uncertain"]:
                kind = "suspicious"
            if self.incident is None:
                self.incident = {"agent_incident_id": uuid.uuid4().hex, "kind": kind, "status": "open",
                                 "started_at": now, "timeline": []}
            inc = self.incident
            escalated = _rank(kind) > _rank(inc["kind"])
            inc["kind"] = kind if escalated or inc["kind"] == "predicted" else inc["kind"]
            d = self.diagnosis(inc, a)
            changed = escalated or inc.get("cause") != d["cause"] or not inc.get("explanation")
            def tab_sites(ev):  # re-send when the extension names another site, not on every focus change
                return sorted({t.get("site") for t in ((ev or {}).get("top_process") or {}).get("tabs") or []})
            if tab_sites(d["evidence"]) and tab_sites(d["evidence"]) != tab_sites(inc.get("evidence")):
                changed = True
            # Where the load comes from (bottleneck resource + top consumers). It is the cause the user
            # sees when the model finds no known fault pattern ("normal").
            if a.get("net_kinds") and a["net_kinds"] != inc.get("net_kinds"):  # another network detector fired
                changed = True
            if a.get("net_kinds"):
                inc["net_kinds"], inc["net_reasons"] = a["net_kinds"], a["net_reasons"]
            attribution = attr_mod.attribute(a.get("resource", "cpu"), a.get("_procs"),
                                             net_pids={t["pid"] for t in a.get("net_talkers") or []})
            old = (inc.get("evidence") or {}).get("attribution") or {}
            def lead(at):
                return [(c["name"], (c.get("tab") or {}).get("label")) for c in at.get("consumers", [])[:1]]
            if d["cause"] == "normal" and (old.get("resource"), lead(old)) != (attribution["resource"], lead(attribution)):
                changed = True
            inc.update(risk=round(a["risk"], 3), cause=d["cause"], confidence=round(d["confidence"], 3),
                       uncertain=d["uncertain"],
                       evidence={**d["evidence"], "attribution": attribution, "candidates": d["candidates"],
                                 "cause_probs": d["cause_probs"],
                                 "warning_reasons": a.get("warning_reasons") or [],
                                 "time_to_impact_s": a.get("time_to_impact_s")})
            if a.get("warning_reasons"):  # re-send only when a different detector fires, not every 5 s
                changed = changed or inc.get("warning_kinds") != a.get("warning_kinds")
                inc["warning_reasons"], inc["warning_kinds"] = a["warning_reasons"], a.get("warning_kinds")
            inc["timeline"] = (inc["timeline"] + [{"ts": now, "risk": round(a["risk"], 3),
                                                   "state": a["state"], "cause": a["cause"]}])[-60:]
            if changed:
                if d["fresh"] or not inc.get("explanation"):  # kept diagnosis: keep its explanation
                    try:
                        inc["explanation"] = self.explain(a, k=d["k"])
                    except Exception:
                        log.exception("SHAP explanation failed")
                top = d["evidence"].get("top_process") or {}
                proc = proc_text(top, d["evidence"].get("process_group"))
                cands = (d["evidence"].get("network") or {}).get("candidates") or []
                if not top and cands:
                    proc = ("one of these programs (" + ", ".join(cands) + ")" if len(cands) > 1
                            else f"probably {cands[0]}")
                site = next((t["site"] for t in top.get("tabs") or [] if t.get("frame") == "main"), None)
                key = d["cause"]
                net_kind = (inc.get("net_kinds") or [None])[0]
                if inc["kind"] == "network" and key not in nw.NETWORK_CAUSES and net_kind:
                    key = NET_CAUSE_BY_KIND[net_kind]  # the detector's advice when the model names no network cause
                if d["cause"] == "suspicious" and top.get("role") == "tab":
                    key = "suspicious_tab_known" if site else "suspicious_tab"
                elif site and d["cause"] in ("cpu_runaway", "memory_leak", "normal_heavy"):
                    proc = f"the {site} tab in {top.get('name')}"  # name the tab, not "chrome"
                if site and key in nw.NETWORK_CAUSES:
                    proc = f"the {site} tab in {top.get('name')}"
                fields = {"proc": proc, "label": top.get("role_label") or "browser tab", "site": site,
                          "browser": (top.get("role_label") or "").split(" ")[0] or top.get("name"),
                          **net_fields(a.get("net") or {})}
                inc["recommendations"] = [r.format_map(fields)
                                          for r in RECOMMENDATIONS.get(key, RECOMMENDATIONS["normal"])]
                inc["recommendations"] = [r[0].upper() + r[1:] for r in inc["recommendations"]]
                if top.get("can_act") is False and key in ADMIN_SENSITIVE:
                    inc["recommendations"] = admin_recommendations(inc["recommendations"], top)
                if d["cause"] == "normal" and inc["kind"] != "network":
                    inc["recommendations"] = attr_mod.advice(attribution)
                inc["summary"] = summary_text(inc)
            return inc, changed
        if self.incident is not None:
            self._healthy_since = self._healthy_since or now
            if now - self._healthy_since >= 60:
                inc, self.incident = self.incident, None
                inc.update(status="resolved", ended_at=now)
                self._switch = (None, 0)
                return inc, True
        return self.incident, False


def summary_text(inc: dict) -> str:
    what = {"predicted": "A slowdown is likely within a minute",
            "slowdown": "The system is responding slowly",
            "exhaustion": "Memory is close to exhaustion",
            "suspicious": "Suspicious background activity detected",
            "failure": "Application failures detected",
            "network": "Unusual network activity"}.get(inc["kind"], "Incident")
    if inc["kind"] == "predicted" and inc.get("warning_reasons"):
        what += ": " + inc["warning_reasons"][0]
    cause = CAUSE_TEXT.get(inc.get("cause"), (inc.get("cause") or "unknown").replace("_", " "))
    conf = inc.get("confidence") or 0
    if inc["kind"] == "network":
        reasons = inc.get("net_reasons") or []
        what += (": " + reasons[0]) if reasons else ""
        top = (inc.get("evidence") or {}).get("top_process") or {}
        name = top.get("name")
        src = f" Program: {name}{' (' + top['tab_label'] + ')' if top.get('tab_label') else ''}." if name else ""
        cands = ((inc.get("evidence") or {}).get("network") or {}).get("candidates") or []
        if not name and cands:
            src = (f" Programs connected to other computers, most likely first: {', '.join(cands)}"
                   " (Windows does not report which one sent the data).")
        if inc.get("cause") in nw.NETWORK_CAUSES and not inc.get("uncertain"):
            return f"{what}. Likely cause: {cause} ({conf:.0%} confidence).{src}"
        if inc.get("uncertain"):
            return f"{what}. {uncertain_text(inc, cause, conf)}{src}"
        return f"{what}.{src}"
    if inc.get("cause") == "normal":  # no known fault pattern: say where the load came from
        source = ((inc.get("evidence") or {}).get("attribution") or {}).get("text")
        return (f"{what}. Cause: {source[0].lower() + source[1:]} (not a known fault pattern)." if source
                else f"{what}. No known fault pattern and no single process stands out.")
    top = (inc.get("evidence") or {}).get("top_process") or {}
    source = f" Source: {top.get('role_label') or top.get('name')} {top['tab_label']}." if top.get("tab_label") else ""
    if inc.get("uncertain"):
        return f"{what}. {uncertain_text(inc, cause, conf)}{source}"
    return f"{what}. Likely cause: {cause} ({conf:.0%} confidence).{source}"


def uncertain_text(inc: dict, cause: str, conf: float) -> str:
    """'Uncertain' means the calibrated model cannot rule out another cause (conformal set with more
    than one member), even when the top cause has a high score: say which."""
    others = [CAUSE_TEXT.get(c, c.replace("_", " ")) for c in
              ((inc.get("evidence") or {}).get("candidates") or []) if c != inc.get("cause")]
    if others:
        return f"Most likely cause: {cause} ({conf:.0%}), but it could also be {' or '.join(others[:2])}."
    return f"Most likely cause: {cause} ({conf:.0%}), not certain."


def fading(old_ev: dict, new_ev: dict) -> bool:
    """True when the newly named process uses less than half the CPU of the one named before (the
    fault is ending, or the busiest process changed to an unrelated, smaller one)."""
    o, n = old_ev.get("top_process") or {}, new_ev.get("top_process") or {}
    if not o.get("pid") or o.get("pid") == n.get("pid"):
        return False
    return (n.get("cpu_pct") or 0) < 0.5 * (o.get("cpu_pct") or 0)


# Causes whose advice is "pause / lower / end it": wrong for programs WinSight may not change.
ADMIN_SENSITIVE = {"cpu_runaway", "memory_leak", "disk_bottleneck", "resource_leak", "suspicious",
                   "suspicious_upload", "network_scan", "normal_heavy"}


def proc_text(top: dict, group: dict | None = None) -> str:
    """'Python program (python.exe) and its 16 worker processes', 'Google Chrome (chrome.exe)'."""
    name = top.get("name")
    if not name:
        return "a process"
    friendly = top.get("display_name") or name
    label = friendly if friendly.lower().removesuffix(".exe") == name.lower().removesuffix(".exe") \
        else f"{friendly} ({name})"
    if top.get("tree") and top.get("children"):
        return f"{label}, with its {top['children']} worker processes,"
    if group and group.get("count", 1) > 1:
        return f"{label} ({group['count']} processes)"
    return label


def admin_recommendations(recs: list[str], top: dict) -> list[str]:
    """Advice for a program that WinSight may not change (part of Windows / admin service): say why,
    and what the user can do instead, never "suspend it"."""
    first = recs[0].split(". ")[0].rstrip(".") + "." if recs else ""
    _, advice = attr_mod.describe(top.get("name") or "")
    out = [first, top.get("note") or programs.NOTES["windows_admin"],
           advice or ("This usually settles on its own. If it keeps coming back, find the program that "
                      "starts it (for example a vendor utility) and turn that program off.")]
    return [r for r in out if r]


def _rank(kind: str) -> int:
    return {"predicted": 0, "failure": 1, "suspicious": 2, "network": 2, "slowdown": 3, "exhaustion": 3}.get(kind, 0)


def net_fields(net: dict) -> dict:
    """Numbers for the network recommendations ("{rate}", "{ips}", "{pps}", "{cpu_text}")."""
    up, ips, pps, cpu = net.get("up_bps"), net.get("remote_ips"), net.get("rx_pps"), net.get("net_cpu_pct")
    return {"rate": f"{up / 1e6:.1f} MB/s" if up else "a steady stream",
            "ips": f"{int(ips)}" if ips else "many",
            "pps": f"{pps:,.0f}" if pps else "thousands of",
            "cpu_text": f"; Windows spends {cpu:.0f}% of the CPU handling them" if cpu and cpu >= 2 else ""}


def network_evidence(a: dict, procs: pd.DataFrame) -> None:
    """Network details for the incident, and the program behind it as the 'most involved process'
    (for a flood: none, the packets come from another machine)."""
    kind = (a.get("net_kinds") or [None])[0] or {v: k for k, v in NET_CAUSE_BY_KIND.items()}.get(a["cause"])
    ev = a["evidence"]
    ev["network"] = {**(a.get("net") or {}), "kinds": a.get("net_kinds") or [],
                     "reasons": a.get("net_reasons") or [], "talkers": a.get("net_talkers") or []}
    tlk = a.get("net_talkers") or []
    lead = nw.lead_talker(tlk, kind, own_pid=os.getpid())
    if lead is None:
        if kind == "upload":
            # Windows does not report which program sent the data: list the candidates instead of
            # naming (and offering to end) the wrong one (see nw.lead_talker).
            ev["network"]["candidates"] = nw.upload_candidates(tlk, own_pid=os.getpid())
        if kind in ("flood", "upload"):
            ev.pop("top_process", None)
            ev.pop("process_group", None)
        return
    row = {}
    if procs is not None and not procs.empty:
        mine = procs[procs.pid == lead["pid"]]
        if len(mine):
            r = mine.iloc[-1]
            row = {"create_time": _f(r.create_time), "cpu_pct": _f(r.cpu_pct),
                   **_role_fields(r["name"], r.get("role") if "role" in r else None)}
    ev["top_process"] = {"pid": lead["pid"], "name": lead["name"], **row, "net_bps": lead["net_bps"],
                         "remote_ips_60s": lead["remote_ips_60s"], "half_open": lead["half_open"]}
    ev.pop("process_group", None)
    programs.enrich([ev["top_process"]])
    LINK.enrich([ev["top_process"]])


def _f(v) -> float | None:
    try:
        v = float(v)
        return None if np.isnan(v) else round(v, 3)
    except (TypeError, ValueError):
        return None


def top_processes(procs: pd.DataFrame, n: int = 8) -> list[dict]:
    if procs.empty:
        return []
    last = procs[procs.ts == procs.ts.max()].sort_values("cpu_pct", ascending=False).head(n)
    rows = [{"pid": int(r.pid), "name": str(r.name), "create_time": _f(r.create_time),
             "exe": getattr(r, "exe", None) if isinstance(getattr(r, "exe", None), str) else None,
             "cpu_pct": _f(r.cpu_pct), "private_mb": _f(r.private_mb),
             "handles": int(r.num_handles) if pd.notna(r.num_handles) else None,
             **_role_fields(r.name, getattr(r, "role", None))}
            for r in last.itertuples()]
    programs.enrich(rows)
    for r in rows:
        r.pop("exe", None)
    return LINK.enrich(rows)


def _role_fields(name, role) -> dict:
    role = role if isinstance(role, str) else None
    label = role_label(name, role)
    return {"role": role, "role_label": label} if label else {}


# Causes whose load is shared by all processes of a program (a worker pool, a browser): name the
# program, not its busiest single process. Leaks and suspicious activity are per process.
FAMILY_CAUSES = {"cpu_runaway", "disk_bottleneck", "normal_heavy", "normal"}


def evidence_for(cause: str, run: dict, top: list[dict]) -> dict:
    """Pick the process most relevant to the diagnosed cause, plus its 'family'."""
    procs = run["processes"]
    ev: dict = {"top_processes": top}
    if procs.empty:
        return ev
    recent = procs[procs.ts >= procs.ts.max() - 60]
    recent = recent[(recent.pid != os.getpid()) & ~recent.name.fillna("").str.lower()
                    .str.removesuffix(".exe").isin(attr_mod.IGNORE)]
    if recent.empty:
        return ev
    if "role" not in recent:
        recent = recent.assign(role=None)
    if "exe" not in recent:
        recent = recent.assign(exe=None)
    g = recent.groupby(["pid", "create_time"], dropna=False)
    agg = g.agg(name=("name", "last"), ppid=("ppid", "last"), cpu=("cpu_pct", "mean"), role=("role", "last"),
                exe=("exe", "last"), m0=("private_mb", "first"), m1=("private_mb", "last"),
                h0=("num_handles", "first"), h1=("num_handles", "last"),
                io=("read_bps", "mean"), wio=("write_bps", "mean")).reset_index()
    agg["mem_growth"] = agg.m1 - agg.m0
    agg["handle_growth"] = agg.h1 - agg.h0
    agg["io_total"] = agg.io.fillna(0) + agg.wio.fillna(0)
    agg["cpu"] = agg.cpu.fillna(0)
    metric = {"memory_leak": "mem_growth", "resource_leak": "handle_growth",
              "disk_bottleneck": "io_total"}.get(cause, "cpu")
    if cause == "app_crash" and not run["proc_events"].empty:
        starts = run["proc_events"][run["proc_events"].kind == "start"]
        if len(starts):
            name = starts.name.value_counts().index[0]
            ev["top_process"] = {"name": name, "pid": None, "restarts": int(starts.name.value_counts().iloc[0]),
                                 "display_name": programs.display_name(name)}
            return ev
    if cause in FAMILY_CAUSES:  # the program whose processes together use the most
        fam_name = agg.groupby("name")[metric].sum().sort_values(ascending=False).index[0]
        family = agg[agg.name == fam_name]
        best = family.sort_values(metric, ascending=False).iloc[0]
    else:
        best = agg.sort_values(metric, ascending=False).iloc[0]
        family = agg[agg.name == best["name"]]
    exe = best.exe if isinstance(best.exe, str) else None
    ev["top_process"] = {"pid": int(best.pid), "name": str(best["name"]), "ppid": _f(best.ppid), "exe": exe,
                         "create_time": _f(best.create_time), "cpu_pct": _f(best.cpu),
                         "mem_growth_mb": _f(best.mem_growth), "handle_growth": _f(best.handle_growth),
                         "io_bps": _f(best.io_total), **_role_fields(best["name"], best.role)}
    if len(family) > 1:
        now_rows = recent[(recent.ts == recent.ts.max()) & (recent.name == best["name"])]
        ev["process_group"] = {"name": str(best["name"]), "count": int(len(family)),
                               "cpu_pct_total": _f(min(100.0, now_rows.cpu_pct.sum())),
                               "common_parent": _f(family.ppid.iloc[0]) if family.ppid.nunique() == 1 else None}
        if cause in FAMILY_CAUSES and not browser_family(str(best["name"])):
            root = pool_root(family, metric)
            if root:  # a worker pool: act on the program that started it, and all its workers
                ev["top_process"] = {**root, "cpu_pct": _f(min(100.0, family.cpu.sum())),
                                     "io_bps": _f(family.io_total.sum()), "tree": True,
                                     "children": int(root.pop("children"))}
    top_proc = ev["top_process"]
    programs.enrich([top_proc])
    top_proc.pop("exe", None)
    if "process_group" in ev:
        ev["process_group"]["display_name"] = top_proc.get("display_name")
    LINK.enrich([top_proc])
    return ev


def pool_root(family: pd.DataFrame, metric: str) -> dict | None:
    """The parent of most of a program's busy processes, when it is the same program (python.exe
    that started python.exe workers): {pid, name, create_time, exe, children} or None."""
    sub = family.groupby("ppid")[metric].agg(["sum", "size"]).sort_values("sum", ascending=False)
    if sub.empty or sub.iloc[0]["size"] < 2 or pd.isna(sub.index[0]):
        return None
    ppid = int(sub.index[0])
    try:
        import psutil
        p = psutil.Process(ppid)
        name = p.name()
        def base(n):  # performance counters name processes without ".exe"
            return str(n).lower().removesuffix(".exe")
        if base(name) != base(family.name.iloc[0]):
            return None
        try:
            exe = p.exe()
        except psutil.Error:
            exe = None
        return {"pid": ppid, "name": name, "create_time": _f(p.create_time()), "exe": exe,
                "children": int(sub.iloc[0]["size"])}
    except Exception:  # noqa: BLE001 - parent gone or not readable
        return None
