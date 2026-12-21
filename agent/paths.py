"""Where the agent keeps its files.

Run from the project folder (research / development) everything stays relative to the current
directory, as before: data/raw, models, data/agent_cloud.json. Installed with the Windows
installer (a PyInstaller build, ``sys.frozen``), the program folder is read-only for the agent:
models ship inside it, and telemetry, log and server settings live in %LOCALAPPDATA%\\WinSight.
"""
import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
# Files bundled with the packaged agent (models) are unpacked under sys._MEIPASS.
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def data_home() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "WinSight"


def default_out() -> Path:
    return data_home() / "raw" if FROZEN else Path("data") / "raw"


def default_models() -> Path:
    return RESOURCE_DIR / "models" if FROZEN else Path("models")


def default_cloud_config() -> Path:
    return data_home() / "agent_cloud.json" if FROZEN else Path("data") / "agent_cloud.json"


def browser_dir() -> Path:
    """Files shared by the browser helper (native messaging host) and the agent. Always under
    %LOCALAPPDATA%: the helper is started by the browser, not from the project folder."""
    return data_home() / "browser"


def default_log_file() -> str | None:
    return str(data_home() / "agent.log") if FROZEN else None


# The installed agent keeps 3 days of telemetry; a research run keeps everything.
DEFAULT_RETENTION_HOURS = 72.0 if FROZEN else 0.0
