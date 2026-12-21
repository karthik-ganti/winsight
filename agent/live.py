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
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from agent import attribution as attr_mod
from agent.browser import role_label
from agent.browser_link import LINK
from ml import dataset as ds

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

    TABLES = ("system", "proc_summary", "processes", "proc_events", "events", "probe")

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
        self._healthy_since: float | None = None
        self.last: dict = {}

    @property
    def ready(self) -> bool:
        return self.ew is not None and self.rc is not None

    # ------------------------------------------------------------- scoring --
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
        a["state"] = ("incident" if a["slow"] or a["exhausted"]
                      else "warning" if a["early_alarm"] else "ok")
        a["_X_rc"], a["_k"], a["_X_ew"] = X_rc, k, X_ew
        a["top_processes"] = top_processes(run["processes"])
        a["evidence"] = evidence_for(a["cause"], run, a["top_processes"])
        a["resource"] = attr_mod.bottleneck(tl)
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

    def explain(self, a: dict, top: int = 6) -> list:
        """Top SHAP factors for the diagnosed cause (signed, human-readable)."""
        vals = self._contribs(self.rc["model"], a["_X_rc"], a["_k"])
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
    def update_incident(self, a: dict) -> tuple[dict | None, bool]:
        """Advance the incident state machine. Returns (incident, changed)."""
        now = a["ts"]
        self._high_streak = self._high_streak + 1 if a.get("early_alarm", a["risk"] >= self.warn_risk) else 0
        active = a["slow"] or a["exhausted"] or self._high_streak >= int(self.meta.get("alarm_persist", 2))
        if active:
            self._healthy_since = None
            kind = ("exhaustion" if a["exhausted"] else "slowdown" if a["slow"] else "predicted")
            if a["cause"] == "suspicious" and not a["uncertain"]:
                kind = "suspicious"
            if self.incident is None:
                self.incident = {"agent_incident_id": uuid.uuid4().hex, "kind": kind, "status": "open",
                                 "started_at": now, "timeline": []}
            inc = self.incident
            escalated = _rank(kind) > _rank(inc["kind"])
            inc["kind"] = kind if escalated or inc["kind"] == "predicted" else inc["kind"]
            changed = escalated or inc.get("cause") != a["cause"] or not inc.get("explanation")
            def tab_sites(ev):  # re-send when the extension names another site, not on every focus change
                return sorted({t.get("site") for t in ((ev or {}).get("top_process") or {}).get("tabs") or []})
            if tab_sites(a["evidence"]) and tab_sites(a["evidence"]) != tab_sites(inc.get("evidence")):
                changed = True
            # Where the load comes from (bottleneck resource + top consumers). It is the cause the user
            # sees when the model finds no known fault pattern ("normal").
            attribution = attr_mod.attribute(a.get("resource", "cpu"), a.get("_procs"))
            old = (inc.get("evidence") or {}).get("attribution") or {}
            def lead(at):
                return [(c["name"], (c.get("tab") or {}).get("label")) for c in at.get("consumers", [])[:1]]
            if a["cause"] == "normal" and (old.get("resource"), lead(old)) != (attribution["resource"], lead(attribution)):
                changed = True
            inc.update(risk=round(a["risk"], 3), cause=a["cause"], confidence=round(a["confidence"], 3),
                       uncertain=a["uncertain"],
                       evidence={**a["evidence"], "attribution": attribution, "candidates": a.get("candidates"),
                                 "cause_probs": a["cause_probs"],
                                 "warning_reasons": a.get("warning_reasons") or [],
                                 "time_to_impact_s": a.get("time_to_impact_s")})
            if a.get("warning_reasons"):  # re-send only when a different detector fires, not every 5 s
                changed = changed or inc.get("warning_kinds") != a.get("warning_kinds")
                inc["warning_reasons"], inc["warning_kinds"] = a["warning_reasons"], a.get("warning_kinds")
            inc["timeline"] = (inc["timeline"] + [{"ts": now, "risk": round(a["risk"], 3),
                                                   "state": a["state"], "cause": a["cause"]}])[-60:]
            if changed:
                try:
                    inc["explanation"] = self.explain(a)
                except Exception:
                    log.exception("SHAP explanation failed")
                top = a["evidence"].get("top_process") or {}
                proc = top.get("name", "a process")
                site = next((t["site"] for t in top.get("tabs") or [] if t.get("frame") == "main"), None)
                key = a["cause"]
                if a["cause"] == "suspicious" and top.get("role") == "tab":
                    key = "suspicious_tab_known" if site else "suspicious_tab"
                elif site and a["cause"] in ("cpu_runaway", "memory_leak", "normal_heavy"):
                    proc = f"the {site} tab in {top.get('name')}"  # name the tab, not "chrome"
                inc["recommendations"] = [r.format(proc=proc, label=top.get("role_label") or "browser tab",
                                                   site=site, browser=(top.get("role_label") or "").split(" ")[0]
                                                   or top.get("name"))
                                          for r in RECOMMENDATIONS.get(key, RECOMMENDATIONS["normal"])]
                inc["recommendations"] = [r[0].upper() + r[1:] for r in inc["recommendations"]]
                if a["cause"] == "normal":
                    inc["recommendations"] = attr_mod.advice(attribution)
                inc["summary"] = summary_text(inc)
            return inc, changed
        if self.incident is not None:
            self._healthy_since = self._healthy_since or now
            if now - self._healthy_since >= 60:
                inc, self.incident = self.incident, None
                inc.update(status="resolved", ended_at=now)
                return inc, True
        return self.incident, False


