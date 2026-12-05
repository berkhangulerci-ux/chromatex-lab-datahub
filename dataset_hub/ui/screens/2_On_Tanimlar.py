"""Ön tanımlar: ortak listeler. Kayıt kodları burada yönetilmez."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from catalog_store import (
    KIND_LABELS,
    add_item,
    delete_item,
    list_items,
    list_parti_prefixes,
    rename_display,
    set_active,
    upsert_parti_prefix,
)
from db import init_db
from hub_store import count_catalog_usage

st.set_page_config(page_title="Ön tanımlar", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
init_db()

SECTIONS = (
    ("fabric_state", "Durum"),
    ("label", "Etiket"),
    ("fabric_type", "Cins"),
    ("fabric_color", "Renk"),
    ("parti", "Parti harfi"),
)

st.markdown("# Ön tanımlar")
st.caption(
    "Durum, etiket, cins ve renk ortak listedir: buradan eklenir, kaydı olan kod silinmez, pasif olur. "
    "Örgü kodu, sipariş, iş emri, makina ve parti no her çekimin kendi alanıdır; kayıt sayfasından yazılır."
)

counts = {kind: len(list_items(kind, active_only=False)) for kind, _title in SECTIONS if kind != "parti"}
counts["parti"] = len(list_parti_prefixes(active_only=False))
if "ontanim_section" not in st.session_state:
    st.session_state.ontanim_section = "fabric_state"

picked = st.pills(
    "Bölüm",
    [kind for kind, _title in SECTIONS],
    format_func=lambda kind: f"{dict(SECTIONS)[kind]}  {counts.get(kind, 0)}",
    selection_mode="single",
    key="ontanim_section",
    label_visibility="collapsed",
)
if not picked:
    st.session_state.ontanim_section = "fabric_state"
    st.rerun()

section = st.session_state.ontanim_section


def _row_save(kind: str, value: str, display: str, active: bool) -> None:
    renamed = rename_display(kind, value, display)
    if not renamed.get("ok"):
        st.error(renamed.get("error") or "kaydedilemedi")
        return
    set_active(kind, value, active)
    st.rerun()


def _row_remove(kind: str, value: str) -> None:
    res = delete_item(kind, value)
    if res.get("ok"):
        st.rerun()
    st.error(res.get("error") or "silinemedi")


if section == "parti":
    st.markdown("**Parti harfi**")
    st.caption("Parti no bu harfle başlar. Örnek: P1234567-01 üretim, T1234567-01 tamir. Harf silinmez; pasif olursa yeni kayıt listesinde beklenmez.")
    prefixes = list_parti_prefixes(active_only=False)
    if prefixes:
        cols = st.columns(2)
        for index, prefix in enumerate(prefixes):
            with cols[index % 2]:
                with st.container(border=True):
                    st.markdown(f"### {prefix['prefix']}")
                    meaning = st.text_input(
                        "Anlam",
                        value=prefix.get("meaning") or "",
                        key=f"pref_mean_{prefix['prefix']}",
                    )
                    active = st.checkbox(
                        "Aktif",
                        value=bool(prefix.get("active")),
                        key=f"pref_act_{prefix['prefix']}",
                    )
                    if st.button("Kaydet", key=f"pref_save_{prefix['prefix']}", use_container_width=True):
                        res = upsert_parti_prefix(prefix["prefix"], meaning, active=active)
                        if res.get("ok"):
                            st.rerun()
                        st.error(res.get("error") or "kaydedilemedi")
    with st.container(border=True):
        st.markdown("**Yeni harf**")
        with st.form("add_prefix", clear_on_submit=True):
            p1, p2, p3 = st.columns([0.6, 2, 0.7])
            with p1:
                pref = st.text_input("Harf", max_chars=1, placeholder="P")
            with p2:
                meaning_new = st.text_input("Anlam", placeholder="Üretim partisi")
            with p3:
                st.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
                add_prefix = st.form_submit_button("Ekle", type="primary", use_container_width=True)
        if add_prefix:
            res = upsert_parti_prefix(pref, meaning_new, active=True)
            if res.get("ok"):
                st.rerun()
            st.error(res.get("error") or "eklenemedi")
    st.stop()

title = KIND_LABELS[section]
items = list_items(section, active_only=False)
st.markdown(f"**{title}**")
st.caption("Kod kayıtta saklanır ve değişmez. Görünen ad ekranda okunur. Kullanımı olan kod Sil yerine pasif olur.")

with st.container(border=True):
    with st.form(f"add_{section}", clear_on_submit=True):
        a1, a2, a3 = st.columns([1.2, 1.8, 0.6])
        with a1:
            new_value = st.text_input("Kod", placeholder="yeni_kod")
        with a2:
            new_display = st.text_input("Görünen ad", placeholder="Yeni ad")
        with a3:
            st.markdown("<div style='height:1.7rem'></div>", unsafe_allow_html=True)
            add_clicked = st.form_submit_button("Ekle", type="primary", use_container_width=True)
if add_clicked:
    res = add_item(section, new_value, new_display or None)
    if res.get("ok"):
        st.rerun()
    st.error(res.get("error") or "eklenemedi")

head = st.columns([1.3, 1.8, 0.7, 0.7, 0.9])
head[0].caption("Kod")
head[1].caption("Görünen ad")
head[2].caption("Kayıt")
head[3].caption("Aktif")
head[4].caption("")

if not items:
    st.info("Bu listede öğe yok. Yukarıdan ekleyin.")

for item in items:
    value = item["value"]
    usage = count_catalog_usage(section, value)
    c1, c2, c3, c4, c5 = st.columns([1.3, 1.8, 0.7, 0.7, 0.9])
    c1.markdown(f"**{value}**")
    display = c2.text_input(
        "Görünen ad",
        value=item["display_name"],
        key=f"disp_{section}_{value}",
        label_visibility="collapsed",
    )
    c3.caption(str(usage))
    active = c4.checkbox(
        "Aktif",
        value=bool(item["active"]),
        key=f"act_{section}_{value}",
        label_visibility="collapsed",
    )
    with c5:
        save_col, del_col = st.columns(2)
        if save_col.button("Kaydet", key=f"save_{section}_{value}", use_container_width=True):
            _row_save(section, value, display, active)
        remove_label = "Sil" if usage == 0 else "Pasif"
        if del_col.button(remove_label, key=f"del_{section}_{value}", use_container_width=True):
            _row_remove(section, value)
