"""18-yama A4 v2 FINAL renk ve beyaz dengesi normalizasyonu (WB + CCM + CIEDE2000).

Sıfır OpenCV bağımlılığı ile (yalnızca NumPy + Pillow) çalışır.
Her kaydın kendi calibration_batch_id spektrometre referans Lab (D65/10°) değerlerini
kullanarak lineer sRGB uzayında düzenlileştirilmiş 3x3+offset CCM matrisi fit eder.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from target_rectify import RectifyResult, load_v2_layout
from thresholds import load_thresholds

# D65 beyaz noktası (CIE 1931 2° standart sRGB dönüşümü için)
_D65_XN, _D65_YN, _D65_ZN = 0.95047, 1.00000, 1.08883

# IEC 61966-2-1 sRGB <-> XYZ (D65) matrisleri
_M_XYZ_TO_LRGB = np.array(
    [
        [3.2404542, -1.5371385, -0.4985314],
        [-0.9692660, 1.8760108, 0.0415560],
        [0.0556434, -0.2040259, 1.0572252],
    ],
    dtype=np.float64,
)
_M_LRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)


def srgb_to_linear(srgb: np.ndarray) -> np.ndarray:
    x = np.clip(srgb.astype(np.float64), 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(lin: np.ndarray) -> np.ndarray:
    x = np.clip(lin.astype(np.float64), 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * (x ** (1.0 / 2.4)) - 0.055)


def lab_to_linear_rgb(lab: np.ndarray) -> np.ndarray:
    """CIELAB (N, 3) -> Linear sRGB (N, 3) [0..1]."""
    L = lab[:, 0]
    a = lab[:, 1]
    b = lab[:, 2]
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0

    delta = 6.0 / 29.0
    f_inv = lambda t: np.where(t > delta, t ** 3, 3.0 * (delta ** 2) * (t - 4.0 / 29.0))
    X = _D65_XN * f_inv(fx)
    Y = _D65_YN * f_inv(fy)
    Z = _D65_ZN * f_inv(fz)
    xyz = np.column_stack([X, Y, Z])
    lrgb = xyz @ _M_XYZ_TO_LRGB.T
    return np.clip(lrgb, 0.0, 1.0)


def linear_rgb_to_lab(lrgb: np.ndarray) -> np.ndarray:
    """Linear sRGB (N, 3) -> CIELAB (N, 3)."""
    xyz = np.clip(lrgb, 0.0, 1.5) @ _M_LRGB_TO_XYZ.T
    x = xyz[:, 0] / _D65_XN
    y = xyz[:, 1] / _D65_YN
    z = xyz[:, 2] / _D65_ZN
    eps = (6.0 / 29.0) ** 3
    kappa = (29.0 / 3.0) ** 3 / 116.0
    f = lambda t: np.where(t > eps, np.cbrt(np.maximum(t, 0.0)), kappa * t + 4.0 / 29.0)
    fx, fy, fz = f(x), f(y), f(z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b = 200.0 * (fy - fz)
    return np.column_stack([L, a, b])


def ciede2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    """Vektörize CIEDE2000 (ΔE00) renk farkı hesabı."""
    L1, a1, b1 = lab1[:, 0], lab1[:, 1], lab1[:, 2]
    L2, a2, b2 = lab2[:, 0], lab2[:, 1], lab2[:, 2]

    C1 = np.hypot(a1, b1)
    C2 = np.hypot(a2, b2)
    C_bar = 0.5 * (C1 + C2)
    C_bar7 = C_bar ** 7
    G = 0.5 * (1.0 - np.sqrt(C_bar7 / (C_bar7 + 25.0 ** 7)))

    a1p = (1.0 + G) * a1
    a2p = (1.0 + G) * a2
    C1p = np.hypot(a1p, b1)
    C2p = np.hypot(a2p, b2)

    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0

    dLp = L2 - L1
    dCp = C2p - C1p

    dhp = h2p - h1p
    dhp = np.where((C1p * C2p) == 0.0, 0.0, np.where(dhp > 180.0, dhp - 360.0, np.where(dhp < -180.0, dhp + 360.0, dhp)))
    dHp = 2.0 * np.sqrt(np.maximum(0.0, C1p * C2p)) * np.sin(np.radians(dhp / 2.0))

    Lp_bar = 0.5 * (L1 + L2)
    Cp_bar = 0.5 * (C1p + C2p)

    hp_sum = h1p + h2p
    hp_diff = np.abs(h1p - h2p)
    hp_bar = np.where(
        (C1p * C2p) == 0.0,
        hp_sum,
        np.where(hp_diff <= 180.0, 0.5 * hp_sum, np.where(hp_sum < 360.0, 0.5 * (hp_sum + 360.0), 0.5 * (hp_sum - 360.0))),
    )

    T = (
        1.0
        - 0.17 * np.cos(np.radians(hp_bar - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * hp_bar))
        + 0.32 * np.cos(np.radians(3.0 * hp_bar + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * hp_bar - 63.0))
    )
    d_theta = 30.0 * np.exp(-(((hp_bar - 275.0) / 25.0) ** 2))
    Cp_bar7 = Cp_bar ** 7
    RC = 2.0 * np.sqrt(Cp_bar7 / (Cp_bar7 + 25.0 ** 7))
    SL = 1.0 + (0.015 * ((Lp_bar - 50.0) ** 2)) / np.sqrt(20.0 + ((Lp_bar - 50.0) ** 2))
    SC = 1.0 + 0.045 * Cp_bar
    SH = 1.0 + 0.015 * Cp_bar * T
    RT = -np.sin(np.radians(2.0 * d_theta)) * RC

    term_L = dLp / SL
    term_C = dCp / SC
    term_H = dHp / SH
    return np.sqrt(np.maximum(0.0, term_L ** 2 + term_C ** 2 + term_H ** 2 + RT * term_C * term_H))


@dataclass
class ColorNormResult:
    ok: bool
    reason: str = "ok"
    patches_used: int = 0
    patches_total: int = 18
    delta_e_before: float = 0.0
    delta_e_after: float = 0.0
    delta_e_max_after: float = 0.0
    delta_e_warn: bool = False
    ccm_3x3: list[list[float]] = field(default_factory=list)
    offset_3: list[float] = field(default_factory=list)
    normalized_roi: Image.Image | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "patches_used": self.patches_used,
            "patches_total": self.patches_total,
            "delta_e_before": round(self.delta_e_before, 2),
            "delta_e_after": round(self.delta_e_after, 2),
            "delta_e_max_after": round(self.delta_e_max_after, 2),
            "delta_e_warn": self.delta_e_warn,
            "ccm_3x3": [[round(v, 5) for v in row] for row in self.ccm_3x3],
            "offset_3": [round(v, 5) for v in self.offset_3],
        }


def _map_mm_to_px(H: np.ndarray, pts_mm: np.ndarray) -> np.ndarray:
    ones = np.ones((len(pts_mm), 1), dtype=np.float64)
    proj = (H @ np.hstack([pts_mm, ones]).T).T
    w = np.where(np.abs(proj[:, 2:3]) < 1e-9, 1e-9, proj[:, 2:3])
    return proj[:, :2] / w


def _extract_reference_lab_map(batch: dict[str, Any] | None) -> dict[str, tuple[float, float, float]]:
    """Calibration batch JSON içinden patch_id -> (L, a, b) haritası çıkarır."""
    if not batch:
        return {}
    # API yanıtı {"batch_id": ..., "batch": {"patches": [...]}} veya doğrudan {"patches": [...]}
    patches = batch.get("patches")
    if patches is None and isinstance(batch.get("batch"), dict):
        patches = batch["batch"].get("patches")
    if not patches:
        return {}
    out: dict[str, tuple[float, float, float]] = {}
    if isinstance(patches, list):
        for p in patches:
            pid = p.get("patch_id") or p.get("id")
            L, a, b = p.get("L"), p.get("a"), p.get("b")
            if pid and L is not None and a is not None and b is not None:
                out[str(pid)] = (float(L), float(a), float(b))
    elif isinstance(patches, dict):
        for pid, p in patches.items():
            if isinstance(p, dict) and all(p.get(k) is not None for k in ("L", "a", "b")):
                out[str(pid)] = (float(p["L"]), float(p["a"]), float(p["b"]))
    return out


def normalize_roi_color(
    raw_image: Image.Image,
    rect: RectifyResult,
    calibration_batch: dict[str, Any] | None,
    *,
    ridge_lambda: float = 1e-3,
    min_patches: int = 6,
    allow_offset: bool = False,
) -> ColorNormResult:
    """Düzeltilmiş A4 homografisiyle 18 yamayı okuyup ROI'ye WB+CCM uygular."""
    if not rect.found or rect.homography_mm_to_px is None or rect.roi_image is None:
        return ColorNormResult(ok=False, reason="rectify_missing", normalized_roi=rect.roi_image)

    ref_map = _extract_reference_lab_map(calibration_batch)
    if len(ref_map) < min_patches:
        return ColorNormResult(ok=False, reason="calibration_patches_missing", normalized_roi=rect.roi_image)

    layout = load_v2_layout()
    layout_patches = layout.get("patches") or []
    if not layout_patches:
        return ColorNormResult(ok=False, reason="layout_missing", normalized_roi=rect.roi_image)

    im = ImageOps.exif_transpose(raw_image).convert("RGB")
    rgb = np.asarray(im, dtype=np.uint8)
    h, w = rgb.shape[:2]
    H = np.asarray(rect.homography_mm_to_px, dtype=np.float64)

    obs_srgb_list: list[np.ndarray] = []
    ref_lab_list: list[tuple[float, float, float]] = []
    grid_1d = np.linspace(-0.28, 0.28, 7)  # yama iç %56 alanı (siyah çerçeveden uzak)

    for lp in layout_patches:
        pid = str(lp.get("id") or "")
        if pid not in ref_map:
            continue
        off = lp.get("center_offset_mm") or {}
        dx = float(off.get("dx", 0.0))
        dy = float(off.get("dy", 0.0))
        sz = float(lp.get("size_mm", 14.0))
        pts_mm = np.array(
            [[dx + gx * sz, dy + gy * sz] for gx in grid_1d for gy in grid_1d],
            dtype=np.float64,
        )
        pts_px = _map_mm_to_px(H, pts_mm)
        xs = np.round(pts_px[:, 0]).astype(int)
        ys = np.round(pts_px[:, 1]).astype(int)
        margin = 3
        valid = (xs >= margin) & (xs < w - margin) & (ys >= margin) & (ys < h - margin)
        if int(valid.sum()) < int(0.8 * len(pts_mm)):
            continue
        pix = rgb[ys[valid], xs[valid]]
        med_rgb = np.median(pix, axis=0) / 255.0
        obs_srgb_list.append(med_rgb)
        ref_lab_list.append(ref_map[pid])

    n_used = len(obs_srgb_list)
    if n_used < min_patches:
        return ColorNormResult(
            ok=False,
            reason=f"too_few_visible_patches ({n_used}<{min_patches})",
            patches_used=n_used,
            patches_total=len(layout_patches),
            normalized_roi=rect.roi_image,
        )

    obs_srgb = np.asarray(obs_srgb_list, dtype=np.float64)
    ref_lab = np.asarray(ref_lab_list, dtype=np.float64)
    obs_lin = srgb_to_linear(obs_srgb)
    ref_lin = lab_to_linear_rgb(ref_lab)

    if allow_offset:
        # Düzenlileştirilmiş (Ridge) 3x4 affine CCM fit: ref_lin ~ [obs_lin, 1] @ W
        X = np.hstack([obs_lin, np.ones((n_used, 1), dtype=np.float64)])  # (N, 4)
        W_prior = np.zeros((4, 3), dtype=np.float64)
        W_prior[:3, :3] = np.eye(3)
        reg = np.diag([ridge_lambda, ridge_lambda, ridge_lambda, ridge_lambda * 2.0])
        W = np.linalg.solve(X.T @ X + reg, X.T @ ref_lin + reg @ W_prior)
        M = W[:3, :]  # (3, 3)
        offset = W[3, :]  # (3,)
    else:
        # Sıfır-korumalı (offset'siz) 3x3 doğrusal Ridge CCM: siyah kumaş dokusu sıfıra ezilmez
        reg = ridge_lambda * np.eye(3, dtype=np.float64)
        M = np.linalg.solve(
            obs_lin.T @ obs_lin + reg,
            obs_lin.T @ ref_lin + reg,
        )
        offset = np.zeros(3, dtype=np.float64)

    # Önce / sonra CIEDE2000 hesapla
    obs_lab_before = linear_rgb_to_lab(obs_lin)
    pred_lin_after = np.clip(obs_lin @ M + offset, 0.0, 1.0)
    obs_lab_after = linear_rgb_to_lab(pred_lin_after)
    de_before = float(np.mean(ciede2000(obs_lab_before, ref_lab)))
    de_after_arr = ciede2000(obs_lab_after, ref_lab)
    de_after = float(np.mean(de_after_arr))
    de_max = float(np.max(de_after_arr))

    th = load_thresholds()
    de_warn = de_after > float(th.get("delta_e_warn", 8.0))

    # ROI görüntüsüne WB+CCM uygula
    roi_srgb = np.asarray(rect.roi_image.convert("RGB"), dtype=np.float64) / 255.0
    roi_lin = srgb_to_linear(roi_srgb)
    roi_corr_lin = np.clip(roi_lin @ M + offset, 0.0, 1.0)
    roi_corr_u8 = np.round(linear_to_srgb(roi_corr_lin) * 255.0).clip(0, 255).astype(np.uint8)
    norm_roi = Image.fromarray(roi_corr_u8, mode="RGB")

    return ColorNormResult(
        ok=True,
        reason="ok",
        patches_used=n_used,
        patches_total=len(layout_patches),
        delta_e_before=de_before,
        delta_e_after=de_after,
        delta_e_max_after=de_max,
        delta_e_warn=de_warn,
        ccm_3x3=M.tolist(),
        offset_3=offset.tolist(),
        normalized_roi=norm_roi,
    )
