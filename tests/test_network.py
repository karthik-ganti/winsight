"""Network watch (Level A) and the lab network faults' safety rules (Level B)."""
import sqlite3
import time

import numpy as np
import pandas as pd

from agent import attribution
from agent.live import Engine, LiveBuffer, summary_text
from injector import peer
from ml import dataset as ds
from ml import netwatch as nw

MB = 1024 ** 2


def timeline(n=180, **cols) -> pd.DataFrame:
    base = {"net_sent_bps": 20_000.0, "net_recv_bps": 60_000.0, "top_remote_ips_60s": 4.0, "tcp_fail_ps": 0.0,
            "top_syn": 0.0, "nic_rx_pps": 80.0, "nic_tx_pps": 60.0, "udp_noport_ps": 0.0, "intr_pct": 0.5, "dpc_pct": 0.3,
            "user_idle_s": 5.0}
    base.update(cols)
    return pd.DataFrame({k: np.full(n, float(v)) for k, v in base.items()}, index=np.arange(n))


def test_quiet_pc_raises_nothing():
    d = nw.detect(timeline())
    assert not d[list(nw.KINDS)].any().any()


def test_missing_network_data_raises_nothing():
    """Recordings from agents before 0.8 have no network table (NaN): no flag, no crash."""
    tl = pd.DataFrame({"net_sent_bps": np.full(120, 5 * MB), "net_recv_bps": np.zeros(120)})
    d = nw.detect(tl)
    assert d.upload.iloc[-1] and not d.scan.any() and not d.flood.any()


def test_upload_scan_flood_detected_with_reasons():
    up = nw.detect(timeline(net_sent_bps=3 * MB, net_recv_bps=50_000, user_idle_s=600)).iloc[-1]
    assert nw.kinds(up) == ["upload"]
    assert "3.1 MB/s" in nw.reasons(up)[0] and "nobody was using the PC" in nw.reasons(up)[0]

    # a video call sends a lot but receives as much: not an upload
    assert not nw.detect(timeline(net_sent_bps=1.5 * MB, net_recv_bps=2 * MB)).upload.iloc[-1]

    scan = nw.detect(timeline(top_remote_ips_60s=120, tcp_fail_ps=6)).iloc[-1]
    assert nw.kinds(scan) == ["scan"] and "120 different addresses" in nw.reasons(scan)[0]
    # a browser contacting many sites whose connections succeed is not a scan
    assert not nw.detect(timeline(top_remote_ips_60s=60)).scan.iloc[-1]
    # a fast port sweep of one host: many failures alone
    assert nw.detect(timeline(tcp_fail_ps=40)).scan.iloc[-1]

    fl = nw.detect(timeline(nic_rx_pps=25_000, net_recv_bps=25_000 * 120, intr_pct=9, dpc_pct=11)).iloc[-1]
    assert nw.kinds(fl) == ["flood"] and "20% of the CPU" in nw.reasons(fl)[0]
    # a big download has as many packets but full-size ones: not a flood
    assert not nw.detect(timeline(nic_rx_pps=8_000, net_recv_bps=8_000 * 1400)).flood.iloc[-1]
    # a fast upload brings back thousands of tiny acknowledgements (19,500/s in the lab): not a flood
    assert not nw.detect(timeline(nic_rx_pps=19_500, nic_tx_pps=12_000, net_recv_bps=19_500 * 60,
                                  net_sent_bps=6.8 * MB)).flood.iloc[-1]


