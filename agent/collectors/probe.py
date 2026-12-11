"""Responsiveness probe.

Times small, fixed tasks that a user would notice slowing down. Probe latency
is the project's ground truth for "degradation": the ML label is derived from
it (see docs/DESIGN.md), so the model is not just re-learning CPU/memory
thresholds that are also its input features.
"""
import hashlib
import os
import subprocess
import tempfile
import time

CREATE_NO_WINDOW = 0x08000000


class ResponsivenessProbe:
    table = "probe"

    def __init__(self, spawn_every: int = 5, resume_every: int = 15, resume_mb: int = 48):
        self._buf = os.urandom(1 << 20)  # 1 MiB
        self._io_block = os.urandom(256 * 1024)
        self._path = os.path.join(tempfile.gettempdir(), f"winperf_probe_{os.getpid()}.bin")
        self._spawn_every = max(1, spawn_every)
        self._resume_every = max(1, resume_every)
        self._n = 0
        # "Dormant app" buffer: touched only every resume_every samples (~30 s).
        # Content is partly random so it behaves like real application memory
        # (neither all-zero pages nor trivially compressible).
        page = 4096
        n_pages = resume_mb * 1024 * 1024 // page
        self._dormant = bytearray(os.urandom(512) + b"\x00" * (page - 512)) * n_pages
        self._dormant_pages = n_pages

    def sample(self) -> dict[str, list[dict]]:
        self._n += 1
        row = {
            "ts": time.time(),
            "compute_ms": self._compute(),
            "io_ms": self._io(),
            "alloc_ms": self._alloc(),
            "spawn_ms": self._spawn() if self._n % self._spawn_every == 0 else None,
            "resume_ms": self._resume() if self._n % self._resume_every == 0 else None,
        }
        return {self.table: [row]}

    def _resume(self) -> float:
        """Time to touch memory that has been idle for ~30 s.

        Under memory pressure Windows trims idle working sets (compresses or pages
        them out), so this is what switching back to a background app feels like.
        """
        t = time.perf_counter()
        d = self._dormant
        total = 0
        for off in range(0, len(d), 4096):
            total += d[off]
        d[0] = total & 0xFF
        return (time.perf_counter() - t) * 1000

    def _compute(self) -> float:
        t = time.perf_counter()
        for _ in range(8):  # ~8 MiB of SHA-256; hashlib releases the GIL
            hashlib.sha256(self._buf).digest()
        return (time.perf_counter() - t) * 1000

    def _io(self) -> float | None:
        t = time.perf_counter()
        try:
            with open(self._path, "wb") as f:
                f.write(self._io_block)
                f.flush()
                os.fsync(f.fileno())
            with open(self._path, "rb") as f:
                f.read()
        except OSError:
            return None
        return (time.perf_counter() - t) * 1000

    @staticmethod
    def _alloc() -> float:
        t = time.perf_counter()
        size = 32 * 1024 * 1024
        b = bytearray(size)
        b[::4096] = b"\x01" * len(range(0, size, 4096))  # touch every page
        del b
        return (time.perf_counter() - t) * 1000

    @staticmethod
    def _spawn() -> float | None:
        t = time.perf_counter()
        try:
            subprocess.run(["cmd.exe", "/c", "exit"], creationflags=CREATE_NO_WINDOW,
                           timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return (time.perf_counter() - t) * 1000

    def close(self) -> None:
        try:
            os.remove(self._path)
        except OSError:
            pass
