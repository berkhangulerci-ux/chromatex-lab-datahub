"""Kayıt detay — Galeri'den Aç ile gelir.

Dosya adı ``_Kayit_Detay.py`` (``_.py`` Streamlit 1.66'da title hatası verir).
Sidebar gizleme: ``ui_chrome`` CSS; sayfa ``st.switch_page`` ile açılır.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from catalog_store import list_items
from db import init_db
from hub_store import (
    delete_record,
    exclude_from_curated,
    get_record,
    include_in_curated,
    rotate_record,
    update_record,
)
from master_store import GATE_REASON_LABELS, get_master, process_record_master
from qc import analyze_image
from validators import validate_parti_no

st.set_page_config(page_title="Kayıt detay", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
init_db()

GALLERY_PAGE = "screens/3_Galeri.py"

rid = st.query_params.get("record_id") or st.session_state.get("gallery_sel")
if not rid:
    st.warning("Kayıt seçilmedi")
    if st.button("← Galeriye dön"):
        st.switch_page(GALLERY_PAGE)
    st.stop()

it = get_record(str(rid))
if not it:
    st.error(f"Kayıt bulunamadı: {rid}")
    if st.button("← Galeriye dön"):
        st.session_state.pop("gallery_sel", None)
        st.query_params.clear()
        st.switch_page(GALLERY_PAGE)
    st.stop()

rec = it["record"]


def _named(kind: str) -> dict[str, str]:
    return {i["value"]: (i["display_name"] or i["value"]) for i in list_items(kind, active_only=False)}


names = {kind: _named(kind) for kind in ("fabric_state", "label", "fabric_type", "fabric_color")}


def _show(kind: str, value: str | None) -> str:
    if not value:
        return "—"
    return names[kind].get(value, value)


codes_head = rec.get("fabric_codes") if isinstance(rec.get("fabric_codes"), dict) else {}
who = it.get("operator") or rec.get("operator") or "operatörsüz"
when = it.get("created_at") or rec.get("created_at") or rec.get("received_at") or ""

st.markdown(
    """