def talkers_frames():
    now = 1000.0
    net = pd.DataFrame([
        {"ts": now, "pid": 10, "name": "backup.exe", "n_conn": 2, "n_est": 2, "n_syn": 0, "n_remote_ips": 1, "remote_ips_60s": 1},
        {"ts": now, "pid": 20, "name": "svc_ab12.pyw", "n_conn": 40, "n_est": 0, "n_syn": 35, "n_remote_ips": 90, "remote_ips_60s": 140},
        {"ts": now, "pid": 30, "name": "nvcontainer.exe", "n_conn": 1, "n_est": 0, "n_syn": 0, "n_remote_ips": 0, "remote_ips_60s": 0},
    ])
    procs = pd.DataFrame([
        {"ts": now, "pid": 10, "name": "backup.exe", "other_bps": 4 * MB, "cpu_pct": 3.0, "create_time": 5.0,
         "private_mb": 80.0, "read_bps": 0.0, "write_bps": 0.0},
        {"ts": now, "pid": 20, "name": "pythonw.exe", "other_bps": 20_000.0, "cpu_pct": 1.0, "create_time": 900.0,
         "private_mb": 15.0, "read_bps": 0.0, "write_bps": 0.0},
        {"ts": now, "pid": 30, "name": "nvcontainer.exe", "other_bps": 9 * MB, "cpu_pct": 0.5, "create_time": 1.0,
         "private_mb": 30.0, "read_bps": 0.0, "write_bps": 0.0},
    ])
    return procs, net


def test_talkers_ignore_programs_without_remote_peers():
    procs, net = talkers_frames()
    t = nw.talkers(procs, net)
    assert [x["name"] for x in t] == ["backup.exe", "svc_ab12.pyw"]  # driver "other I/O" is not traffic
    assert nw.lead_talker(t, "scan")["pid"] == 20
    assert nw.lead_talker(t, "flood") is None  # packets come from another machine
    at = attribution.attribute("network", procs, own_pid=1, net_pids={10, 20})
    assert at["consumers"] == [] and at["text"] == "Heavy network use (Windows does not report which program)"


def test_upload_lists_candidates_instead_of_naming_one():
    """Windows' per-program 'other I/O' misses socket traffic (lab: 0.8 KB/s for a 2.5 MB/s upload)
    and counts device I/O: an upload never names (and offers to end) one program."""
    procs, net = talkers_frames()
    t = nw.talkers(procs, net)
    assert nw.lead_talker(t, "upload") is None
    assert nw.lead_talker(t, "scan")["pid"] == 20  # scans come from the connection table
    assert nw.upload_candidates(t) == ["backup.exe"]  # held a connection; pid 20 only half-open
    own = [dict(t[0], name="WinSightAgent.exe")]
    assert nw.upload_candidates(own) == [] and nw.lead_talker(own, "scan") is None
    inc = {"kind": "network", "cause": "suspicious_upload", "confidence": 0.95, "uncertain": False,
           "net_reasons": ["the PC sent 2.5 MB/s out for the last minute"],
           "evidence": {"network": {"candidates": ["pythonw.exe", "OneDrive.exe"]}}}
    assert summary_text(inc).endswith("Programs connected to other computers, most likely first: pythonw.exe, "
                                      "OneDrive.exe (Windows does not report which one sent the data).")


def test_network_incident_opens_without_slowdown(tmp_path):
    procs, net = talkers_frames()
    eng = Engine(tmp_path, LiveBuffer())
    talk = nw.talkers(procs, net)
    row = nw.detect(timeline(top_remote_ips_60s=140, tcp_fail_ps=6, top_syn=35)).iloc[-1]

    def assessment():
        return {"ts": time.time(), "risk": 0.05, "early_alarm": False, "slow": False, "exhausted": False, "state": "warning",
                "cause": "network_scan", "confidence": 0.9, "uncertain": False, "cause_probs": {},
                "net_alarm": True, "net_kinds": nw.kinds(row), "net_reasons": nw.reasons(row),
                "net": {"remote_ips": 140.0, "fail_ps": 6.0}, "net_talkers": talk, "resource": "network",
                "_procs": procs, "evidence": {"top_process": {"pid": 20, "name": "pythonw.exe",
                                                              "remote_ips_60s": 140, "half_open": 35}}}
    inc, changed = eng.update_incident(assessment())
    assert inc is None and not changed  # one evaluation is not enough (persistence 2)
    inc, changed = eng.update_incident(assessment())
    assert changed and inc["kind"] == "network"
    assert inc["summary"].startswith("Unusual network activity: one program contacted 140 different addresses")
    assert "Likely cause: network scan (90% confidence). Program: pythonw.exe." in inc["summary"]
    assert "140 addresses in one minute" in inc["recommendations"][0]


