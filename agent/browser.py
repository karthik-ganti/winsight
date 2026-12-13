"""Tell browser sub-processes apart from their command line.

Chrome, Edge, Brave, Opera and Vivaldi (Chromium) run every site's tabs, every extension, the
GPU work and the network service in separate processes that all share one executable name, so
"chrome.exe uses 95% CPU" says little. The process type is in the command line:

    chrome.exe                                   -> the browser itself (window, UI)
    chrome.exe --type=renderer ...               -> tab(s) of one site
    chrome.exe --type=renderer --extension-process -> an extension
    chrome.exe --type=gpu-process                -> graphics for all tabs
    chrome.exe --type=utility --utility-sub-type=network.mojom.NetworkService -> network
Firefox uses ``firefox.exe -contentproc ... <type>`` with type tab / gpu / rdd / socket / utility.

Which web page lives inside a tab process is not visible from outside the browser, but ending
one tab process closes only the tabs it hosts (the browser shows a "page crashed" message on
exactly those tabs), which tells the user which tab it was.
"""
import re

CHROMIUM = {"chrome": "Chrome", "msedge": "Edge", "brave": "Brave", "opera": "Opera",
            "vivaldi": "Vivaldi", "msedgewebview2": "WebView2"}
FIREFOX = {"firefox": "Firefox"}

ROLE_LABELS = {"browser": "browser window", "tab": "tab", "extension": "extension",
               "gpu": "GPU process", "network": "network service", "audio": "audio service",
               "storage": "storage service", "utility": "helper process", "crashpad": "crash reporter",
               "other": "helper process"}

_TYPE = re.compile(r"--type=([\w-]+)")
_SUB = re.compile(r"--utility-sub-type=([\w.]+)")


def browser_family(name: str | None) -> str | None:
    """'Chrome' for chrome.exe / chrome, None for non-browsers."""
    if not name:
        return None
    base = name.lower().removesuffix(".exe")
    return CHROMIUM.get(base) or FIREFOX.get(base)


def browser_role(name: str | None, cmdline: str | None) -> str | None:
    """Role of a browser process ('tab', 'extension', 'gpu', ...) or None if not a browser.

    Returns 'browser' for the main process and None when the command line is unknown.
    """
    fam = browser_family(name)
    if fam is None or cmdline is None:
        return None
    if fam == "Firefox":
        if "-contentproc" not in cmdline:
            return "browser"
        last = cmdline.split()[-1].lower() if cmdline.split() else ""
        return {"tab": "tab", "gpu": "gpu", "socket": "network", "rdd": "utility",
                "utility": "utility"}.get(last, "other")
    m = _TYPE.search(cmdline)
    if not m:
        return "browser"
    kind = m.group(1)
    if kind == "renderer":
        return "extension" if "--extension-process" in cmdline else "tab"
    if kind == "gpu-process":
        return "gpu"
    if kind == "crashpad-handler":
        return "crashpad"
    if kind == "utility":
        sub = (_SUB.search(cmdline) or [None, ""])[1].lower()
        if "network" in sub:
            return "network"
        if "audio" in sub:
            return "audio"
        if "storage" in sub:
            return "storage"
        return "utility"
    return "other"


def role_label(name: str | None, role: str | None) -> str | None:
    """Human label such as 'Chrome tab' or 'Edge extension'."""
    fam = browser_family(name)
    if fam is None or role is None:
        return None
    return f"{fam} {ROLE_LABELS.get(role, role)}"
