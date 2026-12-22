"""Plain program names, admin-rights notes, program groups and the incident's kept diagnosis."""
import os
import time

import pandas as pd
import psutil

from agent import programs
from agent.live import Engine, LiveBuffer, admin_recommendations, evidence_for, proc_text, summary_text
from agent.service import pick_programs


def test_friendly_names_and_categories():
    assert programs.display_name("svchost.exe", services=["Windows Management Instrumentation"]) == \
        "Windows service: Windows Management Instrumentation"
    assert programs.display_name("python.exe") == "Python"
    assert programs.display_name("TiWorker.exe") == "Windows Update"
    assert programs.display_name("MsMpEng.exe") == "Microsoft Defender"  # not "Antimalware Service Executable"
    assert programs.display_name("Code.exe") == "Visual Studio Code"
    assert programs.display_name("SomeTool.exe") == "SomeTool"  # unknown, no file: the bare name
    info = programs.program_info("System", "System", 4)
    assert info["category"] == "windows" and info["can_act"] is False and "administrator" in info["note"]
    me = psutil.Process()
    info = programs.program_info(me.name(), me.exe(), me.pid, me.create_time())
    assert info["can_act"] is True and "note" not in info  # the user's own program
    assert info["display_name"] == "Python" and info["about"] == "A Python script"


def test_windows_service_note_explains_administrator_rights():
    for p in psutil.process_iter(["name", "exe", "create_time"]):
        if (p.info["name"] or "").lower() != "svchost.exe":
            continue
        info = programs.program_info("svchost.exe", p.info["exe"], p.pid, p.info["create_time"])
        assert info["can_act"] is False and info["category"] == "windows"
        assert "WinSight" in info["note"]
        break


def test_programs_are_grouped_with_totals():
    rows = [{"pid": 10 + i, "name": "chrome.exe", "cpu_pct": 3.0, "private_mb": 200.0} for i in range(5)]
    rows += [{"pid": 4, "name": "System", "cpu_pct": 1.0, "private_mb": 0.1},
             {"pid": 99, "name": "leaky.exe", "cpu_pct": 0.0, "private_mb": 4000.0}]
    progs = pick_programs(rows)
    chrome = next(g for g in progs if g["name"] == "chrome.exe")
    assert chrome["display_name"] == "Google Chrome" and chrome["category"] == "browser"
    assert chrome["count"] == 5 and chrome["total_cpu_pct"] == 15.0 and chrome["total_private_mb"] == 1000.0
    assert progs[0]["name"] == "chrome.exe"  # busiest first
    assert any(g["name"] == "leaky.exe" for g in progs)  # memory hogs are kept
    system = next(g for g in progs if g["name"] == "System")
    assert system["can_act"] is False and system["note"]


def test_worker_pool_is_named_by_the_program_that_started_it():
    """A CPU hog's many python workers at ~4% each beat one svchost at 6.5%: name the pool and act on
    its parent with all children (the live CPU test on 2026-12-22 named svchost instead)."""
    me = psutil.Process()
    rows = []
    for t in range(0, 60, 5):
        rows += [{"ts": float(t), "pid": 5000 + i, "ppid": me.pid, "name": me.name().removesuffix(".exe"),
                  "create_time": 1.0,  # performance counters drop ".exe"
                  "cpu_pct": 4.0, "private_mb": 20.0, "num_handles": 100, "read_bps": 0.0, "write_bps": 0.0}
                 for i in range(16)]
        rows.append({"ts": float(t), "pid": 5332, "ppid": 900, "name": "svchost.exe", "create_time": 1.0,
                     "cpu_pct": 6.5, "private_mb": 30.0, "num_handles": 500, "read_bps": 0.0, "write_bps": 0.0})
    ev = evidence_for("cpu_runaway", {"processes": pd.DataFrame(rows), "proc_events": pd.DataFrame()}, [])
    top = ev["top_process"]
    assert top["pid"] == me.pid and top["tree"] is True and top["children"] == 16
    assert top["can_act"] is True and top["cpu_pct"] == 64.0
    assert ev["process_group"]["count"] == 16 and ev["process_group"]["display_name"]
    assert proc_text(top) == "Python, with its 16 worker processes,"
    # a memory leak is still the single process that grows
    leak = evidence_for("memory_leak", {"processes": pd.DataFrame(rows), "proc_events": pd.DataFrame()}, [])
    assert "tree" not in leak["top_process"]


def test_no_suspend_advice_for_windows_processes():
    top = {"name": "svchost.exe", "display_name": "Windows service: Windows Update", "can_act": False,
           "note": programs.NOTES["windows_admin"]}
    recs = admin_recommendations(["Svchost is using most of the CPU. If it is stuck, suspend it.", "End it."], top)
    assert recs[0] == "Svchost is using most of the CPU." and "administrator" in recs[1]
    assert not any("suspend it" in r.lower() or "lower its priority" in r.lower() for r in recs)


def test_uncertain_summary_names_the_alternatives():
    inc = {"kind": "slowdown", "cause": "cpu_runaway", "confidence": 0.97, "uncertain": True,
           "evidence": {"candidates": ["cpu_runaway", "suspicious"]}}
    assert summary_text(inc) == ("The system is responding slowly. Most likely cause: runaway CPU process "
                                 "(97%), but it could also be suspicious activity.")


def _assess(cause, conf, slow=True):
    return {"ts": time.time(), "risk": 0.9, "early_alarm": True, "slow": slow, "exhausted": False,
            "state": "incident" if slow else "warning", "cause": cause, "confidence": conf, "uncertain": False,
            "cause_probs": {}, "net_alarm": False, "resource": "cpu", "_procs": None,
            "evidence": {"top_process": {"pid": os.getpid(), "name": "python.exe", "can_act": True}}}


