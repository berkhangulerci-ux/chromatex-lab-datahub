"""Dataset Hub ingest API lifecycle — status / start / stop (:8787).

Streamlit UI (:8788) is left alone; this module controls ``receive_server.py``.
"""

from __future__ import annotations

import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
API_PORT = 8787
UI_PORT = 8788
API_URL = f"http://127.0.0.1:{API_PORT}/"
PID_FILE = ROOT / ".hub_api.pid"
LOG_FILE = ROOT / "hub_api.log"


def port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.2) -> bool:
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def api_healthy(timeout: float = 0.45) -> bool:
    try:
        with urllib.request.urlopen(API_URL, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def hub_status() -> dict[str, Any]:
    # Probe socket first. On some Windows setups closed ports time out instead of
    # RST'ing — skip HTTP when the port is down so tray polls stay cheap.
    port_up = port_listening(API_PORT)
    healthy = api_healthy() if port_up else False
    running = healthy or port_up
    # Avoid port→PID lookup when nothing is listening (poll path).
    pid = _read_pid()
    if pid is None and port_up:
        pid = pid_on_port(API_PORT)
    return {
        "running": running,
        "healthy": healthy,
        "port": API_PORT,
        "url": API_URL.rstrip("/"),
        "ui_running": port_listening(UI_PORT),
        "ui_port": UI_PORT,
        "pid": pid,
        "label": "Çalışıyor" if running else "Durdu",
    }


def _read_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None
    return pid if _pid_alive(pid) else None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        # OpenProcess is cheap; avoid spawning tasklist on every poll.
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return False
    try:
        import os

        os.kill(pid, 0)
        return True
    except OSError:
        return False


def pid_on_port(port: int) -> int | None:
    """Resolve listening PID for *port*.

    On Windows, never use ``Get-NetTCPConnection`` — it frequently hangs and
    can freeze the machine when polled from the tray / Streamlit fragment.
    Prefer ``netstat`` (fast, bounded).
    """
    if sys.platform == "win32":
        try:
            r = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        port_token = f":{port}"
        for line in (r.stdout or "").splitlines():
            parts = line.split()
            # TCP  0.0.0.0:8787  0.0.0.0:0  LISTENING  1234
            if len(parts) < 5 or parts[0].upper() != "TCP":
                continue
            if parts[3].upper() != "LISTENING":
                continue
            local = parts[1]
            if not local.endswith(port_token):
                continue
            # Exact port match (avoid :8787 matching :18787).
            if local.rsplit(":", 1)[-1] != str(port):
                continue
            try:
                return int(parts[4])
            except ValueError:
                return None
        return None

    pid = _pid_via_lsof(port)
    if pid is not None:
        return pid
    return _pid_via_ss(port)


def _pid_via_lsof(port: int) -> int | None:
    try:
        r = subprocess.run(
            ["lsof", "-ti", f"tcp:{port}"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (r.stdout or "").strip().splitlines()
    if text and text[0].isdigit():
        return int(text[0])
    return None


def _pid_via_ss(port: int) -> int | None:
    """Linux fallback when ``lsof`` is not installed (typical on a headless hub)."""
    import re

    try:
        r = subprocess.run(
            ["ss", "-ltnp", f"sport = :{port}"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"pid=(\d+)", r.stdout or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _kill_pid(pid: int) -> None:
    if pid <= 0:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )
    else:
        import os
        import signal

        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def start_hub_api(*, wait_s: float = 8.0) -> dict[str, Any]:
    """Start ``receive_server.py`` detached if not already up."""
    st = hub_status()
    if st["running"]:
        return {"ok": True, "already": True, **st}

    creationflags = 0
    kwargs: dict[str, Any] = {
        "cwd": str(ROOT),
        "stdin": subprocess.DEVNULL,
    }
    log_f = LOG_FILE.open("a", encoding="utf-8")
    try:
        kwargs["stdout"] = log_f
        kwargs["stderr"] = subprocess.STDOUT
        if sys.platform == "win32":
            # Detach so Streamlit / tray parent exit does not kill the API.
            creationflags = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
            )
            kwargs["creationflags"] = creationflags
            kwargs["close_fds"] = True
        else:
            kwargs["start_new_session"] = True

        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "receive_server.py")],
            **kwargs,
        )
    finally:
        try:
            log_f.close()
        except OSError:
            pass
    try:
        PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    except OSError:
        pass

    deadline = time.time() + wait_s
    while time.time() < deadline:
        time.sleep(0.25)
        if hub_status()["running"]:
            return {"ok": True, "already": False, "pid": proc.pid, **hub_status()}

    return {
        "ok": False,
        "already": False,
        "pid": proc.pid,
        "error": f"API {API_PORT} zaman aşımı — {LOG_FILE.name} kontrol edin",
        **hub_status(),
    }


def stop_hub_api() -> dict[str, Any]:
    """Stop ingest API listening on :8787 (does not stop Streamlit UI)."""
    st = hub_status()
    if not st["running"] and not st.get("pid"):
        if PID_FILE.exists():
            try:
                PID_FILE.unlink()
            except OSError:
                pass
        return {"ok": True, "already": True, **hub_status()}

    pids: list[int] = []
    for candidate in (_read_pid(), pid_on_port(API_PORT), st.get("pid")):
        if isinstance(candidate, int) and candidate > 0 and candidate not in pids:
            pids.append(candidate)

    for pid in pids:
        _kill_pid(pid)

    if PID_FILE.exists():
        try:
            PID_FILE.unlink()
        except OSError:
            pass

    deadline = time.time() + 5.0
    while time.time() < deadline:
        time.sleep(0.2)
        if not hub_status()["running"]:
            return {"ok": True, "already": False, "killed": pids, **hub_status()}

    return {
        "ok": not hub_status()["running"],
        "already": False,
        "killed": pids,
        "error": None if not hub_status()["running"] else "Süreç hâlâ ayakta",
        **hub_status(),
    }
