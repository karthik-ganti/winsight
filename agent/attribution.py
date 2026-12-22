"""Resource attribution: which processes caused an incident, when the model sees no known fault.

The root-cause model recognises the fault types it was trained on. A real slowdown can have
other causes (Windows Update installing, an antivirus scan, vendor services, a heavy job the
user started); the model then answers "normal" = "no known fault pattern". The incident still
has a cause: this module names the bottleneck resource and the processes that used most of it,
in plain words, so the user is never left with "no specific cause".
"""
import os
import re
import time

import pandas as pd

from agent.browser import browser_family

RESOURCE_TEXT = {"cpu": "High CPU use", "memory": "High memory use", "disk": "Heavy disk use",
                 "network": "Heavy network use"}

# image name (lower case, no .exe) -> (what it is, advice). Regex keys match vendor families.
PROCESS_INFO = {
    "svchost": ("Windows service host", None),
    "wmiprvse": ("WMI provider host: answers system-management queries, usually from vendor "
                 "utilities, monitoring or security software",
                 "WMI load comes from another program querying the system. Vendor tools (e.g. Dell "
                 "SupportAssist, Lenovo Vantage) are common sources; disable the ones you do not need."),
    "msmpeng": ("Microsoft Defender antivirus",
                "Microsoft Defender is scanning. It finishes on its own; avoid heavy work until it does."),
    "mpdefendercoreservice": ("Microsoft Defender core service",
                              "Microsoft Defender is busy. It finishes on its own."),
    "tiworker": ("Windows Update installer (Windows Modules Installer Worker)",
                 "Windows is installing updates. Let it finish, or pause updates in Settings > Windows Update."),
    "trustedinstaller": ("Windows Modules Installer", "Windows is installing updates or features. Let it finish."),
    "mousocoreworker": ("Windows Update orchestrator", "Windows Update is checking or downloading updates."),
    "usocoreworker": ("Windows Update orchestrator", "Windows Update is checking or downloading updates."),
    "wuauclt": ("Windows Update client", "Windows Update is checking or downloading updates."),
    "searchindexer": ("Windows Search indexer",
                      "Windows is indexing files for search. It slows down when you use the PC; let it finish."),
    "searchprotocolhost": ("Windows Search indexer helper", "Windows is indexing files for search."),
    "searchfilterhost": ("Windows Search indexer helper", "Windows is indexing files for search."),
    "compattelrunner": ("Windows compatibility telemetry", "A scheduled Windows diagnostics task; it ends on its own."),
    "memory compression": ("Windows memory compression",
                           "Windows is compressing memory because RAM is nearly full. Close applications you do not need."),
    "system": ("Windows kernel (drivers and file I/O)", None),
    "dwm": ("Desktop Window Manager (screen drawing)", None),
    "explorer": ("File Explorer / desktop shell", None),
    "onedrive": ("OneDrive sync", "OneDrive is syncing files. Pause syncing from its tray icon if you need the PC now."),
    "msedge": ("Microsoft Edge", "Close tabs or windows you are not using."),
    "chrome": ("Google Chrome", "Close tabs or windows you are not using."),
    "firefox": ("Mozilla Firefox", "Close tabs or windows you are not using."),
    "code": ("Visual Studio Code", None),
    "python": ("Python program", None),
    "pythonw": ("Python program (no window)", None),
    "java": ("Java program", None),
    "node": ("Node.js program", None),
    r"dell\..*|dellsupportassist.*|supportassist.*|.*\.techhub\..*": (
        "Dell vendor service (SupportAssist / TechHub)",
        "Dell support and telemetry services run scans in the background. Turn off the ones you do "
        "not need in Dell SupportAssist settings."),
    r"lenovo.*|.*vantage.*": ("Lenovo vendor service", "Lenovo Vantage services run in the background; "
                              "disable the ones you do not need."),
}
IGNORE = {"idle", "system idle process", "registry", "winsightagent", "winsight", "winsightdashboard"}
MIN_SHARE = {"cpu": 2.0, "memory": 150.0, "disk": 512 * 1024.0, "network": 100 * 1024.0}  # %, MB, B/s, B/s