def test_incident_keeps_its_diagnosis_while_the_pc_recovers(tmp_path):
    eng = Engine(tmp_path, LiveBuffer())
    inc, changed = eng.update_incident(_assess("cpu_runaway", 0.97))
    assert changed and inc["cause"] == "cpu_runaway"
    inc, _ = eng.update_incident(_assess("normal", 0.9))  # load stopped: recovery, not the cause
    assert inc["cause"] == "cpu_runaway" and inc["confidence"] == 0.97
    inc, _ = eng.update_incident(_assess("suspicious", 0.6))  # a weaker, one-off other cause
    assert inc["cause"] == "cpu_runaway"
    eng.update_incident(_assess("suspicious", 0.6))
    inc, _ = eng.update_incident(_assess("suspicious", 0.6))  # third time in a row: it is real
    assert inc["cause"] == "suspicious"
    inc, _ = eng.update_incident(_assess("memory_leak", 0.99))  # at least as confident: at once
    assert inc["cause"] == "memory_leak"


def test_incident_keeps_the_peak_program_while_the_load_fades(tmp_path):
    eng = Engine(tmp_path, LiveBuffer())
    peak = _assess("cpu_runaway", 0.97)
    peak["evidence"] = {"top_process": {"pid": 4536, "name": "python.exe", "cpu_pct": 100.0, "tree": True,
                                        "children": 48}, "process_group": {"count": 48}}
    eng.update_incident(peak)
    fade = _assess("cpu_runaway", 0.99)
    fade["evidence"] = {"top_process": {"pid": 26172, "name": "python.exe", "cpu_pct": 3.0}}
    inc, _ = eng.update_incident(fade)
    assert inc["evidence"]["top_process"]["pid"] == 4536 and inc["evidence"]["process_group"]["count"] == 48
    worse = _assess("cpu_runaway", 0.99)
    worse["evidence"] = {"top_process": {"pid": 777, "name": "other.exe", "cpu_pct": 90.0}}
    inc, _ = eng.update_incident(worse)  # a new, comparably busy culprit is named
    assert inc["evidence"]["top_process"]["pid"] == 777 and "process_group" not in inc["evidence"]


def test_common_names_group_a_makers_background_programs(monkeypatch):
    strings = {r"C:\\Program Files\\McAfee\\mc-fw-host.exe": {"CompanyName": "McAfee, LLC",
                                                                "FileDescription": "McAfee Framework Host Service"},
               r"C:\\Program Files\\McAfee\\mcapexe.exe": {"CompanyName": "McAfee, LLC"},
               r"C:\\Program Files\\Zoom\\Zoom.exe": {"CompanyName": "Zoom Video Communications, Inc.",
                                                        "ProductName": "Zoom Workplace", "FileDescription": "Zoom"},
               r"C:\\Program Files\\Intel\\XtuService.exe": {"CompanyName": "Intel Corporation",
                                                               "FileDescription": "XTU Service"}}
    monkeypatch.setattr(programs, "file_strings", lambda exe: strings.get(exe, {}))
    a = programs.program_info("mc-fw-host.exe", r"C:\\Program Files\\McAfee\\mc-fw-host.exe")
    b = programs.program_info("mcapexe.exe", r"C:\\Program Files\\McAfee\\mcapexe.exe")
    assert a["display_name"] == b["display_name"] == "McAfee antivirus" and a["about"] == "Antivirus"
    assert programs.common_name("Zoom.exe", r"C:\\Program Files\\Zoom\\Zoom.exe") == ("Zoom", "Meetings")
    assert programs.common_name("XtuService.exe", r"C:\\Program Files\\Intel\\XtuService.exe")[0] == "Intel software"
    assert programs.common_name("Dell.TechHub.Analytics.SubAgent.exe")[0] == "Dell software"  # file name only
    rows = programs.group_programs([{"pid": 1, "name": "mc-fw-host.exe", "display_name": "McAfee antivirus", "cpu_pct": 2},
                                    {"pid": 2, "name": "mcapexe.exe", "display_name": "McAfee antivirus", "cpu_pct": 1}])
    assert rows[0]["count"] == 2


def test_product_name_is_preferred_and_described(monkeypatch):
    monkeypatch.setattr(programs, "file_strings", lambda exe: {"CompanyName": "Notion Labs, Inc",
                                                               "ProductName": "Notion", "FileDescription": "Notion"})
    info = programs.program_info("Notion.exe", r"C:\\Users\\u\\AppData\\Local\\Programs\\Notion\\Notion.exe")
    assert info["display_name"] == "Notion" and info["about"] == "App from Notion Labs, Inc"


def test_summary_follows_the_latest_confidence(tmp_path):
    """The summary and advice are rewritten on every check, so what is sent (on the next change or
    when the incident resolves) never shows an older confidence than the incident itself."""
    eng = Engine(tmp_path, LiveBuffer())
    first = _assess("cpu_runaway", 0.97)
    first["evidence"] = {"top_process": {"pid": 4536, "name": "python.exe", "cpu_pct": 100.0, "tree": True,
                                         "children": 43, "display_name": "Python"}}
    inc, _ = eng.update_incident(first)
    inc["explanation"] = [{"feature": "cpu", "value": 1.0}]  # stands in for SHAP (no model in tests)
    later = _assess("cpu_runaway", 0.86)
    later["evidence"] = {"top_process": {**first["evidence"]["top_process"], "children": 48}}
    inc, changed = eng.update_incident(later)
    assert not changed  # nothing new to send yet
    assert "86%" in inc["summary"] and f"{inc['confidence']:.0%}" == "86%"
    assert any("48 worker processes" in r for r in inc["recommendations"])
