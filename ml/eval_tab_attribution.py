"""Evaluate tab naming with the WinSight browser extension (FR-A19).

Question: when a browser tab overloads the PC, does WinSight name the right tab, and can it close
exactly that tab? Without the extension the agent can only say "Edge tab process".

Each trial starts a separate Edge (or Chrome) instance with a throwaway profile and the
extension loaded, opens 5-7 tabs on different local "sites" (127.0.0.x = different sites, so
different tab processes) and makes one of them a harmless miner-like page (Web Workers running
a hashing loop, as in injector browser_miner_sim). The other tabs are idle pages or light
decoys, and sometimes a second tab of the miner's own site. Three placements:

    background  the miner is a background tab in a normal window
    window      the miner is alone in a second window (started minimised where the browser allows)
    foreground  the miner is the tab in front

WinSight's answer is computed exactly as in the agent: BrowserLink maps tabs to processes from
the extension's snapshot, measures the tab processes' CPU, and names the tab(s) of the busiest
one. Then close_tab is sent through the extension and we check that the miner's process load
is gone while the other tabs stay open.

    python -m ml.eval_tab_attribution --trials 8      # per placement
Writes reports/tab_attribution.json and reports/tab_attribution.md. The user's own browser is
never touched: every trial uses its own profile and its process tree is ended afterwards.
"""
import argparse
import http.server
import json
import os
import random
import shutil
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import psutil

from agent import browser_setup
from agent.browser_link import BrowserLink
from injector.faults import BROWSER_WORKER, _find_browser

ROOT = Path(__file__).resolve().parent.parent
PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>%s</title></head><body>
<h3>%s</h3><script>
const q = new URLSearchParams(location.search), n = +(q.get("w") || 0), duty = +(q.get("duty") || 0);
for (let i = 0; i < n; i++) { const w = new Worker("/worker.js"); w.postMessage(duty); }
</script></body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.startswith("/worker.js"):
            body, ctype = BROWSER_WORKER, "application/javascript"
        else:
            host = self.headers.get("Host", "").split(":")[0]
            body, ctype = PAGE % (host, host), "text/html"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


def end_tree(pid: int, profile: str) -> None:
    for _ in range(5):
        procs = []
        for p in psutil.process_iter(["cmdline"]):
            try:
                if profile in " ".join(p.info["cmdline"] or []):
                    procs.append(p)
            except psutil.Error:
                pass
        if not procs:
            break
        for p in procs:
            try:
                p.kill()
            except psutil.Error:
                pass
        time.sleep(1)


def wait_snapshot(link: BrowserLink, browser_pid: int, n_tabs: int, timeout: float = 40) -> dict | None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        for s in link.read_snapshots():
            if s.get("browser_pid") != browser_pid:
                continue
            tabs = [t for t in s.get("tabs") or [] if t.get("site", "").startswith("127.0.0.")]
            if len(tabs) >= n_tabs and all(t.get("frames") for t in tabs):
                return s
        time.sleep(1)
    return None


