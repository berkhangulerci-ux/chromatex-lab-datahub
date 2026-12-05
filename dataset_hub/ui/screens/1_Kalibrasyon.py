"""Kalibrasyon: görüntüleme + spektrometre Lab girişi + baskı kartı."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

_UI = Path(__file__).resolve().parents[1]
_HUB = _UI.parent
for _p in (str(_HUB), str(_UI)):
    if _p in sys.path:
        sys.path.remove(_p)
sys.path.insert(0, str(_UI))
sys.path.insert(0, str(_HUB))

import pandas as pd
import streamlit as st

from calibration_store import (
    create_batch,
    delete_batch,
    get_active_batch_id,
    get_batch,
    is_batch_empty,
    lab_to_srgb,
    list_batches,
    save_patches_bulk,
    set_active_batch,
)
from db import init_db
from print_target_card import (
    CARD_PAGE,
    card_paths,
    create_print_card,
    current_production,
    generator_available,
    list_print_archives,
)
from qtx_import import import_qtx_into_batch, parse_qtx_bytes, resolve_patch_id

st.set_page_config(page_title="Kalibrasyon", layout="wide")
from ui_chrome import (  # noqa: E402
    apply_shared_ui_chrome,
    safe_data_editor,
    safe_dataframe,
    safe_line_chart,
    safe_scatter_chart,
)

apply_shared_ui_chrome()
init_db()
st.title("Kalibrasyon")
st.caption(
    "v2 FINAL baskı kartı · Lab DB · manuel Lab · QTX spektrometre içe aktarım"
)

tab_print, tab_view, tab_entry, tab_qtx, tab_new = st.tabs(
    ["Baskı kartı", "Görüntüle", "Lab gir / düzenle", "QTX yükle", "Yeni batch"]
)

batches = list_batches()
ids = [b["batch_id"] for b in batches]
active = get_active_batch_id()

with tab_print:
    if not generator_available():
        st.subheader("Baskı kartı")
        st.markdown(
            "A4 kalibrasyon kartı ChromaTex Lab deposunda yayımlanır. "
            f"[PDF (600 DPI)]({CARD_PAGE}) dosyasını mat kağıda %100 ölçekle basın. "
            "Baskınızın 18 yamasını ölçün ve QTX veya Lab sekmesinden içeri alın."
        )
    else:
        _render_local_print_card()


def _render_local_print_card() -> None:
    st.caption(
        "600 DPI A4 · ChromaTex Lab · QR `CTL|v2f|YYYYMMDD|<batch>` · "
        "ölçü bloğu (halka/yama) değişmez"
    )
    paths = card_paths()
    prod = current_production()
    left, right = st.columns([1.2, 1])
    with left:
        if paths["png"].is_file():
            st.image(str(paths["png"]), caption="Aktif kart (önizleme)", use_container_width=True)
        else:
            st.warning("Aktif png yok — aşağıdan üretin")
        if prod:
            st.json(prod)
    with right:
        with st.form("print_card_form"):
            batch_slug = st.text_input(
                "QR batch slug",
                value=(prod or {}).get("batch") or "print",
                help="A-Za-z0-9._- · örn. print, lab1, press-A",
            )
            prod_day = st.date_input("Üretim tarihi", value=date.today())
            do_archive = st.checkbox("Tarihli arşiv kopyası (v2/prints/)", value=True)
            submitted_print = st.form_submit_button("Yeni kart üret", type="primary")
        if submitted_print:
            try:
                result = create_print_card(
                    batch=batch_slug.strip() or "print",
                    prod_date=prod_day,
                    archive=do_archive,
                )
                st.session_state["last_print_card"] = result
                st.success(
                    f"Üretildi: {result['production']['code']} · "
                    f"{result['production']['dpi']} DPI"
                )
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))

        last = st.session_state.get("last_print_card")
        active_pdf = paths["pdf"]
        active_png = paths["png"]
        if active_pdf.is_file():
            st.download_button(
                "PDF indir (aktif)",
                data=active_pdf.read_bytes(),
                file_name=active_pdf.name,
                mime="application/pdf",
                key="dl_active_pdf",
            )
        if active_png.is_file():
            st.download_button(
                "PNG indir (aktif)",
                data=active_png.read_bytes(),
                file_name=active_png.name,
                mime="image/png",
                key="dl_active_png",
            )
        if last and last.get("archive_pdf"):
            ap = Path(last["archive_pdf"])
            if ap.is_file():
                st.download_button(
                    f"Arşiv PDF ({ap.name})",
                    data=ap.read_bytes(),
                    file_name=ap.name,
                    mime="application/pdf",
                    key="dl_arch_pdf",
                )

    archives = list_print_archives()
    if archives:
        st.subheader("Son baskılar")
        safe_dataframe(pd.DataFrame(archives), use_container_width=True)

with tab_view:
    if not ids:
        st.warning("Batch yok")
    else:
        sel = st.selectbox("Batch", ids, index=ids.index(active) if active in ids else 0)
        batch = get_batch(sel)
        if batch:
            c1, c2, c3 = st.columns(3)
            c1.metric("Durum", batch.get("status") or "—")
            c2.metric("Yama", batch.get("patch_count") or len(batch.get("patches") or []))
            c3.metric("Aktif", "Evet" if batch.get("is_active") else "Hayır")
            # st.write(dict) uses pyarrow-backed tables — blocked on this host
            st.json(
                {
                    "instrument": batch.get("instrument"),
                    "illuminant": batch.get("illuminant"),
                    "observer": batch.get("observer"),
                    "printer": batch.get("printer"),
                    "measured_at": batch.get("measured_at"),
                }
            )
            act1, act2 = st.columns(2)
            with act1:
                if not batch.get("is_active") and st.button("Bu batch’i aktif yap"):
                    set_active_batch(sel)
                    st.success("Aktif batch güncellendi")
                    st.rerun()
            with act2:
                empty = is_batch_empty(sel)
                can_delete = (not batch.get("is_active")) and (
                    empty or (batch.get("status") == "draft")
                )
                if can_delete:
                    if st.button("Boş batch’i sil", type="primary"):
                        st.session_state["confirm_del_batch"] = sel
                elif batch.get("is_active"):
                    st.caption("Aktif batch silinemez")
                else:
                    st.caption("Lab dolu — silinemez")

            if st.session_state.get("confirm_del_batch") == sel:
                st.warning(f"‘{sel}’ silinsin mi? (geri alınamaz)")
                dy, dn = st.columns(2)
                with dy:
                    if st.button("Evet, sil", type="primary", key="yes_del_batch"):
                        res = delete_batch(sel)
                        st.session_state.pop("confirm_del_batch", None)
                        if res.get("ok"):
                            st.success("Silindi")
                            st.rerun()
                        else:
                            st.error(res.get("error"))
                with dn:
                    if st.button("İptal", key="no_del_batch"):
                        st.session_state.pop("confirm_del_batch", None)
                        st.rerun()

            patches = batch.get("patches") or []
            with_spectrum = sum(1 for p in patches if p.get("spectrum_json"))
            st.caption(f"Spektrum kayıtlı: {with_spectrum}/{len(patches)}")

            st.subheader("Yama swatch")
            cols = st.columns(6)
            for i, p in enumerate(patches):
                L, a, b = p.get("L"), p.get("a"), p.get("b")
                with cols[i % 6]:
                    if L is not None:
                        r, g, bl = lab_to_srgb(float(L), float(a or 0), float(b or 0))
                        st.markdown(
                            f"<div style='height:48px;border-radius:8px;background:rgb({r},{g},{bl});"
                            f"border:1px solid #ccc'></div>",
                            unsafe_allow_html=True,
                        )
                    n_pts = p.get("refl_points")
                    if n_pts is None and p.get("spectrum_json"):
                        try:
                            n_pts = len(json.loads(p["spectrum_json"]))
                        except (TypeError, json.JSONDecodeError):
                            n_pts = None
                    extra = f" · R×{n_pts}" if n_pts else ""
                    st.caption(f"{p.get('label')}  L={L}{extra}")

            df = pd.DataFrame(patches)
            if not df.empty:
                show_cols = ["patch_id", "label", "group_name", "L", "a", "b"]
                if "refl_points" in df.columns:
                    show_cols.append("refl_points")
                safe_dataframe(
                    df[[c for c in show_cols if c in df.columns]],
                    use_container_width=True,
                )
                neut = df[df["group_name"] == "neutral"].dropna(subset=["L"])
                if not neut.empty:
                    st.subheader("Nötr skala L*")
                    safe_line_chart(neut.set_index("label")["L"])
                col = df[df["group_name"] == "color"].dropna(subset=["a", "b"])
                if not col.empty:
                    st.subheader("a* / b* saçılım")
                    safe_scatter_chart(col, x="a", y="b", color="label")

                spectrum_patches = [
                    p for p in patches if p.get("spectrum_json") and p.get("wavelengths_json")
                ]
                if spectrum_patches:
                    st.subheader("Yansıtma spektrumu")
                    labels = [
                        f"{p.get('label') or p['patch_id']} ({p.get('refl_points') or '?'} pt)"
                        for p in spectrum_patches
                    ]
                    pick = st.selectbox(
                        "Yama",
                        range(len(spectrum_patches)),
                        format_func=lambda i: labels[i],
                        key=f"spec_pick_{sel}",
                    )
                    sp = spectrum_patches[pick]
                    try:
                        wls = json.loads(sp["wavelengths_json"])
                        refl = json.loads(sp["spectrum_json"])
                        chart_df = pd.DataFrame({"nm": wls, "%R": refl}).set_index("nm")
                        safe_line_chart(chart_df, height=220)
                        meta_bits = []
                        if sp.get("refl_low") is not None:
                            meta_bits.append(f"low={sp['refl_low']}")
                        if sp.get("refl_interval") is not None:
                            meta_bits.append(f"Δ={sp['refl_interval']} nm")
                        if sp.get("spectrum_viewing"):
                            meta_bits.append(str(sp["spectrum_viewing"]))
                        if sp.get("spectrum_instrument"):
                            meta_bits.append(str(sp["spectrum_instrument"]))
                        if meta_bits:
                            st.caption(" · ".join(meta_bits))
                    except (TypeError, json.JSONDecodeError) as exc:
                        st.warning(f"Spektrum okunamadı: {exc}")

with tab_entry:
    if not ids:
        st.info("Önce yeni batch oluşturun")
    else:
        sel = st.selectbox("Düzenlenecek batch", ids, key="edit_batch")
        batch = get_batch(sel)
        patches = batch.get("patches") or [] if batch else []
        rows = []
        for p in patches:
            rows.append(
                {
                    "patch_id": p["patch_id"],
                    "label": p.get("label"),
                    "L": p.get("L"),
                    "a": p.get("a"),
                    "b": p.get("b"),
                }
            )
        edited = safe_data_editor(
            pd.DataFrame(rows),
            num_rows="fixed",
            use_container_width=True,
            key="lab_editor",
        )
        if st.button("Lab değerlerini kaydet", type="primary"):
            payload = edited.to_dict(orient="records")
            result = save_patches_bulk(sel, payload)
            if result["ok"]:
                st.success("Kaydedildi (measured)")
            else:
                st.warning(f"Eksik yamalar: {result['missing']}")

with tab_qtx:
    st.markdown(
        "Color iMatch / Datacolor **QTX** yükleyin (çoklu dosya destekli; "
        "1 dosya = 1 yama veya tek birleşik QTX). "
        "`BAT_NAME` / `STD_NAME` yama etiketine eşlenir (W, G25, R, Fb, …). "
        "Spektrum varsa Lab (D65 / 10°) hesaplanır."
    )
    if not ids:
        st.info("Önce batch oluşturun veya mevcut batch seçin")
    else:
        qtx_batch = st.selectbox("Hedef batch", ids, key="qtx_batch")
        files = st.file_uploader(
            "QTX dosya(ları)",
            type=["qtx", "txt"],
            accept_multiple_files=True,
        )
        if files and st.button("QTX içe aktar", type="primary"):
            all_ms = []
            parse_errors = []
            for f in files:
                try:
                    ms = parse_qtx_bytes(f.getvalue())
                    stem_pid = resolve_patch_id(Path(f.name).stem)
                    for m in ms:
                        if not m.get("patch_id") and stem_pid:
                            m["patch_id"] = stem_pid
                            m["name"] = m.get("name") or Path(f.name).stem
                    all_ms.extend(ms)
                except Exception as exc:  # noqa: BLE001
                    parse_errors.append(f"{f.name}: {exc}")
            if parse_errors:
                for err_msg in parse_errors:
                    st.error(err_msg)
            if all_ms:
                preview = [
                    {
                        "name": m.get("name"),
                        "patch_id": m.get("patch_id"),
                        "L": m.get("L"),
                        "a": m.get("a"),
                        "b": m.get("b"),
                        "spectrum_pts": len(m["spectrum"]) if m.get("spectrum") else 0,
                        "section": m.get("section"),
                    }
                    for m in all_ms
                ]
                result = import_qtx_into_batch(qtx_batch, all_ms)
                st.session_state["last_qtx_import"] = {
                    "batch": qtx_batch,
                    "preview": preview,
                    "result": result,
                }
        last_qtx = st.session_state.get("last_qtx_import")
        if last_qtx and last_qtx.get("batch") == qtx_batch:
            res = last_qtx["result"]
            if res.get("ok"):
                st.success(f"{res['count']} yama yazıldı → {qtx_batch}")
            else:
                st.warning("Eşleşen yama yok")
            if res.get("unmatched"):
                st.warning(f"Eşleşmeyen: {res['unmatched']}")
            safe_dataframe(pd.DataFrame(last_qtx["preview"]), use_container_width=True)

with tab_new:
    with st.form("new_batch"):
        batch_id = st.text_input("batch_id", value="Target_v2_Final_")
        target_id = st.selectbox(
            "Hedef şablonu",
            ["capture_target_v2_final", "capture_target_v1"],
            index=0,
        )
        printer = st.text_input("Yazıcı")
        paper = st.text_input("Kağıt", value="A4")
        instrument = st.text_input("Cihaz", value="X-Rite Ci7x")
        illuminant = st.text_input("Illuminant", value="D65")
        observer = st.text_input("Observer", value="10")
        notes = st.text_area("Not")
        submitted = st.form_submit_button("Oluştur")
        if submitted:
            res = create_batch(
                batch_id,
                target_id=target_id,
                printer=printer,
                paper=paper,
                instrument=instrument,
                illuminant=illuminant,
                observer=observer,
                notes=notes,
            )
            if res.get("ok"):
                st.success(f"Oluşturuldu: {batch_id}")
                st.rerun()
            else:
                st.error(res.get("error"))
