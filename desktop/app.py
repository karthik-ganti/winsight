"""WinSight Dashboard: a desktop window that shows this PC's own WinSight data, with no internet.

The phone dashboard needs the cloud server. This window reads the files the agent writes on the
PC itself (desktop/data.py) and so keeps working offline. It uses pywebview, which shows the page
in Windows' built-in WebView2 engine. The page is passed in as a string and talks to Python
through pywebview's in-process bridge, so no network port is opened.

    python -m desktop                 # the agent's default data folder
    python -m desktop --data data/raw # a different folder (e.g. a development checkout)
"""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

import psutil

from agent import paths
from agent.actions import ProcessActions
from desktop.data import LocalData

log = logging.getLogger("desktop")
UI_DIR = paths.RESOURCE_DIR / "desktop" / "ui"
STYLE = paths.RESOURCE_DIR / "web" / "style.css"
SHARED_UI = paths.RESOURCE_DIR / "web" / "ui.js"  # labels and building blocks shared with the website
LOCAL_ACTIONS = ("suspend", "resume", "lower_priority", "terminate", "close_tab", "discard_tab")


def default_data_dir() -> Path:
    if paths.FROZEN:
        return paths.data_home() / "raw"
    # A development checkout records to data/raw unless the agent was told otherwise.
    installed = paths.data_home() / "raw"
    return installed if installed.is_dir() else Path("data") / "raw"


def build_page(start: str = "") -> str:
    """index.html with the shared stylesheet and scripts inlined (one self-contained page)."""
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    style = STYLE.read_text(encoding="utf-8") + "\n" + (UI_DIR / "desktop.css").read_text(encoding="utf-8")
    script = SHARED_UI.read_text(encoding="utf-8") + "\n" + (UI_DIR / "app.js").read_text(encoding="utf-8")
    if start:  # open on a given page, e.g. "history" or "incident/<id>"
        script = f"location.hash = {json.dumps('#/' + start)};\n" + script
    return (html.replace("/*STYLE*/", style)
                .replace("/*SCRIPT*/", script))


def start_agent() -> str:
    """Start the agent the same way Windows does at logon (keeps its options, e.g. --no-actions)."""
    startup = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    for name in ("WinSight Agent.lnk", "WinSight Agent.vbs"):  # installed / development setup
        if (startup / name).exists():
            os.startfile(startup / name)
            return "Starting the agent. Live data appears within about 30 seconds."
    return "The agent is not set up to start at logon. Reinstall WinSight, or run: python -m agent install"


def _webview_pids() -> set[int]:
    pids = set()
    for c in psutil.Process().children(recursive=True):
        try:
            if c.name().lower() == "msedgewebview2.exe":
                pids.add(c.pid)
        except psutil.Error:
            pass
    return pids


class Api:
    """Methods the page calls as window.pywebview.api.<name>(...). Everything here runs locally.

    Attributes start with an underscore so pywebview does not expose them to the page.
    """

    def __init__(self, data_dir: Path):
        self._data = LocalData(data_dir)
        self._actions: ProcessActions | None = None

    def _process_actions(self) -> ProcessActions | None:
        d = self._data.machine_dir()
        if d is None:
            return None
        if self._actions is None or self._actions.suspended_file.parent != d:
            self._actions = ProcessActions(d)
        return self._actions

    def status(self) -> dict:
        from agent.browser_link import LINK
        LINK.refresh(write_usage=False)  # names the tabs behind browser processes, if the extension is linked
        out = self._data.status()
        pa = self._process_actions()
        out["suspended"] = pa.suspended_list() if pa else []
        return out

    def history(self, minutes: float = 60) -> dict:
        return self._data.history(minutes=min(max(float(minutes), 5), 24 * 60))

    def incidents(self) -> list[dict]:
        return self._data.incidents(200)

    def incident(self, incident_id: str) -> dict | None:
        return self._data.incident(str(incident_id))

    def act(self, action: str, pid: int, name: str = "", create_time: float | None = None,
            tree: bool = False, tab_id: int | None = None, site: str | None = None) -> dict:
        """Suspend / resume / lower priority / end a process. The user is at this PC and confirmed
        in the dialog; the same safety checks as remote commands still apply (protected system
        processes, other users' processes and WinSight itself are refused)."""
        if action not in LOCAL_ACTIONS:
            return {"ok": False, "detail": "unknown action"}
        pa = self._process_actions() or ProcessActions(paths.data_home())
        # This window's own WebView2 processes (msedgewebview2.exe) are off limits too.
        pa.protected_pids |= _webview_pids()
        target = {"pid": pid, "name": name, "create_time": create_time, "tree": bool(tree),
                  "tab_id": tab_id, "site": site}
        ok, why = pa.check_target(target)
        if not ok:
            return {"ok": False, "detail": why}
        try:
            detail = pa.execute(action, target)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            if type(exc).__name__ == "AccessDenied":
                from agent.actions import admin_refusal
                return {"ok": False, "detail": admin_refusal(name or "This program")}
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
        log.info("local action: %s", detail)
        return {"ok": True, "detail": detail}

    def start_agent(self) -> str:
        return start_agent()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="desktop", description="WinSight offline dashboard")
    ap.add_argument("--data", default=None, help="agent data folder (default: the agent's)")
    ap.add_argument("--debug", action="store_true", help="enable the WebView developer tools")
    ap.add_argument("--page", default="", help=argparse.SUPPRESS)  # e.g. history (for screenshots)
    args = ap.parse_args(argv)
    import webview  # imported late: the tests use Api without a GUI

    data_dir = Path(args.data) if args.data else default_data_dir()
    webview.create_window("WinSight", html=build_page(args.page), js_api=Api(data_dir),
                          width=1120, height=800, min_size=(720, 520), background_color="#f4f6fa")
    webview.start(gui="edgechromium", debug=args.debug, private_mode=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
