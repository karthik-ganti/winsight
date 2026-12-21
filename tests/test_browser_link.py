"""Browser extension link: native messaging framing, tab <-> process mapping, tab actions."""
import io
import json
import threading
import time

import pandas as pd

from agent import attribution as at
from agent.actions import ActionFailed, ProcessActions
from agent.browser_host import Host, encode, read_message
from agent.browser_link import BrowserLink, tab_label

BROWSER_PID = 1000


def snapshot(tmp_path, key="chrome-1", tabs=None, received=None):
    tabs = tabs if tabs is not None else [
        {"id": 11, "window": 1, "site": "www.miner.test", "active": False, "minimized": False, "focused": False,
         "audible": False, "frames": [{"process_id": 5, "main": True, "sites": []}]},
        {"id": 12, "window": 1, "site": "news.test", "active": True, "minimized": False, "focused": True,
         "audible": False, "frames": [{"process_id": 6, "main": True, "sites": []},
                                      {"process_id": 7, "main": False, "sites": ["ads.test"]}]},
        {"id": 13, "window": 1, "site": "news.test", "active": False, "minimized": False, "focused": False,
         "audible": True, "frames": [{"process_id": 6, "main": True, "sites": []}]},
    ]
    snap = {"type": "snapshot", "tabs": tabs, "browser": "Chrome", "browser_pid": BROWSER_PID, "key": key,
            "host_pid": 1, "received": time.time() if received is None else received}
    (tmp_path / f"{key}.tabs.json").write_text(json.dumps(snap))
    return snap


def fake_link(tmp_path):
    link = BrowserLink(tmp_path)
    link.renderer_pids = lambda bpids: {(BROWSER_PID, 5): 501, (BROWSER_PID, 6): 502, (BROWSER_PID, 7): 503}
    link.measure = lambda pids: {501: {"cpu_pct": 24.0, "private_mb": 300.0},
                                 502: {"cpu_pct": 2.0, "private_mb": 400.0},
                                 503: {"cpu_pct": 1.0, "private_mb": 90.0}}
    return link


def test_native_messaging_framing_and_host_files(tmp_path):
    msgs = [{"type": "snapshot", "tabs": []}, {"type": "result", "id": "abc", "status": "succeeded"}]
    stream = io.BytesIO(b"".join(encode(m) for m in msgs))
    assert read_message(stream) == msgs[0] and read_message(stream) == msgs[1]
    assert read_message(stream) is None  # browser closed the pipe

    out = io.BytesIO()
    host = Host(io.BytesIO(), out, tmp_path, key="edge-7")
    host.on_message(msgs[0])
    saved = json.loads((tmp_path / "edge-7.tabs.json").read_text())
    assert saved["key"] == "edge-7" and saved["received"] > 0
    host.on_message(msgs[1])
    assert json.loads((tmp_path / "edge-7.res-abc.json").read_text())["status"] == "succeeded"

    # The pump asks for snapshots and forwards the agent's commands and usage to the extension.
    (tmp_path / "edge-7.cmd-1.json").write_text(json.dumps({"id": "1", "action": "close_tab", "tab_id": 3}))
    (tmp_path / "edge-7.usage.json").write_text(json.dumps({"ts": 1, "tabs": []}))
    threading.Timer(0.3, host.stop.set).start()
    host.pump()
    out.seek(0)
    sent = []
    while (m := read_message(out)) is not None:
        sent.append(m["type"])
    assert sent[0] == "snapshot" and "command" in sent and "usage" in sent
    assert not (tmp_path / "edge-7.cmd-1.json").exists()


