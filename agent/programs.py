"""Plain names for running programs, and whether WinSight may act on them.

People do not know what "svchost.exe" or "Dell.TechHub.Analytics.SubAgent.exe" is. Each process the
agent reports gets:
  display_name  what the program is, in words ("Google Chrome", "Windows service: Windows Update")
  category      "windows" (part of Windows), "browser", or "app"
  publisher     who made it (from the program file), when known
  can_act       False for processes WinSight must not or cannot change
  note          why not, in plain words (only when can_act is False)

WinSight runs WITHOUT administrator rights on purpose: a monitoring tool that can change any program
is a risk of its own. Windows therefore lets it pause or end only programs of the signed-in user.
Windows itself and services that run with administrator (SYSTEM) rights are out of its reach.
"""
import os
import re
import threading

from agent.browser import browser_family

# Never paused or ended, even when Windows would allow it: the PC, its security or WinSight need them.
PROTECTED = {
    "system", "idle", "registry", "memory compression", "secure system", "smss.exe", "csrss.exe",
    "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe",
    "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe",
    "conhost.exe", "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "smartscreen.exe", "audiodg.exe", "spoolsv.exe", "wudfhost.exe",
    "winsightagent.exe", "winsight.exe", "winsightdashboard.exe", "winsightbrowserhost.exe",
}
OWN = {"winsightagent.exe", "winsight.exe", "winsightdashboard.exe", "winsightbrowserhost.exe"}

# Names whose file description is missing, too technical or misleading.
FRIENDLY = {
    "system": "Windows kernel (drivers and file I/O)", "registry": "Windows registry",
    "memory compression": "Windows memory compression", "memcompression": "Windows memory compression",
    "secure system": "Windows secure kernel", "system idle process": "Idle time", "idle": "Idle time",
    "svchost": "Windows service host", "python": "Python program", "pythonw": "Python program (no window)",
    "java": "Java program", "javaw": "Java program", "node": "Node.js program", "code": "Visual Studio Code",
    "wmiprvse": "WMI Provider Host (system information queries)", "msmpeng": "Microsoft Defender antivirus",
    "explorer": "File Explorer and desktop", "dwm": "Desktop Window Manager (draws the screen)",
    "tiworker": "Windows Update installer", "searchhost": "Windows Search", "textinputhost": "Windows keyboard and input",
    "widgetboard": "Windows Widgets", "widgetservice": "Windows Widgets", "msedgewebview2": "Microsoft Edge WebView2 (used by apps)",
    "winsightagent": "WinSight agent", "winsightbrowserhost": "WinSight browser link",
    "winsightdashboard": "WinSight dashboard",
}
GENERIC = re.compile(r"operating system|^$", re.I)
NOTES = {
    "own": "This is WinSight itself.",
    "windows_needed": "Part of Windows that the PC needs to keep running, so WinSight never pauses or ends it.",
    "windows_admin": ("Part of Windows. It runs with administrator (SYSTEM) rights, and WinSight runs without "
                      "administrator rights, so it cannot pause or end it."),
    "service_admin": ("A background service{by} that runs with administrator (SYSTEM) rights. WinSight runs "
                      "without administrator rights, so it cannot pause or end it. Turn it off in that "
                      "program's own settings, or in Windows Services as an administrator."),
    "security": "Security software. WinSight never pauses or ends it.",
    "other_user": "Belongs to another user account on this PC, so WinSight cannot change it.",
}
SECURITY = {"msmpeng.exe", "nissrv.exe", "securityhealthservice.exe", "securityhealthsystray.exe",
            "smartscreen.exe", "mpdefendercoreservice.exe"}

_lock = threading.Lock()
_files: dict[str, dict] = {}                 # exe path -> version strings
_owner: dict[tuple, bool | None] = {}        # (pid, create_time) -> owned by this user?
_me: list = []


def _clean(s: str | None) -> str:
    s = re.sub(r"\((R|TM|C)\)|[®™©]", "", s or "", flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" -")


def file_strings(exe: str | None) -> dict:
    """FileDescription / ProductName / CompanyName of a program file (cached; {} if unreadable)."""
    if not exe or not os.path.isabs(exe):
        return {}
    with _lock:
        if exe in _files:
            return _files[exe]
    out = {}
    try:
        import win32api
        lang, cp = win32api.GetFileVersionInfo(exe, "\\VarFileInfo\\Translation")[0]
        for k in ("FileDescription", "ProductName", "CompanyName"):
            try:
                out[k] = _clean(win32api.GetFileVersionInfo(exe, f"\\StringFileInfo\\{lang:04X}{cp:04X}\\{k}"))
            except Exception:  # noqa: BLE001 - the string is optional
                pass
    except Exception:  # noqa: BLE001 - no version resource, not Windows, file gone
        out = {}
    with _lock:
        if len(_files) > 2000:
            _files.clear()
        _files[exe] = out
    return out


def owned_by_me(pid: int | None, create_time: float | None = None) -> bool | None:
    """True if the process runs as the signed-in user; False for SYSTEM / other users / access denied;
    None if it is gone or unknown. Cached by (pid, start time)."""
    if not pid:
        return None
    key = (int(pid), round(create_time or 0, 1))
    with _lock:
        if key in _owner:
            return _owner[key]
    try:
        import psutil
        if not _me:
            _me.append(psutil.Process().username())
        res = psutil.Process(int(pid)).username() == _me[0]
    except Exception as exc:  # noqa: BLE001
        res = False if type(exc).__name__ == "AccessDenied" else None
    with _lock:
        if len(_owner) > 5000:
            _owner.clear()
        if res is not None:
            _owner[key] = res
    return res


