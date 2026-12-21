"""Network telemetry: protocol counters, network-card packets and connections per program.

Two tables, every `network_interval` seconds (default 2 s, about 3 ms of work, no admin rights):

  network    one row: TCP/UDP counters (failed and reset connections, retransmissions, datagrams
             to closed ports), packets per second on the network cards, the share of CPU time
             Windows spends in interrupts and DPCs (network drivers run there), and connection
             counts summed over all programs.
  net_procs  the programs with the most remote addresses / half-open connections / connections.

Privacy: remote addresses are held in memory for one minute only, to COUNT how many different
addresses a program talks to. They are never stored or sent; only the counts are.
"""
import ipaddress
import time

import psutil
import win32pdh

PDH_SINGLE = {
    "tcp4_est": r"\TCPv4\Connections Established", "tcp6_est": r"\TCPv6\Connections Established",
    "tcp4_fail": r"\TCPv4\Connection Failures", "tcp6_fail": r"\TCPv6\Connection Failures",
    "tcp4_reset": r"\TCPv4\Connections Reset", "tcp6_reset": r"\TCPv6\Connections Reset",
    "tcp4_active": r"\TCPv4\Connections Active", "tcp6_active": r"\TCPv6\Connections Active",
    "tcp4_retx": r"\TCPv4\Segments Retransmitted/sec", "tcp6_retx": r"\TCPv6\Segments Retransmitted/sec",
    "tcp4_seg": r"\TCPv4\Segments/sec", "tcp6_seg": r"\TCPv6\Segments/sec",
    "udp4_rx": r"\UDPv4\Datagrams Received/sec", "udp6_rx": r"\UDPv6\Datagrams Received/sec",
    "udp4_noport": r"\UDPv4\Datagrams No Port/sec", "udp6_noport": r"\UDPv6\Datagrams No Port/sec",
    "intr_pct": r"\Processor(_Total)\% Interrupt Time", "dpc_pct": r"\Processor(_Total)\% DPC Time",
}
# Summed over all network cards.
PDH_NIC = {
    "nic_rx_pps": r"\Network Interface(*)\Packets Received/sec",
    "nic_tx_pps": r"\Network Interface(*)\Packets Sent/sec",
    "nic_discard": r"\Network Interface(*)\Packets Received Discarded",
    "nic_err": r"\Network Interface(*)\Packets Received Errors",
}
# Running totals since boot: the collector turns them into per-second rates.
CUMULATIVE = ("tcp4_fail", "tcp6_fail", "tcp4_reset", "tcp6_reset", "tcp4_active", "tcp6_active",
              "nic_discard", "nic_err")
SEEN_S = 60       # distinct remote addresses per program are counted over this many seconds
TOP_PROCS = 8


