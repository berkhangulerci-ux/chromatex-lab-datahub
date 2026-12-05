"""Kayıt detay formu kumaş kodlarını gösterir ve makina no kaydeder.

Canlı inbox'a yazmaz. Temp klasör kullanır.
"""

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

    tmp = Path(tempfile.mkdtemp(prefix="hub-detail-codes-"))
    db.DB_PATH = tmp / "hub.sqlite"
    db._INITIALIZED_PATHS.discard(db.DB_PATH)
    hub_store.INBOX = tmp / "inbox"
    folder = hub_store.INBOX / "20261130" / "detail-one"
    folder.mkdir(parents=True)
    Image.new("RGB", (24, 16), (30, 60, 90)).save(folder / "cap.jpg", format="JPEG", quality=80)
    rec = {
        "record_id": "detail-one",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "operator": "Ayşe",
        "label": "normal_kumas",
        "fabric_type": "Suprem",
        "fabric_state": "ham",
        "fabric_color": "Ekru",
        "calibration_batch_id": "batch-test",
        "train_eligible": True,
        "fabric_codes": {"parti_no": "P1234567-01", "orgu_kodu": "ORG-1"},
        "capture": {"client_type": "android", "image_file": "cap.jpg"},
        "stored_image": "cap.jpg",
    }
    (folder / "record.json").write_text(json.dumps(rec), encoding="utf-8")
    if hub_store.rebuild_index() != 1:
        _fail("seed")

    page = Path(__file__).resolve().parent / "ui" / "screens" / "_Kayit_Detay.py"
    at = AppTest.from_file(str(page), default_timeout=40)
    at.query_params["record_id"] = "detail-one"
    at.run()
    if at.exception:
        _fail(f"run {at.exception}")

    labels = [widget.label for widget in at.text_input]
    for name in ("Örgü kodu", "Sipariş No", "İş emri No", "Makina No", "Parti No"):
        if name not in labels:
            _fail(f"formda yok: {name} / {labels}")

    by_label = {widget.label: widget for widget in at.text_input}
    if by_label["Parti No"].value != "P1234567-01":
        _fail(f"parti ön dolu değil: {by_label['Parti No'].value}")
    if by_label["Örgü kodu"].value != "ORG-1":
        _fail("örgü ön dolu değil")

    by_label["Makina No"].set_value("M-42")
    by_label["Sipariş No"].set_value("SIP-9")
    by_label["İş emri No"].set_value("IE-9")
    save = next(button for button in at.button if button.label == "Kaydet")
    save.click().run()
    if at.exception:
        _fail(f"save {at.exception}")

    saved = json.loads((folder / "record.json").read_text(encoding="utf-8"))
    codes = saved.get("fabric_codes") or {}
    if codes.get("makina_no") != "M-42":
        _fail(f"makina yazılmadı {codes}")
    if codes.get("sip_no") != "SIP-9" or codes.get("isemri_no") != "IE-9":
        _fail(f"sip/iş emri {codes}")
    if codes.get("parti_no") != "P1234567-01" or codes.get("orgu_kodu") != "ORG-1":
        _fail(f"eski kod silindi {codes}")
    print("detail fabric codes OK")


if __name__ == "__main__":
    main()
