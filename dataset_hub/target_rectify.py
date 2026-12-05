"""A4 Capture Target v2 FINAL tespiti, homography düzeltme ve 100x100 mm kumaş ROI kırpımı.

Sıfır OpenCV bağımlılığı ile (yalnızca numpy + scipy.ndimage + Pillow) çalışır.
Geometri tek kaynağı: calibration_target/target_layout_v2_final.json
  - Kumaş deliği: 100 x 100 mm (fabric_half = 50.0 mm)
  - Yeşil halka:  50.0 .. 55.0 mm (5 mm)
  - Beyaz halka:  55.0 .. 61.0 mm (6 mm)
  - Siyah halka:  61.0 .. 69.0 mm (8 mm, dış kenar = 138 x 138 mm)
  - Yön çapası:   (-75.5, -75.5) mm, 7 x 7 mm siyah kare (sol-üst)
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage

ROOT = Path(__file__).resolve().parent
LAYOUT_V2_PATH = ROOT.parent / "calibration_target" / "target_layout_v2_final.json"

# v2 FINAL fiziksel sabitler (mm, hedef merkezi = 0,0)
FABRIC_HALF_MM = 50.0
COLOR_OUTER_HALF_MM = 55.0
BLACK_INNER_HALF_MM = 61.0
BLACK_OUTER_HALF_MM = 69.0
ANCHOR_OFFSET_MM = 75.5
ANCHOR_SIZE_MM = 7.0


@dataclass
class RectifyResult:
    found: bool
    reason: str = "ok"
    corners_px: list[list[float]] = field(default_factory=list)
    orientation_rot_deg: int = 0
    anchor_confidence: float = 0.0
    px_per_mm: float = 0.0
    perspective_skew: float = 1.0
    green_ring_ratio: float = 0.0
    image_size: tuple[int, int] = (0, 0)
    roi_size_px: int = 0
    roi_px_per_mm: float = 0.0
    inner_margin_mm: float = 2.0
    homography_mm_to_px: list[list[float]] | None = None
    roi_image: Image.Image | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "found": self.found,
            "reason": self.reason,
            "corners_px": [[round(x, 2), round(y, 2)] for x, y in self.corners_px],
            "orientation_rot_deg": self.orientation_rot_deg,
            "anchor_confidence": round(self.anchor_confidence, 1),
            "px_per_mm": round(self.px_per_mm, 3),
            "perspective_skew": round(self.perspective_skew, 4),
            "green_ring_ratio": round(self.green_ring_ratio, 3),
            "image_size": list(self.image_size),
            "roi_size_px": self.roi_size_px,
            "roi_px_per_mm": round(self.roi_px_per_mm, 3),
            "inner_margin_mm": self.inner_margin_mm,
        }


def load_v2_layout() -> dict[str, Any]:
    from card_source import layout_file

    path = layout_file()
    if path is not None and path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def _fit_line_robust(pts: np.ndarray) -> tuple[float, float, float] | None:
    """2D nokta kümesine (N, 2) gürbüz doğru a*x + b*y + c = 0 fit eder (a^2 + b^2 = 1)."""
    if len(pts) < 6:
        return None

    def _svd_line(p: np.ndarray) -> tuple[float, float, float]:
        mean = p.mean(axis=0)
        centered = p - mean
        _, _, vt = np.linalg.svd(centered, full_matrices=False)
        normal = vt[-1]
        a, b = float(normal[0]), float(normal[1])
        norm = math.hypot(a, b) or 1.0
        a, b = a / norm, b / norm
        c = -(a * float(mean[0]) + b * float(mean[1]))
        return a, b, c

    a, b, c = _svd_line(pts)
    dists = np.abs(a * pts[:, 0] + b * pts[:, 1] + c)
    med = float(np.median(dists))
    thresh = max(1.5, 2.5 * med)
    inliers = pts[dists <= thresh]
    if len(inliers) >= 6:
        a, b, c = _svd_line(inliers)
    return a, b, c


def _intersect_lines(
    l1: tuple[float, float, float], l2: tuple[float, float, float]
) -> tuple[float, float] | None:
    a1, b1, c1 = l1
    a2, b2, c2 = l2
    det = a1 * b2 - a2 * b1
    if abs(det) < 1e-8:
        return None
    x = (b1 * c2 - b2 * c1) / det
    y = (c1 * a2 - c2 * a1) / det
    return (float(x), float(y))


def _solve_homography(src_pts: np.ndarray, dst_pts: np.ndarray) -> np.ndarray | None:
    """4 nokta çifti için 3x3 homografi matrisi H (dst ~ H @ src) çözer."""
    A = []
    b = []
    for (x, y), (u, v) in zip(src_pts, dst_pts):
        A.append([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y])
        b.append(u)
        A.append([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y])
        b.append(v)
    try:
        h = np.linalg.solve(np.asarray(A, dtype=np.float64), np.asarray(b, dtype=np.float64))
    except np.linalg.LinAlgError:
        return None
    return np.array(
        [
            [h[0], h[1], h[2]],
            [h[3], h[4], h[5]],
            [h[6], h[7], 1.0],
        ],
        dtype=np.float64,
    )


def _map_points(H: np.ndarray, pts_mm: np.ndarray) -> np.ndarray:
    ones = np.ones((len(pts_mm), 1), dtype=np.float64)
    hom = np.hstack([pts_mm, ones])
    proj = (H @ hom.T).T
    w = np.where(np.abs(proj[:, 2:3]) < 1e-9, 1e-9, proj[:, 2:3])
    return proj[:, :2] / w


def _extract_quad_corners(mask: np.ndarray) -> np.ndarray | None:
    """Boşluklu kare halka maskesinden 4 dış köşeyi [TL, TR, BR, BL] alt-piksel doğruluğuyla bulur."""
    filled = ndimage.binary_fill_holes(mask)
    eroded = ndimage.binary_erosion(filled)
    outer_edge = filled & ~eroded
    ys, xs = np.nonzero(outer_edge)
    if len(xs) < 40:
        return None

    pts = np.column_stack([xs.astype(np.float64), ys.astype(np.float64)])
    s = pts[:, 0] + pts[:, 1]
    d = pts[:, 0] - pts[:, 1]
    init = np.array(
        [
            pts[int(np.argmin(s))],  # TL
            pts[int(np.argmax(d))],  # TR
            pts[int(np.argmax(s))],  # BR
            pts[int(np.argmin(d))],  # BL
        ],
        dtype=np.float64,
    )

    lines: list[tuple[float, float, float]] = []
    for i in range(4):
        p0 = init[i]
        p1 = init[(i + 1) % 4]
        vec = p1 - p0
        seg_len = float(np.hypot(vec[0], vec[1]))
        if seg_len < 20.0:
            return None
        unit = vec / seg_len
        rel = pts - p0
        t = (rel[:, 0] * unit[0] + rel[:, 1] * unit[1]) / seg_len
        perp = np.abs(rel[:, 0] * (-unit[1]) + rel[:, 1] * unit[0])
        band = max(4.0, 0.04 * seg_len)
        sel = (t >= 0.12) & (t <= 0.88) & (perp <= band)
        if int(sel.sum()) < 8:
            return None
        line = _fit_line_robust(pts[sel])
        if line is None:
            return None
        lines.append(line)

    refined = []
    for i in range(4):
        # Köşe i: önceki kenar (i-1) ile mevcut kenar (i) kesişimi
        pt = _intersect_lines(lines[(i - 1) % 4], lines[i])
        if pt is None:
            return None
        refined.append(pt)
    return np.asarray(refined, dtype=np.float64)


def _measure_green_ring_ratio(rgb: np.ndarray, H_mm_to_px: np.ndarray) -> float:
    """50..55 mm yeşil halka çevresinde yeşil piksel oranını ölçer (0..1)."""
    h, w = rgb.shape[:2]
    r_mid = 0.5 * (FABRIC_HALF_MM + COLOR_OUTER_HALF_MM)  # 52.5 mm
    samples = []
    grid = np.linspace(-r_mid, r_mid, 36)
    for g in grid:
        samples.append((g, -r_mid))
        samples.append((g, r_mid))
        samples.append((-r_mid, g))
        samples.append((r_mid, g))
    pts_px = _map_points(H_mm_to_px, np.asarray(samples, dtype=np.float64))
    xs = np.round(pts_px[:, 0]).astype(int)
    ys = np.round(pts_px[:, 1]).astype(int)
    valid = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    if int(valid.sum()) < 20:
        return 0.0
    pix = rgb[ys[valid], xs[valid]].astype(np.float32)
    r, g, b = pix[:, 0], pix[:, 1], pix[:, 2]
    # Yeşil halka: G belirgin şekilde R ve B'den yüksek
    is_green = (g - np.maximum(r, b) > 14.0) & (g > 45.0)
    return float(np.mean(is_green))


def _detect_orientation_anchor(
    gray: np.ndarray, corners_work: np.ndarray
) -> tuple[np.ndarray, int, float]:
    """Sol-üst (-75.5, -75.5) mm siyah yön çapasını bularak köşeleri 0/90/180/270° hizalar."""
    h, w = gray.shape[:2]
    mm_corners = np.array(
        [
            [-BLACK_OUTER_HALF_MM, -BLACK_OUTER_HALF_MM],
            [BLACK_OUTER_HALF_MM, -BLACK_OUTER_HALF_MM],
            [BLACK_OUTER_HALF_MM, BLACK_OUTER_HALF_MM],
            [-BLACK_OUTER_HALF_MM, BLACK_OUTER_HALF_MM],
        ],
        dtype=np.float64,
    )
    H = _solve_homography(mm_corners, corners_work)
    if H is None:
        return corners_work, 0, 0.0

    # 4 köşedeki aday çapa merkezleri (TL, TR, BR, BL sırasıyla)
    anchor_centers = [
        (-ANCHOR_OFFSET_MM, -ANCHOR_OFFSET_MM),
        (ANCHOR_OFFSET_MM, -ANCHOR_OFFSET_MM),
        (ANCHOR_OFFSET_MM, ANCHOR_OFFSET_MM),
        (-ANCHOR_OFFSET_MM, ANCHOR_OFFSET_MM),
    ]
    offsets = np.linspace(-2.2, 2.2, 5)
    means: list[float] = []
    for ax, ay in anchor_centers:
        pts = np.array([[ax + dx, ay + dy] for dx in offsets for dy in offsets], dtype=np.float64)
        px = _map_points(H, pts)
        xs = np.round(px[:, 0]).astype(int)
        ys = np.round(px[:, 1]).astype(int)
        valid = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
        if int(valid.sum()) < 5:
            means.append(255.0)
        else:
            means.append(float(np.mean(gray[ys[valid], xs[valid]])))

    idx = int(np.argmin(means))
    others = [means[i] for i in range(4) if i != idx]
    conf = float(np.mean(others) - means[idx])
    if conf < 18.0:
        # Çapa kadraj dışında veya belirsiz: mevcut yönü koru
        return corners_work, 0, max(0.0, conf)

    # Köşeleri idx başa gelecek şekilde döndür (idx=0->0°, 1->90°, 2->180°, 3->270°)
    rotated = np.roll(corners_work, -idx, axis=0)
    return rotated, idx * 90, conf


def _find_black_ring_candidates(gray: np.ndarray, rgb: np.ndarray) -> list[tuple[float, np.ndarray, float]]:
    """v2 FINAL 138x138 mm siyah halkasını lokal eşik + yeşil halka doğrulamasıyla arar."""
    h, w = gray.shape[:2]
    min_dim = min(h, w)
    kernel = max(35, int(min_dim * 0.14) | 1)
    local_mean = ndimage.uniform_filter(gray.astype(np.float32), size=kernel)

    # İki eşik seviyesi: normal ışık + gölgeli/düşük kontrast yedek
    candidates: list[tuple[float, np.ndarray, float]] = []
    for delta, abs_max in ((24.0, 145.0), (15.0, 165.0)):
        dark = (gray < (local_mean - delta)) & (gray < abs_max)
        # Küçük gürültüyü temizle, ince kopuklukları birleştir
        dark = ndimage.binary_closing(dark, structure=np.ones((3, 3), dtype=bool))
        labeled, num = ndimage.label(dark)
        if num == 0:
            continue
        slices = ndimage.find_objects(labeled)
        for comp_id, slc in enumerate(slices, start=1):
            if slc is None:
                continue
            ys, xs = slc
            bh = ys.stop - ys.start
            bw = xs.stop - xs.start
            if bw < min_dim * 0.18 or bh < min_dim * 0.18:
                continue
            aspect = bw / max(1, bh)
            if aspect < 0.55 or aspect > 1.85:
                continue

            sub = labeled[slc] == comp_id
            area = int(sub.sum())
            fill = area / float(bw * bh)
            # 138 mm dış / 122 mm iç kare halka teorik doluluk: 1 - (122/138)^2 = 0.218
            if fill < 0.08 or fill > 0.52:
                continue

            # Merkez %40'ın içi boş olmalı (kumaş penceresi)
            cy0, cy1 = int(bh * 0.30), int(bh * 0.70)
            cx0, cx1 = int(bw * 0.30), int(bw * 0.70)
            center_dark = float(np.mean(sub[cy0:cy1, cx0:cx1]))
            if center_dark > 0.22:
                continue

            corners_sub = _extract_quad_corners(sub)
            if corners_sub is None:
                continue
            corners = corners_sub.copy()
            corners[:, 0] += xs.start
            corners[:, 1] += ys.start

            # Dışbükeylik ve kenar uzunluğu kontrolü
            sides = [
                float(np.hypot(*(corners[(i + 1) % 4] - corners[i])))
                for i in range(4)
            ]
            if min(sides) < min_dim * 0.18:
                continue
            skew = max(sides) / max(1e-6, min(sides))
            if skew > 1.65:
                continue

            mm_corners = np.array(
                [
                    [-BLACK_OUTER_HALF_MM, -BLACK_OUTER_HALF_MM],
                    [BLACK_OUTER_HALF_MM, -BLACK_OUTER_HALF_MM],
                    [BLACK_OUTER_HALF_MM, BLACK_OUTER_HALF_MM],
                    [-BLACK_OUTER_HALF_MM, BLACK_OUTER_HALF_MM],
                ],
                dtype=np.float64,
            )
            H = _solve_homography(mm_corners, corners)
            if H is None:
                continue
            green_ratio = _measure_green_ring_ratio(rgb, H)
            if green_ratio < 0.35:
                continue

            # Skor: yeşil halka uyumu + kare simetri + boyut
            score = green_ratio * 2.0 + (1.0 / skew) + (min(sides) / min_dim) * 0.5
            candidates.append((score, corners, green_ratio))

        if candidates:
            break

    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates


def rectify_v2_target(
    image_or_path: Path | str | Image.Image,
    *,
    roi_size_px: int = 512,
    inner_margin_mm: float = 2.0,
    return_roi: bool = True,
    work_max_dim: int = 800,
) -> RectifyResult:
    """Görüntüde A4 v2 FINAL hedefi bulur, perspektifi düzeltir ve 100x100 mm kumaş ROI'sini kırpar.

    Args:
        image_or_path: JPEG/PNG dosya yolu veya açık PIL.Image nesnesi.
        roi_size_px: Çıktı kare ROI kenar uzunluğu (px). Varsayılan 512.
        inner_margin_mm: Kesim kenarı kağıt/makas payını dışlamak için iç marj (mm).
            2.0 mm -> [-48, +48] mm = 96 x 96 mm temiz kumaş alanı.
        return_roi: True ise RectifyResult.roi_image içine PIL.Image üretir.
        work_max_dim: Tespit aşamasında küçültülmüş çalışma boyutu (hız için).
    """
    if isinstance(image_or_path, (str, Path)):
        with Image.open(image_or_path) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
    else:
        im = ImageOps.exif_transpose(image_or_path).convert("RGB")

    orig_w, orig_h = im.size
    scale = min(1.0, float(work_max_dim) / max(orig_w, orig_h))
    work_w = max(1, int(round(orig_w * scale)))
    work_h = max(1, int(round(orig_h * scale)))
    work_im = im.resize((work_w, work_h), Image.Resampling.BILINEAR) if scale < 1.0 else im
    rgb = np.asarray(work_im, dtype=np.uint8)
    gray = np.asarray(work_im.convert("L"), dtype=np.float32)

    candidates = _find_black_ring_candidates(gray, rgb)
    if not candidates:
        return RectifyResult(
            found=False,
            reason="target_not_found",
            image_size=(orig_w, orig_h),
            roi_size_px=roi_size_px,
            inner_margin_mm=inner_margin_mm,
        )

    _, corners_work, green_ratio = candidates[0]
    corners_work, rot_deg, anchor_conf = _detect_orientation_anchor(gray, corners_work)

    sx = orig_w / float(work_w)
    sy = orig_h / float(work_h)
    corners_full = corners_work.copy()
    corners_full[:, 0] *= sx
    corners_full[:, 1] *= sy

    sides_full = [
        float(np.hypot(*(corners_full[(i + 1) % 4] - corners_full[i])))
        for i in range(4)
    ]
    px_per_mm = (sum(sides_full) / 4.0) / (2.0 * BLACK_OUTER_HALF_MM)
    skew = max(sides_full) / max(1e-6, min(sides_full))

    mm_corners = np.array(
        [
            [-BLACK_OUTER_HALF_MM, -BLACK_OUTER_HALF_MM],
            [BLACK_OUTER_HALF_MM, -BLACK_OUTER_HALF_MM],
            [BLACK_OUTER_HALF_MM, BLACK_OUTER_HALF_MM],
            [-BLACK_OUTER_HALF_MM, BLACK_OUTER_HALF_MM],
        ],
        dtype=np.float64,
    )
    H_mm_to_px = _solve_homography(mm_corners, corners_full)
    if H_mm_to_px is None:
        return RectifyResult(
            found=False,
            reason="homography_failed",
            image_size=(orig_w, orig_h),
            roi_size_px=roi_size_px,
            inner_margin_mm=inner_margin_mm,
        )

    roi_half_mm = max(10.0, FABRIC_HALF_MM - float(inner_margin_mm))
    roi_span_mm = 2.0 * roi_half_mm
    roi_px_per_mm = roi_size_px / roi_span_mm

    roi_im: Image.Image | None = None
    if return_roi:
        # Çıktı ROI pikselleri (0..roi_size_px) -> fiziksel mm [-roi_half, +roi_half] -> kaynak piksel
        roi_dst_px = np.array(
            [
                [0.0, 0.0],
                [float(roi_size_px), 0.0],
                [float(roi_size_px), float(roi_size_px)],
                [0.0, float(roi_size_px)],
            ],
            dtype=np.float64,
        )
        roi_mm = np.array(
            [
                [-roi_half_mm, -roi_half_mm],
                [roi_half_mm, -roi_half_mm],
                [roi_half_mm, roi_half_mm],
                [-roi_half_mm, roi_half_mm],
            ],
            dtype=np.float64,
        )
        src_roi_corners = _map_points(H_mm_to_px, roi_mm)
        # PIL PERSPECTIVE transform: dst -> src katsayıları (a,b,c,d,e,f,g,h)
        H_dst_to_src = _solve_homography(roi_dst_px, src_roi_corners)
        if H_dst_to_src is not None:
            coeffs = (
                float(H_dst_to_src[0, 0]),
                float(H_dst_to_src[0, 1]),
                float(H_dst_to_src[0, 2]),
                float(H_dst_to_src[1, 0]),
                float(H_dst_to_src[1, 1]),
                float(H_dst_to_src[1, 2]),
                float(H_dst_to_src[2, 0]),
                float(H_dst_to_src[2, 1]),
            )
            roi_im = im.transform(
                (roi_size_px, roi_size_px),
                Image.Transform.PERSPECTIVE,
                coeffs,
                resample=Image.Resampling.BICUBIC,
            )

    return RectifyResult(
        found=True,
        reason="ok",
        corners_px=corners_full.tolist(),
        orientation_rot_deg=rot_deg,
        anchor_confidence=anchor_conf,
        px_per_mm=px_per_mm,
        perspective_skew=skew,
        green_ring_ratio=green_ratio,
        image_size=(orig_w, orig_h),
        roi_size_px=roi_size_px,
        roi_px_per_mm=roi_px_per_mm,
        inner_margin_mm=inner_margin_mm,
        homography_mm_to_px=H_mm_to_px.tolist(),
        roi_image=roi_im,
    )