def trial(exe: str, port: int, placement: str, rng: random.Random, settle_s: float, workers: int) -> dict:
    n_decoys = rng.randint(4, 6)
    hosts = rng.sample(range(2, 60), n_decoys + 1)
    miner_host = f"127.0.0.{hosts[0]}"
    miner = f"http://{miner_host}:{port}/?w={workers}&duty=0.9"
    decoys = []
    for i, h in enumerate(hosts[1:]):
        kind = "light" if i % 3 == 1 else "idle"
        decoys.append(f"http://127.0.0.{h}:{port}/" + ("?w=1&duty=0.15" if kind == "light" else ""))
    sibling = rng.random() < 0.5  # a second, idle tab of the miner's own site
    if sibling:
        decoys.append(f"http://{miner_host}:{port}/?idle=1")
    # The first URL on the command line becomes the active tab.
    if placement == "foreground":
        urls = [miner] + decoys
    elif placement == "window":
        urls = [miner]  # alone in its own window; the decoys get a second window
    else:
        pos = rng.randint(1, len(decoys))
        urls = decoys[:pos] + [miner] + decoys[pos:]
    profile = tempfile.mkdtemp(prefix="winsight_tabs_")
    common = [exe, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--disable-sync",
              f"--load-extension={ROOT / 'browser_extension'}",
              "--disable-features=DisableLoadExtensionCommandLineSwitch",
              "--window-position=-1900,40", "--window-size=1000,700"]  # off-screen: keeps out of the user's way
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 4  # SW_SHOWNOACTIVATE: do not steal the user's focus
    if placement == "window":  # the miner's window starts minimised, the decoys get a second window
        si_min = subprocess.STARTUPINFO()
        si_min.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si_min.wShowWindow = 7  # SW_SHOWMINNOACTIVE
        proc = subprocess.Popen(common + [miner], startupinfo=si_min)
        time.sleep(4)
        subprocess.Popen(common + ["--new-window"] + decoys, startupinfo=si)
    else:
        proc = subprocess.Popen(common + urls, startupinfo=si)
    rec = {"placement": placement, "tabs": len(decoys) + 1, "sibling": sibling, "miner_site": miner_host}
    link = BrowserLink()
    t_launch = time.time()
    try:
        snap = wait_snapshot(link, proc.pid, len(decoys) + 1)
        if snap is None:
            rec["error"] = "no snapshot from the extension"
            return rec
        rec["link_s"] = round(time.time() - t_launch, 1)
        link.refresh()
        time.sleep(settle_s)
        link.refresh()
        mine = {pid for pid, tabs in link._by_pid.items() if any(t["key"] == snap["key"] for t in tabs)}
        miner_pids = {pid for pid in mine if any(t["frame"] == "main" and t["site"] == miner_host
                                                and t["tab_id"] in _miner_tab_ids(snap, miner_host) for t in
                                                link.tabs_for(pid))}
        rec["tab_processes"] = len(mine)
        rec["mapped_tabs"] = sum(1 for pid in mine for t in link.tabs_for(pid) if t["frame"] == "main")
        usage = {pid: link.usage_for(pid).get("cpu_pct") or 0 for pid in mine}
        hot = max(usage, key=usage.get)
        named = link.describe(hot)
        rec.update(hot_cpu_pct=usage[hot], hot_is_miner_process=hot in miner_pids,
                   named=named.get("tab_label"),
                   named_sites=sorted({t["site"] for t in named.get("tabs", []) if t.get("frame") == "main"}),
                   second_cpu_pct=sorted(usage.values())[-2] if len(usage) > 1 else None)
        rec["correct"] = rec["named_sites"] == [miner_host]
        rec["unique_tab"] = len([t for t in named.get("tabs", []) if t.get("frame") == "main"]) == 1
        rec["time_to_name_s"] = round(time.time() - t_launch, 1)
        # Close exactly the miner tab through the extension, then check the load is gone.
        tab = next(t for t in link.tabs_for(hot) if t["frame"] == "main" and t["site"] == miner_host)
        rec["miner_tab_state"] = {"visible": tab["visible"], "focused": tab["focused"]}
        t0 = time.time()
        status, detail = link.tab_command("close_tab", hot, tab["tab_id"], tab["site"])
        rec.update(close_status=status, close_detail=detail, close_s=round(time.time() - t0, 2))
        time.sleep(6)
        link.refresh()
        after = wait_snapshot(link, proc.pid, 0, timeout=10) or {}
        left = [t for t in after.get("tabs") or [] if t.get("site", "").startswith("127.0.0.")]
        rec["tabs_left"] = len(left)
        rec["miner_tab_gone"] = all(t["id"] != tab["tab_id"] for t in left)
        rec["others_kept"] = len(left) == len(decoys)
        try:
            p = psutil.Process(hot)
            p.cpu_percent(None)
            time.sleep(2)
            rec["hot_cpu_after_pct"] = round(p.cpu_percent(None) / psutil.cpu_count(), 1)
        except psutil.Error:
            rec["hot_cpu_after_pct"] = 0.0  # its renderer process ended with the tab
        return rec
    finally:
        end_tree(proc.pid, profile)
        shutil.rmtree(profile, ignore_errors=True)


def _miner_tab_ids(snap: dict, host: str) -> set:
    return {t["id"] for t in snap.get("tabs") or [] if t.get("site") == host}


