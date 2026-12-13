"""Offline desktop dashboard: local data layer, local actions and the page build (no window)."""
import json
import sqlite3
import subprocess
import sys
import time

import psutil
import pytest

from agent.actions import ProcessActions
from agent.storage import SCHEMA
from desktop.app import Api, build_page
from desktop.data import LocalData


def make_db(path, rows: dict):
    con = sqlite3.connect(path)
    for table, cols in SCHEMA.items():
        con.execute(f"CREATE TABLE {table} ({', '.join(f'{c} {t}' for c, t in cols)})")
    for table, recs in rows.items():
        for r in recs:
            con.execute(f"INSERT INTO {table} ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})",
                        tuple(r.values()))
    con.commit()
    con.close()


@pytest.fixture()
def data(tmp_path):
    """One machine folder with a run database, a live heartbeat and an incident log."""
    now = time.time()
    m = tmp_path / "raw" / "pc1"
    m.mkdir(parents=True)
    make_db(m / "20260101-000000.db", {
        "meta": [{"key": "agent_version", "value": "0.6.0"}, {"key": "start_ts", "value": str(now - 600)}],
        "system": [{"ts": now - 600 + i, "cpu_pct": 10.0 + i % 50, "mem_pct": 60.0, "disk_busy_pct": 5.0,
                    "mem_committed_mb": 8000.0, "mem_commit_limit_mb": 16000.0} for i in range(0, 600, 2)],
        "assessments": [{"ts": now - 300 + i, "risk": 0.1, "state": "ok", "cause": "normal",
                         "confidence": 0.9, "uncertain": 0, "slow": 0, "exhausted": 0,
                         "incident_id": "live" if i > 280 else None} for i in range(0, 300, 5)],
        "processes": [{"ts": now - 1, "pid": 100 + i, "name": f"app{i}", "create_time": now - 900,
                       "cpu_pct": float(i), "private_mb": 50.0 * i} for i in range(12)],
    })
    (m / "agent.heartbeat").write_text(json.dumps({"ts": now - 2, "pid": 1, "machine_id": "pc1"}))
    recs = [
        {"agent_incident_id": "old", "kind": "slowdown", "status": "open", "started_at": now - 5000,
         "evidence": {"timeline": [{"ts": now - 4990}, {"ts": now - 4900}]}},  # agent stopped meanwhile
        {"agent_incident_id": "done", "kind": "predicted", "status": "open", "started_at": now - 400},
        {"agent_incident_id": "done", "kind": "slowdown", "status": "resolved", "started_at": now - 400,
         "ended_at": now - 350},
        {"agent_incident_id": "live", "kind": "exhaustion", "status": "open", "started_at": now - 20},
    ]
    (m / "incidents.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n{\"partial")
    return LocalData(tmp_path / "raw")


def test_status_reads_latest_sample_and_top_processes(data):
    s = data.status()
    assert s["agent"]["running"] and s["agent"]["machine_id"] == "pc1" and s["agent"]["version"] == "0.6.0"
    assert s["system"]["commit_pct"] == pytest.approx(50.0)
    assert s["assessment"]["incident_id"] == "live"
    assert 0 < len(s["top_processes"]) <= 8 and s["top_processes"][0]["name"] == "app11"


def test_history_is_thinned_and_lists_overlapping_incidents(data):
    h = data.history(minutes=60, points=50)
    assert 40 <= len(h["system"]) <= 60 and h["risk"]
    assert {i["agent_incident_id"] for i in h["incidents"]} == {"done", "live"}  # "old" ended before


def test_incidents_latest_state_newest_first_and_interrupted(data):
    incs = data.incidents()
    assert [i["agent_incident_id"] for i in incs] == ["live", "done", "old"]
    by_id = {i["agent_incident_id"]: i for i in incs}
    assert by_id["live"]["status"] == "open"            # the running agent still tracks it
    assert by_id["done"]["status"] == "resolved"        # the last record wins
    assert by_id["old"]["status"] == "interrupted"      # left open when the agent stopped
    assert by_id["old"]["ended_at"] == pytest.approx(time.time() - 4900, abs=5)
    assert data.incident("old")["status"] == "interrupted" and data.incident("nope") is None


def test_open_incidents_are_interrupted_when_the_agent_is_not_running(data):
    hb = data.machine_dir() / "agent.heartbeat"
    hb.write_text(json.dumps({"ts": time.time() - 3600}))
    assert not data.status()["agent"]["running"]
    assert {i["status"] for i in data.incidents()} == {"resolved", "interrupted"}


def test_empty_folder(tmp_path):
    d = LocalData(tmp_path / "missing")
    assert d.status()["system"] is None and d.incidents() == [] and d.history()["system"] == []


@pytest.fixture()
def sleeper():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    proc = psutil.Process(p.pid)
    yield proc
    p.kill()
    p.wait()


def test_local_actions_share_the_paused_list_with_the_agent(data, sleeper):
    api = Api(data.data_dir)
    target = dict(pid=sleeper.pid, name=sleeper.name(), create_time=sleeper.create_time())
    r = api.act("suspend", **target)
    assert r["ok"], r
    assert sleeper.status() == psutil.STATUS_STOPPED
    # The agent (a separate ProcessActions on the same folder) sees it, and so does the window.
    assert [p["pid"] for p in ProcessActions(data.machine_dir()).suspended_list()] == [sleeper.pid]
    assert [p["pid"] for p in api.status()["suspended"]] == [sleeper.pid]
    assert api.act("resume", **target)["ok"]
    assert sleeper.status() != psutil.STATUS_STOPPED
    assert api.status()["suspended"] == []


def test_local_actions_are_checked(data, sleeper):
    api = Api(data.data_dir)
    assert api.act("format_disk", sleeper.pid)["detail"] == "unknown action"
    assert api.act("terminate", 4, "System")["ok"] is False  # protected: refused, never attempted
    assert api.act("suspend", sleeper.pid, "notepad.exe")["detail"] == "PID now belongs to a different program"
    assert sleeper.is_running() and sleeper.status() != psutil.STATUS_STOPPED


def test_page_is_self_contained():
    page = build_page("history")
    assert "/*STYLE*/" not in page and "/*SCRIPT*/" not in page
    assert "--brand" in page and "pywebviewready" in page and 'location.hash = "#/history"' in page
    assert "<script src" not in page and "<link" not in page  # nothing is fetched, even locally
