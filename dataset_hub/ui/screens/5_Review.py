"""QC kayıt detayına taşındı. Bu sayfa menüde yoktur."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

st.set_page_config(page_title="Review", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
st.title("Review")
st.info("QC artık açık kaydın detayındadır. Galeriden kaydı açın.")
if st.button("Galeri"):
    st.switch_page("screens/3_Galeri.py")
