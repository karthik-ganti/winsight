# PyInstaller build of the WinSight agent: two programs sharing one folder.
#   WinSightAgent.exe  background agent, no window (started at logon)
#   winsight.exe       console tool: connect / enroll / status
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
    ],
    noarchive=False,
)

agent_a = Analysis([str(ROOT / "packaging" / "winsight_agent.py")], **common)
cli_a = Analysis([str(ROOT / "packaging" / "winsight_cli.py")], **common)

exe_kw = dict(debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
              version=str(ROOT / "packaging" / "version_info.txt"))
agent_exe = EXE(PYZ(agent_a.pure), agent_a.scripts, [], exclude_binaries=True,
                name="WinSightAgent", console=False, **exe_kw)
cli_exe = EXE(PYZ(cli_a.pure), cli_a.scripts, [], exclude_binaries=True,
              name="winsight", console=True, **exe_kw)

COLLECT(agent_exe, agent_a.binaries, agent_a.datas,
        cli_exe, cli_a.binaries, cli_a.datas,
        strip=False, upx=False, name="WinSight")