<style>
[data-testid="stMain"] [data-testid="stImage"] img {
  max-height: 440px;
  width: 100%;
  object-fit: contain;
  background: #e7eee9;
  border-radius: 12px;
}
</style>
""",
    unsafe_allow_html=True,
)

top_l, top_r = st.columns([5, 1])
with top_l:
    st.markdown("# Kayıt")
    st.caption(f"{who} · {when} · parti {codes_head.get('parti_no') or '—'} · makina {codes_head.get('makina_no') or '—'}")
with top_r:
    if st.button("Galeri", use_container_width=True):
        st.session_state.pop("confirm_del", None)
        st.switch_page(GALLERY_PAGE)

photo_col, form_col = st.columns([1, 1.25], gap="large")
with photo_col:
    m_info = get_master(it["record_id"])
    m_path = m_info.get("master_path") if m_info else None
    has_master = bool(m_path and Path(str(m_path)).is_file())
    if has_master:
        view_choice = st.segmented_control(
            "Görünüm",
            ["Ham çekim", "Master 100×100", "Yan yana"],
            default="Ham çekim",
            label_visibility="collapsed",
        )
        if view_choice == "Master 100×100":
            st.image(str(m_path), width="stretch", alt="Master 100x100")
        elif view_choice == "Yan yana":
            p_raw, p_mst = st.columns(2)
            with p_raw:
                st.caption("Ham")
                if it.get("image_path"):
                    st.image(it["image_path"], width="stretch", alt="Ham çekim")
            with p_mst:
                st.caption("Master 100×100")
                st.image(str(m_path), width="stretch", alt="Master 100x100")
        else:
            if it.get("image_path"):
                st.image(it["image_path"], width="stretch", alt="Ham çekim")
        de_txt = f"ΔE00: {m_info['delta_e_after']:.2f}" if m_info.get("delta_e_after") is not None else ""
        sharp_txt = f"LapVar: {m_info['roi_sharpness']:.0f}" if m_info.get("roi_sharpness") is not None else ""
        st.caption(f"Master kapı: **{m_info['gate_status']}** · {de_txt} · {sharp_txt}")
    else:
        if it.get("image_path"):
            st.image(it["image_path"], width="stretch", alt="Ham çekim")
        else:
            st.info("Görüntü yok")
        if m_info and m_info.get("gate_reasons"):
            reasons_str = ", ".join(GATE_REASON_LABELS.get(r, r) for r in m_info["gate_reasons"])
            st.caption(f"Master kapı ({m_info['gate_status']}): {reasons_str}")
        if it.get("image_path") and st.button("Master ROI üret", width="content"):
            res_m = process_record_master(it["record_id"], force=True)
            if res_m.get("ok"):
                st.rerun()
            else:
                st.error(res_m.get("error") or "Master üretilemedi")

with form_col:
    def _options_and_idx(kind: str, current: str | None) -> tuple[list[str], int]:
        vals = [i["value"] for i in list_items(kind, active_only=True)]
        if current and current not in vals:
            vals = [current] + vals
        if not vals:
            vals = [current or ""]
        idx = vals.index(current) if current in vals else 0
        return vals, idx

    state_vals, state_idx = _options_and_idx("fabric_state", rec.get("fabric_state"))
    label_vals, label_idx = _options_and_idx("label", rec.get("label"))
    type_vals, type_idx = _options_and_idx("fabric_type", rec.get("fabric_type"))
    color_vals, color_idx = _options_and_idx("fabric_color", rec.get("fabric_color"))
    codes = dict(rec.get("fabric_codes") or {})

    with st.container(border=True):
        st.markdown("**Sınıflandırma**")
        s1, s2 = st.columns(2)
        with s1:
            ns = st.selectbox("Durum", state_vals, index=state_idx, format_func=lambda v: _show("fabric_state", v))
            nt = st.selectbox("Cins", type_vals, index=type_idx, format_func=lambda v: _show("fabric_type", v))
        with s2:
            nl = st.selectbox("Etiket", label_vals, index=label_idx, format_func=lambda v: _show("label", v))
            nc = st.selectbox("Renk", color_vals, index=color_idx, format_func=lambda v: _show("fabric_color", v))

        st.markdown("**Kumaş kodları**")
        k1, k2 = st.columns(2)
        with k1:
            orgu = st.text_input("Örgü kodu", value=codes.get("orgu_kodu") or "")
            isemri = st.text_input("İş emri No", value=codes.get("isemri_no") or "")
            parti = st.text_input("Parti No", value=codes.get("parti_no") or "", help="P9999999-99 veya T9999999-99. Boş kalabilir.")
        with k2:
            sip = st.text_input("Sipariş No", value=codes.get("sip_no") or "")
            makina = st.text_input("Makina No", value=codes.get("makina_no") or "")
            note = st.text_input("Not", value=rec.get("label_note") or "")

        foot_l, foot_r = st.columns([1.4, 1])
        with foot_l:
            eligible = st.checkbox("Eğitime uygun", value=bool(rec.get("train_eligible")))
        with foot_r:
            save_clicked = st.button("Kaydet", type="primary", use_container_width=True)

    if save_clicked:
        ok_p, err = validate_parti_no(parti)
        if not ok_p:
            st.error(err)
        else:
            codes["orgu_kodu"] = orgu.strip()
            codes["sip_no"] = sip.strip()
            codes["isemri_no"] = isemri.strip()
            codes["makina_no"] = makina.strip()
            codes["parti_no"] = parti.strip().upper() if parti.strip() else ""
            saved = update_record(
                it["record_id"],
                {
                    "fabric_state": ns,
                    "label": nl,
                    "fabric_type": nt,
                    "fabric_color": nc,
                    "fabric_codes": codes,
                    "train_eligible": eligible,
                    "label_note": note,
                },
            )
            if not saved.get("ok"):
                st.error(saved.get("error") or "kaydedilemedi")
            else:
                st.success("Güncellendi")
                st.rerun()

with st.expander("Yön"):
    rot_l, rot_r = st.columns(2)
    with rot_l:
        if st.button("Sola 90°", use_container_width=True):
            res = rotate_record(it["record_id"], 90)
            if res.get("ok"):
                st.rerun()
            st.error(res.get("error") or "döndürülemedi")
    with rot_r:
        if st.button("Sağa 90°", use_container_width=True):
            res = rotate_record(it["record_id"], 270)
            if res.get("ok"):
                st.rerun()
            st.error(res.get("error") or "döndürülemedi")
    card_deg = int(it.get("orientation_rot_deg") or 0)
    if card_deg in (90, 180, 270) and st.button(f"Karta göre düzelt ({card_deg}°)", use_container_width=True):
        res = rotate_record(it["record_id"], card_deg)
        if res.get("ok"):
            st.rerun()
        st.error(res.get("error") or "döndürülemedi")

with st.expander("Kalite kontrol"):
    if it.get("image_path") and st.button("QC çalıştır", use_container_width=True):
        qc_res = analyze_image(Path(it["image_path"]))
        update_record(it["record_id"], {"hub_qc": qc_res})
        st.session_state["detail_qc"] = qc_res
        st.rerun()
    shown_qc = st.session_state.get("detail_qc") or rec.get("hub_qc")
    if shown_qc:
        st.json(shown_qc)
        if st.button("Kalite skoruna göre eğitime uygun yap"):
            update_record(
                it["record_id"],
                {"train_eligible": bool(shown_qc.get("train_eligible_heuristic"))},
            )
            st.rerun()
    if st.button("Tek kare önizleme", use_container_width=True):
        st.session_state["fidelity_record_id"] = it["record_id"]
        st.switch_page("screens/8_Export.py")

with st.expander("Ham kayıt ve silme"):
    st.caption(it["record_id"])
    st.json(
        {
            "record_id": it["record_id"],
            "label": rec.get("label"),
            "fabric_state": rec.get("fabric_state"),
            "fabric_type": rec.get("fabric_type"),
            "fabric_color": rec.get("fabric_color"),
            "fabric_codes": rec.get("fabric_codes"),
            "calibration_batch_id": rec.get("calibration_batch_id"),
            "train_eligible": rec.get("train_eligible"),
            "client_type": (rec.get("capture") or {}).get("client_type"),
            "hub_flags": rec.get("hub_flags"),
            "created_at": rec.get("created_at") or rec.get("received_at"),
        }
    )
    a1, a2, a3 = st.columns(3)
    with a1:
        if st.button("Eğitim kümesinden çıkar", type="secondary", use_container_width=True):
            exclude_from_curated(it["record_id"], reason="gallery")
            st.warning("Çıkarıldı")
            st.rerun()
    with a2:
        if st.button("Eğitim kümesine al", use_container_width=True):
            include_in_curated(it["record_id"])
            st.success("Geri alındı")
            st.rerun()
    with a3:
        if st.button("Sil", type="primary", use_container_width=True):
            st.session_state["confirm_del"] = it["record_id"]
    if st.session_state.get("confirm_del") == it["record_id"]:
        st.error("Kalıcı silme — onayla")
        yy, nn = st.columns(2)
        with yy:
            if st.button("Evet, sil", key="detail_yes_del", type="primary"):
                delete_record(it["record_id"])
                st.session_state.pop("gallery_sel", None)
                st.session_state.pop("confirm_del", None)
                st.query_params.clear()
                st.switch_page(GALLERY_PAGE)
        with nn:
            if st.button("İptal", key="detail_no_del"):
                st.session_state.pop("confirm_del", None)
                st.rerun()
