"""Entry point of WinSightAgent.exe: the background agent (no console window).

Started at logon by the Startup shortcut the installer creates. Settings, telemetry and log are
in %LOCALAPPDATA%\\WinSight (see agent/paths.py). A windowless program has nowhere to show an
error, so a crash is written to agent-crash.log there.
"""
import os
import sys
import time
import traceback

# A windowless program has no stdout/stderr; anything printed would raise.
for name in ("stdout", "stderr"):
    if getattr(sys, name) is None:
        setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))

from agent.lowfootprint import limit_math_threads

limit_math_threads()  # about 1 GB less committed memory on a 16-thread PC

try:
    from agent.main import main
    code = main()
except SystemExit:
    raise
except BaseException:  # noqa: BLE001 - record anything that would otherwise vanish
    from agent.paths import data_home
    data_home().mkdir(parents=True, exist_ok=True)
    with open(data_home() / "agent-crash.log", "a", encoding="utf-8") as f:
        f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{traceback.format_exc()}\n")
    os._exit(1)  # do not wait for collector threads that may still be running
raise SystemExit(code)
