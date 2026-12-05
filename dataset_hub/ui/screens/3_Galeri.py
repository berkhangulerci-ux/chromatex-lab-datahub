"""Galeri: 48'lik sayfa, gün grupları, üstte raf seçici."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from calibration_store import list_batches
from catalog_store import list_items
from db import init_db
from hub_store import (
    PAGE_SIZE,
    album_counts,
    delete_record,
    ensure_thumbs,
    index_is_built,
    list_operators,
    query_records_page,
    rebuild_index,
)

st.set_page_config(page_title="Galeri", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
init_db()

IST = ZoneInfo("Europe/Istanbul")
DETAIL_PAGE = "screens/_Kayit_Detay.py"
ALBUMS = (
    ("yeniler", "Yeniler"),
    ("benimkiler", "Benimkiler"),
    ("hatalilar", "Hatalılar"),
    ("arsiv", "Arşiv"),
    ("dondur", "Döndür"),
    ("tumu", "Tümü"),
)

if not index_is_built():
    with st.spinner("İndeks hazırlanıyor…"):
        rebuild_index()

if "gallery_album" not in st.session_state:
    st.session_state.gallery_album = "yeniler"
if "gallery_page" not in st.session_state:
    st.session_state.gallery_page = 0
if "gallery_operator" not in st.session_state:
    names = list_operators()
    st.session_state.gallery_operator = names[0] if names else "__empty__"


def open_detail(record_id: str) -> None:
    st.session_state["gallery_sel"] = record_id
    st.query_params["record_id"] = record_id
    st.switch_page(DETAIL_PAGE)


def _titles() -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for kind in ("label", "fabric_type", "fabric_color", "fabric_state"):
        for item in list_items(kind, active_only=False):
            out[(kind, item["value"])] = item["display_name"] or item["value"]
    return out


def _show(titles: dict[tuple[str, str], str], kind: str, value: str | None) -> str:
    if not value:
        return "—"
    return titles.get((kind, value), value)


def _day_and_time(created_sort: str | None) -> tuple[str, str]:
    if not created_sort:
        return "Tarihsiz", ""
    try:
        dt = datetime.strptime(created_sort, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return "Tarihsiz", ""
    local = dt.astimezone(IST)
    today = datetime.now(IST).date()
    day = local.date()
    if day == today:
        head = "Bugün"
    elif day == today - timedelta(days=1):
        head = "Dün"
    else:
        head = local.strftime("%d.%m.%Y")
    return head, local.strftime("%H:%M")


titles = _titles()
labels = [""] + [i["value"] for i in list_items("label", active_only=True)]
types = [""] + [i["value"] for i in list_items("fabric_type", active_only=True)]
colors = [""] + [i["value"] for i in list_items("fabric_color", active_only=True)]
states = [""] + [i["value"] for i in list_items("fabric_state", active_only=True)]
batch_ids = [""] + [b["batch_id"] for b in list_batches()]


def _opt_label(kind: str, value: str) -> str:
    if not value:
        return "tümü"
    return _show(titles, kind, value)


st.markdown("# Galeri")

operator = st.session_state.get("gallery_operator") or "__empty__"
counts = album_counts(operator=operator)
album_keys = [key for key, _title in ALBUMS]
album_titles = dict(ALBUMS)


def _album_label(key: str) -> str:
    return f"{album_titles[key]}  {counts.get(key, 0)}"


picked = st.pills(
    "Raflar",
    album_keys,
    format_func=_album_label,
    selection_mode="single",
    key="gallery_album",
    label_visibility="collapsed",
)
if not picked:
    st.session_state.gallery_album = "yeniler"
    st.rerun()

if st.session_state.gallery_album == "benimkiler":
    op_names = list_operators()
    st.selectbox(
        "Operatör",
        ["__empty__"] + op_names,
        format_func=lambda value: "Operatörsüz" if value == "__empty__" else value,
        key="gallery_operator",
    )

with st.expander("Filtreler", expanded=False):
    f1, f2, f3 = st.columns(3)
    f4, f5, f6 = st.columns(3)
    with f1:
        fl = st.selectbox("Etiket", labels, format_func=lambda v: _opt_label("label", v), key="gal_label")
    with f2:
        ft = st.selectbox("Cins", types, format_func=lambda v: _opt_label("fabric_type", v), key="gal_type")
    with f3:
        fc = st.selectbox("Renk", colors, format_func=lambda v: _opt_label("fabric_color", v), key="gal_color")
    with f4:
        fs = st.selectbox("Durum", states, format_func=lambda v: _opt_label("fabric_state", v), key="gal_state")
    with f5:
        te = st.selectbox("Eğitim", ["", "evet", "hayir"], key="gal_train")
    with f6:
        fb = st.selectbox("Batch", batch_ids, key="gal_batch")
    parti_q = st.text_input("Parti ara", placeholder="P1234567-01", key="gal_parti")

album = st.session_state.gallery_album
operator = st.session_state.get("gallery_operator") or "__empty__"
train_flag = True if te == "evet" else False if te == "hayir" else None
sig = (album, operator, fl, ft, fc, fs, te, fb, parti_q)
if st.session_state.get("gallery_sig") != sig:
    st.session_state.gallery_sig = sig
    st.session_state.gallery_page = 0

page = int(st.session_state.gallery_page or 0)
items, total = query_records_page(
    album=album,
    operator=operator if album == "benimkiler" else None,
    label=fl or None,
    fabric_type=ft or None,
    fabric_color=fc or None,
    fabric_state=fs or None,
    train_eligible=train_flag,
    parti_no=parti_q or None,
    batch_id=fb or None,
    limit=PAGE_SIZE,
    offset=page * PAGE_SIZE,
)
if items and any(not (it.get("thumb_path") and Path(str(it["thumb_path"])).is_file()) for it in items):
    with st.spinner("Küçük resimler hazırlanıyor…"):
        ensure_thumbs(items)

pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
if page >= pages:
    page = pages - 1
    st.session_state.gallery_page = page

st.caption(f"{total} kayıt · sayfa {page + 1}/{pages} · bu sayfada {len(items)}")

if "confirm_del_grid" not in st.session_state:
    st.session_state.confirm_del_grid = None

if not items:
    st.info("Bu rafta kayıt yok.")
else:
    groups: list[tuple[str, list[dict]]] = []
    for it in items:
        head, clock = _day_and_time(it.get("created_sort"))
        row = dict(it)
        row["_clock"] = clock
        if not groups or groups[-1][0] != head:
            groups.append((head, []))
        groups[-1][1].append(row)

    for head, rows in groups:
        st.markdown(f'<div class="gallery-day">{head}</div>', unsafe_allow_html=True)
        for start in range(0, len(rows), 3):
            cols = st.columns(3)
            for col, it in zip(cols, rows[start : start + 3]):
                with col:
                    with st.container(border=True):
                        shown = it.get("thumb_path") or ""
                        if shown and Path(shown).is_file():
                            st.image(shown, use_container_width=True)
                        else:
                            st.caption("görüntü yok")
                        label = _show(titles, "label", it.get("label"))
                        fabric = _show(titles, "fabric_type", it.get("fabric_type"))
                        who = it.get("operator") or "operatörsüz"
                        st.markdown(
                            f'<div class="gallery-card-meta"><b>{label}</b>'
                            f"<span>{fabric} · {who} · {it.get('_clock') or ''}</span></div>",
                            unsafe_allow_html=True,
                        )
                        rid = it["record_id"]
                        open_col, del_col = st.columns(2)
                        with open_col:
                            if st.button("Aç", key=f"open_{rid}", use_container_width=True):
                                open_detail(rid)
                        with del_col:
                            if st.button("Sil", key=f"del_{rid}", use_container_width=True):
                                st.session_state.confirm_del_grid = rid
                        if st.session_state.get("confirm_del_grid") == rid:
                            st.warning("Kalıcı silinsin mi?")
                            y, n = st.columns(2)
                            with y:
                                if st.button("Evet, sil", key=f"yes_del_{rid}", type="primary", use_container_width=True):
                                    delete_record(rid)
                                    st.session_state.confirm_del_grid = None
                                    st.rerun()
                            with n:
                                if st.button("İptal", key=f"no_del_{rid}", use_container_width=True):
                                    st.session_state.confirm_del_grid = None
                                    st.rerun()

nav_l, nav_m, nav_r = st.columns([1, 1.2, 1])
with nav_l:
    if st.button("Önceki", disabled=page <= 0, use_container_width=True):
        st.session_state.gallery_page = page - 1
        st.rerun()
with nav_m:
    st.caption(f"Sayfa {page + 1} / {pages}")
with nav_r:
    if st.button("Sonraki", disabled=(page + 1) >= pages, use_container_width=True):
        st.session_state.gallery_page = page + 1
        st.rerun()
