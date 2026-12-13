"""Heartbeat contents without the ML engine (collect-only PCs can still be managed remotely)."""
import threading

from agent.service import CloudLoop, LatestSnapshot, pick_top


class _Sink:
    def put(self, table, rows):
        pass


def test_pick_top_includes_memory_hogs():
    rows = [{"pid": i, "name": f"p{i}", "cpu_pct": 10 - i, "private_mb": 10} for i in range(8)]
    rows.append({"pid": 99, "name": "leaky", "cpu_pct": 0.0, "private_mb": 5000})
    top = pick_top(rows, n=3)
    assert 99 in [p["pid"] for p in top]
    assert top[0]["pid"] == 0  # sorted by CPU


def test_heartbeat_falls_back_to_latest_sample():
    snap = LatestSnapshot(_Sink())
    snap.put("system", [{"ts": 1, "cpu_pct": 42.0, "mem_pct": 61.0, "mem_committed_mb": 900,
                         "mem_commit_limit_mb": 1000, "disk_busy_pct": 3.0}])
    snap.put("processes", [{"ts": 1, "pid": 7, "name": "old", "cpu_pct": 99},
                           {"ts": 2, "pid": 8, "name": "chrome", "cpu_pct": 5.0, "private_mb": 300,
                            "create_time": 123.0, "num_handles": 10}])
    loop = CloudLoop(client=None, live=None, executor=None, stop=threading.Event(),
                     agent_version="t", snapshot=snap)
    hb = loop.heartbeat_payload()
    assert hb["cpu_pct"] == 42.0 and abs(hb["commit_pct"] - 90.0) < 1e-9
    assert [p["name"] for p in hb["top_processes"]] == ["chrome"]  # only the newest sample
    assert hb["state"] == "ok" and hb["suspended"] == []


class _FlakyClient:
    def __init__(self):
        self.online, self.sent = False, []

    def incident(self, payload):
        if not self.online:
            raise ConnectionError("offline")
        self.sent.append(payload)


def test_offline_incidents_survive_restart_and_send_latest_state(tmp_path):
    box = tmp_path / "outbox.json"
    client = _FlakyClient()
    loop = CloudLoop(client=client, live=None, executor=None, stop=threading.Event(),
                     agent_version="t", outbox_file=box)
    loop.submit_incident({"agent_incident_id": "a", "status": "open"})
    loop.submit_incident({"agent_incident_id": "b", "status": "open"})
    loop.submit_incident({"agent_incident_id": "a", "status": "resolved"})
    loop._flush_incidents()  # offline: nothing lost
    assert len(loop.outbox) == 3

    restarted = CloudLoop(client=client, live=None, executor=None, stop=threading.Event(),
                          agent_version="t", outbox_file=box)  # agent restarted while offline
    client.online = True
    restarted._flush_incidents()
    assert client.sent == [{"agent_incident_id": "b", "status": "open"},
                           {"agent_incident_id": "a", "status": "resolved"}]  # no stale "open" for a
    assert restarted.outbox == [] and CloudLoop(client=client, live=None, executor=None,
                                                stop=threading.Event(), agent_version="t",
                                                outbox_file=box).outbox == []
