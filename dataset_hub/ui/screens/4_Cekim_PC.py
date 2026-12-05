"""PC webcam çekim — aynı sahne kaydı standardı."""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from calibration_store import get_active_batch_id
from catalog_store import list_items
from db import ROOT, init_db
from validators import ensure_client_type, validate_parti_no, validate_record_fields
from catalog_store import active_values_map
from calibration_store import known_batch_ids

st.set_page_config(page_title="PC Çekim", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
init_db()
st.title("PC webcam çekim")
st.caption("Tablet ile aynı meta standardı · client_type=pc_webcam")

INBOX = ROOT / "inbox"

states = [i["value"] for i in list_items("fabric_state", active_only=True)]
labels = [i["value"] for i in list_items("label", active_only=True)]
types = [i["value"] for i in list_items("fabric_type", active_only=True)]
colors = [i["value"] for i in list_items("fabric_color", active_only=True)]

c1, c2 = st.columns([1, 1])
with c1:
    operator = st.text_input("Operatör", value="pc_ops")
    batch_id = st.text_input("calibration_batch_id", value=get_active_batch_id() or "")
    fabric_state = st.selectbox("Kumaş durumu", states)
    label = st.selectbox("Etiket", labels)
    fabric_type = st.selectbox("Kumaş cinsi", types)
    fabric_color = st.selectbox("Kumaş rengi", colors)
with c2:
    orgu = st.text_input("Örgü kodu")
    sip = st.text_input("Sipariş No")
    isemri = st.text_input("İş emri No")
    makina = st.text_input("Makina No")
    parti = st.text_input("Parti No (P9999999-99)")

img = st.camera_input("Webcam ile çek")
uploaded = st.file_uploader("veya dosya yükle", type=["jpg", "jpeg", "png"])

frame = img or uploaded
if frame and st.button("Hub’a kaydet", type="primary"):
    ok_p, err = validate_parti_no(parti)
    if not ok_p:
        st.error(err)
        st.stop()

    record_id = str(uuid.uuid4())
    now = datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")
    day = datetime.now().strftime("%Y%m%d")
    ext = Path(frame.name).suffix if getattr(frame, "name", None) else ".jpg"
    if not ext:
        ext = ".jpg"
    image_name = f"scene_capture_pc_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}"
    payload = frame.getvalue()

    record = {
        "record_id": record_id,
        "created_at": now,
        "operator": operator,
        "device_id": "pc-webcam-local",
        "calibration_batch_id": batch_id,
        "fabric_window_mm": 100,
        "train_eligible": False,
        "uploaded": True,
        "fabric_state": fabric_state,
        "label": label,
        "fabric_type": fabric_type,
        "fabric_color": fabric_color,
        "fabric_codes": {
            "orgu_kodu": orgu,
            "sip_no": sip,
            "isemri_no": isemri,
            "makina_no": makina,
            "parti_no": parti.strip().upper() if parti.strip() else "",
        },
        "capture": {
            "client_type": "pc_webcam",
            "device": {"device_id": "pc-webcam-local", "model": "PC Webcam", "app_version": "hub-ui"},
            "camera": {},
            "light": {},
            "image_file": image_name,
            "purpose": "scene_capture",
        },
        "received_at": datetime.now(timezone.utc).isoformat(),
        "stored_image": image_name,
    }
    record = ensure_client_type(record, default="pc_webcam")
    validation = validate_record_fields(
        record,
        known_batch_ids=known_batch_ids(),
        catalog=active_values_map(),
    )
    if not validation["ok"]:
        st.error("; ".join(validation["errors"]))
        st.stop()
    if validation["flags"]:
        record["hub_flags"] = validation["flags"]
        record["hub_warnings"] = validation["warnings"]

    dest = INBOX / day / record_id
    dest.mkdir(parents=True, exist_ok=True)
    image_file = dest / image_name
    image_file.write_bytes(payload)
    try:
        from hub_store import bake_exif_upright, upsert_record_index, write_thumb

        bake_exif_upright(image_file)
    except Exception:
        pass
    (dest / "record.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        from hub_store import upsert_record_index, write_thumb

        write_thumb(image_file, dest)
        upsert_record_index(dest, record)
    except Exception:
        pass
    st.success(f"Kaydedildi: {record_id}")
    st.image(payload)
    if validation["warnings"]:
        st.warning(validation["warnings"])
