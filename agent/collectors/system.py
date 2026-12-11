"""System-wide performance counters (CPU, memory, disk, network)."""
import os
import time

import psutil
import win32api
import win32gui
import win32process

from .pdh import PdhQuery

MB = 1024 ** 2
GB = 1024 ** 3

PDH_COUNTERS = {
    "cpu_perf_pct": r"\Processor Information(_Total)\% Processor Performance",
    "proc_queue_len": r"\System\Processor Queue Length",
    "ctx_switches_ps": r"\System\Context Switches/sec",
    "interrupts_ps": r"\Processor(_Total)\Interrupts/sec",
    "committed_bytes": r"\Memory\Committed Bytes",
    "commit_limit_bytes": r"\Memory\Commit Limit",
    "pages_ps": r"\Memory\Pages/sec",
    "page_faults_ps": r"\Memory\Page Faults/sec",
    "disk_idle_pct": r"\PhysicalDisk(_Total)\% Idle Time",
    "disk_queue_len": r"\PhysicalDisk(_Total)\Current Disk Queue Length",
    "disk_sec_per_transfer": r"\PhysicalDisk(_Total)\Avg. Disk sec/Transfer",
}


class SystemCollector:
    table = "system"

    def __init__(self):
        self._pdh = PdhQuery(PDH_COUNTERS)
        self._sys_drive = os.environ.get("SystemDrive", "C:") + "\\"
        self._self = psutil.Process()
        self._ncpu = psutil.cpu_count() or 1
        psutil.cpu_percent(None)
        self._self.cpu_percent(None)
        self._prev_t = time.time()
        self._prev_disk = psutil.disk_io_counters()
        self._prev_net = psutil.net_io_counters()

    def sample(self) -> dict[str, list[dict]]:
        now = time.time()
        dt = max(now - self._prev_t, 1e-3)
        pdh = self._pdh.sample()
        vm = psutil.virtual_memory()
        disk = psutil.disk_io_counters()
        net = psutil.net_io_counters()
        pd, pn = self._prev_disk, self._prev_net

        def rate(cur, prev):
            return max(cur - prev, 0) / dt

        def scaled(key, factor):
            v = pdh.get(key)
            return None if v is None else v * factor

        row = {
            "ts": now,
            "cpu_pct": psutil.cpu_percent(None),
            "cpu_perf_pct": pdh["cpu_perf_pct"],
            "proc_queue_len": pdh["proc_queue_len"],
            "ctx_switches_ps": pdh["ctx_switches_ps"],
            "interrupts_ps": pdh["interrupts_ps"],
            "mem_pct": vm.percent,
            "mem_avail_mb": vm.available / MB,
            "mem_committed_mb": scaled("committed_bytes", 1 / MB),
            "mem_commit_limit_mb": scaled("commit_limit_bytes", 1 / MB),
            "pages_ps": pdh["pages_ps"],
            "page_faults_ps": pdh["page_faults_ps"],
            "swap_pct": psutil.swap_memory().percent,
            "disk_read_bps": rate(disk.read_bytes, pd.read_bytes),
            "disk_write_bps": rate(disk.write_bytes, pd.write_bytes),
            "disk_read_iops": rate(disk.read_count, pd.read_count),
            "disk_write_iops": rate(disk.write_count, pd.write_count),
            "disk_busy_pct": None if pdh["disk_idle_pct"] is None else max(0.0, 100.0 - pdh["disk_idle_pct"]),
            "disk_queue_len": pdh["disk_queue_len"],
            "disk_sec_per_transfer": pdh["disk_sec_per_transfer"],
            "disk_free_gb": psutil.disk_usage(self._sys_drive).free / GB,
            "net_sent_bps": rate(net.bytes_sent, pn.bytes_sent),
            "net_recv_bps": rate(net.bytes_recv, pn.bytes_recv),
            # User context: which process owns the foreground window, and how long since input.
            "fg_pid": _foreground_pid(),
            "user_idle_s": _user_idle_seconds(),
            # Agent overhead, reported as share of the whole machine.
            "agent_cpu_pct": self._self.cpu_percent(None) / self._ncpu,
            "agent_rss_mb": self._self.memory_info().rss / MB,
        }
        self._prev_t, self._prev_disk, self._prev_net = now, disk, net
        return {self.table: [row]}

    def close(self) -> None:
        self._pdh.close()


def _foreground_pid() -> int | None:
    try:
        hwnd = win32gui.GetForegroundWindow()
        return win32process.GetWindowThreadProcessId(hwnd)[1] if hwnd else None
    except Exception:
        return None


def _user_idle_seconds() -> float | None:
    try:
        idle_ms = (win32api.GetTickCount() - win32api.GetLastInputInfo()) & 0xFFFFFFFF
        return idle_ms / 1000.0
    except Exception:
        return None
