"""QC eşikleri."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from db import init_db
from thresholds import DEFAULTS, load_thresholds, save_thresholds

st.set_page_config(page_title="Eşikler", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
init_db()
st.title("QC eşikleri")

th = load_thresholds()
edited = {}
for key, default in DEFAULTS.items():
    edited[key] = st.number_input(key, value=float(th.get(key, default)))

if st.button("Kaydet", type="primary"):
    save_thresholds(edited)
    st.success("thresholds.json güncellendi")