def summary_text(inc: dict) -> str:
    what = {"predicted": "A slowdown is likely within a minute",
            "slowdown": "The system is responding slowly",
            "exhaustion": "Memory is close to exhaustion",
            "suspicious": "Suspicious background activity detected",
            "failure": "Application failures detected"}.get(inc["kind"], "Incident")
    if inc["kind"] == "predicted" and inc.get("warning_reasons"):
        what += ": " + inc["warning_reasons"][0]
    cause = inc.get("cause", "unknown").replace("_", " ")
    conf = inc.get("confidence") or 0
    if inc.get("cause") == "normal":  # no known fault pattern: say where the load came from
        source = ((inc.get("evidence") or {}).get("attribution") or {}).get("text")
        return (f"{what}. Cause: {source[0].lower() + source[1:]} (not a known fault pattern)." if source
                else f"{what}. No known fault pattern and no single process stands out.")
    top = (inc.get("evidence") or {}).get("top_process") or {}
    source = f" Source: {top.get('role_label') or top.get('name')} {top['tab_label']}." if top.get("tab_label") else ""
    if inc.get("uncertain"):
        return f"{what}. Cause uncertain (best guess: {cause}, {conf:.0%}).{source}"
    return f"{what}. Likely cause: {cause} ({conf:.0%} confidence).{source}"


def _rank(kind: str) -> int:
    return {"predicted": 0, "failure": 1, "suspicious": 2, "slowdown": 3, "exhaustion": 3}.get(kind, 0)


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
    return LINK.enrich([{"pid": int(r.pid), "name": str(r.name), "create_time": _f(r.create_time),
                         "cpu_pct": _f(r.cpu_pct), "private_mb": _f(r.private_mb),
                         "handles": int(r.num_handles) if pd.notna(r.num_handles) else None,
                         **_role_fields(r.name, getattr(r, "role", None))}
                        for r in last.itertuples()])


def _role_fields(name, role) -> dict:
    role = role if isinstance(role, str) else None
    label = role_label(name, role)
    return {"role": role, "role_label": label} if label else {}


def evidence_for(cause: str, run: dict, top: list[dict]) -> dict:
    """Pick the process most relevant to the diagnosed cause, plus its 'family'."""
    procs = run["processes"]
    ev: dict = {"top_processes": top}
    if procs.empty:
        return ev
    recent = procs[procs.ts >= procs.ts.max() - 60]
    if "role" not in recent:
        recent = recent.assign(role=None)
    g = recent.groupby(["pid", "create_time"], dropna=False)
    agg = g.agg(name=("name", "last"), ppid=("ppid", "last"), cpu=("cpu_pct", "mean"), role=("role", "last"),
                m0=("private_mb", "first"), m1=("private_mb", "last"),
                h0=("num_handles", "first"), h1=("num_handles", "last"),
                io=("read_bps", "mean"), wio=("write_bps", "mean")).reset_index()
    agg["mem_growth"] = agg.m1 - agg.m0
    agg["handle_growth"] = agg.h1 - agg.h0
    agg["io_total"] = agg.io + agg.wio
    metric = {"memory_leak": "mem_growth", "resource_leak": "handle_growth",
              "disk_bottleneck": "io_total"}.get(cause, "cpu")
    if cause == "app_crash" and not run["proc_events"].empty:
        starts = run["proc_events"][run["proc_events"].kind == "start"]
        if len(starts):
            name = starts.name.value_counts().index[0]
            ev["top_process"] = {"name": name, "pid": None, "restarts": int(starts.name.value_counts().iloc[0])}
            return ev
    best = agg.sort_values(metric, ascending=False).iloc[0]
    family = agg[agg.name == best["name"]]
    ev["top_process"] = {"pid": int(best.pid), "name": str(best["name"]), "ppid": _f(best.ppid),
                         "create_time": _f(best.create_time), "cpu_pct": _f(best.cpu),
                         "mem_growth_mb": _f(best.mem_growth), "handle_growth": _f(best.handle_growth),
                         "io_bps": _f(best.io_total), **_role_fields(best["name"], best.role)}
    LINK.enrich([ev["top_process"]])
    if len(family) > 1:
        now_rows = recent[(recent.ts == recent.ts.max()) & (recent.name == best["name"])]
        ev["process_group"] = {"name": str(best["name"]), "count": int(len(family)),
                               "cpu_pct_total": _f(now_rows.cpu_pct.sum()),
                               "common_parent": _f(family.ppid.iloc[0]) if family.ppid.nunique() == 1 else None}
    return ev
