"""Tek kare önizleme. Tüm inbox listelenmez; arama indeksten gelir."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import numpy as np
import streamlit as st
from PIL import Image

from calibration_store import get_active_batch_id, get_batch
from camera_sim import (
    TARGET_CAMERA_PRESETS,
    TargetCameraSpec,
    simulate_real_to_target_camera,
)
from color_norm import normalize_roi_color
from fidelity import compare_real_synthetic, neutral_scale_reference
from hub_store import search_records
from qc import laplacian_var_array
from target_rectify import rectify_v2_target
from ui_chrome import safe_dataframe


def render_fidelity_preview() -> None:
    st.caption("Kayıt kimliği, operatör veya parti ile ara. Açılışta bütün arşiv okunmaz.")
    pinned = str(st.session_state.get("fidelity_record_id") or "")
    query = st.text_input("Kayıt ara", value=pinned, key="fidelity_query")
    hits = search_records(query, limit=30, record_id=pinned or None)
    if not hits:
        st.info("Eşleşen kayıt yok")
        return
    labels = {
        it["record_id"]: (
            f"{it['record_id'][:10]}… | {it.get('operator') or '—'} | "
            f"{it.get('fabric_type') or '-'} / {it.get('label') or '-'}"
        )
        for it in hits
    }
    ids = [it["record_id"] for it in hits]
    default_ix = ids.index(pinned) if pinned in ids else 0
    chosen = st.selectbox(
        "Kayıt",
        ids,
        index=default_ix,
        format_func=lambda rid: labels.get(rid, rid),
    )
    sel = next(it for it in hits if it["record_id"] == chosen)
    if not sel.get("image_path"):
        st.warning("Bu kayıtta görüntü yolu yok")
        return

    tab_cam, tab_phys = st.tabs(
        ["Hedef kamera önizleme", "Örgü simülatörü ve nötr skala"]
    )
    with tab_cam:
        preset_name = st.selectbox(
            "Hedef kamera profili",
            list(TARGET_CAMERA_PRESETS.keys()),
            key="fidelity_preset",
        )
        base_spec = TARGET_CAMERA_PRESETS[preset_name]
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            wd_mm = st.slider("Çalışma mesafesi (mm)", 50, 1000, int(base_spec.working_distance_mm), 10)
        with c2:
            line_speed = st.slider("Hat hızı (mm/s)", 0, 1500, int(base_spec.line_speed_mms), 25)
        with c3:
            cct_k = st.slider("Işık sıcaklığı (K)", 2700, 8500, int(base_spec.light_cct_k), 100)
        with c4:
            is_mono = st.checkbox("Monokrom", value=bool(base_spec.is_monochrome))
        spec_d = asdict(base_spec)
        spec_d.update(
            working_distance_mm=float(wd_mm),
            line_speed_mms=float(line_speed),
            light_cct_k=float(cct_k),
            is_monochrome=bool(is_mono),
        )
        spec = TargetCameraSpec(**spec_d)
        if st.button("Hedef kamerada göster", type="primary"):
            img_path = Path(sel["image_path"])
            with st.spinner("Altın ROI çıkarılıyor ve hedef kamera fiziği uygulanıyor…"):
                with Image.open(img_path) as raw_im:
                    rect = rectify_v2_target(raw_im, roi_size_px=512, return_roi=True)
                    if rect.found and rect.roi_image is not None:
                        batch_id = sel.get("calibration_batch_id") or get_active_batch_id()
                        batch = get_batch(batch_id) if batch_id else None
                        golden_pil = rect.roi_image
                        if batch is not None:
                            cn = normalize_roi_color(raw_im, rect, batch)
                            if cn.ok and cn.normalized_roi is not None:
                                golden_pil = cn.normalized_roi
                    else:
                        golden_pil = raw_im.convert("RGB").resize((512, 512))
                    golden_pil = golden_pil.copy()
                sim_pil, sim_meta = simulate_real_to_target_camera(
                    golden_pil, spec, seed=42, return_pil=True
                )
                g_arr = np.asarray(golden_pil.convert("L"), dtype=np.uint8)
                s_arr = np.asarray(sim_pil.convert("L"), dtype=np.uint8)
                sim_meta["golden_laplacian_var"] = round(laplacian_var_array(g_arr), 1)
                sim_meta["simulated_laplacian_var"] = round(laplacian_var_array(s_arr), 1)
            left, right = st.columns(2)
            with left:
                st.subheader("Altın kumaş bölgesi")
                st.image(golden_pil, use_container_width=True)
            with right:
                st.subheader(f"Hedef kamera: {spec.name}")
                st.image(sim_pil, use_container_width=True)
            st.json(sim_meta)

    with tab_phys:
        st.subheader("Aktif batch nötr skala")
        refs = neutral_scale_reference()
        if refs:
            safe_dataframe(refs, use_container_width=True)
        else:
            st.info("Aktif batch / nötr yama yok")
        if st.button("Örgü simülatörü ile karşılaştır"):
            with st.spinner("Hesaplanıyor…"):
                result = compare_real_synthetic(Path(sel["image_path"]))
            left, right = st.columns(2)
            with left:
                st.subheader("Gerçek")
                st.image(sel["image_path"], use_container_width=True)
                st.json(result.get("real"))
            with right:
                st.subheader("Sentetik (physics.py)")
                if result.get("synthetic_image") is not None:
                    st.image(result["synthetic_image"], use_container_width=True)
                st.json(result.get("synthetic"))
            st.subheader("Metrikler")
            st.json(result.get("metrics"))
