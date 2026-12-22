"""Resource attribution: the cause shown when the model finds no known fault pattern."""
import pandas as pd

from agent import attribution as at
from agent.live import summary_text


def procs(rows):
    cols = ["ts", "pid", "name", "cpu_pct", "private_mb", "read_bps", "write_bps"]
    return pd.DataFrame([dict(zip(cols, r)) for r in rows])


def test_cpu_attribution_names_services_and_groups_programs():
    rows = []
    for t in range(0, 60, 5):
        rows += [(t, 101, "svchost", 12.0, 80, 0, 0), (t, 102, "svchost", 3.0, 40, 0, 0),
                 (t, 200, "WmiPrvSE", 6.0, 45, 0, 0), (t, 300, "chrome", 1.5, 300, 0, 0),
                 (t, 301, "chrome", 1.5, 200, 0, 0), (t, 999, "pythonw", 40.0, 200, 0, 0)]
    a = at.attribute("cpu", procs(rows), own_pid=999, services={101: ["Windows Update"], 102: ["DNS Client"]})
    got = [(c["name"], c["count"], c["value"], c.get("services")) for c in a["consumers"]]
    # each svchost separately (named by its services), chrome's processes together, own agent excluded
    assert got == [("svchost", 1, 12.0, ["Windows Update"]), ("WmiPrvSE", 1, 6.0, None),
                   ("svchost", 1, 3.0, ["DNS Client"])]
    assert a["text"].startswith("High CPU use by svchost (Windows Update), WmiPrvSE (WMI provider host")
    assert at.attribute("cpu", procs(rows), own_pid=999, services={}, top=5)["consumers"][3]["count"] == 2
    recs = at.advice(a)
    assert any("Vendor tools" in r for r in recs) and "known fault pattern" in recs[-1]


def test_memory_and_disk_metrics():
    rows = [(t, 1, "python", 5.0, 1800 + t, 0, 0) for t in range(0, 60, 5)]
    rows += [(t, 2, "MsMpEng", 2.0, 400, 8e6, 1e6) for t in range(0, 60, 5)]
    mem = at.attribute("memory", procs(rows), own_pid=0, services={})
    assert [c["name"] for c in mem["consumers"]] == ["python", "MsMpEng"]
    disk = at.attribute("disk", procs(rows), own_pid=0, services={})
    assert [c["name"] for c in disk["consumers"]] == ["MsMpEng"]
    assert "Defender" in disk["text"] and disk["text"].startswith("Heavy disk use")


def test_bottleneck_choice():
    base = {"cpu_pct": 30.0, "disk_busy_pct": 10.0, "commit_pct": 70.0, "mem_pct": 70.0, "exhausted": 0}
    tl = pd.DataFrame([base] * 60)
    assert at.bottleneck(tl) == "cpu"
    assert at.bottleneck(tl.assign(disk_busy_pct=85.0)) == "disk"
    assert at.bottleneck(tl.assign(commit_pct=95.0)) == "memory"
    assert at.bottleneck(tl.assign(exhausted=1)) == "memory"


def test_describe_vendor_patterns():
    assert at.describe("Dell.TechHub.Instrumentation.SubAgent")[0].startswith("Dell")
    assert at.describe("TiWorker.exe")[0].startswith("Windows Update")
    assert at.describe("unknownapp") == (None, None)


def test_summary_uses_attribution_for_normal_cause():
    inc = {"kind": "slowdown", "cause": "normal", "confidence": 0.99, "uncertain": False,
           "evidence": {"attribution": {"text": "High CPU use by TiWorker (Windows Update installer)"}}}
    assert summary_text(inc) == ("The system is responding slowly. Cause: high CPU use by TiWorker "
                                 "(Windows Update installer) (not a known fault pattern).")
    inc["evidence"] = {}
    assert "no single process stands out" in summary_text(inc)
    inc.update(cause="cpu_runaway", evidence={})
    assert "Likely cause: runaway CPU process (99% confidence)" in summary_text(inc)
