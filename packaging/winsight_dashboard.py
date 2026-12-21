"""Entry point of WinSightDashboard.exe: the offline desktop dashboard (a window, no console).

Shows this PC's own WinSight data without the internet (see desktop/app.py). A windowless
program has nowhere to print an error, so a crash is written to dashboard-crash.log in
%LOCALAPPDATA%\\WinSight and shown in a message box.
"""
import ctypes
import os
import sys
import time
import traceback

for name in ("stdout", "stderr"):
    if getattr(sys, name) is None:
        setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))

from agent.lowfootprint import limit_math_threads

limit_math_threads()  # about 1 GB less committed memory on a 16-thread PC

try:
    from desktop.app import main
    code = main()
except SystemExit:
    raise
except BaseException:  # noqa: BLE001 - record anything that would otherwise vanish
    from agent.paths import data_home
    data_home().mkdir(parents=True, exist_ok=True)
    log = data_home() / "dashboard-crash.log"
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{traceback.format_exc()}\n")
    ctypes.windll.user32.MessageBoxW(
        None, "The WinSight Dashboard could not start. It needs the Microsoft Edge WebView2 "
              f"runtime, which Windows 10 and 11 normally include.\n\nDetails: {log}",
        "WinSight Dashboard", 0x10)
    os._exit(1)
raise SystemExit(code)
