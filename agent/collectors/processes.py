"""Per-process telemetry: top-K processes, aggregate counts, start/exit events.

Uses the PDH "Process V2" counter set, which returns every process in one call
(~20 ms for ~300 processes). Querying each process through psutil costs ~1 s of
CPU per sample on Windows because protected processes fall back to a full
system snapshot per call, which would break the "lightweight agent" requirement.
psutil is only used for details of new / top-K processes (exe path, cmdline).
"""
import time

import psutil
import win32pdh

from agent.browser import browser_family, browser_role

MB = 1024 ** 2
COUNTERS = {
    "cpu": "% Processor Time",
    "private": "Private Bytes",
    "rss": "Working Set",
    "handles": "Handle Count",
    "threads": "Thread Count",
    "read_bps": "IO Read Bytes/sec",
    "write_bps": "IO Write Bytes/sec",
    "other_bps": "IO Other Bytes/sec",  # socket traffic is counted here (not as read/write)
    "ppid": "Creating Process ID",
}
SKIP = {"_Total", "Idle", "System", "Secure System", "Registry", "Memory Compression"}


class ProcessCollector:
    def __init__(self, top_k: int = 10):
        self.top_k = top_k
        self._ncpu = psutil.cpu_count() or 1
        self._query = win32pdh.OpenQuery()
        self._h = {k: win32pdh.AddEnglishCounter(self._query, rf"\Process V2(*)\{c}")
                   for k, c in COUNTERS.items()}
        self._details: dict[str, dict] = {}   # instance "name:pid" -> {exe, create_time}
        self._known: dict[str, dict] = {}     # instance -> last row
        self._first = True
        win32pdh.CollectQueryData(self._query)
        self.sample()  # prime: establishes the initial process set without emitting events

    def sample(self) -> dict[str, list[dict]]:
        now = time.time()
        win32pdh.CollectQueryData(self._query)
        arrays = {}
        for k, h in self._h.items():
            try:
                arrays[k] = win32pdh.GetFormattedCounterArray(
                    h, win32pdh.PDH_FMT_DOUBLE | win32pdh.PDH_FMT_NOCAP100)
            except Exception:
                arrays[k] = {}

        current: dict[str, dict] = {}
        for inst, cpu in arrays["cpu"].items():
            name, _, pid = inst.rpartition(":")
            if not pid.isdigit() or name in SKIP:
                continue
            current[inst] = {
                "ts": now,
                "pid": int(pid),
                "ppid": _int(arrays["ppid"].get(inst)),
                "name": name,
                "cpu_pct": cpu / self._ncpu,  # share of the whole machine, 0-100
                "rss_mb": arrays["rss"].get(inst, 0.0) / MB,
                "private_mb": arrays["private"].get(inst, 0.0) / MB,
                "num_threads": _int(arrays["threads"].get(inst)),
                "num_handles": _int(arrays["handles"].get(inst)),
                "read_bps": arrays["read_bps"].get(inst, 0.0),
                "write_bps": arrays["write_bps"].get(inst, 0.0),
                "other_bps": arrays["other_bps"].get(inst, 0.0),
            }

        started = [i for i in current if i not in self._known]
        exited = [i for i in self._known if i not in current]

        out: dict[str, list[dict]] = {}
        if not self._first:
            out["proc_summary"] = [{
                "ts": now, "n_procs": len(current),
                "n_threads": sum(r["num_threads"] or 0 for r in current.values()),
                "n_handles": sum(r["num_handles"] or 0 for r in current.values()),
                "total_private_mb": sum(r["private_mb"] for r in current.values()),
                "n_new": len(started), "n_exited": len(exited),
            }]
            events = []
            for inst in started:
                d = self._detail(inst, current[inst]["pid"], want_cmdline=True)
                events.append({**_ident(current[inst]), "ts": now, "kind": "start",
                               "exe": d["exe"], "cmdline": d.get("cmdline"),
                               "create_time": d["create_time"]})
            for inst in exited:
                d = self._details.pop(inst, {})
                events.append({**_ident(self._known[inst]), "ts": now, "kind": "exit",
                               "exe": d.get("exe"), "cmdline": None,
                               "create_time": d.get("create_time")})
            out["proc_events"] = events
            out["processes"] = self._top_rows(current)
        else:
            for inst in exited:
                self._details.pop(inst, None)

        self._known = current
        self._first = False
        return out

    def _top_rows(self, current: dict[str, dict]) -> list[dict]:
        rows = list(current.items())
        chosen: dict[str, dict] = {}
        keys = [lambda r: r["cpu_pct"], lambda r: r["private_mb"],
                lambda r: r["num_handles"] or 0, lambda r: r["read_bps"] + r["write_bps"],
                lambda r: r["other_bps"]]
        for key in keys:
            for inst, r in sorted(rows, key=lambda x: key(x[1]), reverse=True)[: self.top_k]:
                chosen[inst] = r
        out = []
        for inst, r in chosen.items():
            d = self._detail(inst, r["pid"])
            out.append({**r, "exe": d["exe"], "create_time": d["create_time"], "role": d.get("role")})
        return out

    def _detail(self, inst: str, pid: int, want_cmdline: bool = False) -> dict:
        d = self._details.get(inst)
        if d is None:
            d = {"exe": None, "create_time": None, "role": None}
            name = inst.rpartition(":")[0]
            try:
                p = psutil.Process(pid)
                d["exe"] = _safe(p.exe)
                d["create_time"] = _safe(p.create_time)
                # Browsers run tabs, extensions and GPU work as same-named processes; the
                # command line says which is which (read once per process, browsers only).
                if want_cmdline or browser_family(name):
                    cmd = _safe(lambda: " ".join(p.cmdline()))
                    d["cmdline"] = cmd[:1000] if cmd else None
                    d["role"] = browser_role(name, d["cmdline"])
            except psutil.Error:
                pass
            self._details[inst] = d
        return d

    def close(self) -> None:
        win32pdh.CloseQuery(self._query)


def _ident(r: dict) -> dict:
    return {"pid": r["pid"], "ppid": r["ppid"], "name": r["name"]}


def _int(v) -> int | None:
    return None if v is None else int(v)


def _safe(fn):
    try:
        return fn()
    except Exception:
        return None
