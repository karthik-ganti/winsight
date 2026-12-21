"""Which browser tab runs in which Windows process: the agent side of the browser extension.

The WinSight Tab Monitor extension reports every tab's site and, for each of its frames, the
browser's internal render-process id (chrome.webNavigation frame.processId). The same id is in
the tab process's command line as --renderer-client-id=N. Renderer ids are counted per browser
instance, so the pair (browser main process id, renderer id) identifies one Windows process
exactly - no matching by timing or guessing.

BrowserLink.refresh() (every few seconds, in the agent) reads the extension's snapshots, builds
pid -> tabs, measures each tab process's CPU and memory itself (the process collector keeps
only the top-K processes) and hands the per-tab numbers back to the extension's popup.
Everything else in the agent asks LINK for the tabs behind a process id.
"""
import json
import logging
import re
import threading
import time
import uuid
from pathlib import Path

import psutil

from agent import paths
from agent.browser import browser_family

log = logging.getLogger("agent.browser_link")

FRESH_S = 20.0          # a snapshot older than this is ignored (browser closed or helper stopped)
STALE_FILE_S = 3600.0   # leftovers of a helper that was killed are deleted after this
_CLIENT_ID = re.compile(r"--renderer-client-id=(\d+)")
NOT_SITES = {"", "about", "data", "blob", "javascript"}  # blank or script frames, not a site
TAB_FIELDS = ("browser", "tab_id", "site", "title", "visible", "focused", "audible", "frame", "in_tab")