def is_remote(ip: str) -> bool:
    """A real peer: not loopback, unspecified or link-local (those never leave the PC)."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return not (a.is_loopback or a.is_unspecified or a.is_link_local or a.is_multicast)


class NetworkCollector:
    def __init__(self):
        self._query = win32pdh.OpenQuery()
        self._h: dict[str, int] = {}
        for key, path in {**PDH_SINGLE, **PDH_NIC}.items():
            try:
                self._h[key] = win32pdh.AddEnglishCounter(self._query, path)
            except Exception:  # counter set missing (e.g. IPv6 disabled): value stays None
                pass
        win32pdh.CollectQueryData(self._query)
        self._prev: dict[str, float] = {}
        self._prev_t = time.time()
        self._seen: dict[int, dict[str, float]] = {}   # pid -> remote ip -> last seen (memory only)
        self._names: dict[int, tuple[float | None, str]] = {}
        self.sample()  # prime the running totals

    # ------------------------------------------------------------------ PDH --
    def _counters(self) -> dict[str, float | None]:
        win32pdh.CollectQueryData(self._query)
        out: dict[str, float | None] = {}
        for key in {**PDH_SINGLE, **PDH_NIC}:
            h = self._h.get(key)
            try:
                if h is None:
                    out[key] = None
                elif key in PDH_NIC:
                    vals = win32pdh.GetFormattedCounterArray(h, win32pdh.PDH_FMT_DOUBLE | win32pdh.PDH_FMT_NOCAP100)
                    out[key] = float(sum(vals.values())) if vals else 0.0
                else:
                    out[key] = win32pdh.GetFormattedCounterValue(h, win32pdh.PDH_FMT_DOUBLE)[1]
            except Exception:
                out[key] = None
        return out

    def _name(self, pid: int) -> str:
        cached = self._names.get(pid)
        if cached is not None:
            return cached[1]
        try:
            name = psutil.Process(pid).name()
        except psutil.Error:
            name = "?"
        self._names[pid] = (time.time(), name)
        return name

    # --------------------------------------------------------------- sample --
    def sample(self) -> dict[str, list[dict]]:
        now = time.time()
        dt = max(now - self._prev_t, 1e-3)
        c = self._counters()

        def rate(*keys):
            total, ok = 0.0, False
            for k in keys:
                cur, prev = c.get(k), self._prev.get(k)
                if cur is not None and prev is not None:
                    total += max(cur - prev, 0.0) / dt
                    ok = True
            return total if ok else None

        def add(*keys):
            vals = [c[k] for k in keys if c.get(k) is not None]
            return float(sum(vals)) if vals else None

        procs: dict[int, dict] = {}
        all_remote: set[str] = set()
        n_conns = n_syn = 0
        try:
            conns = psutil.net_connections("inet")
        except (psutil.Error, OSError):
            conns = []
        for cn in conns:
            if not cn.pid:  # TIME_WAIT / closed sockets have no owner
                continue
            n_conns += 1
            p = procs.setdefault(cn.pid, {"n_conn": 0, "n_est": 0, "n_syn": 0, "ips": set()})
            p["n_conn"] += 1
            if cn.status == psutil.CONN_ESTABLISHED:
                p["n_est"] += 1
            elif cn.status == psutil.CONN_SYN_SENT:
                p["n_syn"] += 1
                n_syn += 1
            if cn.raddr and is_remote(cn.raddr.ip):
                p["ips"].add(cn.raddr.ip)
                all_remote.add(cn.raddr.ip)

        # Distinct remote addresses per program over the last minute (scans touch many briefly).
        for pid, p in procs.items():
            seen = self._seen.setdefault(pid, {})
            for ip in p["ips"]:
                seen[ip] = now
        for pid in list(self._seen):
            seen = {ip: t for ip, t in self._seen[pid].items() if now - t <= SEEN_S}
            if seen:
                self._seen[pid] = seen
            else:
                del self._seen[pid]
                self._names.pop(pid, None)
        ips_60 = {pid: len(s) for pid, s in self._seen.items()}

        rows = []
        pids = set(procs) | set(ips_60)
        ranked = sorted(pids, key=lambda pid: (ips_60.get(pid, 0), procs.get(pid, {}).get("n_syn", 0),
                                               procs.get(pid, {}).get("n_conn", 0)), reverse=True)
        for pid in ranked[:TOP_PROCS]:
            p = procs.get(pid, {"n_conn": 0, "n_est": 0, "n_syn": 0, "ips": set()})
            rows.append({"ts": now, "pid": pid, "name": self._name(pid), "n_conn": p["n_conn"],
                         "n_est": p["n_est"], "n_syn": p["n_syn"], "n_remote_ips": len(p["ips"]),
                         "remote_ips_60s": ips_60.get(pid, 0)})

        row = {
            "ts": now,
            "tcp_est": add("tcp4_est", "tcp6_est"),
            "tcp_fail_ps": rate("tcp4_fail", "tcp6_fail"),
            "tcp_reset_ps": rate("tcp4_reset", "tcp6_reset"),
            "tcp_open_ps": rate("tcp4_active", "tcp6_active"),
            "tcp_retx_ps": add("tcp4_retx", "tcp6_retx"),
            "tcp_seg_ps": add("tcp4_seg", "tcp6_seg"),
            "udp_rx_ps": add("udp4_rx", "udp6_rx"),
            "udp_noport_ps": add("udp4_noport", "udp6_noport"),
            "nic_rx_pps": c.get("nic_rx_pps"), "nic_tx_pps": c.get("nic_tx_pps"),
            "nic_drop_ps": rate("nic_discard", "nic_err"),
            "intr_pct": c.get("intr_pct"), "dpc_pct": c.get("dpc_pct"),
            "n_conns": n_conns, "n_syn_sent": n_syn, "n_remote_ips": len(all_remote),
            "top_remote_ips_60s": max(ips_60.values(), default=0),
            "top_syn": max((p["n_syn"] for p in procs.values()), default=0),
        }
        self._prev = {k: c[k] for k in CUMULATIVE if c.get(k) is not None}
        self._prev_t = now
        return {"network": [row], "net_procs": rows}

    def close(self) -> None:
        win32pdh.CloseQuery(self._query)
