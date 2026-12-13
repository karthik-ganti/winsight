"""Windows version and CPU name without WMI.

On Python 3.12+ ``platform.release()``, ``version()`` and ``processor()`` query WMI, which can
stall for minutes (e.g. while an installer is running) and then fail; the agent must start
reliably at logon, so these come straight from the registry instead.
"""
import winreg


def _reg(path: str, *names: str) -> list:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            return [winreg.QueryValueEx(key, n)[0] for n in names]
    except OSError:
        return [None] * len(names)


def os_description() -> str:
    """e.g. 'Windows 11 (10.0.26300)' - the same format platform gave before."""
    major, minor, build = _reg(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
                               "CurrentMajorVersionNumber", "CurrentMinorVersionNumber",
                               "CurrentBuildNumber")
    if major is None or build is None:
        return "Windows"
    release = "11" if int(major) == 10 and int(build) >= 22000 else str(major)
    return f"Windows {release} ({major}.{minor}.{build})"


def cpu_name() -> str:
    """e.g. 'Intel64 Family 6 Model 186 Stepping 3, GenuineIntel' (as platform.processor())."""
    ident, vendor = _reg(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                         "Identifier", "VendorIdentifier")
    return ", ".join(x for x in (ident, vendor) if x) or "unknown"