def describe(name: str) -> tuple[str | None, str | None]:
    key = (name or "").lower().removesuffix(".exe")
    if key in PROCESS_INFO:
        return PROCESS_INFO[key]
    for pat, info in PROCESS_INFO.items():
        if any(ch in pat for ch in "\\.*|") and re.fullmatch(pat, key):
            return info
    return None, None


_svc_cache: tuple[float, dict[int, list[str]]] = (0.0, {})


def services_by_pid(max_age_s: float = 120.0) -> dict[int, list[str]]:
    """Display names of the running Windows services, by hosting process id (cached)."""
    global _svc_cache
    if time.time() - _svc_cache[0] < max_age_s:
        return _svc_cache[1]
    out: dict[int, list[str]] = {}
    try:
        import psutil
        for s in psutil.win_service_iter():
            try:
                pid = s.pid()
                if pid:
                    out.setdefault(pid, []).append(s.display_name())
            except Exception:  # noqa: BLE001 - a service vanished or access denied
                continue
    except Exception:  # noqa: BLE001 - not Windows / psutil without service support
        out = {}
    _svc_cache = (time.time(), out)
    return out


def bottleneck(tl: pd.DataFrame, window: int = 60, network: bool = False) -> str:
    """The resource under most pressure over the last window of the timeline. `network`: a network
    detector fired (ml/netwatch.py) and the PC is not out of memory or disk-bound."""
    w = tl.iloc[-window:]

    def mean(c):
        return float(w[c].mean()) if c in w and w[c].notna().any() else 0.0

    if "exhausted" in w and w.exhausted.iloc[-5:].max() > 0:
        return "memory"
    cpu, disk = mean("cpu_pct"), mean("disk_busy_pct")
    if mean("commit_pct") >= 90 or mean("mem_pct") >= 92:
        return "memory"
    if disk >= 60 and disk >= cpu:
        return "disk"
    if network and cpu < 80:
        return "network"
    return "cpu"


