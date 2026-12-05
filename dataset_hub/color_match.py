"""Spektrofotometresiz göreli renk kıyaslama (A ↔ B, 18-yama B→A transferi) ve Go/No-Go doğrulama.

Ham çekimlere dokunulmaz. İki çekim aynı A4 v2 kalibrasyon kartıyla yapıldığında,
B çekiminin 18 renk yamasını A çekiminin 18 renk yamasına lineer sRGB (veya 16-bit
RAW/DNG) uzayında eşleyen 3×3 Ridge transfer matrisi fit eder; ardından ortadaki
kumaş penceresinin renk farkını (ΔE00, ΔL*, Δa*, Δb*, ΔC*) ve güven kapılarını hesaplar.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from color_norm import ciede2000, linear_rgb_to_lab, linear_to_srgb, srgb_to_linear
from db import PROJECT
from target_rectify import FABRIC_HALF_MM, load_v2_layout, rectify_v2_target

BENCHMARK_DIR: Path = PROJECT / "data" / "color_match_benchmarks"
BENCHMARK_FILE: Path = BENCHMARK_DIR / "benchmark_pairs.json"
RAW_EXTENSIONS = frozenset({".dng", ".cr2", ".nef", ".arw", ".rw2", ".orf", ".raf"})


def _map_points(H: np.ndarray, pts_mm: np.ndarray) -> np.ndarray:
    ones = np.ones((len(pts_mm), 1), dtype=np.float64)
    proj = (H @ np.hstack([pts_mm, ones]).T).T
    w = np.where(np.abs(proj[:, 2:3]) < 1e-9, 1e-9, proj[:, 2:3])
    return proj[:, :2] / w


def load_capture_image(
    source: Path | str | bytes | bytearray | memoryview | Image.Image,
    *,
    filename: str = "",
) -> tuple[Image.Image, np.ndarray, bool]:
    """Görüntüyü yükler ve (display_pil_rgb, linear_rgb_0_1, is_linear_raw) döndürür."""
    if isinstance(source, Image.Image):
        im = ImageOps.exif_transpose(source).convert("RGB")
        lin = srgb_to_linear(np.asarray(im, dtype=np.float64) / 255.0)
        return im, lin, False

    raw_bytes: bytes | None = None
    path_obj: Path | None = None
    if isinstance(source, (bytes, bytearray, memoryview)):
        raw_bytes = bytes(source)
        ext = Path(filename or "capture.jpg").suffix.lower()
    elif isinstance(source, (str, Path)):
        path_obj = Path(source)
        ext = (Path(filename).suffix if filename else path_obj.suffix).lower()
    else:
        raise TypeError(f"Desteklenmeyen görüntü kaynağı: {type(source)}")

    if ext in RAW_EXTENSIONS:
        try:
            import rawpy  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "RAW/DNG dosyası için 'rawpy' paketi gerekli: pip install rawpy"
            ) from exc

        ctx = rawpy.imread(io.BytesIO(raw_bytes)) if raw_bytes is not None else rawpy.imread(str(path_obj))
        with ctx as raw:
            lin_u16 = raw.postprocess(
                gamma=(1, 1),
                no_auto_bright=True,
                output_bps=16,
                use_camera_wb=True,
            )
        lin_rgb = np.clip(lin_u16.astype(np.float64) / 65535.0, 0.0, 1.0)
        disp_u8 = np.round(linear_to_srgb(lin_rgb) * 255.0).clip(0, 255).astype(np.uint8)
        return Image.fromarray(disp_u8, mode="RGB"), lin_rgb, True

    if raw_bytes is not None:
        with Image.open(io.BytesIO(raw_bytes)) as raw_im:
            im = ImageOps.exif_transpose(raw_im).convert("RGB")
            im.load()
    else:
        with Image.open(path_obj) as raw_im:  # type: ignore[arg-type]
            im = ImageOps.exif_transpose(raw_im).convert("RGB")
            im.load()

    lin_rgb = srgb_to_linear(np.asarray(im, dtype=np.float64) / 255.0)
    return im, lin_rgb, False


def extract_card_sample(
    source: Path | str | bytes | bytearray | memoryview | Image.Image,
    *,
    filename: str = "",
    roi_size_px: int = 512,
    inner_margin_mm: float = 2.0,
    core_frac: float = 0.5,
) -> dict[str, Any]:
    """A4 v2 hedeften 18 yama lineer RGB medyanlarını ve merkez kumaş örneğini çıkarır."""
    display_pil, lin_rgb, is_linear_raw = load_capture_image(source, filename=filename)
    rect = rectify_v2_target(
        display_pil,
        roi_size_px=roi_size_px,
        inner_margin_mm=inner_margin_mm,
        return_roi=True,
    )
    if not rect.found or rect.homography_mm_to_px is None or rect.roi_image is None:
        return {
            "ok": False,
            "reason": rect.reason,
            "rect": rect.to_dict(),
            "is_linear_raw": is_linear_raw,
        }

    layout = load_v2_layout()
    layout_patches = layout.get("patches") or []
    if not layout_patches:
        return {
            "ok": False,
            "reason": "layout_missing",
            "rect": rect.to_dict(),
            "is_linear_raw": is_linear_raw,
        }

    h, w = lin_rgb.shape[:2]
    H = np.asarray(rect.homography_mm_to_px, dtype=np.float64)
    grid_1d = np.linspace(-0.28, 0.28, 7)

    patch_ids: list[str] = []
    patch_lin_list: list[np.ndarray] = []
    patch_valid_list: list[bool] = []
    margin = 3

    for lp in layout_patches:
        pid = str(lp.get("id") or "")
        if not pid:
            continue
        off = lp.get("center_offset_mm") or {}
        dx = float(off.get("dx", 0.0))
        dy = float(off.get("dy", 0.0))
        sz = float(lp.get("size_mm", 14.0))
        pts_mm = np.array(
            [[dx + gx * sz, dy + gy * sz] for gx in grid_1d for gy in grid_1d],
            dtype=np.float64,
        )
        pts_px = _map_points(H, pts_mm)
        xs = np.round(pts_px[:, 0]).astype(int)
        ys = np.round(pts_px[:, 1]).astype(int)
        valid = (xs >= margin) & (xs < w - margin) & (ys >= margin) & (ys < h - margin)
        patch_ids.append(pid)
        if int(valid.sum()) < int(0.8 * len(pts_mm)):
            patch_valid_list.append(False)
            patch_lin_list.append(np.zeros(3, dtype=np.float64))
        else:
            pix_lin = lin_rgb[ys[valid], xs[valid]]
            patch_valid_list.append(True)
            patch_lin_list.append(np.median(pix_lin, axis=0))

    # Merkez kumaş örneklemesi (lineer RGB üzerinden doğrudan 48x48 mm ızgara)
    roi_half_mm = max(10.0, FABRIC_HALF_MM - float(inner_margin_mm))
    span = np.linspace(-roi_half_mm, roi_half_mm, 48)
    gx_m, gy_m = np.meshgrid(span, span)
    fab_pts_mm = np.column_stack([gx_m.ravel(), gy_m.ravel()])
    fab_px = _map_points(H, fab_pts_mm)
    fxs = np.round(fab_px[:, 0]).astype(int)
    fys = np.round(fab_px[:, 1]).astype(int)
    fvalid = (fxs >= 0) & (fxs < w) & (fys >= 0) & (fys < h)

    if int(fvalid.sum()) < 100:
        return {
            "ok": False,
            "reason": "fabric_out_of_bounds",
            "rect": rect.to_dict(),
            "is_linear_raw": is_linear_raw,
        }

    core_half = roi_half_mm * float(core_frac)
    core_mask = (
        fvalid
        & (np.abs(fab_pts_mm[:, 0]) <= core_half)
        & (np.abs(fab_pts_mm[:, 1]) <= core_half)
    )
    use_mask = core_mask if int(core_mask.sum()) >= 25 else fvalid
    fabric_lin = np.mean(lin_rgb[fys[use_mask], fxs[use_mask]], axis=0)
    fabric_raw_lab = linear_rgb_to_lab(fabric_lin[None, :])[0]

    # 4 kadran ışık homojenliği (quad_spread_de00, kesim kenarı gölgesinden uzak %70 iç alan)
    q_min = 0.08 * roi_half_mm
    q_max = 0.70 * roi_half_mm
    gx_flat = fab_pts_mm[:, 0]
    gy_flat = fab_pts_mm[:, 1]
    quad_masks = [
        fvalid & (gx_flat <= -q_min) & (gx_flat >= -q_max) & (gy_flat <= -q_min) & (gy_flat >= -q_max),
        fvalid & (gx_flat >= q_min) & (gx_flat <= q_max) & (gy_flat <= -q_min) & (gy_flat >= -q_max),
        fvalid & (gx_flat <= -q_min) & (gx_flat >= -q_max) & (gy_flat >= q_min) & (gy_flat <= q_max),
        fvalid & (gx_flat >= q_min) & (gx_flat <= q_max) & (gy_flat >= q_min) & (gy_flat <= q_max),
    ]
    quad_labs: list[np.ndarray] = []
    for qm in quad_masks:
        if int(qm.sum()) >= 9:
            q_lin = np.mean(lin_rgb[fys[qm], fxs[qm]], axis=0, keepdims=True)
            quad_labs.append(linear_rgb_to_lab(q_lin)[0])
    quad_spread_de00 = 0.0
    if len(quad_labs) >= 2:
        q_arr = np.asarray(quad_labs, dtype=np.float64)
        pairs_de = [
            float(ciede2000(q_arr[i : i + 1], q_arr[j : j + 1])[0])
            for i in range(len(q_arr))
            for j in range(i + 1, len(q_arr))
        ]
        quad_spread_de00 = max(pairs_de) if pairs_de else 0.0

    # Beyaz kalibrasyon halkası (55..61 mm -> r=58 mm, 4 kenar: Üst, Alt, Sol, Sağ) ışık yönü profili
    r_ring = 58.0
    ring_g = np.linspace(-45.0, 45.0, 25)
    ring_sides = (
        np.column_stack([ring_g, np.full_like(ring_g, -r_ring)]),
        np.column_stack([ring_g, np.full_like(ring_g, r_ring)]),
        np.column_stack([np.full_like(ring_g, -r_ring), ring_g]),
        np.column_stack([np.full_like(ring_g, r_ring), ring_g]),
    )
    ring_lumas: list[float] = []
    for side_pts in ring_sides:
        side_px = _map_points(H, side_pts)
        sxs = np.round(side_px[:, 0]).astype(int)
        sys_ = np.round(side_px[:, 1]).astype(int)
        sv = (sxs >= 0) & (sxs < w) & (sys_ >= 0) & (sys_ < h)
        if int(sv.sum()) < 5:
            ring_lumas.append(float("nan"))
        else:
            med_lin = np.median(lin_rgb[sys_[sv], sxs[sv]], axis=0)
            ring_lumas.append(float(0.2126 * med_lin[0] + 0.7152 * med_lin[1] + 0.0722 * med_lin[2]))
    ring_arr = np.asarray(ring_lumas, dtype=np.float64)
    finite_ring = np.isfinite(ring_arr)
    if int(finite_ring.sum()) >= 2 and float(np.nanmean(ring_arr)) > 1e-6:
        ring_norm = ring_arr / float(np.nanmean(ring_arr))
        ring_spread_pct = float((np.nanmax(ring_norm) - np.nanmin(ring_norm)) * 100.0)
        ring_norm_list = [round(float(v), 4) if np.isfinite(v) else None for v in ring_norm]
    else:
        ring_norm_list = [1.0, 1.0, 1.0, 1.0]
        ring_spread_pct = 0.0

    return {
        "ok": True,
        "reason": "ok",
        "is_linear_raw": is_linear_raw,
        "rect": rect.to_dict(),
        "roi_pil": rect.roi_image,
        "patch_ids": patch_ids,
        "patch_lin": np.asarray(patch_lin_list, dtype=np.float64),
        "patch_valid": np.asarray(patch_valid_list, dtype=bool),
        "fabric_lin": fabric_lin,
        "fabric_raw_lab": fabric_raw_lab,
        "quad_spread_de00": round(float(quad_spread_de00), 2),
        "ring_norm_tblr": ring_norm_list,
        "ring_spread_pct": round(float(ring_spread_pct), 1),
    }


def _describe_shade_diff(
    de00: float,
    dL: float,
    da: float,
    db: float,
    dC: float,
) -> tuple[str, str]:
    if de00 < 0.5:
        verdict = "Çok yakın eşleşme (ΔE00 < 0.5)"
    elif de00 <= 1.0:
        verdict = "Kabul edilebilir fark (ΔE00 ≤ 1.0)"
    elif de00 <= 2.0:
        verdict = "Sınır / hafif ton farkı (1.0 < ΔE00 ≤ 2.0)"
    else:
        verdict = "Belirgin ton farkı (ΔE00 > 2.0)"

    axes: list[str] = []
    if abs(dL) >= 0.35:
        axes.append(f"{'daha açık' if dL > 0 else 'daha koyu'} (ΔL* {dL:+.2f})")
    if abs(da) >= 0.35:
        axes.append(f"{'daha kırmızı' if da > 0 else 'daha yeşil'} (Δa* {da:+.2f})")
    if abs(db) >= 0.35:
        axes.append(f"{'daha sarı' if db > 0 else 'daha mavi'} (Δb* {db:+.2f})")
    if abs(dC) >= 0.45:
        axes.append(f"{'daha doygun' if dC > 0 else 'daha soluk'} (ΔC* {dC:+.2f})")

    direction = ", ".join(axes) if axes else "Belirgin eksen kayması yok"
    return verdict, direction


def compare_pair_ab(
    source_a: Path | str | bytes | bytearray | memoryview | Image.Image,
    source_b: Path | str | bytes | bytearray | memoryview | Image.Image,
    *,
    filename_a: str = "",
    filename_b: str = "",
    ridge_lambda: float = 1e-3,
    min_patches: int = 12,
    roi_size_px: int = 512,
    inner_margin_mm: float = 2.0,
) -> dict[str, Any]:
    """Spektro okuması olmadan B'nin 18 yamasını A'ya eşleyip iki kumaşı kıyaslar."""
    sa = extract_card_sample(
        source_a,
        filename=filename_a,
        roi_size_px=roi_size_px,
        inner_margin_mm=inner_margin_mm,
    )
    if not sa.get("ok"):
        return {
            "ok": False,
            "error": f"Standart A hedef okunamadı: {sa.get('reason', 'hata')}",
            "sample_a": sa,
        }

    sb = extract_card_sample(
        source_b,
        filename=filename_b,
        roi_size_px=roi_size_px,
        inner_margin_mm=inner_margin_mm,
    )
    if not sb.get("ok"):
        return {
            "ok": False,
            "error": f"Numune B hedef okunamadı: {sb.get('reason', 'hata')}",
            "sample_a": sa,
            "sample_b": sb,
        }

    mask = sa["patch_valid"] & sb["patch_valid"]
    n_common = int(mask.sum())
    if n_common < min_patches:
        return {
            "ok": False,
            "error": f"Yetersiz ortak yama ({n_common} < {min_patches})",
            "sample_a": sa,
            "sample_b": sb,
        }

    XA = sa["patch_lin"][mask]
    XB = sb["patch_lin"][mask]
    reg = float(ridge_lambda) * np.eye(3, dtype=np.float64)
    M_ba = np.linalg.solve(XB.T @ XB + reg, XB.T @ XA + reg)

    p_a_lab = linear_rgb_to_lab(XA)
    p_b_raw_lab = linear_rgb_to_lab(XB)
    p_b_cal_lin = np.clip(XB @ M_ba, 0.0, 1.0)
    p_b_cal_lab = linear_rgb_to_lab(p_b_cal_lin)

    de_p_raw = ciede2000(p_a_lab, p_b_raw_lab)
    de_p_cal = ciede2000(p_a_lab, p_b_cal_lab)

    common_pids = [pid for pid, ok_flag in zip(sa["patch_ids"], mask) if ok_flag]
    patch_table = []
    for idx, pid in enumerate(common_pids):
        dlab = p_b_cal_lab[idx] - p_a_lab[idx]
        patch_table.append(
            {
                "patch_id": pid,
                "de_raw": round(float(de_p_raw[idx]), 2),
                "de_cal": round(float(de_p_cal[idx]), 2),
                "dL": round(float(dlab[0]), 2),
                "da": round(float(dlab[1]), 2),
                "db": round(float(dlab[2]), 2),
            }
        )

    patch_res_mean = float(np.mean(de_p_cal))
    patch_res_med = float(np.median(de_p_cal))
    patch_res_max = float(np.max(de_p_cal))

    fab_lab_a = sa["fabric_raw_lab"]
    fab_lab_b_raw = sb["fabric_raw_lab"]
    fab_b_cal_lin = np.clip(sb["fabric_lin"][None, :] @ M_ba, 0.0, 1.0)
    fab_lab_b_cal = linear_rgb_to_lab(fab_b_cal_lin)[0]

    delta_e00_raw = float(ciede2000(fab_lab_a[None, :], fab_lab_b_raw[None, :])[0])
    delta_e00_cal = float(ciede2000(fab_lab_a[None, :], fab_lab_b_cal[None, :])[0])

    dL = float(fab_lab_b_cal[0] - fab_lab_a[0])
    da = float(fab_lab_b_cal[1] - fab_lab_a[1])
    db = float(fab_lab_b_cal[2] - fab_lab_a[2])
    c_a = math.hypot(float(fab_lab_a[1]), float(fab_lab_a[2]))
    c_b = math.hypot(float(fab_lab_b_cal[1]), float(fab_lab_b_cal[2]))
    dC = c_b - c_a

    srgb_a = [int(v) for v in np.round(linear_to_srgb(sa["fabric_lin"]) * 255.0).clip(0, 255)]
    srgb_b_cal = [int(v) for v in np.round(linear_to_srgb(fab_b_cal_lin[0]) * 255.0).clip(0, 255)]

    verdict_tr, direction_tr = _describe_shade_diff(delta_e00_cal, dL, da, db, dC)

    # Güven kapıları (A↔B göreli farkları üzerinden; tek karedeki kumaş deseni A==A'da hata üretmez)
    ra = sa["rect"]
    rb = sb["rect"]
    quad_spread_max = max(float(sa["quad_spread_de00"]), float(sb["quad_spread_de00"]))
    skew_max = max(float(ra["perspective_skew"]), float(rb["perspective_skew"]))
    skew_diff = abs(float(ra["perspective_skew"]) - float(rb["perspective_skew"]))
    ppm_a = float(ra["px_per_mm"])
    ppm_b = float(rb["px_per_mm"])
    scale_diff_pct = abs(ppm_a - ppm_b) / max(1e-6, min(ppm_a, ppm_b)) * 100.0

    ring_a = np.asarray(
        [np.nan if v is None else float(v) for v in (sa.get("ring_norm_tblr") or [1.0] * 4)],
        dtype=np.float64,
    )
    ring_b = np.asarray(
        [np.nan if v is None else float(v) for v in (sb.get("ring_norm_tblr") or [1.0] * 4)],
        dtype=np.float64,
    )
    both_ring = np.isfinite(ring_a) & np.isfinite(ring_b)
    light_tilt_diff_pct = (
        float(np.max(np.abs(ring_b[both_ring] - ring_a[both_ring])) * 100.0)
        if np.any(both_ring)
        else 0.0
    )

    blockers: list[str] = []
    warnings: list[str] = []

    if patch_res_mean > 2.0:
        blockers.append(
            f"18-yama eşleşme artığı çok yüksek ({patch_res_mean:.2f} > 2.0) — ışık, pozlama veya açı kaymış."
        )
    elif patch_res_mean > 1.2:
        warnings.append(
            f"18-yama eşleşme artığı orta-yüksek ({patch_res_mean:.2f} > 1.2) — hafif ışık/ton farkı."
        )

    if light_tilt_diff_pct > 18.0:
        blockers.append(
            f"A ve B arasında belirgin ışık/gölge yönü farkı var (%{light_tilt_diff_pct:.1f} > %18)."
        )
    elif light_tilt_diff_pct > 10.0:
        warnings.append(
            f"A ve B arasında hafif ışık/gölge açısı farkı var (%{light_tilt_diff_pct:.1f} > %10)."
        )

    if skew_max > 1.25:
        blockers.append(f"Hedef perspektif eğikliği çok yüksek (skew={skew_max:.3f} > 1.25).")
    elif skew_diff > 0.08:
        blockers.append(
            f"A ve B arasında yüksek açı/eğim farkı var (skew farkı={skew_diff:.3f} > 0.08)."
        )
    elif skew_diff > 0.04:
        warnings.append(
            f"A ve B arasında açı/eğim farkı var (skew_max={skew_max:.3f}, fark={skew_diff:.3f})."
        )

    if scale_diff_pct > 25.0:
        blockers.append(f"A ve B çekim mesafesi çok farklı (ölçek farkı %{scale_diff_pct:.1f}).")
    elif scale_diff_pct > 10.0:
        warnings.append(f"A ve B çekim yüksekliği biraz farklı (ölçek farkı %{scale_diff_pct:.1f}).")

    if blockers:
        confidence = "LOW"
    elif warnings:
        confidence = "MEDIUM"
    else:
        confidence = "HIGH"

    # Kalibre edilmiş Numune B ROI görüntüsü (A'nın renk uzayında)
    b_roi_srgb = np.asarray(sb["roi_pil"].convert("RGB"), dtype=np.float64) / 255.0
    b_roi_lin = srgb_to_linear(b_roi_srgb)
    b_cal_lin = np.clip(b_roi_lin @ M_ba, 0.0, 1.0)
    b_cal_u8 = np.round(linear_to_srgb(b_cal_lin) * 255.0).clip(0, 255).astype(np.uint8)
    roi_b_cal_pil = Image.fromarray(b_cal_u8, mode="RGB")

    # Yan yana renk kartelası (sol: A, sağ: B kalibreli)
    swatch_arr = np.zeros((96, 320, 3), dtype=np.uint8)
    swatch_arr[:, :160, :] = np.asarray(srgb_a, dtype=np.uint8)
    swatch_arr[:, 160:, :] = np.asarray(srgb_b_cal, dtype=np.uint8)
    swatch_pil = Image.fromarray(swatch_arr, mode="RGB")

    return {
        "ok": True,
        "patches_common": n_common,
        "patch_residual_raw_mean": round(float(np.mean(de_p_raw)), 2),
        "patch_residual_mean": round(patch_res_mean, 2),
        "patch_residual_med": round(patch_res_med, 2),
        "patch_residual_max": round(patch_res_max, 2),
        "delta_e00_raw": round(delta_e00_raw, 2),
        "delta_e00_cal": round(delta_e00_cal, 2),
        "delta_L": round(dL, 2),
        "delta_a": round(da, 2),
        "delta_b": round(db, 2),
        "delta_C": round(dC, 2),
        "fab_lab_a": [round(float(v), 2) for v in fab_lab_a],
        "fab_lab_b_raw": [round(float(v), 2) for v in fab_lab_b_raw],
        "fab_lab_b_cal": [round(float(v), 2) for v in fab_lab_b_cal],
        "srgb_a": srgb_a,
        "srgb_b_cal": srgb_b_cal,
        "verdict_tr": verdict_tr,
        "direction_tr": direction_tr,
        "confidence": confidence,
        "warnings": warnings,
        "blockers": blockers,
        "light_tilt_diff_pct": round(light_tilt_diff_pct, 1),
        "ring_spread_a_pct": float(sa.get("ring_spread_pct") or 0.0),
        "ring_spread_b_pct": float(sb.get("ring_spread_pct") or 0.0),
        "quad_spread_max": round(quad_spread_max, 2),
        "skew_max": round(skew_max, 4),
        "skew_diff": round(skew_diff, 4),
        "scale_diff_pct": round(scale_diff_pct, 1),
        "is_linear_raw": bool(sa["is_linear_raw"] and sb["is_linear_raw"]),
        "ccm_ba_3x3": [[round(float(v), 5) for v in row] for row in M_ba.tolist()],
        "patch_table": patch_table,
        "roi_a_pil": sa["roi_pil"],
        "roi_b_raw_pil": sb["roi_pil"],
        "roi_b_cal_pil": roi_b_cal_pil,
        "swatch_pil": swatch_pil,
    }


def compute_spectro_delta_e(
    lab_a: tuple[float, float, float],
    lab_b: tuple[float, float, float],
) -> float:
    """Spektrofotometre L*a*b* A ve B değerlerinden CIEDE2000 farkını döndürür."""
    a = np.asarray([lab_a], dtype=np.float64)
    b = np.asarray([lab_b], dtype=np.float64)
    return round(float(ciede2000(a, b)[0]), 2)


def load_benchmark_entries(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or BENCHMARK_FILE
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("entries"), list):
        return list(data["entries"])
    return []


def _write_benchmark_entries(entries: list[dict[str, Any]], path: Path | None = None) -> None:
    target = path or BENCHMARK_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(entries),
        "entries": entries,
    }
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def save_benchmark_entry(
    entry: dict[str, Any],
    *,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    """Yeni bir Go/No-Go doğrulama çiftini kalıcı olarak kaydeder."""
    entries = load_benchmark_entries(path)
    row = dict(entry)
    row.setdefault("entry_id", uuid.uuid4().hex[:12])
    row.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    cam = row.get("camera_de00")
    spec = row.get("spectro_de00")
    if cam is not None and spec is not None:
        err = float(cam) - float(spec)
        row["error"] = round(err, 3)
        row["abs_error"] = round(abs(err), 3)
    entries.append(row)
    _write_benchmark_entries(entries, path)
    return entries


def delete_benchmark_entry(
    entry_id: str,
    *,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    entries = [e for e in load_benchmark_entries(path) if e.get("entry_id") != entry_id]
    _write_benchmark_entries(entries, path)
    return entries


def _calc_metrics(sub: list[dict[str, Any]], pass_threshold: float) -> dict[str, Any]:
    if not sub:
        return {
            "n": 0,
            "pearson_r": None,
            "r2": None,
            "mae": None,
            "rmse": None,
            "max_err": None,
            "bias": None,
            "pass_fail_agreement_pct": None,
        }
    spec = np.asarray([float(e["spectro_de00"]) for e in sub], dtype=np.float64)
    cam = np.asarray([float(e["camera_de00"]) for e in sub], dtype=np.float64)
    diff = cam - spec
    abs_diff = np.abs(diff)
    mae = float(np.mean(abs_diff))
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    max_err = float(np.max(abs_diff))
    bias = float(np.mean(diff))

    agree = (cam <= pass_threshold) == (spec <= pass_threshold)
    agree_pct = float(np.mean(agree) * 100.0)

    pearson_r: float | None = None
    r2: float | None = None
    if len(sub) >= 2 and float(np.std(spec)) > 1e-9 and float(np.std(cam)) > 1e-9:
        pearson_r = float(np.corrcoef(spec, cam)[0, 1])
        r2 = float(pearson_r ** 2)

    return {
        "n": len(sub),
        "pearson_r": round(pearson_r, 4) if pearson_r is not None else None,
        "r2": round(r2, 4) if r2 is not None else None,
        "mae": round(mae, 3),
        "rmse": round(rmse, 3),
        "max_err": round(max_err, 3),
        "bias": round(bias, 3),
        "pass_fail_agreement_pct": round(agree_pct, 1),
    }


def evaluate_benchmark(
    entries: list[dict[str, Any]],
    *,
    pass_threshold: float = 1.0,
) -> dict[str, Any]:
    """Kayıtlı (kamera ΔE00, spektro ΔE00) çiftlerinden Go / No-Go kararını üretir."""
    valid = [
        e
        for e in entries
        if e.get("camera_de00") is not None and e.get("spectro_de00") is not None
    ]
    all_metrics = _calc_metrics(valid, pass_threshold)
    high_only = _calc_metrics(
        [e for e in valid if e.get("confidence") == "HIGH"],
        pass_threshold,
    )

    n = all_metrics["n"]
    r2 = all_metrics["r2"]
    mae = all_metrics["mae"]

    if n < 5:
        verdict = "INSUFFICIENT_DATA"
        verdict_tr = f"Yetersiz veri ({n}/5+ çift gerekli)"
    elif r2 is not None and mae is not None and r2 >= 0.90 and mae <= 0.70:
        verdict = "GO"
        verdict_tr = "GO — Spektro doğrulaması güçlü (R² ≥ 0.90, MAE ≤ 0.70)"
    elif r2 is not None and mae is not None and r2 >= 0.80 and mae <= 1.10:
        verdict = "CONDITIONAL_GO"
        verdict_tr = "KOŞULLU GO — Ön kontrol / hızlı kıyaslama için uygun (RAW + açı kilidi önerilir)"
    else:
        verdict = "NO_GO"
        verdict_tr = "NO-GO — Sapma yüksek; ticari spektro yerine doğrudan kullanılamaz"

    return {
        "verdict": verdict,
        "verdict_tr": verdict_tr,
        "pass_threshold": pass_threshold,
        "all": all_metrics,
        "high_only": high_only,
    }


def run_csv_benchmark(csv_path: Path, out_json: Path | None = None) -> dict[str, Any]:
    """CSV (pair_name, path_a, path_b, spectro_de00) dosyasından toplu benchmark çalıştırır."""
    rows_out: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, start=1):
            pa = Path(str(row.get("path_a") or "").strip())
            pb = Path(str(row.get("path_b") or "").strip())
            name = str(row.get("pair_name") or f"pair_{idx}").strip()
            spec_raw = str(row.get("spectro_de00") or "").strip()
            spec_de = float(spec_raw) if spec_raw else None
            res = compare_pair_ab(pa, pb)
            if not res.get("ok"):
                rows_out.append({"pair_name": name, "ok": False, "error": res.get("error")})
                continue
            item = {
                "pair_name": name,
                "ok": True,
                "camera_de00": res["delta_e00_cal"],
                "raw_de00": res["delta_e00_raw"],
                "patch_residual_mean": res["patch_residual_mean"],
                "confidence": res["confidence"],
                "spectro_de00": spec_de,
            }
            if spec_de is not None:
                item["error"] = round(res["delta_e00_cal"] - spec_de, 3)
            rows_out.append(item)

    eval_res = evaluate_benchmark([r for r in rows_out if r.get("ok")])
    payload = {"rows": rows_out, "evaluation": eval_res}
    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Spektrosuz A↔B 18-yama renk kıyaslayıcı")
    parser.add_argument("--a", type=Path, help="Standart A görüntü yolu")
    parser.add_argument("--b", type=Path, help="Numune B görüntü yolu")
    parser.add_argument("--spectro-de", type=float, default=None, help="Opsiyonel gerçek spektro ΔE00")
    parser.add_argument("--csv", type=Path, help="Toplu CSV yolu (pair_name,path_a,path_b,spectro_de00)")
    parser.add_argument("--out", type=Path, help="Toplu JSON rapor çıkış yolu")
    args = parser.parse_args()

    if args.csv:
        report = run_csv_benchmark(args.csv, args.out)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    if not args.a or not args.b:
        parser.error("--a ve --b veya --csv gerekli")

    res = compare_pair_ab(args.a, args.b)
    if not res.get("ok"):
        raise SystemExit(res.get("error") or "Kıyaslama başarısız")
    out = {k: v for k, v in res.items() if not k.endswith("_pil")}
    if args.spectro_de is not None:
        out["spectro_de00"] = args.spectro_de
        out["error"] = round(float(res["delta_e00_cal"]) - float(args.spectro_de), 3)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
