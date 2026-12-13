"""Browser sub-process roles from command lines (agent/browser.py)."""
from agent.browser import browser_family, browser_role, role_label


def test_chromium_roles():
    assert browser_role("chrome.exe", r'"C:\Program Files\Google\Chrome\Application\chrome.exe"') == "browser"
    assert browser_role("chrome", "chrome.exe --type=renderer --renderer-client-id=7") == "tab"
    assert browser_role("chrome", "chrome.exe --type=renderer --extension-process --renderer-client-id=9") == "extension"
    assert browser_role("msedge", "msedge.exe --type=gpu-process --gpu-preferences=x") == "gpu"
    assert browser_role("msedge", "msedge.exe --type=utility --utility-sub-type=network.mojom.NetworkService") == "network"
    assert browser_role("msedge", "msedge.exe --type=utility --utility-sub-type=storage.mojom.StorageService") == "storage"
    assert browser_role("brave.exe", "brave.exe --type=crashpad-handler") == "crashpad"


def test_firefox_and_non_browsers():
    assert browser_role("firefox.exe", "firefox.exe -contentproc -childID 3 -isForBrowser 12 tab") == "tab"
    assert browser_role("firefox.exe", "firefox.exe") == "browser"
    assert browser_role("python.exe", "python.exe --type=renderer") is None
    assert browser_role("chrome.exe", None) is None
    assert browser_family("notepad.exe") is None


def test_labels():
    assert role_label("chrome", "tab") == "Chrome tab"
    assert role_label("msedge.exe", "extension") == "Edge extension"
    assert role_label("python", "tab") is None


def test_dataset_roles_and_foreground_feature():
    import numpy as np
    import pandas as pd
    from ml.dataset import process_aggregates, process_roles
    procs = pd.DataFrame({"ts": [10.2, 10.2, 11.2], "pid": [100, 200, 200], "ppid": [1, 100, 100],
                          "name": ["msedge", "msedge", "msedge"], "create_time": [5.0, 6.0, 6.0],
                          "cpu_pct": [1.0, 30.0, 35.0], "private_mb": [200.0, 80.0, 81.0],
                          "read_bps": 0.0, "write_bps": 0.0, "num_handles": 10})
    events = pd.DataFrame({"kind": ["start"], "pid": [200], "name": ["msedge"], "create_time": [6.0],
                           "cmdline": ["msedge.exe --type=renderer --renderer-client-id=4"]})
    assert list(process_roles(procs, events)) == [None, "tab", "tab"]
    sec = np.array([10, 11])
    tl = pd.DataFrame({"cpu_pct": [40.0, 40.0], "fg_pid": [100.0, 999.0]}, index=sec)
    agg = process_aggregates(procs, tl, sec, events)
    assert agg.top_is_browser_tab.tolist() == [1.0, 1.0]
    # tab's parent (browser window) in front -> 1; another app in front -> 0
    assert agg.top_cpu_fg_app.tolist() == [1.0, 0.0]
    assert agg.browser_cpu_pct.iloc[0] == 31.0