def attribute(resource: str, procs: pd.DataFrame, own_pid: int | None = None, top: int = 3,
              services: dict[int, list[str]] | None = None, link=None, net_pids=None) -> dict:
    """Top consumers of `resource` over the last 60 s, grouped by program name. "network" names no
    program (`net_pids` is kept for callers): see the comment below."""
    out = {"resource": resource, "consumers": [], "text": ""}
    if procs is None or procs.empty:
        return out
    recent = procs[procs.ts >= procs.ts.max() - 60]
    own_pid = os.getpid() if own_pid is None else own_pid
    recent = recent[(recent.pid != own_pid) & ~recent.name.fillna("").str.lower()
                    .str.removesuffix(".exe").isin(IGNORE)]
    if recent.empty:
        return out
    if "other_bps" not in recent:
        recent = recent.assign(other_bps=0.0)
    if resource == "network":
        # Windows' per-program "other I/O" misses socket traffic and counts device I/O (see
        # ml/netwatch.lead_talker), so no program is named for network load.
        return {**out, "text": "Heavy network use (Windows does not report which program)"}
    per_pid = recent.groupby(["pid", "name"], dropna=False).agg(
        cpu=("cpu_pct", "mean"), mem=("private_mb", "last"),
        io=("read_bps", "mean"), wio=("write_bps", "mean"), net=("other_bps", "mean")).reset_index()
    per_pid["io"] = per_pid.io.fillna(0) + per_pid.wio.fillna(0)
    per_pid["net"] = per_pid.net.fillna(0)
    metric = {"cpu": "cpu", "memory": "mem", "disk": "io", "network": "net"}[resource]
    per_pid = per_pid.fillna({"cpu": 0, "mem": 0}).sort_values(metric, ascending=False)
    # One entry per program (chrome x12 = all its processes), except service hosts: every svchost
    # runs different Windows services, so each is its own entry and is named by its services.
    is_host = per_pid.name.fillna("").str.lower().str.removesuffix(".exe") == "svchost"
    per_pid["key"] = per_pid.name.where(~is_host, per_pid.name + "#" + per_pid.pid.astype(str))
    groups = per_pid.groupby("key", sort=False).agg(name=("name", "first"), value=(metric, "sum"),
                                                    count=("pid", "size"), cpu=("cpu", "sum"), mem=("mem", "sum"))
    groups = groups.sort_values("value", ascending=False)
    groups = groups[groups.value >= MIN_SHARE[resource]].head(top)
    for key, g in groups.iterrows():
        name = g["name"]
        pids = per_pid[per_pid.key == key].pid.astype(int).tolist()
        what, advice = describe(name)
        c = {"name": str(name), "count": int(g["count"]), "pid": pids[0] if pids else None,
             "value": round(float(g["value"]), 1), "cpu_pct": round(float(g["cpu"]), 1),
             "private_mb": round(float(g["mem"]), 1), "what": what, "advice": advice}
        if str(name).lower().removesuffix(".exe") == "svchost":
            svc = services if services is not None else services_by_pid()
            names = [s for p in pids[:3] for s in svc.get(p, [])]
            if names:
                c["services"] = list(dict.fromkeys(names))[:4]
        try:  # plain name, and whether WinSight may change it (Windows / admin services: no)
            from agent.programs import program_info
            c.update(program_info(str(name), None, pids[0] if pids else None, None, c.get("services")))
        except Exception:  # noqa: BLE001
            pass
        if browser_family(str(name)):  # name the tab behind the busiest browser process
            if link is None:
                from agent.browser_link import LINK as link
            d = link.describe(pids[0]) if pids else {}
            if d:
                site = next((t["site"] for t in d["tabs"] if t.get("frame") == "main"), d["tabs"][0]["site"])
                c["tab"] = {"pid": pids[0], "label": d["tab_label"], "site": site, "tabs": d["tabs"][:3]}
                c["advice"] = (f"Most of it comes from the {site} tab in {name}. Close it, or discard it to "
                               "free its memory, if you are not using it.")
        out["consumers"].append(c)
    out["text"] = attribution_text(out)
    return out


def _label(c: dict) -> str:
    if c.get("tab"):
        return f"{c['tab']['label']} in {c['name']}"
    s = c["name"]
    if c.get("services"):
        s += f" ({', '.join(c['services'][:2])})"
    elif c.get("what") and c["name"].lower() not in ("python", "pythonw", "code"):
        s += f" ({c['what'].split(':')[0].split(' (')[0]})"
    if c.get("count", 1) > 1:
        s += f" x{c['count']}"
    return s


def attribution_text(attr: dict) -> str:
    cons = attr.get("consumers") or []
    if not cons:
        return ""
    names = [_label(c) for c in cons]
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"{RESOURCE_TEXT.get(attr['resource'], 'Load')} by {joined}"


def advice(attr: dict) -> list[str]:
    cons = attr.get("consumers") or []
    if not cons:
        return ["No known fault pattern and no single process stands out; keep monitoring."]
    recs = [c["advice"] for c in cons if c.get("advice")]
    first = cons[0]
    what = f"{first['name']}" + (f" ({first['services'][0]})" if first.get("services") else "")
    if first.get("can_act") is False and first.get("note"):  # Windows / admin service: say why not
        recs = [r for r in recs if r != first.get("advice")]
        recs.insert(0, f"{what} used most of the {attr['resource']}. {first['note']}"
                    + (f" {first['advice']}" if first.get("advice") else ""))
    elif not first.get("advice"):
        recs.insert(0, f"{what} used most of the {attr['resource']}. "
                       "If you started it, this is expected; otherwise lower its priority or pause it.")
    recs.append("This load does not match a known fault pattern, so WinSight reports where it came from "
                "instead of a diagnosis.")
    return list(dict.fromkeys(recs))[:4]
