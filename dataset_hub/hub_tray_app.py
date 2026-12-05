"""Desktop tray — Dataset Hub API start/stop/status.

Works in a graphical session (Windows, macOS, Linux). A headless server uses
start_hub.py or the sample units in deploy/ instead.

  python hub_tray_app.py

İkon rengi: yeşil = API çalışıyor, kırmızı = durdu.
Menü: Başlat / Durdur / Yönetim UI / Durumu yenile / Çıkış
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hub_lifecycle import API_PORT, UI_PORT, hub_status, start_hub_api, stop_hub_api  # noqa: E402

try:
    import pystray
    from PIL import Image, ImageDraw
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "hub_tray_app için pystray + pillow gerekli:\n"
        "  python -m pip install -r requirements-tray.txt"
    ) from exc


def _icon(running: bool) -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fill = (61, 207, 122, 255) if running else (196, 91, 91, 255)
    rim = (26, 47, 40, 255)
    draw.ellipse((4, 4, size - 5, size - 5), fill=rim)
    draw.ellipse((12, 12, size - 13, size - 13), fill=fill)
    return img


class HubTray:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cached_running = False
        self.icon = pystray.Icon(
            "dataset-hub",
            _icon(False),
            "Dataset Hub",
            menu=self._menu(),
        )
        self._stop_poll = threading.Event()

    def _menu(self) -> pystray.Menu:
        return pystray.Menu(
            pystray.MenuItem(lambda item: self._title(), lambda: None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Başlat", self._on_start, enabled=lambda item: not self._running()),
            pystray.MenuItem("Durdur", self._on_stop, enabled=lambda item: self._running()),
            pystray.MenuItem("Yönetim UI (8788)", self._on_open_ui),
            pystray.MenuItem("Durumu yenile", self._on_refresh),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Çıkış", self._on_quit),
        )

    def _running(self) -> bool:
        # Menu enabled= lambdas can fire often — use cache, not live hub_status().
        with self._lock:
            return self._cached_running

    def _title(self) -> str:
        if self._running():
            return f"Dataset Hub · çalışıyor (:{API_PORT})"
        return f"Dataset Hub · durdu (:{API_PORT})"

    def _refresh_icon(self) -> None:
        st = hub_status()
        running = bool(st["running"])
        with self._lock:
            self._cached_running = running
        self.icon.icon = _icon(running)
        self.icon.title = (
            f"Dataset Hub · çalışıyor (:{API_PORT})"
            if running
            else f"Dataset Hub · durdu (:{API_PORT})"
        )
        self.icon.update_menu()

    def _on_start(self, _icon=None, _item=None) -> None:
        def work() -> None:
            start_hub_api()
            self._refresh_icon()

        threading.Thread(target=work, daemon=True).start()

    def _on_stop(self, _icon=None, _item=None) -> None:
        def work() -> None:
            stop_hub_api()
            self._refresh_icon()

        threading.Thread(target=work, daemon=True).start()

    def _on_open_ui(self, _icon=None, _item=None) -> None:
        st = hub_status()
        if not st.get("ui_running"):
            # UI yoksa arka planda streamlit başlat
            creationflags = 0
            kwargs = {"cwd": str(ROOT)}
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
                kwargs["creationflags"] = creationflags
                kwargs["close_fds"] = True
            else:
                kwargs["start_new_session"] = True
            log = (ROOT / "hub_ui.log").open("a", encoding="utf-8")
            try:
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "streamlit",
                        "run",
                        str(ROOT / "ui" / "app.py"),
                        "--server.port",
                        str(UI_PORT),
                        "--server.headless",
                        "true",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    **kwargs,
                )
            finally:
                log.close()
            time.sleep(1.5)
        webbrowser.open(f"http://127.0.0.1:{UI_PORT}")

    def _on_refresh(self, _icon=None, _item=None) -> None:
        self._refresh_icon()

    def _on_quit(self, _icon=None, _item=None) -> None:
        self._stop_poll.set()
        self.icon.stop()

    def _poll(self) -> None:
        while not self._stop_poll.wait(4.0):
            try:
                self._refresh_icon()
            except Exception:
                pass

    def run(self) -> None:
        self._refresh_icon()
        threading.Thread(target=self._poll, daemon=True).start()
        self.icon.run()


def main() -> None:
    HubTray().run()


if __name__ == "__main__":
    main()