def test_upload_alarm_needs_a_minute_of_agreement(tmp_path):
    """Backups look like a suspicious upload for a few evaluations; a real one stays suspicious."""
    eng = Engine(tmp_path, LiveBuffer())
    for _ in range(11):
        assert eng.net_alarm(["upload"], "suspicious_upload") == (False, False)
    assert eng.net_alarm(["upload"], "normal_heavy") == (False, False)  # streak broken
    for _ in range(11):
        eng.net_alarm(["upload"], "suspicious_upload")
    assert eng.net_alarm(["upload"], "suspicious_upload") == (True, True)
    assert eng.net_alarm(["scan"], "normal") == (True, False)  # scans alarm at once


def test_upload_needs_the_model_to_agree():
    """Backups upload too: the summary of a rule-only network incident never claims a cause."""
    inc = {"kind": "network", "cause": "normal_heavy", "confidence": 0.8, "uncertain": False,
           "net_reasons": ["the PC sent 4.0 MB/s out for the last minute"],
           "evidence": {"top_process": {"name": "OneDrive.exe"}}}
    assert summary_text(inc) == ("Unusual network activity: the PC sent 4.0 MB/s out for the last minute. "
                                 "Program: OneDrive.exe.")


def test_old_recordings_load_with_empty_network_features(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    from agent.storage import SCHEMA
    for t, cols in SCHEMA.items():
        if t in ("network", "net_procs"):
            continue  # an agent < 0.8 database
        con.execute(f"CREATE TABLE {t} ({', '.join(c for c, _ in cols if c != 'other_bps')})")
    con.commit()
    con.close()
    run = ds.load_run(db)
    assert run["network"].empty and "other_bps" in run["processes"]


def test_flood_only_on_a_private_lan_and_never_from_a_cloud(monkeypatch):
    monkeypatch.setattr(peer, "on_cloud_vm", lambda timeout=1.0: False)
    assert peer.flood_allowed("192.168.1.20", True)[0]
    assert not peer.flood_allowed("192.168.1.20", False)[0]   # needs --allow-flood
    assert not peer.flood_allowed("8.8.8.8", True)[0]         # never a public address
    assert not peer.flood_allowed("127.0.0.1", True)[0]
    monkeypatch.setattr(peer, "on_cloud_vm", lambda timeout=1.0: True)
    assert "cloud" in peer.flood_allowed("10.0.0.5", True)[1]


def test_network_faults_need_a_peer_address(monkeypatch):
    from injector import faults
    monkeypatch.delenv("WINSIGHT_PEER", raising=False)
    try:
        faults.peer_address()
        raise AssertionError("expected a refusal")
    except RuntimeError as exc:
        assert "lab peer" in str(exc)
    monkeypatch.setenv("WINSIGHT_PEER", "example.com")  # names would mean lookups: addresses only
    try:
        faults.peer_address()
        raise AssertionError("expected a refusal")
    except ValueError:
        pass


def test_collector_reports_counts_only():
    from agent.collectors.network import NetworkCollector, is_remote
    assert is_remote("8.8.8.8") and not is_remote("127.0.0.1") and not is_remote("::1") and not is_remote("fe80::1")
    c = NetworkCollector()
    try:
        out = c.sample()
    finally:
        c.close()
    row = out["network"][0]
    assert {"tcp_fail_ps", "nic_rx_pps", "top_remote_ips_60s", "intr_pct"} <= set(row)
    for r in out["net_procs"]:  # no addresses are ever recorded
        assert not any(isinstance(v, str) and v.count(".") == 3 for k, v in r.items() if k != "name")