class BrowserLink:
    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else paths.browser_dir()
        self._lock = threading.Lock()
        self._by_pid: dict[int, list[dict]] = {}
        self._usage: dict[int, dict] = {}            # pid -> {"cpu_pct", "private_mb"}
        self._client_ids: dict[tuple[int, float], tuple[int, int] | None] = {}  # (pid, ctime) -> (ppid, id)
        self._cpu_prev: dict[int, tuple[float, float]] = {}                    # pid -> (cpu seconds, t)
        self._ncpu = psutil.cpu_count() or 1
        self.snapshots: list[dict] = []
        self.updated = 0.0

    # ------------------------------------------------------------ reading --
    def read_snapshots(self) -> list[dict]:
        out, now = [], time.time()
        for f in self.dir.glob("*.tabs.json"):
            try:
                snap = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            age = now - float(snap.get("received") or 0)
            if age <= FRESH_S and snap.get("browser_pid"):
                out.append(snap)
            elif age > STALE_FILE_S:
                for g in self.dir.glob(f"{snap.get('key') or f.name.split('.')[0]}.*"):
                    g.unlink(missing_ok=True)
        return out

    def renderer_pids(self, browser_pids: set[int]) -> dict[tuple[int, int], int]:
        """(browser main pid, renderer client id) -> Windows pid of the renderer."""
        out, alive = {}, set()
        for bpid in browser_pids:
            try:
                kids = psutil.Process(bpid).children()
            except psutil.Error:
                continue
            for p in kids:
                try:
                    key = (p.pid, p.create_time())
                    alive.add(key)
                    if key not in self._client_ids:
                        m = _CLIENT_ID.search(" ".join(p.cmdline()))
                        self._client_ids[key] = (bpid, int(m.group(1))) if m else None
                    ident = self._client_ids[key]
                    if ident:
                        out[ident] = p.pid
                except psutil.Error:
                    continue
        for key in [k for k in self._client_ids if k not in alive]:
            del self._client_ids[key]
        return out

    def measure(self, pids: set[int]) -> dict[int, dict]:
        """CPU (share of the whole PC, like the process collector) and private memory per pid."""
        now, out = time.monotonic(), {}
        for pid in pids:
            try:
                p = psutil.Process(pid)
                with p.oneshot():
                    t = p.cpu_times()
                    cpu_s = t.user + t.system
                    mem = getattr(p.memory_info(), "private", None) or p.memory_info().rss
            except psutil.Error:
                continue
            prev = self._cpu_prev.get(pid)
            self._cpu_prev[pid] = (cpu_s, now)
            cpu = None
            if prev and now > prev[1]:
                cpu = max(0.0, 100.0 * (cpu_s - prev[0]) / (now - prev[1]) / self._ncpu)
            out[pid] = {"cpu_pct": None if cpu is None else round(cpu, 1), "private_mb": round(mem / 2 ** 20, 1)}
        for pid in [p for p in self._cpu_prev if p not in pids]:
            del self._cpu_prev[pid]
        return out

    # ------------------------------------------------------------ refresh --
    def refresh(self, write_usage: bool = True) -> None:
        snaps = self.read_snapshots()
        if not snaps:
            with self._lock:
                self._by_pid, self._usage, self.snapshots = {}, {}, []
            return
        ids = self.renderer_pids({int(s["browser_pid"]) for s in snaps})
        by_pid: dict[int, list[dict]] = {}
        for snap in snaps:
            for tab in snap.get("tabs") or []:
                for fr in tab.get("frames") or []:
                    pid = ids.get((int(snap["browser_pid"]), int(fr.get("process_id", -1))))
                    if pid is None:
                        continue
                    if fr.get("main"):
                        by_pid.setdefault(pid, []).append(_tab_entry(snap, tab, "main"))
                    for site in fr.get("sites") or []:  # a frame of another site embedded in this tab
                        if site in NOT_SITES:
                            continue
                        if not fr.get("main") or site != tab.get("site"):
                            by_pid.setdefault(pid, []).append({**_tab_entry(snap, tab, "embedded"),
                                                               "site": site, "in_tab": tab.get("site")})
        for pid, tabs in by_pid.items():  # main frames first, then the busiest-looking (hidden) ones
            tabs.sort(key=lambda t: (t["frame"] != "main", t["visible"]))
        usage = self.measure(set(by_pid))
        with self._lock:
            self._by_pid, self._usage, self.snapshots = by_pid, usage, snaps
            self.updated = time.time()
        if write_usage:  # the agent does; the desktop dashboard only reads
            self._write_usage(snaps, by_pid, usage)

    def _write_usage(self, snaps: list[dict], by_pid: dict[int, list[dict]], usage: dict[int, dict]) -> None:
        """Per-tab CPU / memory for the extension popup (a process shared by n tabs is split n ways)."""
        for snap in snaps:
            rows = []
            for pid, tabs in by_pid.items():
                mains = [t for t in tabs if t["frame"] == "main" and t["key"] == snap.get("key")]
                u = usage.get(pid) or {}
                for t in mains:
                    n = len([x for x in tabs if x["frame"] == "main"])
                    rows.append({"tab_id": t["tab_id"], "site": t["site"], "hidden": not t["visible"],
                                 "pid": pid, "shared": n,
                                 "cpu_pct": None if u.get("cpu_pct") is None else round(u["cpu_pct"] / n, 1),
                                 "private_mb": round((u.get("private_mb") or 0) / n, 1)})
            rows.sort(key=lambda r: -(r["cpu_pct"] or 0))
            try:
                tmp = self.dir / f"{snap['key']}.usage.json.tmp"
                tmp.write_text(json.dumps({"ts": time.time(), "tabs": rows[:30]}), encoding="utf-8")
                tmp.replace(self.dir / f"{snap['key']}.usage.json")
            except (OSError, KeyError):
                pass

    # ------------------------------------------------------------- lookup --
    @property
    def active(self) -> bool:
        return bool(self._by_pid) and time.time() - self.updated <= FRESH_S

    def tabs_for(self, pid) -> list[dict]:
        if not self.active:
            return []
        try:
            return list(self._by_pid.get(int(pid), []))
        except (TypeError, ValueError):
            return []

    def usage_for(self, pid) -> dict:
        try:
            return dict(self._usage.get(int(pid), {}))
        except (TypeError, ValueError):
            return {}

    def describe(self, pid) -> dict:
        """{"tabs": [...], "tab_label": "www.example.com (hidden tab)"} for a tab process, else {}."""
        tabs = self.tabs_for(pid)
        if not tabs:
            return {}
        return {"tabs": [{k: t[k] for k in TAB_FIELDS if t.get(k) is not None} for t in tabs[:6]],
                "tab_label": tab_label(tabs)}

    def enrich(self, rows: list[dict]) -> list[dict]:
        """Add tab info to process dicts (top processes, evidence, heartbeat) in place."""
        if not self.active:
            return rows
        for r in rows:
            if r.get("pid") and browser_family(r.get("name")):
                r.update(self.describe(r["pid"]))
        return rows

    # ------------------------------------------------------------ actions --
    def find_tab(self, pid, tab_id) -> dict | None:
        self.refresh()
        for t in self.tabs_for(pid):
            if t["tab_id"] == tab_id and t["frame"] == "main":
                return t
        return None

    def tab_command(self, action: str, pid, tab_id, site: str | None, timeout_s: float = 8.0) -> tuple[str, str]:
        """Close or discard a tab through the extension. Returns (status, detail)."""
        try:
            tab_id = int(tab_id)
        except (TypeError, ValueError):
            return "rejected", "no tab given"
        t = self.find_tab(pid, tab_id)
        if t is None:
            return "rejected", "that tab is no longer open in this process (or the browser extension is not linked)"
        if site and t["site"] != site:
            return "rejected", "the tab now shows a different site"
        cid = uuid.uuid4().hex
        tmp = self.dir / f"{t['key']}.cmd-{cid}.tmp"
        tmp.write_text(json.dumps({"id": cid, "action": action, "tab_id": tab_id, "site": t["site"]}),
                       encoding="utf-8")
        tmp.replace(self.dir / f"{t['key']}.cmd-{cid}.json")
        res = self.dir / f"{t['key']}.res-{cid}.json"
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if res.exists():
                try:
                    r = json.loads(res.read_text(encoding="utf-8"))
                    res.unlink(missing_ok=True)
                    return r.get("status", "failed"), r.get("detail", "")
                except (OSError, ValueError):
                    pass
            time.sleep(0.2)
        (self.dir / f"{t['key']}.cmd-{cid}.json").unlink(missing_ok=True)
        return "failed", "the browser did not answer (is it still open?)"


