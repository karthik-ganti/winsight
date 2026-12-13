"""Start the agent hidden at every logon (per user, no admin rights needed).

    python -m agent install [--retention-hours 72] [--no-actions] [--machine-id laptop2]
    python -m agent status
    python -m agent uninstall

`install` writes a small VBScript into the user's Startup folder that launches
`pythonw -m agent` without a console window. The installed agent keeps its own
data in %LOCALAPPDATA%\\WinSight (separate from research data in data/raw, so the
retention limit can never delete collected datasets) and uses the trained models
and cloud settings of this project folder.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .main import machine_id_arg
from .paths import FROZEN, data_home

PROJECT = Path(__file__).resolve().parent.parent
LAUNCHER_NAME = "WinSight Agent.vbs"


def startup_dir() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"




def pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def agent_args(retention_hours: float, no_actions: bool, machine_id: str | None = None) -> list[str]:
    home = data_home()
    args = ["-m", "agent", "--quiet",
            "--out", str(home / "raw"),
            "--log-file", str(home / "agent.log"),
            "--models", str(PROJECT / "models"),
            "--cloud-config", str(PROJECT / "data" / "agent_cloud.json"),
            "--retention-hours", str(retention_hours)]
    if no_actions:
        args.append("--no-actions")
    if machine_id:
        args += ["--machine-id", machine_id]
    return args


def launcher_script(args: list[str]) -> str:
    def q(s: str) -> str:  # VBScript string literal; inner quotes doubled
        return '"' + s.replace('"', '""') + '"'
    cmd = " ".join(f'"{a}"' if " " in a else a for a in [pythonw(), *args])
    return ("' WinSight agent launcher (created by `python -m agent install`)\r\n"
            'Set sh = CreateObject("WScript.Shell")\r\n'
            f"sh.CurrentDirectory = {q(str(PROJECT))}\r\n"
            f"sh.Run {q(cmd)}, 0, False\r\n")


def heartbeat_status() -> str:
    beats = list((data_home() / "raw").glob("*/agent.heartbeat"))
    if not beats:
        return "not running"
    hb = json.loads(beats[0].read_text())
    age = time.time() - hb.get("ts", 0)
    return (f"running (pid {hb.get('pid')}, last heartbeat {age:.0f} s ago)" if age < 30
            else f"not running (last heartbeat {age / 60:.0f} min ago)")


def autostart_main(argv) -> None:
    ap = argparse.ArgumentParser(prog="agent", description="Start the WinSight agent at logon")
    ap.add_argument("command", choices=("install", "uninstall", "status"))
    ap.add_argument("--retention-hours", type=float, default=72)
    ap.add_argument("--no-actions", action="store_true", help="installed agent never runs remote actions")
    ap.add_argument("--machine-id", type=machine_id_arg, default=None,
                    help="name used instead of this PC's hostname (data folder, dashboard)")
    ap.add_argument("--no-start", action="store_true", help="install only, do not start now")
    ap.add_argument("--startup-dir", default=None, help=argparse.SUPPRESS)  # for tests
    args = ap.parse_args(argv)
    if FROZEN:  # installed with the Windows installer: it owns the logon shortcut
        if args.command == "status":
            print(f"agent: {heartbeat_status()}")
            print(f"data and log: {data_home()}")
        else:
            print("Use Windows Settings > Apps to uninstall WinSight; reinstall to change settings.")
        return
    target = Path(args.startup_dir or startup_dir()) / LAUNCHER_NAME

    if args.command == "install":
        if not (PROJECT / "models").exists():
            print("note: no trained models yet - the agent will run in collect-only mode")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(launcher_script(agent_args(args.retention_hours, args.no_actions, args.machine_id)), encoding="utf-8")
        print(f"installed: {target}")
        print(f"data and log: {data_home()}")
        if not args.no_start:
            subprocess.Popen(["wscript.exe", str(target)], close_fds=True)
            print("started in the background (python -m agent status to check)")
    elif args.command == "uninstall":
        if target.exists():
            target.unlink()
            print(f"removed {target}")
        else:
            print("not installed")
        print("a running agent keeps running until logoff; end pythonw.exe in Task Manager to stop it now")
    else:
        print(f"autostart: {'installed' if target.exists() else 'not installed'} ({target})")
        print(f"agent:     {heartbeat_status()}")
