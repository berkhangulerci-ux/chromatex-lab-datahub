#!/usr/bin/env bash
# ChromaTex Lab DataHub — macOS and Linux
set -euo pipefail
cd "$(dirname "$0")"
if ! python3 -c "import fastapi, uvicorn, streamlit, PIL, pandas, numpy, scipy" 2>/dev/null; then
  python3 -m pip install -q -r requirements.txt
fi
exec python3 start_hub.py "$@"
