"""Fault implementations for the injection lab.

Every fault runs in its own child process and follows the same shape:
  * ramp  - intensity grows linearly from 0 to the target over `ramp` seconds,
            so there are precursor patterns for the predictor to learn;
  * hold  - stays at the target for `hold` seconds;
  * stop  - releases every resource it took (also on Ctrl+C / timeout).

All faults are bounded by safety limits (memory floor, file-size caps,
temporary-directory only) so they cannot damage the machine.
"""
import ipaddress
import math
import multiprocessing as mp
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

import psutil

MB = 1024 ** 2
WORK_DIR = os.path.join(tempfile.gettempdir(), "winperf_injector")
MEMORY_FLOOR_MB = 150  # never push available RAM below this


@dataclass
class FaultSpec:
    name: str
    root_cause: str          # label used by the root-cause classifier
    description: str
    fn: Callable


@dataclass
class Ctx:
    """Handed to every fault: timing, intensity and a channel to report PIDs."""
    stop: object             # multiprocessing.Event
    ramp: float
    hold: float
    intensity: float         # 0.0 - 1.0
    queue: object            # multiprocessing.Queue
    t0: float = field(default_factory=time.monotonic)

    def elapsed(self) -> float:
        return time.monotonic() - self.t0

    def progress(self) -> float:
        return 1.0 if self.ramp <= 0 else min(1.0, self.elapsed() / self.ramp)

    def done(self) -> bool:
        return self.stop.is_set() or self.elapsed() >= self.ramp + self.hold

    def sleep(self, s: float) -> None:
        self.stop.wait(s)

    def report(self, **kw) -> None:
        self.queue.put(kw)


REGISTRY: dict[str, FaultSpec] = {}


def fault(name: str, root_cause: str, description: str):
    def deco(fn):
        REGISTRY[name] = FaultSpec(name, root_cause, description, fn)
        return fn
    return deco


# ---------------------------------------------------------------- CPU -------
def _spin(stop) -> None:
    x = 0
    while not stop.is_set():
        for _ in range(200_000):
            x += 1


@fault("cpu_hog", "cpu_runaway",
       "Runaway busy-loop workers oversubscribing the CPU: ramps up to (1 + 2 x intensity) x logical CPUs.")
def cpu_hog(ctx: Ctx) -> None:
    # Pilot finding: busy workers <= logical CPUs leave free cores and turbo boost
    # makes short tasks *faster*; responsiveness only suffers once runnable
    # threads outnumber cores, so the target oversubscribes the CPU.
    target = max(1, round((1 + 2 * ctx.intensity) * (os.cpu_count() or 1)))
    wstop = mp.Event()
    workers: list[mp.Process] = []
    try:
        while not ctx.done():
            want = max(1, math.ceil(target * ctx.progress()))
            while len(workers) < want:
                p = mp.Process(target=_spin, args=(wstop,), daemon=True)
                p.start()
                workers.append(p)
                ctx.report(pid=p.pid, role="worker")
            ctx.sleep(0.5)
    finally:
        wstop.set()
        for p in workers:
            p.join(timeout=5)
            if p.is_alive():
                p.terminate()


