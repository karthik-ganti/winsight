"""Fault implementations for the injection lab.

Every fault runs in its own child process and follows the same shape:
  * ramp  - intensity grows linearly from 0 to the target over `ramp` seconds,
            so there are precursor patterns for the predictor to learn;
  * hold  - stays at the target for `hold` seconds;
  * stop  - releases every resource it took (also on Ctrl+C / timeout).

All faults are bounded by safety limits (memory floor, file-size caps,
temporary-directory only) so they cannot damage the machine.
"""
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
MEMORY_FLOOR_MB = 400  # never push available RAM below this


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
       "Background process(es) stuck in a busy loop; workers added gradually up to intensity x logical CPUs.")
def cpu_hog(ctx: Ctx) -> None:
    target = max(1, round(ctx.intensity * (os.cpu_count() or 1)))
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
@fault("memory_leak", "memory_leak",
       "Allocates and touches memory steadily until RAM use reaches 80-97% (by intensity), then holds it.")
def memory_leak(ctx: Ctx) -> None:
    vm = psutil.virtual_memory()
    target_pct = 80 + 17 * ctx.intensity
    need = max(target_pct / 100 * vm.total - (vm.total - vm.available), 512 * MB)
    chunk = 32 * MB
    pages = len(range(0, chunk, 4096))
    chunks: list[bytearray] = []
    ctx.report(target_pct=round(target_pct, 1), planned_mb=round(need / MB))
    rr = 0
    while not ctx.done():
        desired = need * ctx.progress()
        while (len(chunks) * chunk < desired
               and psutil.virtual_memory().available > MEMORY_FLOOR_MB * MB
               and not ctx.stop.is_set()):
            b = bytearray(chunk)
            b[::4096] = b"\x01" * pages  # touch every page so it is really committed
            chunks.append(b)
        # Keep a rolling subset "hot" so the leaked memory stays resident,
        # pushing other processes' pages out (the real symptom of a leak).
        for _ in range(min(8, len(chunks))):
            c = chunks[rr % len(chunks)]
            c[::4096] = b"\x02" * pages
            rr += 1
        ctx.sleep(0.5)
    ctx.report(allocated_mb=len(chunks) * 32)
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
