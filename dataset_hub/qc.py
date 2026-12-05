"""Inbox görüntü QC metrikleri + A4 v2 FINAL ROI doğrulama + train_eligible heuristic."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps, ImageStat

from target_rectify import rectify_v2_target
from thresholds import load_thresholds


def laplacian_var_array(gray_u8: np.ndarray, step: int = 4) -> float:
    """Vektörize NumPy 4-komşu Laplacian varyansı (eski Python döngüsünden ~100x hızlı)."""
    h, w = gray_u8.shape[:2]
    if h < 3 or w < 3:
        return 0.0
    g = gray_u8.astype(np.float32)
    ys = slice(1, h - 1, max(1, step))
    xs = slice(1, w - 1, max(1, step))
    c = g[ys, xs]
    lap = (
        g[0 : h - 2 : max(1, step), xs]
        + g[2:h: max(1, step), xs]
        + g[ys, 0 : w - 2 : max(1, step)]
        + g[ys, 2:w: max(1, step)]
        - 4.0 * c
    )
    if lap.size < 10:
        return 0.0
    return float(np.var(lap))


def laplacian_var(gray_pixels: list[int] | np.ndarray, w: int, h: int) -> float:
    """Geriye dönük uyumlu Laplacian varyansı."""
    arr = np.asarray(gray_pixels, dtype=np.float32)
    if arr.ndim == 1:
        if arr.size != w * h:
            return 0.0
        arr = arr.reshape((h, w))
    return laplacian_var_array(arr, step=4)


def region_stats(im: Image.Image, box: tuple[float, float, float, float]) -> dict[str, Any]:
    w, h = im.size
    x0, y0, x1, y1 = [int(v) for v in (box[0] * w, box[1] * h, box[2] * w, box[3] * h)]
    crop = im.crop((x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)))
    gray = crop.convert("L")
    gst = ImageStat.Stat(gray)
    return {
        "luma": round(gst.mean[0], 1),
        "luma_std": round(gst.stddev[0], 1),
    }


def _analyze_roi_stats(roi_im: Image.Image) -> dict[str, Any]:
    """Kırpılmış 100x100 mm (veya 96x96 mm) kumaş ROI üzerinde netlik, tekstür ve ışık dengesi."""
    gray = roi_im.convert("L")
    arr = np.asarray(gray, dtype=np.uint8)
    sharp = laplacian_var_array(arr, step=2)
    gst = ImageStat.Stat(gray)
    q_tl = region_stats(roi_im, (0.05, 0.05, 0.45, 0.45))["luma"]
    q_tr = region_stats(roi_im, (0.55, 0.05, 0.95, 0.45))["luma"]
    q_bl = region_stats(roi_im, (0.05, 0.55, 0.45, 0.95))["luma"]
    q_br = region_stats(roi_im, (0.55, 0.55, 0.95, 0.95))["luma"]
    quads = [q_tl, q_tr, q_bl, q_br]
    return {
        "sharpness": round(sharp, 1),
        "luma": round(gst.mean[0], 1),
        "luma_std": round(gst.stddev[0], 1),
        "quad_spread": round(max(quads) - min(quads), 1),
    }


def analyze_image(
    path: Path | str,
    *,
    run_target_rectify: bool = True,
    roi_size_px: int = 512,
) -> dict[str, Any]:
    th = load_thresholds()
    with Image.open(path) as raw:
        im = ImageOps.exif_transpose(raw).convert("RGB")
        w, h = im.size
        gray_arr = np.asarray(im.convert("L"), dtype=np.uint8)
        sharp = laplacian_var_array(gray_arr, step=4)
        center = region_stats(im, (0.30, 0.30, 0.70, 0.70))
        top = region_stats(im, (0.20, 0.02, 0.80, 0.12))
        bottom = region_stats(im, (0.20, 0.88, 0.80, 0.98))
        left = region_stats(im, (0.02, 0.30, 0.12, 0.70))
        right = region_stats(im, (0.88, 0.30, 0.98, 0.70))

        rect_dict: dict[str, Any] | None = None
        roi_stats: dict[str, Any] | None = None
        if run_target_rectify:
            rect = rectify_v2_target(im, roi_size_px=roi_size_px, return_roi=True)
            rect_dict = rect.to_dict()
            if rect.found and rect.roi_image is not None:
                roi_stats = _analyze_roi_stats(rect.roi_image)

    edges = [top["luma"], bottom["luma"], left["luma"], right["luma"]]
    edge_mean = sum(edges) / 4.0
    edge_spread = max(edges) - min(edges)
    notes: list[str] = []
    if edge_mean < th["edge_luma_min"]:
        notes.append("Işık yetersiz")
    elif edge_mean > th["edge_luma_max"]:
        notes.append("Işık fazla")
    else:
        notes.append("Kenar luma OK")
    if edge_spread > th["edge_spread_max"]:
        notes.append("Eşitsiz ışık")

    # ROI başarıyla çıkarıldıysa tekstür ve netlik değerlendirmesinde ROI metriklerini kullan
    eff_std = roi_stats["luma_std"] if roi_stats is not None else center["luma_std"]
    eff_sharp = roi_stats["sharpness"] if roi_stats is not None else sharp

    if eff_std < 8:
        notes.append("Merkez tekstür ZAYIF")
    elif eff_std < 18:
        notes.append("Merkez tekstür ORTA")
    else:
        notes.append("Merkez tekstür İYİ")
    if eff_sharp < 20:
        notes.append("Netlik DÜŞÜK")
    elif eff_sharp < 80:
        notes.append("Netlik ORTA")
    else:
        notes.append("Netlik İYİ")

    if rect_dict is not None:
        if rect_dict["found"]:
            notes.append(
                f"A4 v2 OK ({rect_dict['px_per_mm']:.1f} px/mm, skew={rect_dict['perspective_skew']:.2f})"
            )
        else:
            notes.append("A4 v2 hedef bulunamadı")

    train = (
        eff_std >= th["min_center_luma_std"]
        and eff_sharp >= th["min_sharpness"]
        and th["edge_luma_min"] <= edge_mean <= th["edge_luma_max"]
        and edge_spread <= th["edge_spread_max"]
    )
    notes.append("train_eligible_heuristic=" + ("EVET" if train else "HAYIR"))

    result: dict[str, Any] = {
        "width": w,
        "height": h,
        "sharpness": round(sharp, 1),
        "center": center,
        "edge_mean": round(edge_mean, 1),
        "edge_spread": round(edge_spread, 1),
        "train_eligible_heuristic": train,
        "notes": notes,
    }
    if rect_dict is not None:
        result["target_rectify"] = rect_dict
    if roi_stats is not None:
        result["roi_qc"] = roi_stats
    return result