# ------------------------------------------------------------- memory -------
def commit_available_mb() -> float:
    """Remaining commit charge (RAM + page file) before allocations start failing."""
    import ctypes

    class MemStatus(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    m = MemStatus()
    m.dwLength = ctypes.sizeof(MemStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPageFile / MB


COMMIT_SAFETY_MB = 1024  # stop growing if less commit than this is left (no app may fail to allocate)


@fault("memory_leak", "memory_leak",
       "Leaks memory until free RAM falls to 150-330 MB (by intensity) and keeps scanning it, "
       "forcing other applications to be paged out.")
def memory_leak(ctx: Ctx) -> None:
    # Pilot finding: holding 95% RAM with mostly idle pages causes almost no paging
    # (Windows compresses it). Real leak slowdowns come from memory that is still
    # in use, so the leaked buffers are scanned continuously.
    floor_mb = 600 - 450 * ctx.intensity
    start_avail = psutil.virtual_memory().available / MB
    need_mb = max(start_avail - floor_mb, 512)
    chunk = 32 * MB
    pages = len(range(0, chunk, 4096))
    chunks: list[bytearray] = []
    ctx.report(floor_mb=round(floor_mb), planned_mb=round(need_mb),
               commit_avail_mb=round(commit_available_mb()))
    stopped_by_safety = False
    while not ctx.done():
        desired_mb = need_mb * ctx.progress()
        while (len(chunks) * 32 < desired_mb and not ctx.stop.is_set()
               and psutil.virtual_memory().available / MB > floor_mb):
            if commit_available_mb() < COMMIT_SAFETY_MB:
                stopped_by_safety = True
                break
            b = bytearray(chunk)
            b[::4096] = b"\x01" * pages  # touch every page so it is really committed
            chunks.append(b)
        # Scan all leaked memory (like a growing cache that is still being read).
        for c in chunks:
            c[::4096] = b"\x02" * pages
            if ctx.stop.is_set():
                break
        ctx.sleep(0.2)
    ctx.report(allocated_mb=len(chunks) * 32, stopped_by_commit_safety=stopped_by_safety)
    chunks.clear()


# --------------------------------------------------------------- disk -------
def _disk_worker(path: str, size: int, stop: threading.Event) -> None:
    block = os.urandom(1 * MB)
    with open(path, "r+b") as f:
        n = 0
        while not stop.is_set():
            f.seek(random.randrange(0, size - len(block)))
            f.write(block)
            n += 1
            if n % 4 == 0:
                f.flush()
                os.fsync(f.fileno())
            f.seek(random.randrange(0, size - len(block)))
            f.read(len(block))


@fault("disk_io", "disk_bottleneck",
       "Random 1 MiB writes with fsync and reads from 1-8 threads (by intensity), ramped gradually.")
def disk_io(ctx: Ctx) -> None:
    os.makedirs(WORK_DIR, exist_ok=True)
    max_threads = 1 + round(ctx.intensity * 7)
    size = 256 * MB
    stop = threading.Event()
    threads, paths = [], []
    try:
        while not ctx.done():
            want = max(1, math.ceil(max_threads * ctx.progress()))
            while len(threads) < want:
                path = os.path.join(WORK_DIR, f"disk_io_{os.getpid()}_{len(paths)}.bin")
                with open(path, "wb") as f:
                    f.truncate(size)
                paths.append(path)
                t = threading.Thread(target=_disk_worker, args=(path, size, stop), daemon=True)
                t.start()
                threads.append(t)
            ctx.sleep(0.5)
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=10)
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass


# ----------------------------------------------------- handles / threads ----
@fault("resource_leak", "resource_leak",
       "Leaks kernel handles (events) and idle threads steadily, like a buggy long-running service.")
def resource_leak(ctx: Ctx) -> None:
    import win32event

    target_handles = int(20_000 + 180_000 * ctx.intensity)
    target_threads = int(200 + 1_800 * ctx.intensity)
    threading.stack_size(64 * 1024)
    stop = threading.Event()
    handles, threads = [], []
    while not ctx.done():
        p = ctx.progress()
        while len(handles) < target_handles * p:
            handles.append(win32event.CreateEvent(None, 0, 0, None))
        while len(threads) < target_threads * p:
            t = threading.Thread(target=stop.wait, daemon=True)
            t.start()
            threads.append(t)
        ctx.sleep(0.5)
    ctx.report(handles=len(handles), threads=len(threads))
    stop.set()
    handles.clear()


# -------------------------------------------------------------- crashes -----
# SetErrorMode(0) is required: shells such as Git Bash start children with
# crash reporting suppressed, and then Windows logs no Event 1000.
CRASH_CODE = ("import ctypes; k = ctypes.windll.kernel32; k.SetErrorMode(0); "
              "k.RaiseFailFastException(None, None, 0)")


@fault("crash_loop", "app_crash",
       "An application that keeps crashing and being restarted; crash rate rises over the ramp.")
def crash_loop(ctx: Ctx) -> None:
    slowest, fastest = 30.0, 1.5 + 8.0 * (1 - ctx.intensity)
    crashes = 0
    while not ctx.done():
        p = subprocess.Popen([sys.executable, "-c", CRASH_CODE],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ctx.report(pid=p.pid, role="crasher")
        crashes += 1
        interval = slowest + (fastest - slowest) * ctx.progress()
        ctx.sleep(interval)
    ctx.report(crashes=crashes)


# ------------------------------------------------- legitimate heavy work ----
def _heavy_worker(stop, seed: int) -> None:
    import zlib
    rnd = random.Random(seed)
    text = (" ".join(rnd.choice(["alpha", "beta", "gamma", "delta", "omega", "sigma"])
                     for _ in range(200_000))).encode()
    os.makedirs(WORK_DIR, exist_ok=True)
    out = os.path.join(WORK_DIR, f"heavy_{os.getpid()}.out")
    try:
        while not stop.is_set():
            data = zlib.compress(text, 9)          # compute
            buf = bytearray(len(text) * 4)         # transient memory
            buf[: len(data)] = data
            with open(out, "wb") as f:             # output written to disk
                f.write(data)
            del buf
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


@fault("heavy_workload", "normal_heavy",
       "Legitimate user-style batch job (compression + transient memory + output files). "
       "Expected to be slow but NOT a fault. Supplement with real apps via `injector mark`.")
def heavy_workload(ctx: Ctx) -> None:
    target = max(1, round(ctx.intensity * (os.cpu_count() or 1) * 0.75))
    wstop = mp.Event()
    workers: list[mp.Process] = []
    try:
        while not ctx.done():
            want = max(1, math.ceil(target * ctx.progress()))
            while len(workers) < want:
                p = mp.Process(target=_heavy_worker, args=(wstop, len(workers)), daemon=True)
                p.start()
                workers.append(p)
                ctx.report(pid=p.pid, role="worker")
            ctx.sleep(0.5)
    finally:
        wstop.set()
        for p in workers:
            p.join(timeout=10)
            if p.is_alive():
                p.terminate()


# ------------------------------------------- suspicious (benign simulation) -
# A HARMLESS imitation of cryptominer-like behaviour, for the "suspicious vs
# ordinary load" experiment. It only reproduces observable traits:
#   * script dropped in and run from a temp folder, under a random service-like name
#   * windowless interpreter (pythonw), parent is not the user's shell
#   * throttled, long-lived CPU use (duty cycle, as miners do to stay unnoticed)
#   * periodic "beacon" connection attempts to a CLOSED localhost port
# It does not persist, touch the registry, read user data or send any traffic
# off the machine, and everything is removed when the session ends.
SUSPICIOUS_SCRIPT = r'''
import socket, sys, time
duty = float(sys.argv[1])
end = time.time() + float(sys.argv[2])
next_beacon = 0.0
while time.time() < end:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 0.1 * duty:
        pass
    time.sleep(0.1 * (1 - duty))
    if time.time() >= next_beacon:
        next_beacon = time.time() + 10
        s = socket.socket()
        s.settimeout(0.2)
        try:
            s.connect(("127.0.0.1", 4444))  # nothing listens here: refused at once
        except OSError:
            pass
        finally:
            s.close()
'''


@fault("suspicious_sim", "suspicious",
       "Harmless miner-like simulation: throttled windowless workers run from a temp-folder "
       "script with periodic localhost beacon attempts. No persistence, no external traffic.")
def suspicious_sim(ctx: Ctx) -> None:
    os.makedirs(WORK_DIR, exist_ok=True)
    script = os.path.join(WORK_DIR, f"svc_{os.urandom(4).hex()}.pyw")
    with open(script, "w", encoding="utf8") as f:
        f.write(SUSPICIOUS_SCRIPT)
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    target = max(1, round((0.3 + 0.4 * ctx.intensity) * (os.cpu_count() or 1)))
    duty = 0.6 + 0.3 * ctx.intensity
    lifetime = ctx.ramp + ctx.hold + 5
    procs: list[subprocess.Popen] = []
    try:
        while not ctx.done():
            want = max(1, math.ceil(target * ctx.progress()))
            while len(procs) < want:
                p = subprocess.Popen([exe, script, f"{duty:.2f}", f"{lifetime:.0f}"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=0x08000000)  # CREATE_NO_WINDOW
                procs.append(p)
                ctx.report(pid=p.pid, role="suspicious")
            ctx.sleep(0.5)
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        try:
            os.remove(script)
        except OSError:
            pass


# ------------------------------------------------------------- browser ------
# A local page whose Web Workers run hashing loops: the CPU pattern of in-browser cryptojacking,
# without any mining or network traffic. The page and worker are served by a tiny HTTP server
# bound to 127.0.0.1 inside this process. The browser runs as a separate instance with its own
# temporary profile, so cleanup can end exactly its process tree (never the user's own browser).
BROWSER_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>%(title)s</title></head>
<body style="font-family:sans-serif"><h3>%(title)s</h3><p id="s">starting...</p><script>
const q = new URLSearchParams(location.hash.slice(1));
const maxW = +q.get("w"), ramp = +q.get("ramp") * 1000, end = Date.now() + (+q.get("secs")) * 1000;
const duty = +q.get("duty"), t0 = Date.now(), ws = [];
function tick() {
  const now = Date.now();
  if (now >= end) { ws.forEach((w) => w.terminate()); ws.length = 0; s.textContent = "finished"; return; }
  const want = Math.max(1, Math.ceil(maxW * Math.min(1, (now - t0) / Math.max(ramp, 1))));
  while (ws.length < want) { const w = new Worker("worker.js"); w.postMessage(duty); ws.push(w); }
  s.textContent = ws.length + " workers";
  setTimeout(tick, 1000);
}
tick();
</script></body></html>"""
BROWSER_WORKER = """onmessage = (e) => {
  const duty = e.data; let h = 2166136261 >>> 0;
  function slice() {
    const stop = performance.now() + 100 * duty;
    while (performance.now() < stop) for (let i = 0; i < 5000; i++) h = Math.imul(h ^ i, 16777619) >>> 0;
    setTimeout(slice, 100 * (1 - duty));
  }
  slice();
};"""


def _find_browser() -> str | None:
    """Edge (present on every Windows 11 PC), else Chrome."""
    roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for root in filter(None, roots):
            path = os.path.join(root, rel)
            if os.path.exists(path):
                return path
    return None


def _browser_load(ctx: Ctx, title: str, workers: int, duty: float, background: bool) -> None:
    import http.server
    import socketserver
    exe = _find_browser()
    if exe is None:
        raise RuntimeError("no Edge or Chrome found")
    files = {"/": BROWSER_PAGE % {"title": title}, "/worker.js": BROWSER_WORKER}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = files.get(self.path.split("?")[0])
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript" if self.path.endswith(".js") else "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    profile = os.path.join(WORK_DIR, f"browser_{os.urandom(4).hex()}")
    os.makedirs(profile, exist_ok=True)
    url = (f"http://127.0.0.1:{port}/#w={workers}&duty={duty:.2f}&ramp={ctx.ramp:.0f}"
           f"&secs={ctx.ramp + ctx.hold:.0f}")
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7 if background else 1  # SW_SHOWMINNOACTIVE (minimised, no focus) / SW_SHOWNORMAL
    proc = subprocess.Popen([exe, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                             "--disable-extensions", "--disable-sync", "--new-window", url], startupinfo=si)
    ctx.report(pid=proc.pid, role="browser")
    try:
        while not ctx.done():
            ctx.sleep(0.5)
    finally:
        _kill_browser_instance(proc.pid, profile)
        srv.shutdown()
        srv.server_close()
        for _ in range(10):
            shutil.rmtree(profile, ignore_errors=True)
            if not os.path.exists(profile):
                break
            time.sleep(1)


def _kill_browser_instance(pid: int, profile: str, passes: int = 5) -> None:
    """End every process of our browser instance: the launched tree plus anything whose command
    line names our temporary profile (crash reporters and late helpers), until none is left."""
    for _ in range(passes):
        tree = []
        try:
            root = psutil.Process(pid)
            tree = root.children(recursive=True) + [root]
        except psutil.Error:
            pass
        for p in psutil.process_iter(["cmdline"]):
            try:
                if any(profile in a for a in (p.info["cmdline"] or [])) and p not in tree:
                    tree.append(p)
            except psutil.Error:
                pass
        if not tree:
            return
        for p in tree:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(tree, timeout=5)


@fault("browser_miner_sim", "suspicious",
       "Harmless cryptojacking-like simulation: a local page in a minimised browser window runs "
       "hashing loops in Web Workers while the user is in another app. No mining, localhost only.")
def browser_miner_sim(ctx: Ctx) -> None:
    n = os.cpu_count() or 1
    _browser_load(ctx, "Background page", max(1, round((0.3 + 0.4 * ctx.intensity) * n)),
                  0.6 + 0.3 * ctx.intensity, background=True)


@fault("browser_heavy", "normal_heavy",
       "Legitimate heavy web app: the same kind of Web Worker load as browser_miner_sim, but in the "
       "foreground browser window the user is looking at. Expected to be slow but NOT a fault.")
def browser_heavy(ctx: Ctx) -> None:
    n = os.cpu_count() or 1
    _browser_load(ctx, "Photo editor (simulated)", max(1, round((0.4 + 0.5 * ctx.intensity) * n)),
                  0.9, background=False)


# ------------------------------------------------------------- network ------
# Network faults need a lab PEER (injector/peer.py) on another machine of the lab: it receives the
# uploads and is the scan target. Nothing is sent to anyone else:
#   * uploads go to the peer's receiver,
#   * the scan probes the peer's ports and unused addresses of the peer's own /24 lab subnet,
#   * the flood is sent BY the peer AT this machine, only on a private home LAN (never in a cloud).
# The runner passes the peer with --peer (environment variable WINSIGHT_PEER).
PEER_SINK, PEER_CONTROL = 9500, 9501
SCAN_PORTS = (21, 22, 23, 25, 80, 135, 139, 443, 445, 1433, 3306, 3389, 5900, 8080)

UPLOAD_SCRIPT = r"""
import os, socket, sys, time
host, port = sys.argv[1], int(sys.argv[2])
rate1, ramp, end = float(sys.argv[3]), float(sys.argv[4]), time.time() + float(sys.argv[5])
buf = os.urandom(64 * 1024)
t0 = time.time()
while time.time() < end:
    try:
        s = socket.create_connection((host, port), timeout=5)
    except OSError:
        time.sleep(2)
        continue
    stop_at = min(end, time.time() + 30)  # a new connection every 30 s, like a bot checking in
    next_t = time.time()
    try:
        while time.time() < stop_at:
            rate = max(64 * 1024, rate1 * min(1.0, (time.time() - t0) / max(ramp, 1)))
            s.sendall(buf)
            next_t += len(buf) / rate
            d = next_t - time.time()
            if d > 0:
                time.sleep(d)
    except OSError:
        pass
    finally:
        s.close()
"""

SCAN_SCRIPT = r"""
import ipaddress, random, socket, sys, time
peer, ports = sys.argv[1], [int(p) for p in sys.argv[2].split(",")]
rate1, ramp, end = float(sys.argv[3]), float(sys.argv[4]), time.time() + float(sys.argv[5])
net = ipaddress.ip_network(peer + "/24", strict=False)
hosts = [str(h) for h in net.hosts()]
open_socks, t0 = [], time.time()
while time.time() < end:
    rate = max(2.0, rate1 * min(1.0, (time.time() - t0) / max(ramp, 1)))
    for _ in range(max(1, int(rate / 10))):
        # half of the probes sweep the peer's ports, half try other addresses of its subnet
        ip = peer if random.random() < 0.5 else random.choice(hosts)
        s = socket.socket()
        s.setblocking(False)
        try:
            s.connect_ex((ip, random.choice(ports) if ip != peer else random.randint(1, 9000)))
        except OSError:
            pass
        open_socks.append((time.time(), s))
    now = time.time()
    while open_socks and (now - open_socks[0][0] > 3 or len(open_socks) > 400):
        open_socks.pop(0)[1].close()  # give up after 3 s, like a scanner
    time.sleep(0.1)
for _, s in open_socks:
    s.close()
"""


def peer_address() -> str:
    peer = os.environ.get("WINSIGHT_PEER", "").strip()
    if not peer:
        raise RuntimeError("network faults need a lab peer: run injector/peer.py on another lab machine "
                           "and pass --peer ADDRESS")
    ipaddress.ip_address(peer)  # an address, not a host name (no lookups to anyone else)
    return peer


def _hidden_script(ctx: Ctx, code: str, args: list[str]) -> subprocess.Popen:
    """Run `code` from a temp-folder script under a random service-like name, windowless (as malware does)."""
    os.makedirs(WORK_DIR, exist_ok=True)
    script = os.path.join(WORK_DIR, f"svc_{os.urandom(4).hex()}.pyw")
    with open(script, "w", encoding="utf8") as f:
        f.write(code)
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    p = subprocess.Popen([exe, script, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x08000000)  # CREATE_NO_WINDOW
    ctx.report(pid=p.pid, role="suspicious")
    return p


def _wait_and_clean(ctx: Ctx, procs: list[subprocess.Popen]) -> None:
    try:
        while not ctx.done():
            ctx.sleep(0.5)
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        for f in os.listdir(WORK_DIR) if os.path.isdir(WORK_DIR) else []:
            if f.startswith("svc_") and f.endswith(".pyw"):
                try:
                    os.remove(os.path.join(WORK_DIR, f))
                except OSError:
                    pass


@fault("bot_upload", "suspicious_upload",
       "Harmless data-theft imitation: a hidden program run from a temp folder keeps sending random data "
       "(0.6-3 MB/s by intensity, new connection every 30 s) to the lab peer's receiver.")
def bot_upload(ctx: Ctx) -> None:
    peer = peer_address()
    rate = (0.6 + 2.4 * ctx.intensity) * MB
    p = _hidden_script(ctx, UPLOAD_SCRIPT, [peer, str(PEER_SINK), f"{rate:.0f}", f"{ctx.ramp:.0f}",
                                            f"{ctx.ramp + ctx.hold + 5:.0f}"])
    ctx.report(rate_mb_s=round(rate / MB, 2))
    _wait_and_clean(ctx, [p])


@fault("bulk_upload", "normal_heavy",
       "Legitimate upload (like OneDrive or a photo backup): the injector itself reads a local file and "
       "uploads it to the lab peer in 'files' of 20-120 MB with short pauses, 2-8 MB/s. NOT a fault.")
def bulk_upload(ctx: Ctx) -> None:
    peer = peer_address()
    rate1 = (2 + 6 * ctx.intensity) * MB
    os.makedirs(WORK_DIR, exist_ok=True)
    src = os.path.join(WORK_DIR, f"upload_{os.getpid()}.bin")
    with open(src, "wb") as f:  # the "photos" being backed up
        for _ in range(64):
            f.write(os.urandom(MB))
    rnd = random.Random(os.getpid())
    files = 0
    try:
        while not ctx.done():
            size = rnd.randint(20, 120) * MB
            try:
                s = socket_connect(peer, PEER_SINK)
            except OSError:
                ctx.sleep(2)
                continue
            sent, next_t = 0, time.monotonic()
            with s, open(src, "rb") as f:
                while sent < size and not ctx.done():
                    chunk = f.read(256 * 1024)
                    if not chunk:
                        f.seek(0)
                        continue
                    try:
                        s.sendall(chunk)
                    except OSError:
                        break
                    sent += len(chunk)
                    rate = max(256 * 1024, rate1 * ctx.progress())
                    next_t += len(chunk) / rate
                    d = next_t - time.monotonic()
                    if d > 0:
                        ctx.sleep(d)
            files += 1
            ctx.sleep(rnd.uniform(2, 10))  # next file
    finally:
        ctx.report(files=files)
        try:
            os.remove(src)
        except OSError:
            pass


def socket_connect(host: str, port: int):
    import socket
    return socket.create_connection((host, port), timeout=5)


@fault("scan_sim", "network_scan",
       "Harmless worm/scanner imitation: a hidden program from a temp folder tries 5-50 connections per second "
       "(by intensity) to the lab peer's ports and to unused addresses of the lab subnet, giving up after 3 s.")
def scan_sim(ctx: Ctx) -> None:
    peer = peer_address()
    rate = 5 + 45 * ctx.intensity
    p = _hidden_script(ctx, SCAN_SCRIPT, [peer, ",".join(map(str, SCAN_PORTS)), f"{rate:.0f}",
                                          f"{ctx.ramp:.0f}", f"{ctx.ramp + ctx.hold + 5:.0f}"])
    ctx.report(attempts_per_s=round(rate))
    _wait_and_clean(ctx, [p])


@fault("packet_flood", "network_flood",
       "Packet flood AT this PC: the lab peer (started with --allow-flood) sends small UDP packets to a closed "
       "port here, ramping to 3,000-40,000 per second. Home LAN only: refused on cloud VMs.")
def packet_flood(ctx: Ctx) -> None:
    import json
    import socket
    from .peer import on_cloud_vm
    peer = peer_address()
    if on_cloud_vm():
        raise RuntimeError("packet_flood is not allowed on a cloud VM (provider policy); use a home LAN")
    pps = 3000 + 37000 * ctx.intensity
    with socket.create_connection((peer, PEER_CONTROL), timeout=10) as s:
        s.sendall((json.dumps({"pps": pps, "ramp": ctx.ramp, "hold": ctx.hold}) + "\n").encode())
        answer = json.loads(s.makefile().readline() or "{}")
        ctx.report(pps=round(pps), peer_answer=answer.get("detail"))
        if not answer.get("ok"):
            raise RuntimeError(f"peer refused the flood: {answer.get('detail')}")
        while not ctx.done():  # the flood runs while this connection stays open
            ctx.sleep(0.5)


# ----------------------------------------------------------------- none -----
@fault("none", "normal",
       "No fault: a labeled normal-operation session (negative examples).")
def none(ctx: Ctx) -> None:
    while not ctx.done():
        ctx.sleep(1.0)


# --------------------------------------------------------------- entry ------
def fault_entry(name: str, ramp: float, hold: float, intensity: float, stop, queue) -> None:
    """Target of the fault child process."""
    ctx = Ctx(stop=stop, ramp=ramp, hold=hold, intensity=intensity, queue=queue)
    ctx.report(pid=os.getpid(), role="main")
    REGISTRY[name].fn(ctx)


def cleanup_work_dir() -> int:
    if not os.path.isdir(WORK_DIR):
        return 0
    n = len(os.listdir(WORK_DIR))
    shutil.rmtree(WORK_DIR, ignore_errors=True)
    return n
