"""Register the WinSight browser helper (native messaging host) with Chrome and Edge.

Browsers find a native messaging host through a per-user registry key that points to a small
JSON manifest (no administrator rights needed). The manifest names the helper program and the
only extension allowed to start it, so other extensions cannot talk to WinSight.

    winsight browser setup     # register (the installer does this)
    winsight browser remove    # unregister
    winsight browser status    # registration + whether an extension is linked right now

Run from the project folder (development), the helper is ``python -m agent.browser_host``,
started through a small .cmd file next to the manifest.
"""
import json
import sys
import time
from pathlib import Path

from agent import paths

HOST_NAME = "com.winsight.browser"
# Fixed by the "key" in browser_extension/manifest.json, so the ID is the same on every PC.
EXTENSION_IDS = ("lakadpcfacfeoodiofccmjhbghmnnihn",)
REG_KEYS = {
    "Chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "Edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
    "Brave": r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
}


def host_command() -> Path:
    """The program the browser starts."""
    if paths.FROZEN:
        return Path(sys.executable).resolve().parent / "WinSightBrowserHost.exe"
    d = paths.browser_dir()
    d.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parent.parent
    cmd = d / "winsight_browser_host.cmd"
    cmd.write_text(f'@echo off\r\ncd /d "{root}"\r\n"{sys.executable}" -u -m agent.browser_host %*\r\n',
                   encoding="utf-8")
    return cmd


def manifest(path: Path) -> dict:
    return {"name": HOST_NAME, "description": "WinSight browser link", "path": str(path), "type": "stdio",
            "allowed_origins": [f"chrome-extension://{i}/" for i in EXTENSION_IDS]}


def manifest_file() -> Path:
    return paths.browser_dir() / f"{HOST_NAME}.json"


def setup() -> Path:
    import winreg
    mf = manifest_file()
    mf.parent.mkdir(parents=True, exist_ok=True)
    mf.write_text(json.dumps(manifest(host_command()), indent=2), encoding="utf-8")
    for key in REG_KEYS.values():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{key}\{HOST_NAME}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(mf))
    return mf


def registered() -> dict[str, str | None]:
    import winreg
    out = {}
    for browser, key in REG_KEYS.items():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{key}\{HOST_NAME}") as k:
                out[browser] = winreg.QueryValueEx(k, "")[0]
        except OSError:
            out[browser] = None
    return out


def remove() -> None:
    import winreg
    for key in REG_KEYS.values():
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{key}\{HOST_NAME}")
        except OSError:
            pass
    manifest_file().unlink(missing_ok=True)


def linked_browsers(max_age_s: float = 20.0) -> list[dict]:
    out = []
    for f in paths.browser_dir().glob("*.tabs.json"):
        try:
            snap = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if time.time() - snap.get("received", 0) <= max_age_s:
            out.append({"browser": snap.get("browser"), "tabs": len(snap.get("tabs") or []),
                        "extension": snap.get("ext_version")})
    return out


def browser_main(argv) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "setup":
        print(f"registered the WinSight browser link for {', '.join(REG_KEYS)}: {setup()}")
        print("Now add the WinSight Tab Monitor extension to the browser (see the README).")
        return 0
    if cmd == "remove":
        remove()
        print("browser link unregistered")
        return 0
    if cmd == "status":
        for browser, mf in registered().items():
            print(f"{browser:7s} {'registered' if mf else 'not registered'}{f' ({mf})' if mf else ''}")
        live = linked_browsers()
        print("linked now: " + (", ".join(f"{b['browser']} ({b['tabs']} tabs, extension {b['extension']})"
                                          for b in live) if live else "none"))
        return 0
    print("usage: browser setup | remove | status")
    return 2