def _key(name: str) -> str:
    return (name or "").lower().removesuffix(".exe")


def display_name(name: str, exe: str | None = None, services: list[str] | None = None) -> str:
    key = _key(name)
    if key == "svchost" and services:
        return "Windows service: " + ", ".join(services[:2])
    if key in FRIENDLY:
        return FRIENDLY[key]
    fs = file_strings(exe)
    desc, prod = fs.get("FileDescription", ""), fs.get("ProductName", "")

    def good(s):
        return s and not GENERIC.search(s) and _key(s) != key and len(s) >= 3 and "\\" not in s

    if good(desc) and (len(desc) <= 45 or not good(prod) or len(prod) >= len(desc)):
        return desc if len(desc) <= 60 else desc[:57] + "..."
    if good(prod):
        return prod
    from agent.attribution import describe
    what, _ = describe(name)
    if what:
        return what.split(":")[0].split(" (")[0]
    return re.sub(r"\.exe$", "", name or "?", flags=re.I)


def in_windows(exe: str | None) -> bool:
    root = os.environ.get("SystemRoot", r"C:\Windows").lower().rstrip("\\") + "\\"
    return bool(exe) and exe.lower().startswith(root)


def program_info(name: str, exe: str | None = None, pid: int | None = None, create_time: float | None = None,
                 services: list[str] | None = None) -> dict:
    """display_name, category, publisher, can_act and note for one process."""
    exe = exe if exe and os.path.isabs(exe) else None  # "Registry", "MemCompression": no file
    low = (name or "").lower()
    low_exe = low if low.endswith(".exe") or " " in low or low in PROTECTED else low + ".exe"
    windows = (in_windows(exe) or (not exe and low_exe in PROTECTED) or (pid is not None and int(pid) <= 4)
               or _key(name) in ("memcompression",))
    category = "browser" if browser_family(name) else "windows" if windows else "app"
    fs = file_strings(exe)
    info = {"display_name": display_name(name, exe, services), "category": category,
            "publisher": fs.get("CompanyName") or ("Microsoft" if windows else None)}
    mine = owned_by_me(pid, create_time)
    note = None
    if low_exe in OWN:
        note = NOTES["own"]
    elif low_exe in SECURITY or _key(name) == "mpdefendercoreservice":
        note = NOTES["security"]
    elif mine is False:
        if windows:
            note = NOTES["windows_admin"]
        else:
            pub = info["publisher"]
            note = NOTES["service_admin"].format(by=f" from {pub}" if pub else "")
    elif low_exe in PROTECTED or (pid is not None and int(pid) <= 4):
        note = NOTES["windows_admin"] if mine is None and windows else NOTES["windows_needed"]
    info["can_act"] = note is None and mine is not False
    if note:
        info["note"] = note
    return info


def enrich(rows: list[dict], services: dict[int, list[str]] | None = None) -> list[dict]:
    """Add program_info fields to process dicts (with pid, name and optionally exe / create_time)."""
    if services is None and any(_key(r.get("name")) == "svchost" for r in rows):
        from agent.attribution import services_by_pid
        services = services_by_pid()
    for r in rows:
        try:
            r.update(program_info(r.get("name") or "?", r.get("exe"), r.get("pid"), r.get("create_time"),
                                  (services or {}).get(r.get("pid"))))
        except Exception:  # noqa: BLE001 - friendly names are a nicety, never a failure
            pass
    return rows


def group_programs(rows: list[dict], n: int = 8) -> list[dict]:
    """One entry per program (display name) with totals; the busiest member's fields are kept so an
    action on the program row targets its busiest process."""
    groups: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: -(r.get("cpu_pct") or 0)):
        if not r.get("name") or _key(r.get("name")) in ("system idle process", "idle"):
            continue
        k = r.get("display_name") or r.get("name") or "?"
        g = groups.get(k)
        if g is None:
            groups[k] = g = {**r, "count": 0, "total_cpu_pct": 0.0, "total_private_mb": 0.0}
        g["count"] += 1
        g["total_cpu_pct"] += r.get("cpu_pct") or 0
        g["total_private_mb"] += r.get("private_mb") or 0
        if g.get("can_act") is False and r.get("can_act"):  # act on a member WinSight may change
            g.update({k2: v for k2, v in r.items() if k2 not in ("count", "total_cpu_pct", "total_private_mb")})
    out = sorted(groups.values(), key=lambda g: -g["total_cpu_pct"])
    by_cpu = out[:n - 2]
    by_mem = [g for g in sorted(out, key=lambda g: -g["total_private_mb"]) if g not in by_cpu][:2]
    res = []
    for g in by_cpu + by_mem:
        g = {k: v for k, v in g.items() if k not in ("exe", "ppid", "ts")}
        g["total_cpu_pct"] = round(g["total_cpu_pct"], 1)
        g["total_private_mb"] = round(g["total_private_mb"], 1)
        res.append(g)
    return res
