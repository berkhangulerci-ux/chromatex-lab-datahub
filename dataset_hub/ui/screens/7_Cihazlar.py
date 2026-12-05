"""Cihazlar + OTA durumu."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from db import ROOT, init_db

st.set_page_config(page_title="Cihazlar", layout="wide")
from ui_chrome import apply_shared_ui_chrome, safe_dataframe  # noqa: E402

apply_shared_ui_chrome()
init_db()
st.title("Cihazlar")
st.page_link("screens/0_Tablet_APK.py", label="Tablet APK — boş tablete indir")

devices_path = ROOT / "devices.json"

if devices_path.exists():
    data = json.loads(devices_path.read_text(encoding="utf-8"))
    devices = list((data.get("devices") or {}).values())
    st.subheader(f"Kayıtlı cihazlar ({len(devices)})")
    safe_dataframe(devices, use_container_width=True)
else:
    st.info("devices.json yok")

st.caption("APK indirme ve sürüm bilgisi Tablet APK sayfasındadır.")
