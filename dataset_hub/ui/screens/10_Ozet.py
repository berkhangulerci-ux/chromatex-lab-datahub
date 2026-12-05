"""Laboratuvar özeti. Sayaçlar indeks sorgusudur."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from calibration_store import get_active_batch_id, list_batches
from catalog_store import list_items
from db import init_db
from hub_store import index_is_built, rebuild_index, stats

st.set_page_config(page_title="Özet", page_icon="🧵", layout="wide")
from ui_chrome import apply_shared_ui_chrome, safe_bar_chart  # noqa: E402

apply_shared_ui_chrome()

init_db()
if not index_is_built():
    with st.spinner("İndeks hazırlanıyor…"):
        rebuild_index()

s = stats()
active = get_active_batch_id()
batches = list_batches()

st.markdown(
    f"""
<div class="hub-hero">
  <h1>Dataset Hub</h1>
  <p>Aktif batch: <b>{active or "—"}</b></p>
</div>
""",
    unsafe_allow_html=True,
)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Toplam kayıt", s["total"])
c2.metric("Eğitime uygun", s["train_eligible"])
c3.metric("Eğitim dışı", s["excluded"])
c4.metric("Kalibrasyon batch", len(batches))

st.subheader("Etiket dağılımı")
if s["by_label"]:
    safe_bar_chart(s["by_label"])
else:
    st.info("Inbox henüz boş — tablet veya PC webcam ile kayıt ekleyin.")

st.subheader("İstemci dağılımı")
st.json(s["by_client"] or {})

st.subheader("Katalog özeti")
cols = st.columns(4)
for col, kind in zip(cols, ["fabric_state", "label", "fabric_type", "fabric_color"]):
    items = list_items(kind, active_only=True)
    with col:
        st.caption(kind)
        st.write(f"{len(items)} aktif")

st.divider()
st.subheader("İndeks")
st.caption("Yalnızca record.json alanlarını okur. Çekim dosyalarını silmez ve yeniden kodlamaz.")
if st.button("İndeksi yenile"):
    with st.spinner("İndeks yenileniyor…"):
        n = rebuild_index()
    st.success(f"{n} kayıt indekslendi")