def summarize(trials: list[dict]) -> dict:
    ok = [t for t in trials if "error" not in t]
    out = {"trials": len(trials), "errors": len(trials) - len(ok)}
    for group, rows in [("all", ok)] + [(p, [t for t in ok if t["placement"] == p])
                                        for p in ("background", "window", "foreground")]:
        if not rows:
            continue
        out[group] = {
            "n": len(rows),
            "named_correct_site": round(sum(t["correct"] for t in rows) / len(rows), 3),
            "hot_process_is_miner": round(sum(t["hot_is_miner_process"] for t in rows) / len(rows), 3),
            "unique_tab": round(sum(t["unique_tab"] for t in rows) / len(rows), 3),
            "close_succeeded": round(sum(t.get("close_status") == "succeeded" for t in rows) / len(rows), 3),
            "only_that_tab_closed": round(sum(bool(t.get("miner_tab_gone") and t.get("others_kept"))
                                              for t in rows) / len(rows), 3),
            "median_link_s": sorted(t["link_s"] for t in rows)[len(rows) // 2],
            "median_close_s": sorted(t["close_s"] for t in rows)[len(rows) // 2],
            "mean_hot_cpu_pct": round(sum(t["hot_cpu_pct"] for t in rows) / len(rows), 1),
            "mean_cpu_after_close_pct": round(sum(t.get("hot_cpu_after_pct") or 0 for t in rows) / len(rows), 1),
        }
    return out


def write_report(summary: dict, trials: list[dict], path_md: Path) -> None:
    lines = ["# Tab attribution with the WinSight browser extension (FR-A19)", "",
             "Each trial: a separate browser instance with the extension, 5-8 tabs on different local sites,",
             "one of them a harmless miner-like page (Web Workers), the rest idle or light decoys, sometimes a",
             "second idle tab of the miner's site. WinSight names the tab(s) of the busiest tab process,",
             "then closes that tab through the extension. Without the extension the agent can only say",
             '"Edge tab process" (no site).', "",
             "| Placement | Trials | Right site named | Busiest process = miner | One tab named | Close OK | Only that tab closed | CPU before -> after (% of PC) | Median close time |",
             "|---|---|---|---|---|---|---|---|---|"]
    for g in ("background", "window", "foreground", "all"):
        s = summary.get(g)
        if s:
            lines.append(f"| {g} | {s['n']} | {s['named_correct_site']:.0%} | {s['hot_process_is_miner']:.0%} | "
                         f"{s['unique_tab']:.0%} | {s['close_succeeded']:.0%} | {s['only_that_tab_closed']:.0%} | "
                         f"{s['mean_hot_cpu_pct']} -> {s['mean_cpu_after_close_pct']} | {s['median_close_s']} s |")
    lines += ["", f"Trials with errors: {summary['errors']} of {summary['trials']}.", "",
              "Examples of what WinSight said:", ""]
    for t in trials[:6]:
        if "error" not in t:
            lines.append(f"- {t['placement']}: \"{t['named']}\" (miner {t['miner_site']}, "
                         f"{t['hot_cpu_pct']}% CPU)")
    path_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=8, help="per placement")
    ap.add_argument("--settle", type=float, default=8.0, help="seconds of load before WinSight answers")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=str(ROOT / "reports"))
    args = ap.parse_args(argv)
    exe = _find_browser()
    if exe is None:
        raise SystemExit("no Edge or Chrome found")
    if not browser_setup.registered().get("Edge"):
        browser_setup.setup()
    srv = socketserver.ThreadingTCPServer(("0.0.0.0", 0), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    rng = random.Random(args.seed)
    plan = [p for _ in range(args.trials) for p in ("background", "window", "foreground")]
    trials = []
    for i, placement in enumerate(plan, 1):
        try:
            t = trial(exe, port, placement, rng, args.settle, args.workers)
        except Exception as exc:  # noqa: BLE001 - one broken trial must not end the run
            t = {"placement": placement, "error": f"{type(exc).__name__}: {exc}"}
        trials.append(t)
        print(f"[{i}/{len(plan)}] {placement}: " + (t.get("error") or
              f"named {t['named']!r} correct={t['correct']} close={t['close_status']} "
              f"others_kept={t['others_kept']} cpu {t['hot_cpu_pct']}->{t['hot_cpu_after_pct']}"), flush=True)
        time.sleep(2)
    srv.shutdown()
    summary = summarize(trials)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "tab_attribution.json").write_text(json.dumps({"summary": summary, "trials": trials,
                                                          "browser": Path(exe).stem,
                                                          "settings": {k: v for k, v in vars(args).items() if k != "out"}},
                                                         indent=2), encoding="utf-8")
    write_report(summary, trials, out / "tab_attribution.md")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
