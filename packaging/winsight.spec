# PyInstaller build of WinSight: four programs sharing one folder.
#   WinSightAgent.exe        background agent, no window (started at logon)
#   winsight.exe             console tool: connect / enroll / status / browser setup
#   WinSightDashboard.exe    offline dashboard window for this PC (pywebview + WebView2)
#   WinSightBrowserHost.exe  browser link, started by Chrome / Edge for the WinSight extension
# Build with packaging\build.ps1 (uses the clean .venv-build environment).
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
MODELS = ROOT / "models"
assert (MODELS / "live_meta.json").exists(), "train the models first (python -m ml.train_baselines)"

common = dict(
    pathex=[str(ROOT)],
    # Only what live inference needs: the trained models and their metadata.
    datas=[(str(p), "models") for p in MODELS.glob("*") if p.suffix in (".joblib", ".json")]
          + collect_data_files("xgboost"),
    # XGBoost loads its native library from xgboost/lib at import time.
    binaries=collect_dynamic_libs("xgboost", destdir="xgboost/lib"),
    hiddenimports=[
        "win32timezone",                       # event-log timestamps (pywin32)
        "ml.hybrid", "ml.conformal",           # imported lazily by the live engine
        *collect_submodules("xgboost"),        # unpickling the saved models
        *collect_submodules("sklearn.preprocessing"),
        *collect_submodules("sklearn.pipeline"),
        *collect_submodules("sklearn.linear_model"),
        *collect_submodules("sklearn.impute"),
        *collect_submodules("sklearn.ensemble"),
    ],
    excludes=[
        "shap", "torch", "matplotlib", "tkinter", "IPython", "jupyter", "notebook", "pytest",
        "fastapi", "uvicorn", "starlette", "sqlalchemy", "pywebpush", "server", "injector",
        "ml.train_baselines", "ml.train_temporal", "ml.cross_machine",
        # pywebview uses Windows' WebView2 through WinForms; leave out the other GUI toolkits.
        "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy", "gi", "cefpython3",
    ],
    noarchive=False,
)

agent_a = Analysis([str(ROOT / "packaging" / "winsight_agent.py")], **common)
cli_a = Analysis([str(ROOT / "packaging" / "winsight_cli.py")], **common)
# The dashboard page: its own files plus the website's stylesheet and shared UI script, inlined at start-up.
dash_a = Analysis([str(ROOT / "packaging" / "winsight_dashboard.py")],
                  **{**common, "datas": common["datas"]
                     + [(str(p), "desktop/ui") for p in (ROOT / "desktop" / "ui").glob("*.*")]
                     + [(str(ROOT / "web" / f), "web") for f in ("style.css", "ui.js")]})

# The browser helper needs only the standard library and psutil (small, starts fast).
host_a = Analysis([str(ROOT / "packaging" / "winsight_browser_host.py")],
                  **{**common, "datas": [], "binaries": [], "hiddenimports": [],
                     "excludes": common["excludes"] + ["numpy", "pandas", "sklearn", "xgboost", "joblib",
                                                       "scipy", "webview", "cryptography", "requests"]})

exe_kw = dict(debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
              version=str(ROOT / "packaging" / "version_info.txt"))
agent_exe = EXE(PYZ(agent_a.pure), agent_a.scripts, [], exclude_binaries=True,
                name="WinSightAgent", console=False, **exe_kw)
cli_exe = EXE(PYZ(cli_a.pure), cli_a.scripts, [], exclude_binaries=True,
              name="winsight", console=True, **exe_kw)
dash_exe = EXE(PYZ(dash_a.pure), dash_a.scripts, [], exclude_binaries=True,
               name="WinSightDashboard", console=False, **exe_kw)

# Console program: the browser talks to it over stdin/stdout (it starts it without a window).
host_exe = EXE(PYZ(host_a.pure), host_a.scripts, [], exclude_binaries=True,
               name="WinSightBrowserHost", console=True, **exe_kw)

COLLECT(agent_exe, agent_a.binaries, agent_a.datas,
        cli_exe, cli_a.binaries, cli_a.datas,
        dash_exe, dash_a.binaries, dash_a.datas,
        host_exe, host_a.binaries, host_a.datas,
        strip=False, upx=False, name="WinSight")
