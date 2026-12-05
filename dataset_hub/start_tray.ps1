# Dataset Hub — Windows sistem tepsisi (sağ alt)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

python -c "import fastapi, uvicorn, pystray, PIL" 2>$null
if ($LASTEXITCODE -ne 0) {
    python -m pip install -q -r requirements.txt -r requirements-tray.txt
}
Write-Host "Dataset Hub tray basliyor (API :8787 start/stop)..."
python hub_tray_app.py
