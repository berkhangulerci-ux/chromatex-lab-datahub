"""Master Galeri — Kapıdan geçen 100x100 mm normalize Master ROI görüntüleri ve etiket yönetimi."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from calibration_store import list_batches
from catalog_store import list_items
from db import init_db
from hub_store import (
    exclude_from_curated,
    get_record,
    include_in_curated,
    list_operators,
    update_record,
)
from master_store import (
    GATE_REASON_LABELS,
    bulk_update_labels,
    get_master,
    master_stats,
    prepare_all_masters,
    process_record_master,
    query_master_page,
)
from validators import validate_parti_no

st.set_page_config(page_title="Master Galeri", layout="wide")
from ui_chrome import apply_shared_ui_chrome, safe_bar_chart  # noqa: E402

apply_shared_ui_chrome()
init_db()

SHELVES: tuple[tuple[str, str], ...] = (
    ("passed", "Master Hazır"),
    ("warn", "Uyarılı"),
    ("defects", "Hatalı Kumaş"),
    ("normals", "Normal Kumaş"),
    ("failed", "Kapıdan Kalan"),
    ("all", "Tümü"),
)

SORT_OPTIONS: tuple[tuple[str, str], ...] = (
    ("newest", "En yeni"),
    ("delta_e_desc", "En yüksek ΔE00"),
    ("sharpness_asc", "En düşük netlik"),
    ("label_asc", "Etikete göre"),
)

GATE_BADGE: dict[str, tuple[str, str]] = {
    "passed": ("green", "Geçti"),
    "warn": ("orange", "Uyarı"),
    "failed": ("red", "Kaldı"),
    "excluded": ("gray", "Dışlandı"),
}

if "master_shelf" not in st.session_state:
    st.session_state.master_shelf = "passed"
if "master_page" not in st.session_state:
    st.session_state.master_page = 0
if "master_inspect_rid" not in st.session_state:
    st.session_state.master_inspect_rid = None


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


def _opt_label(titles: dict[tuple[str, str], str], kind: str, value: str) -> str:
    if not value:
        return "Tümü"
    return _show(titles, kind, value)


def _clear_inspect() -> None:
    st.session_state.master_inspect_rid = None


@st.dialog("Master Kayıt İnceleme", width="large", on_dismiss=_clear_inspect)
def _inspect_dialog(rid: str, titles: dict[tuple[str, str], str]) -> None:
    it = get_record(rid)
    m = get_master(rid)
    if not it or not m:
        st.warning("Kayıt bulunamadı.")
        if st.button("Kapat", width="content"):
            _clear_inspect()
            st.rerun()
        return

    rec = it["record"]
    codes = dict(rec.get("fabric_codes") or {})
    img_c1, img_c2 = st.columns(2, gap="medium")
    with img_c1:
        st.caption("Ham çekim (dokunulmaz)")
        if it.get("image_path") and Path(str(it["image_path"])).is_file():
            st.image(str(it["image_path"]), width="stretch", alt=f"Ham çekim {rid}")
        else:
            st.info("Ham görüntü yok")
    with img_c2:
        st.caption("100×100 mm Normalize Master (512×512 PNG)")
        mp = m.get("master_path")
        if mp and Path(str(mp)).is_file():
            st.image(str(mp), width="stretch", alt=f"Master ROI {rid}")
        else:
            st.warning("Bu kayıt için normalize Master ROI üretilemedi.")

    color, text = GATE_BADGE.get(m["gate_status"], ("gray", m["gate_status"]))
    reasons_text = ", ".join(GATE_REASON_LABELS.get(r, r) for r in m.get("gate_reasons") or [])
    st.markdown(f":{color}-badge[{text}]  {reasons_text}" if reasons_text else f":{color}-badge[{text}]")

    m1, m2, m3, m4 = st.columns(4)
    de_b = m.get("delta_e_before")
    de_a = m.get("delta_e_after")
    m1.metric("ΔE00 (Önce → Sonra)", f"{de_b:.1f} → {de_a:.1f}" if de_b is not None and de_a is not None else "—")
    m2.metric("Netlik (LapVar)", f"{m['roi_sharpness']:.0f}" if m.get("roi_sharpness") is not None else "—")
    m3.metric("Ölçek / Eğiklik", f"{m['px_per_mm']:.1f} px/mm · {m['perspective_skew']:.2f}" if m.get("px_per_mm") else "—")
    m4.metric("Yamalar", f"{m.get('patches_used', 0)}/{m.get('patches_total', 18)}")
    st.caption(
        f"ID: `{rid}` · Batch: `{m.get('calibration_batch_id') or '—'}` · "
        f"Luma: {m.get('roi_luma') if m.get('roi_luma') is not None else '—'} · "
        f"Std: {m.get('roi_luma_std') if m.get('roi_luma_std') is not None else '—'} · "
        f"Maks ΔE00: {m.get('delta_e_max_after') if m.get('delta_e_max_after') is not None else '—'}"
    )

    def _opts(kind: str, current: str | None) -> tuple[list[str], int]:
        vals = [i["value"] for i in list_items(kind, active_only=True)]
        if current and current not in vals:
            vals = [current] + vals
        if not vals:
            vals = [current or ""]
        return vals, vals.index(current) if current in vals else 0

    lbl_vals, lbl_idx = _opts("label", rec.get("label"))
    st_vals, st_idx = _opts("fabric_state", rec.get("fabric_state"))
    tp_vals, tp_idx = _opts("fabric_type", rec.get("fabric_type"))
    cl_vals, cl_idx = _opts("fabric_color", rec.get("fabric_color"))

    with st.form(f"master_edit_form_{rid}"):
        f1, f2 = st.columns(2)
        with f1:
            nl = st.selectbox("Etiket", lbl_vals, index=lbl_idx, format_func=lambda v: _show(titles, "label", v))
            nt = st.selectbox("Cins", tp_vals, index=tp_idx, format_func=lambda v: _show(titles, "fabric_type", v))
            orgu = st.text_input("Örgü kodu", value=codes.get("orgu_kodu") or "")
            parti = st.text_input("Parti No", value=codes.get("parti_no") or "")
        with f2:
            ns = st.selectbox("Durum", st_vals, index=st_idx, format_func=lambda v: _show(titles, "fabric_state", v))
            nc = st.selectbox("Renk", cl_vals, index=cl_idx, format_func=lambda v: _show(titles, "fabric_color", v))
            makina = st.text_input("Makina No", value=codes.get("makina_no") or "")
            note = st.text_input("Not", value=rec.get("label_note") or "")
        eligible = st.checkbox("Eğitime uygun", value=bool(rec.get("train_eligible")))
        saved_btn = st.form_submit_button("Değişiklikleri kaydet", type="primary", width="stretch")

    if saved_btn:
        ok_p, err_p = validate_parti_no(parti)
        if not ok_p:
            st.error(err_p)
        else:
            codes["orgu_kodu"] = orgu.strip()
            codes["makina_no"] = makina.strip()
            codes["parti_no"] = parti.strip().upper() if parti.strip() else ""
            res = update_record(
                rid,
                {
                    "label": nl,
                    "fabric_state": ns,
                    "fabric_type": nt,
                    "fabric_color": nc,
                    "fabric_codes": codes,
                    "label_note": note,
                    "train_eligible": eligible,
                },
            )
            if res.get("ok"):
                _clear_inspect()
                st.toast(f"Güncellendi: {rid[:8]}")
                st.rerun()
            else:
                st.error(res.get("error") or "Kaydedilemedi")

    b1, b2, b3 = st.columns(3)
    with b1:
        if st.button("Master'ı yeniden hesapla", width="stretch"):
            process_record_master(rid, force=True)
            st.toast("Master ROI yeniden hesaplandı")
            st.rerun()
    with b2:
        if st.button("Tam kayıt detayına git", width="stretch"):
            _clear_inspect()
            st.session_state["gallery_sel"] = rid
            st.query_params["record_id"] = rid
            st.switch_page("screens/_Kayit_Detay.py")
    with b3:
        if st.button("Kapat", width="stretch"):
            _clear_inspect()
            st.rerun()


titles = _titles()
active_label_items = list_items("label", active_only=True)
active_label_values = [i["value"] for i in active_label_items]
active_label_set = set(active_label_values)
all_known_labels = list(dict.fromkeys([i["value"] for i in list_items("label", active_only=False)]))
types = [""] + [i["value"] for i in list_items("fabric_type", active_only=True)]
colors = [""] + [i["value"] for i in list_items("fabric_color", active_only=True)]
states = [""] + [i["value"] for i in list_items("fabric_state", active_only=True)]
batch_ids = [""] + [b["batch_id"] for b in list_batches()]
operators = [""] + ["__empty__"] + list_operators()

stats = master_stats()

# Header
head_l, head_r1, head_r2 = st.columns([3.4, 1.5, 0.9], vertical_alignment="bottom")
with head_l:
    st.title("Master Galeri — Eğitim Hazırlık")
    st.caption(
        "Kapılardan geçen kayıtların 100×100 mm merkez kumaş penceresini "
        "(3×3 lineer Ridge CCM ile kalibrasyon kartına göre normalize) gösterir. "
        "Ham görüntülere dokunulmaz."
    )
with head_r1:
    pending_n = stats["pending"]
    prep_label = (
        f"Master görüntüleri hazırla ({pending_n} bekliyor)"
        if pending_n > 0
        else "Bekleyenleri kontrol et"
    )
    run_prepare = st.button(
        prep_label,
        icon=":material/auto_fix_high:",
        type="primary" if pending_n > 0 else "secondary",
        width="stretch",
    )
with head_r2:
    with st.popover("İşlemler", icon=":material/tune:", width="stretch"):
        run_force = st.button("Tümünü yeniden hesapla", width="stretch")
        if st.button("Dışa aktarmaya git", width="stretch"):
            st.switch_page("screens/8_Export.py")

if run_prepare or run_force:
    prog = st.progress(0.0, text="Master ROI hazırlanıyor…")

    def _on_prog(idx: int, total: int, rid: str) -> None:
        if total > 0:
            prog.progress(min(1.0, idx / float(total)), text=f"{idx}/{total} işleniyor: {rid[:10]}…")

    summary = prepare_all_masters(force=bool(run_force), on_progress=_on_prog)
    prog.empty()
    st.toast(
        f"Tamamlandı: {summary['processed']} işlendi "
        f"(Geçti: {summary['passed']}, Uyarı: {summary['warn']}, Kaldı: {summary['failed']})"
    )
    st.rerun()

# KPI row
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Kapıdan Geçen", stats["passed"], border=True)
k2.metric("Uyarılı", stats["warn"], border=True)
k3.metric("Hatalı / Normal", f"{stats['defects_ready']} / {stats['normals_ready']}", border=True)
k4.metric("Kapıdan Kalan", stats["failed"] + stats["excluded"], border=True)
k5.metric(
    "Ort. ΔE00",
    f"{stats['mean_delta_e_after']:.2f}" if stats["mean_delta_e_after"] is not None else "—",
    border=True,
)

# Shelf counts
shelf_counts = {
    "passed": stats["passed"],
    "warn": stats["warn"],
    "defects": stats["defects_ready"],
    "normals": stats["normals_ready"],
    "failed": stats["failed"] + stats["excluded"],
    "all": stats["processed"],
}
shelf_titles = dict(SHELVES)
shelf_keys = [k for k, _ in SHELVES]

st.pills(
    "Raflar",
    shelf_keys,
    format_func=lambda k: f"{shelf_titles[k]}  {shelf_counts.get(k, 0)}",
    selection_mode="single",
    required=True,
    key="master_shelf",
    label_visibility="collapsed",
)

# Primary filters
f1, f2, f3, f4 = st.columns([1.4, 1.0, 1.0, 1.0])
with f1:
    sel_labels = st.multiselect(
        "Etiket",
        all_known_labels,
        format_func=lambda v: _show(titles, "label", v),
        placeholder="Tüm etiketler",
        key="mg_labels",
    )
with f2:
    sel_type = st.selectbox("Cins", types, format_func=lambda v: _opt_label(titles, "fabric_type", v), key="mg_type")
with f3:
    sel_color = st.selectbox("Renk", colors, format_func=lambda v: _opt_label(titles, "fabric_color", v), key="mg_color")
with f4:
    sort_keys = [k for k, _ in SORT_OPTIONS]
    sort_titles = dict(SORT_OPTIONS)
    sort_by = st.selectbox("Sıralama", sort_keys, format_func=lambda k: sort_titles[k], key="mg_sort")

# Secondary filters & view options (always read from session defaults if collapsed)
with st.expander("Diğer filtreler ve görünüm", expanded=False):
    sf1, sf2, sf3, sf4 = st.columns(4)
    with sf1:
        sel_state = st.selectbox("Durum", states, format_func=lambda v: _opt_label(titles, "fabric_state", v), key="mg_state")
    with sf2:
        sel_bin = st.selectbox(
            "İkili sınıf",
            ["", "normal", "defect", "uncertain"],
            format_func=lambda v: {"": "Tümü", "normal": "Normal", "defect": "Hatalı", "uncertain": "Belirsiz"}[v],
            key="mg_bin",
        )
    with sf3:
        sel_batch = st.selectbox("Kalibrasyon Batch", batch_ids, format_func=lambda v: v or "Tümü", key="mg_batch")
    with sf4:
        sel_op = st.selectbox(
            "Operatör",
            operators,
            format_func=lambda v: "Tümü" if not v else ("Operatörsüz" if v == "__empty__" else v),
            key="mg_op",
        )
    sf5, sf6, sf7, sf8 = st.columns([1.6, 0.9, 0.7, 1.1])
    with sf5:
        search_q = st.text_input("Ara (Parti / Kayıt ID / Not)", placeholder="P1234567-01 veya ID", key="mg_search")
    with sf6:
        max_de = st.number_input("Maks. ΔE00 (0 = sınır yok)", min_value=0.0, max_value=50.0, value=0.0, step=0.5, key="mg_max_de")
    with sf7:
        grid_cols = st.selectbox("Sütun", [3, 4], index=0, key="mg_cols")
    with sf8:
        view_mode = st.selectbox("Görünüm", ["Yalnızca Master ROI", "Ham + Master"], key="mg_view")
    only_non_cat = st.checkbox("Yalnızca katalog dışı etiketler", key="mg_non_cat")

with st.expander("Etiket dağılımı (Master Hazır)", expanded=False):
    if stats["by_label_ready"]:
        display_dist = {_show(titles, "label", k): v for k, v in stats["by_label_ready"].items()}
        safe_bar_chart(display_dist)
    else:
        st.info("Henüz kapıdan geçen Master kayıt yok.")

shelf = st.session_state.master_shelf or "passed"
page_size = int(st.session_state.get("mg_page_size") or 24)
sig = (
    shelf,
    tuple(sel_labels),
    sel_type,
    sel_color,
    sel_state,
    sel_bin,
    sel_batch,
    sel_op,
    search_q,
    float(max_de),
    bool(only_non_cat),
    sort_by,
    page_size,
)
if st.session_state.get("master_sig") != sig:
    st.session_state.master_sig = sig
    st.session_state.master_page = 0

page = int(st.session_state.master_page or 0)
items, total = query_master_page(
    shelf=shelf,
    labels=sel_labels or None,
    binary_class=sel_bin or None,
    fabric_type=sel_type or None,
    fabric_color=sel_color or None,
    fabric_state=sel_state or None,
    batch_id=sel_batch or None,
    operator=sel_op or None,
    search=search_q or None,
    max_delta_e=float(max_de) if max_de > 0 else None,
    only_non_catalog_labels=bool(only_non_cat),
    catalog_active_labels=active_label_set,
    sort_by=sort_by,
    limit=page_size,
    offset=page * page_size,
)

pages = max(1, (total + page_size - 1) // page_size)
if page >= pages:
    page = pages - 1
    st.session_state.master_page = page

st.caption(f"{total} Master kayıt · sayfa {page + 1}/{pages} · bu sayfada {len(items)}")

# Bulk selection & editing bar
selected_ids = [it["record_id"] for it in items if st.session_state.get(f"msel_{it['record_id']}")]
b_col1, b_col2, b_col3, b_col4, b_col5, b_col6 = st.columns([0.9, 1.0, 1.5, 1.0, 1.0, 0.9], vertical_alignment="bottom")
with b_col1:
    if st.button("Sayfayı seç", disabled=not items, width="stretch"):
        for it in items:
            st.session_state[f"msel_{it['record_id']}"] = True
        st.rerun()
with b_col2:
    if st.button("Seçimi temizle", disabled=not selected_ids, width="stretch"):
        for it in items:
            st.session_state[f"msel_{it['record_id']}"] = False
        st.rerun()
with b_col3:
    bulk_lbl = st.selectbox(
        "Toplu etiket",
        active_label_values or [""],
        format_func=lambda v: _show(titles, "label", v),
        disabled=not selected_ids,
        key="mg_bulk_label",
    )
with b_col4:
    if st.button(
        f"Etiketi uygula ({len(selected_ids)})" if selected_ids else "Etiketi uygula",
        disabled=not selected_ids or not bulk_lbl,
        type="primary" if selected_ids else "secondary",
        width="stretch",
    ):
        res = bulk_update_labels(selected_ids, label=bulk_lbl)
        for rid in selected_ids:
            st.session_state[f"msel_{rid}"] = False
            st.session_state.pop(f"mlbl_{rid}", None)
        st.toast(f"{res['updated']} kaydın etiketi güncellendi")
        st.rerun()
with b_col5:
    if st.button("Eğitimden çıkar", disabled=not selected_ids, width="stretch"):
        res = bulk_update_labels(selected_ids, action="exclude")
        for rid in selected_ids:
            st.session_state[f"msel_{rid}"] = False
        st.toast(f"{res['updated']} kayıt çıkarıldı")
        st.rerun()
with b_col6:
    if st.button("Eğitime al", disabled=not selected_ids, width="stretch"):
        res = bulk_update_labels(selected_ids, action="include")
        for rid in selected_ids:
            st.session_state[f"msel_{rid}"] = False
        st.toast(f"{res['updated']} kayıt alındı")
        st.rerun()

# Grid
if stats["processed"] == 0:
    st.info(
        "Henüz işlenmiş Master görüntü yok. Sağ üstteki **Master görüntüleri hazırla** "
        "düğmesiyle 100×100 mm normalize Master ROI galerisini oluşturabilirsiniz."
    )
elif not items:
    st.info("Bu raf ve filtrelerle eşleşen Master kayıt yok.")
else:
    n_cols = int(grid_cols)
    for start in range(0, len(items), n_cols):
        cols = st.columns(n_cols)
        for col, it in zip(cols, items[start : start + n_cols]):
            rid = it["record_id"]
            with col:
                with st.container(border=True):
                    top_c1, top_c2 = st.columns([0.22, 0.78], vertical_alignment="center")
                    with top_c1:
                        st.checkbox("Seç", key=f"msel_{rid}", label_visibility="collapsed")
                    with top_c2:
                        b_color, b_text = GATE_BADGE.get(it["gate_status"], ("gray", it["gate_status"]))
                        de_val = it.get("delta_e_after")
                        de_badge = f"  :blue-badge[ΔE {de_val:.1f}]" if de_val is not None else ""
                        st.markdown(f":{b_color}-badge[{b_text}]{de_badge}")

                    m_thumb = it.get("master_thumb_path") or it.get("master_path")
                    raw_img = it.get("thumb_path") or it.get("image_path")
                    if view_mode == "Ham + Master":
                        p1, p2 = st.columns(2)
                        with p1:
                            if raw_img and Path(str(raw_img)).is_file():
                                st.image(str(raw_img), width="stretch", alt=f"Ham {rid}")
                            else:
                                st.caption("Ham yok")
                        with p2:
                            if m_thumb and Path(str(m_thumb)).is_file():
                                st.image(str(m_thumb), width="stretch", alt=f"Master {rid}")
                            else:
                                st.caption("Master yok")
                    else:
                        if m_thumb and Path(str(m_thumb)).is_file():
                            st.image(str(m_thumb), width="stretch", alt=f"Master ROI {rid}")
                        elif raw_img and Path(str(raw_img)).is_file():
                            st.image(str(raw_img), width="stretch", alt=f"Ham çekim {rid}")
                            st.caption("Master üretilmedi (ham önizleme)")
                        else:
                            st.caption("Görüntü yok")

                    cur_lbl = it.get("label") or ""
                    lbl_display = _show(titles, "label", cur_lbl)
                    canon_lbl = it.get("canonical_label") or ""
                    if cur_lbl and cur_lbl not in active_label_set and canon_lbl:
                        lbl_line = f"**{lbl_display}** `→ {canon_lbl}`"
                    else:
                        lbl_line = f"**{lbl_display}**"
                    st.markdown(lbl_line)

                    f_type = _show(titles, "fabric_type", it.get("fabric_type"))
                    f_color = _show(titles, "fabric_color", it.get("fabric_color"))
                    f_state = _show(titles, "fabric_state", it.get("fabric_state"))
                    sharp_s = f"{it['roi_sharpness']:.0f}" if it.get("roi_sharpness") is not None else "—"
                    parti_s = it.get("parti_no") or rid[:8]
                    st.caption(
                        f"{f_type} · {f_color} · {f_state}\n\n"
                        f"Lap {sharp_s} · {it.get('patches_used', 0)}/18 yama · {parti_s}"
                    )

                    if it.get("gate_reasons"):
                        reason_txts = [GATE_REASON_LABELS.get(r, r) for r in it["gate_reasons"]]
                        st.caption("Neden: " + ", ".join(reason_txts))

                    # Inline label editing
                    card_opts = list(active_label_values)
                    if cur_lbl and cur_lbl not in card_opts:
                        card_opts = [cur_lbl] + card_opts
                    if not card_opts:
                        card_opts = [cur_lbl]
                    lbl_idx = card_opts.index(cur_lbl) if cur_lbl in card_opts else 0
                    new_lbl = st.selectbox(
                        "Etiket",
                        card_opts,
                        index=lbl_idx,
                        format_func=lambda v: _show(titles, "label", v),
                        key=f"mlbl_{rid}",
                        label_visibility="collapsed",
                    )

                    a1, a2, a3 = st.columns(3)
                    with a1:
                        if st.button(
                            "Kaydet",
                            key=f"msave_{rid}",
                            type="primary" if new_lbl != cur_lbl else "secondary",
                            width="stretch",
                        ):
                            res = update_record(rid, {"label": new_lbl})
                            if res.get("ok"):
                                st.toast(f"Etiket kaydedildi: {_show(titles, 'label', new_lbl)}")
                                st.rerun()
                            else:
                                st.error(res.get("error") or "Kaydedilemedi")
                    with a2:
                        if st.button("İncele", key=f"minsp_{rid}", width="stretch"):
                            st.session_state.master_inspect_rid = rid
                    with a3:
                        is_active_train = bool(it.get("train_eligible")) and not bool(it.get("curated_excluded"))
                        if is_active_train:
                            if st.button("Çıkar", key=f"mexcl_{rid}", width="stretch"):
                                exclude_from_curated(rid, reason="master_gallery")
                                st.toast("Eğitim kümesinden çıkarıldı")
                                st.rerun()
                        else:
                            if st.button("Al", key=f"mincl_{rid}", width="stretch"):
                                include_in_curated(rid)
                                m_now = get_master(rid)
                                if m_now is None or not m_now.get("master_path"):
                                    process_record_master(rid, force=False)
                                st.toast("Eğitim kümesine alındı")
                                st.rerun()

# Pagination
nav_l, nav_m, nav_sz, nav_r = st.columns([1, 1.2, 0.8, 1], vertical_alignment="center")
with nav_l:
    if st.button("Önceki", disabled=page <= 0, width="stretch"):
        st.session_state.master_page = page - 1
        st.rerun()
with nav_m:
    st.caption(f"Sayfa {page + 1} / {pages}")
with nav_sz:
    st.selectbox("Sayfa başı", [12, 24, 48], index=1, key="mg_page_size", label_visibility="collapsed")
with nav_r:
    if st.button("Sonraki", disabled=(page + 1) >= pages, width="stretch"):
        st.session_state.master_page = page + 1
        st.rerun()

# Inspection modal
inspect_rid = st.session_state.get("master_inspect_rid")
if inspect_rid:
    _inspect_dialog(str(inspect_rid), titles)