def test_tabs_mapped_to_processes_exactly(tmp_path):
    snapshot(tmp_path)
    snapshot(tmp_path, key="old-1", received=time.time() - 600)  # a closed browser: ignored
    link = fake_link(tmp_path)
    link.refresh()
    miner = link.describe(501)
    assert miner["tabs"][0]["site"] == "www.miner.test" and miner["tab_label"] == "www.miner.test (hidden tab)"
    news = link.describe(502)
    assert [t["tab_id"] for t in news["tabs"]] == [13, 12]  # hidden first: the likelier culprit
    assert news["tab_label"] == "news.test (2 tabs, in front)"
    ads = link.describe(503)
    assert ads["tabs"][0]["frame"] == "embedded" and ads["tab_label"] == "ads.test (embedded in a news.test tab)"
    assert link.describe(999) == {}
    rows = link.enrich([{"pid": 501, "name": "chrome"}, {"pid": 501, "name": "python"}])
    assert rows[0]["tab_label"] and "tabs" not in rows[1]
    # Per-tab usage for the extension popup: a process shared by two tabs is split between them.
    usage = json.loads((tmp_path / "chrome-1.usage.json").read_text())["tabs"]
    assert usage[0] == {"tab_id": 11, "site": "www.miner.test", "hidden": True, "pid": 501, "shared": 1,
                        "cpu_pct": 24.0, "private_mb": 300.0}
    assert {u["tab_id"]: u["cpu_pct"] for u in usage}[12] == 1.0


def test_no_extension_means_no_change(tmp_path):
    link = BrowserLink(tmp_path)
    link.refresh()
    assert not link.active and link.enrich([{"pid": 1, "name": "chrome"}]) == [{"pid": 1, "name": "chrome"}]


def test_tab_label_wording():
    tab = {"site": "a.test", "frame": "main", "visible": True, "focused": False, "audible": False}
    assert tab_label([tab]) == "a.test (tab)"
    assert tab_label([{**tab, "audible": True, "visible": False}]) == "a.test (tab playing audio)"
    assert tab_label([tab, {**tab, "site": "b.test"}, {**tab, "site": "c.test"}]) == "a.test and 2 more sites"


def test_tab_command_round_trip_and_safety(tmp_path):
    snapshot(tmp_path)
    link = fake_link(tmp_path)

    def fake_host():  # answers the first command like the extension would
        for _ in range(50):
            cmds = list(tmp_path.glob("chrome-1.cmd-*.json"))
            if cmds:
                cmd = json.loads(cmds[0].read_text())
                cmds[0].unlink()
                (tmp_path / f"chrome-1.res-{cmd['id']}.json").write_text(json.dumps(
                    {"id": cmd["id"], "status": "succeeded", "detail": f"closed the {cmd['site']} tab"}))
                return
            time.sleep(0.05)

    threading.Thread(target=fake_host, daemon=True).start()
    assert link.tab_command("close_tab", 501, 11, "www.miner.test") == ("succeeded", "closed the www.miner.test tab")
    # The tab must still be in that process and show the same site.
    assert link.tab_command("close_tab", 502, 11, None)[0] == "rejected"
    assert link.tab_command("close_tab", 501, 11, "other.test")[0] == "rejected"
    assert link.tab_command("discard_tab", 501, None, None)[0] == "rejected"


def test_executor_routes_tab_actions(tmp_path, monkeypatch):
    import agent.browser_link as bl
    calls = []
    monkeypatch.setattr(bl.LINK, "tab_command", lambda *a: calls.append(a) or ("rejected", "gone"))
    pa = ProcessActions(tmp_path)
    try:
        pa.execute("close_tab", {"pid": 501, "tab_id": 11, "site": "x.test"})
        raise AssertionError("should fail")
    except ActionFailed as exc:
        assert exc.status == "rejected" and exc.detail == "gone"
    assert calls == [("close_tab", 501, 11, "x.test")]


def test_attribution_names_the_tab(tmp_path):
    snapshot(tmp_path)
    link = fake_link(tmp_path)
    link.refresh()
    rows = []
    for t in range(0, 60, 5):
        rows += [{"ts": t, "pid": 501, "name": "chrome", "cpu_pct": 24.0, "private_mb": 300, "read_bps": 0,
                  "write_bps": 0},
                 {"ts": t, "pid": 502, "name": "chrome", "cpu_pct": 2.0, "private_mb": 400, "read_bps": 0,
                  "write_bps": 0}]
    a = at.attribute("cpu", pd.DataFrame(rows), own_pid=1, services={}, link=link)
    c = a["consumers"][0]
    assert c["tab"]["site"] == "www.miner.test" and c["count"] == 2
    assert a["text"] == "High CPU use by www.miner.test (hidden tab) in chrome"
    assert "www.miner.test tab" in at.advice(a)[0]
