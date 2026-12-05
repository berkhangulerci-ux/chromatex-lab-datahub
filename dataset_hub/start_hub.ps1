# Dataset Hub — Windows. Same entry as start_hub.sh: python start_hub.py
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

python -c "import fastapi, uvicorn, streamlit, PIL, pandas, numpy, scipy" 2>$null
if ($LASTEXITCODE -ne 0) {
    python -m pip install -q -r requirements.txt
}
python start_hub.py @args
