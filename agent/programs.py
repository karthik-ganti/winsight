"""Plain names for running programs, and whether WinSight may act on them.

People do not know what "svchost.exe" or "Dell.TechHub.Analytics.SubAgent.exe" is. Each process the
agent reports gets:
  display_name  the name people know it by ("Google Chrome", "Microsoft Defender", "McAfee antivirus")
  about         what it is, in a few words ("Web browser", "Antivirus built into Windows")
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

# The name people know a program by, and what it is in a few words. File descriptions are often
# technical ("Antimalware Service Executable"); people know "Microsoft Defender". Processes with the
# same name here are shown as one program ("Windows Update" = TiWorker + TrustedInstaller + ...).
_WIN_CORE = ("Windows core", "Part of Windows that keeps the PC running")
_UPDATE = ("Windows Update", "Downloads and installs Windows updates")
_SEARCH = ("Windows Search", "Finds files, apps and settings")
_DEFENDER = ("Microsoft Defender", "Antivirus built into Windows")
_WINSIGHT = ("WinSight", "This monitoring app")
COMMON: dict[str, tuple[str, str]] = {
    # Windows
    "system": ("Windows system", "The core of Windows: drivers and file access"),
    "registry": ("Windows settings store", "Where Windows keeps its settings"),
    "memory compression": ("Windows memory saver", "Compresses memory so more fits in RAM"),
    "memcompression": ("Windows memory saver", "Compresses memory so more fits in RAM"),
    "secure system": ("Windows security core", "Protected part of Windows"),
    "system idle process": ("Idle time", "Unused CPU time"), "idle": ("Idle time", "Unused CPU time"),
    "smss": _WIN_CORE, "csrss": _WIN_CORE, "wininit": _WIN_CORE, "winlogon": _WIN_CORE, "services": _WIN_CORE,
    "lsass": ("Windows sign-in", "Checks passwords and keeps you signed in"),
    "lsaiso": ("Windows sign-in", "Checks passwords and keeps you signed in"),
    "svchost": ("Windows background service", "Background part of Windows"),
    "wmiprvse": ("Windows Management (WMI)", "Answers apps that ask Windows about the PC"),
    "explorer": ("File Explorer", "Windows desktop, taskbar and folders"),
    "dwm": ("Windows display", "Draws the windows on the screen"),
    "taskhostw": ("Windows Task Host", "Runs small Windows background tasks"),
    "sihost": ("Windows desktop", "Parts of the desktop and notifications"),
    "startmenuexperiencehost": ("Start menu", "The Windows Start menu"),
    "shellexperiencehost": ("Windows taskbar", "Clock, calendar and quick settings"),
    "shellhost": ("Windows taskbar", "Clock, calendar and quick settings"),
    "runtimebroker": ("Windows app permissions", "Checks what Store apps may use"),
    "applicationframehost": ("Windows app window", "Frames the windows of Store apps"),
    "dllhost": ("COM Surrogate", "Runs helper code for apps and Explorer"),
    "backgroundtaskhost": ("Windows background task", "A small task of a Store app"),
    "tiworker": _UPDATE, "trustedinstaller": _UPDATE, "wuauclt": _UPDATE, "musnotification": _UPDATE,
    "usoclient": _UPDATE, "mousocoreworker": _UPDATE, "msiexec": ("Windows Installer", "Installs or removes a program"),
    "searchhost": _SEARCH, "searchindexer": _SEARCH, "searchprotocolhost": _SEARCH, "searchfilterhost": _SEARCH,
    "searchapp": _SEARCH, "searchui": _SEARCH,
    "textinputhost": ("Windows keyboard", "Typing, emoji and touch keyboard"),
    "ctfmon": ("Windows keyboard", "Typing, emoji and touch keyboard"),
    "widgets": ("Windows Widgets", "News and weather panel"), "widgetboard": ("Windows Widgets", "News and weather panel"),
    "widgetservice": ("Windows Widgets", "News and weather panel"),
    "spoolsv": ("Print Spooler", "Sends documents to printers"),
    "audiodg": ("Windows audio", "Plays sound"), "fontdrvhost": ("Windows fonts", "Draws text on the screen"),
    "conhost": ("Console window", "Window of a command-line program"),
    "wudfhost": ("Windows device driver", "Driver for a USB or built-in device"),
    "taskmgr": ("Task Manager", "Windows Task Manager"),
    "phoneexperiencehost": ("Phone Link", "Connects your phone to the PC"),
    "msedgewebview2": ("Edge WebView2", "Shows web pages inside other apps"),
    "msmpeng": _DEFENDER, "nissrv": _DEFENDER, "mpdefendercoreservice": _DEFENDER, "mpcmdrun": _DEFENDER,
    "defenderaiplatformhost": _DEFENDER,
    "gamingservices": ("Xbox gaming services", "Installs and runs Xbox and Store games"),
    "gamingservicesnet": ("Xbox gaming services", "Installs and runs Xbox and Store games"),
    "gameinputredistservice": ("Xbox game controllers", "Game controller support"),
    "xboxservice": ("Xbox game controllers", "Game controller support"),
    "crashpad_handler": ("Crash reporter", "Sends crash reports of an app"),
    "securityhealthservice": ("Windows Security", "Shows the PC's security status"),
    "securityhealthsystray": ("Windows Security", "Shows the PC's security status"),
    "smartscreen": ("Defender SmartScreen", "Checks downloads and websites"),
    # common apps
    "chrome": ("Google Chrome", "Web browser"), "msedge": ("Microsoft Edge", "Web browser"),
    "firefox": ("Firefox", "Web browser"), "brave": ("Brave", "Web browser"), "opera": ("Opera", "Web browser"),
    "code": ("Visual Studio Code", "Code editor"), "devenv": ("Visual Studio", "Programming tool"),
    "python": ("Python", "A Python script"), "pythonw": ("Python", "A Python script (no window)"),
    "java": ("Java", "A Java program"), "javaw": ("Java", "A Java program"),
    "node": ("Node.js", "A JavaScript program"), "git": ("Git", "Version control"),
    "dart": ("Dart", "Flutter and Dart developer tool"), "adb": ("Android Debug Bridge", "Phone developer tool"),
    "bash": ("Bash", "Command line"),
    "cmd": ("Command Prompt", "Command line"), "powershell": ("PowerShell", "Command line"),
    "pwsh": ("PowerShell", "Command line"), "windowsterminal": ("Windows Terminal", "Command line"),
    "onedrive": ("OneDrive", "Keeps files in sync with the cloud"),
    "ms-teams": ("Microsoft Teams", "Chat and meetings"), "teams": ("Microsoft Teams", "Chat and meetings"),
    "outlook": ("Outlook", "Email and calendar"), "olk": ("Outlook", "Email and calendar"),
    "winword": ("Microsoft Word", "Documents"), "excel": ("Microsoft Excel", "Spreadsheets"),
    "powerpnt": ("Microsoft PowerPoint", "Presentations"),
    "whatsapp": ("WhatsApp", "Messages and calls"), "telegram": ("Telegram", "Messages"),
    "zoom": ("Zoom", "Meetings"), "discord": ("Discord", "Chat and voice"), "spotify": ("Spotify", "Music"),
    "steam": ("Steam", "Games"), "vlc": ("VLC", "Video player"), "acrobat": ("Adobe Acrobat", "PDF reader"),
    "acrord32": ("Adobe Acrobat", "PDF reader"),
    "winsightagent": _WINSIGHT, "winsight": _WINSIGHT, "winsightbrowserhost": _WINSIGHT,
    "winsightdashboard": _WINSIGHT,
}
# Makers that install many small background programs with technical names. Shown as one program
# ("McAfee antivirus", 6 processes), matched on the file's company name (or the file name).
BRANDS: list[tuple[str, str, str]] = [  # (regex on company / file name, name, what it is)
    (r"^mcafee", "McAfee antivirus", "Antivirus"),
    (r"^norton|^symantec", "Norton antivirus", "Antivirus"),
    (r"^avast", "Avast antivirus", "Antivirus"), (r"^avg\b", "AVG antivirus", "Antivirus"),
    (r"^kaspersky|^ao kaspersky", "Kaspersky antivirus", "Antivirus"),
    (r"quick ?heal", "Quick Heal antivirus", "Antivirus"), (r"^eset\b", "ESET antivirus", "Antivirus"),
    (r"^bitdefender", "Bitdefender antivirus", "Antivirus"),
    (r"^dell\b|^dell\.", "Dell software", "Support and update tools from Dell"),
    (r"^hp\b|^hewlett", "HP software", "Support and update tools from HP"),
    (r"^lenovo", "Lenovo software", "Support and update tools from Lenovo"),
    (r"^asustek|^asus\b", "ASUS software", "Support and update tools from ASUS"),
    (r"^acer\b", "Acer software", "Support and update tools from Acer"),
    (r"^intel\b", "Intel software", "Drivers and tools from Intel"),
    (r"^nvidia", "NVIDIA graphics", "Graphics driver and tools"),
    (r"^advanced micro devices|^amd\b", "AMD graphics", "Graphics driver and tools"),
    (r"^realtek", "Realtek audio", "Sound driver and tools"),
    (r"^dolby", "Dolby audio", "Sound enhancement"),
]
GENERIC = re.compile(r"operating system|^microsoft windows$|^$", re.I)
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


def common_name(name: str, exe: str | None = None, services: list[str] | None = None) -> tuple[str, str | None]:
    """(the name people know the program by, what it is in a few words or None)."""
    key = _key(name)
    if key == "svchost" and services:
        return "Windows service: " + ", ".join(services[:2]), "Background part of Windows"
    if key in COMMON:
        return COMMON[key]
    fs = file_strings(exe)
    company = fs.get("CompanyName", "")
    for pattern, brand, what in BRANDS:
        if re.search(pattern, company, re.I) or re.search(pattern, key, re.I):
            return brand, what
    desc, prod = fs.get("FileDescription", ""), fs.get("ProductName", "")

    def good(s):
        return s and not GENERIC.search(s) and _key(s) != key and len(s) >= 3 and "\\" not in s

    # the product ("Zoom Workplace") is the name people know; the description says what this file does
    if good(prod) and len(prod) <= 40:
        return prod, desc if good(desc) and desc.lower() != prod.lower() and len(desc) <= 60 else None
    if good(desc):
        return (desc if len(desc) <= 60 else desc[:57] + "..."), None
    from agent.attribution import describe
    what, _ = describe(name)
    if what:
        return what.split(":")[0].split(" (")[0], None
    return re.sub(r"\.exe$", "", name or "?", flags=re.I), None


def display_name(name: str, exe: str | None = None, services: list[str] | None = None) -> str:
    return common_name(name, exe, services)[0]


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
    common, about = common_name(name, exe, services)
    if not about:
        about = ("Part of Windows" if category == "windows" else "Web browser" if category == "browser"
                 else f"App from {fs['CompanyName']}" if fs.get("CompanyName") else None)
    info = {"display_name": common, "about": about, "category": category,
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
