"""Galeri arayüzü: raflar grid'den önce, temp veritabanı. Canlı inbox'a yazmaz."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

import db
import hub_store


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def main() -> None:
    from streamlit.testing.v1 import AppTest

    tmp = Path(tempfile.mkdtemp(prefix="hub-gallery-ui-"))
    db.DB_PATH = tmp / "hub.sqlite"
    db._INITIALIZED_PATHS.discard(db.DB_PATH)
    hub_store.INBOX = tmp / "inbox"
    folder = hub_store.INBOX / "20261130" / "ui-one"
    folder.mkdir(parents=True)
    Image.new("RGB", (30, 20), (20, 80, 40)).save(folder / "cap.jpg", format="JPEG", quality=80)
    rec = {
        "record_id": "ui-one",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "operator": "Ayşe",
        "label": "normal_kumas",
        "fabric_type": "Suprem",
        "fabric_state": "ham",
        "fabric_color": "Ekru",
        "train_eligible": True,
        "fabric_codes": {"parti_no": "P1234567-01"},
        "capture": {"client_type": "android", "image_file": "cap.jpg"},
        "stored_image": "cap.jpg",
    }
    (folder / "record.json").write_text(json.dumps(rec), encoding="utf-8")
    if hub_store.rebuild_index() != 1:
        _fail("seed")

    page = Path(__file__).resolve().parent / "ui" / "screens" / "3_Galeri.py"
    at = AppTest.from_file(str(page), default_timeout=40)
    at.run()
    if at.exception:
        _fail(f"run {at.exception}")
    pills = list(at.pills)
    if len(pills) != 1:
        _fail(f"pills {len(pills)}")
    if list(at.radio):
        _fail("radio still on page")
    if pills[0].value != "yeniler":
        _fail(f"default album {pills[0].value}")
    labels = " ".join(pills[0].options)
    for name in ("Yeniler", "Benimkiler", "Hatalılar", "Arşiv", "Döndür", "Tümü"):
        if name not in labels and name not in " ".join(pills[0].formatted_values or []):
            # options are raw keys; formatted labels live on the proto via format_func
            shown = pills[0].format_func("yeniler") if pills[0].value else ""
            if name == "Yeniler" and "Yeniler" not in str(shown):
                _fail(f"missing {name} in {shown}")
    formatted = [pills[0].format_func(key) for key in ("yeniler", "benimkiler", "hatalilar", "arsiv", "dondur", "tumu")]
    blob = " | ".join(formatted)
    for name in ("Yeniler", "Benimkiler", "Hatalılar", "Arşiv", "Döndür", "Tümü"):
        if name not in blob:
            _fail(f"raf etiketi yok: {name} / {blob}")

    order: list[str] = []

    def walk(node) -> None:
        kind = getattr(node, "type", "")
        if kind == "button_group":
            order.append("pills")
        label = getattr(node, "label", "")
        if kind == "button" and label == "Aç":
            order.append("open")
        kids = getattr(node, "children", None)
        if isinstance(kids, dict):
            for group in kids.values():
                for child in group:
                    walk(child)

    walk(at.main)
    if "pills" not in order or "open" not in order or order.index("pills") > order.index("open"):
        _fail(f"raf sırası {order[:8]}")

    at.pills[0].set_value("tumu").run()
    if at.exception:
        _fail(f"tumu {at.exception}")
    captions = " ".join(c.value for c in at.caption)
    if "1 kayıt" not in captions:
        _fail(f"caption {captions}")
    print("gallery ui OK")


if __name__ == "__main__":
    main()
