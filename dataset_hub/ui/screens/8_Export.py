"""Curated export + Real-to-Target-Camera synthetic dataset generator."""

from __future__ import annotations

import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _path  # noqa: E402, F401

import streamlit as st

from camera_sim import (
    TARGET_CAMERA_PRESETS,
    TargetCameraSpec,
    generate_target_camera_dataset,
)
from db import PROJECT, init_db
from export_curated import DEFAULT_OUT, export_curated
from hub_store import stats

st.set_page_config(page_title="Dışa aktarma", layout="wide")
from ui_chrome import apply_shared_ui_chrome  # noqa: E402

apply_shared_ui_chrome()
init_db()
st.title("Dışa aktarma")
st.caption(
    "Ham çekimlere dokunmaz. Önce altın kumaş bölgesini çıkarır, "
    "sonra bu bölgeden hedef kameraya göre eğitim seti üretir."
)

s = stats()
st.write(f"Eğitime uygun: **{s['train_eligible']}** · eğitim dışı: {s['excluded']} · toplam: {s['total']}")
allowed_root = (PROJECT / "data").resolve()

tab_roi, tab_cam, tab_one = st.tabs(["Altın ROI", "Hedef kamera seti", "Tek kare"])

with tab_roi:
    st.subheader("Altın kumaş bölgesi")
    out = st.text_input("Altın ROI çıkış klasörü (`data/` altında)", value=str(DEFAULT_OUT))

    if st.button("Altın ROI Dışa Aktar", type="primary"):
        target_path = Path(out).expanduser().resolve()
        if not target_path.is_relative_to(allowed_root):
            st.error(f"Güvenlik: çıkış klasörü `{allowed_root}` altında olmalıdır.")
        else:
            with st.spinner("A4 hedef doğrultma + 18-yama WB/CCM normalizasyonu çalışıyor…"):
                manifest = export_curated(target_path)
            st.success(f"{manifest['count']} kayıt aktarıldı")
            st.json(
                {
                    "count": manifest["count"],
                    "split_counts": manifest.get("split_counts"),
                    "binary_counts": manifest.get("binary_counts"),
                    "class_counts": manifest.get("class_counts"),
                }
            )

with tab_cam:
    st.subheader("Hedef kameraya göre eğitim seti")
    st.caption(
        "Yeni bir kalite kontrol kamerası aldığında sıfırdan yüzlerce çekim yapmadan, "
        "Altın ROI kütüphanesini o kameranın lens/hız/ışık/sensör fiziğinden geçirerek ML seti üretir."
    )

    preset_name = st.selectbox("Hedef kamera profili", list(TARGET_CAMERA_PRESETS.keys()), key="export_preset")
    base_spec = TARGET_CAMERA_PRESETS[preset_name]

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        pixel_um = st.number_input("Piksel boyutu (µm)", min_value=0.5, max_value=20.0, value=float(base_spec.pixel_um), step=0.05)
        focal_mm = st.number_input("Odak uzaklığı (mm)", min_value=1.0, max_value=100.0, value=float(base_spec.focal_length_mm), step=0.5)
    with c2:
        wd_mm = st.number_input("Çalışma mesafesi (mm)", min_value=30.0, max_value=2000.0, value=float(base_spec.working_distance_mm), step=10.0)
        f_stop = st.number_input("Diyafram (f/#)", min_value=1.0, max_value=22.0, value=float(base_spec.f_stop), step=0.2)
    with c3:
        line_speed = st.number_input("Kumaş / hat hızı (mm/s)", min_value=0.0, max_value=3000.0, value=float(base_spec.line_speed_mms), step=10.0)
        shutter_us = st.number_input("Pozlama (µs)", min_value=10.0, max_value=50000.0, value=float(base_spec.shutter_us), step=20.0)
    with c4:
        cct_k = st.number_input("Işık sıcaklığı (K)", min_value=2500.0, max_value=9500.0, value=float(base_spec.light_cct_k), step=100.0)
        is_mono = st.checkbox("Monokrom sensör", value=bool(base_spec.is_monochrome))

    c5, c6 = st.columns(2)
    with c5:
        train_variants = st.slider("Eğitim örneği başına sentetik varyasyon", min_value=1, max_value=15, value=5)
    with c6:
        sim_out = st.text_input(
            "Hedef kamera ML seti çıkış klasörü (`data/` altında)",
            value=str(PROJECT / "data" / "target_camera_sim"),
        )

    spec_dict = asdict(base_spec)
    spec_dict.update(
        pixel_um=float(pixel_um),
        focal_length_mm=float(focal_mm),
        working_distance_mm=float(wd_mm),
        f_stop=float(f_stop),
        line_speed_mms=float(line_speed),
        shutter_us=float(shutter_us),
        light_cct_k=float(cct_k),
        is_monochrome=bool(is_mono),
    )
    custom_spec = TargetCameraSpec(**spec_dict)
    st.info(
        f"Hesaplanan hedef ölçek: **{custom_spec.px_per_mm:.2f} px/mm** · "
        f"Hareket bulanıklığı: **{custom_spec.motion_blur_px:.2f} px** · "
        f"Monokrom: **{'Evet' if custom_spec.is_monochrome else 'Hayır'}**"
    )

    if st.button("Hedef kamera setini üret", type="primary"):
        src_curated = Path(out).expanduser().resolve()
        dst_sim = Path(sim_out).expanduser().resolve()
        if not dst_sim.is_relative_to(allowed_root):
            st.error(f"Güvenlik: çıkış klasörü `{allowed_root}` altında olmalıdır.")
        elif not (src_curated / "manifest.json").exists():
            st.error(f"Önce Altın ROI dışa aktarın (`{src_curated / 'manifest.json'}` bulunamadı).")
        else:
            with st.spinner("Hedef kamera simülasyonu çalışıyor…"):
                sim_manifest = generate_target_camera_dataset(
                    src_curated,
                    dst_sim,
                    custom_spec,
                    train_variants=int(train_variants),
                    eval_variants=1,
                )
            st.success(
                f"{sim_manifest['source_count']} gerçek kumaştan → "
                f"**{sim_manifest['count']}** hedef-kamera ML örneği üretildi!"
            )
            st.json(
                {
                    "target_camera": custom_spec.name,
                    "split_counts": sim_manifest.get("split_counts"),
                    "binary_counts": sim_manifest.get("binary_counts"),
                    "output_dir": str(dst_sim),
                }
            )

with tab_one:
    from fidelity_panel import render_fidelity_preview

    render_fidelity_preview()
