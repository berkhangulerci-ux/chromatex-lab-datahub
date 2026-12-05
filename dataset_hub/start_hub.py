"""Start ChromaTex Lab DataHub on Windows, macOS, and Linux.

  python start_hub.py
  python start_hub.py --api-only
  python start_hub.py --ui-only

The ingest API is detached. Streamlit stays in the foreground.
Ctrl+C stops the UI and leaves the API running.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hub_lifecycle import API_PORT, UI_PORT, start_hub_api  # noqa: E402


def _seed() -> None:
    subprocess.run(
        [sys.executable, str(ROOT / "seed_v1_calibration.py")],
        cwd=str(ROOT),
        check=True,
    )


def _run_ui() -> int:
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(ROOT / "ui" / "app.py"),
        "--server.port",
        str(UI_PORT),
        "--server.address",
        "0.0.0.0",
        "--server.headless",
        "true",
    ]
    print(f"UI   -> http://0.0.0.0:{UI_PORT}")
    return subprocess.call(cmd, cwd=str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="Start ChromaTex Lab DataHub")
    parser.add_argument("--api-only", action="store_true", help="Detached ingest API, no UI")
    parser.add_argument("--ui-only", action="store_true", help="Streamlit only")
    args = parser.parse_args()
    if args.api_only and args.ui_only:
        print("Use only one of --api-only or --ui-only", file=sys.stderr)
        return 2

    _seed()
    if not args.ui_only:
        result = start_hub_api()
        if not result.get("ok"):
            print(result.get("error") or "API failed to start", file=sys.stderr)
            return 1
        state = "already up" if result.get("already") else "started"
        print(f"API  -> http://0.0.0.0:{API_PORT} ({state})")
    if args.api_only:
        return 0
    return _run_ui()


if __name__ == "__main__":
    raise SystemExit(main())