def _tab_entry(snap: dict, tab: dict, frame: str) -> dict:
    visible = bool(tab.get("active")) and not tab.get("minimized")
    e = {"browser": snap.get("browser"), "key": snap.get("key"), "tab_id": tab.get("id"),
         "site": tab.get("site") or "", "visible": visible, "focused": bool(tab.get("focused")),
         "audible": bool(tab.get("audible")), "frame": frame}
    if tab.get("title"):
        e["title"] = tab["title"]
    return e


def tab_label(tabs: list[dict]) -> str:
    """'www.example.com (hidden tab)', 'www.youtube.com (3 tabs)', 'ads.net inside news.com'."""
    mains = [t for t in tabs if t.get("frame") == "main"]
    if not mains:
        t = tabs[0]
        return f"{t['site']} (embedded in a {t.get('in_tab') or 'page'} tab)"
    sites = list(dict.fromkeys(t["site"] or "new tab" for t in mains))
    if len(sites) == 1:
        state = ("in front" if any(t.get("focused") for t in mains)
                 else "playing audio" if any(t.get("audible") for t in mains)
                 else "hidden" if not any(t.get("visible") for t in mains) else None)
        if len(mains) == 1:
            return f"{sites[0]} ({'hidden tab' if state == 'hidden' else 'tab ' + state if state else 'tab'})"
        return f"{sites[0]} ({len(mains)} tabs{', ' + state if state else ''})"
    return f"{sites[0]} and {len(sites) - 1} more site{'s' if len(sites) > 2 else ''}"


LINK = BrowserLink()


class BrowserLoop(threading.Thread):
    """Refreshes LINK every few seconds. Costs almost nothing while no browser is linked."""

    def __init__(self, stop: threading.Event, link: BrowserLink = LINK, interval: float = 5.0, storage=None):
        super().__init__(name="browser", daemon=True)
        self.stop, self.link, self.interval, self.storage = stop, link, interval, storage

    def run(self) -> None:
        while not self.stop.wait(self.interval):
            try:
                self.link.refresh()
                if self.storage is not None and self.link.active:
                    self.storage.put("browser_tabs", self.rows())
            except Exception:  # noqa: BLE001
                log.exception("browser link refresh failed")

    def rows(self) -> list[dict]:
        """Tab processes using noticeable CPU or memory, for offline evaluation (stays on the PC)."""
        now, out = time.time(), []
        for pid, tabs in self.link._by_pid.items():
            u = self.link.usage_for(pid)
            if (u.get("cpu_pct") or 0) < 1 and (u.get("private_mb") or 0) < 300:
                continue
            for t in tabs:
                out.append({"ts": now, "pid": pid, "browser": t["browser"], "tab_id": t["tab_id"],
                            "site": t["site"], "frame": t["frame"], "visible": int(t["visible"]),
                            "audible": int(t["audible"]), "cpu_pct": u.get("cpu_pct"),
                            "private_mb": u.get("private_mb")})
        return out
