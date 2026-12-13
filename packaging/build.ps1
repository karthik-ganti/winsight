# Build the WinSight agent installer: build\installer\WinSight-Agent-Setup-<version>.exe
#
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Server https://your-server
#
# One-time setup (a clean environment keeps PyTorch, SHAP and the server out of the installer;
# use the same scikit-learn / XGBoost versions that trained models\):
#   python -m venv .venv-build
#   .venv-build\Scripts\pip install pyinstaller numpy pandas scikit-learn xgboost joblib psutil pywin32 requests cryptography pywebview
#   winget install JRSoftware.InnoSetup --scope user
param([string]$Server = "")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Push-Location $PSScriptRoot
try {
    & "$root\.venv-build\Scripts\pyinstaller.exe" winsight.spec --noconfirm `
        --distpath "$root\build\dist" --workpath "$root\build\work"
    if ($LASTEXITCODE) { throw "PyInstaller failed" }
    $iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
              "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
            Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { throw "Inno Setup 6 not found: winget install JRSoftware.InnoSetup --scope user" }
    & $iscc "/DDefaultServer=$Server" winsight.iss
    if ($LASTEXITCODE) { throw "Inno Setup failed" }
} finally {
    Pop-Location
}
