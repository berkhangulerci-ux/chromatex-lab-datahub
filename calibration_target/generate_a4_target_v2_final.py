"""Capture Target v2 FINAL — delik hizalama halkası + cetvel + 18 spektro yama.

Revizyonlar (Mobil tespit optimizasyonu):
  1. Halka sırası (içten dışa): kesim 100mm | yeşil 5mm | beyaz 6mm | siyah 8mm.
  2. Yönelim işareti: sol üst 7x7 mm asimetrik siyah anchor.
  3. Kesim kılavuzu (kırmızı çember yok).
  4. Metadata (JSON): homografi / yama koordinatları (mm).
  5. Başlık bandı: sol mobil ikon + ChromaTex Lab metni + sağ QR (ikonla aynı Y,
     sağ yama sütunuyla aynı X, 14 mm); tarih QR altında. Ölçü bloğu değişmez.
  6. Baskı 600 DPI (mürekkep püskürtmeli).

Varsayılan: dry run (layout geometrisi + 25 mm altı piksel). Yazmaz.
Üretim: python generate_a4_target_v2_final.py --write [--batch SLUG]
QR payload: CTL|v2f|YYYYMMDD|<batch>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

PAGE_W_MM = 210.0
PAGE_H_MM = 297.0
DPI = 600

WINDOW_MM = 100.0
RING_COLOR_MM = 5.0
RING_WHITE_MM = 6.0
RING_BLACK_MM = 8.0
RING_COLOR_SRGB = (20, 170, 70)

ANCHOR_SIZE_MM = 7.0
ANCHOR_OFFSET_MM = 3.0

PATCH_MM = 14.0
PATCH_GAP_MM = 5.5
LABEL_MM = 3.2
RULER_TICK_MM = 5.0
GAP_MM = 3.0
MARGIN_MM = 10.0

# Başlık bandı (title_h = 22 mm, blok 25 mm'de başlar).
ICON_MM = 16.0
ICON_Y_MM = 4.0
ICON_TEXT_GAP_MM = 3.0
# QR: üstte ikonla aynı Y; soldan sağ yama sütunu X; yama boyutu 14 mm.
QR_MM = PATCH_MM
QR_DATE_GAP_MM = 0.8
TITLE_BAND_MM = 25.0
TITLE_INNER_H_MM = 22.0

_LAB_ROOT = Path(__file__).resolve().parents[1]
APP_ICON = (
    _LAB_ROOT
    / "mobile_capture"
    / "ios"
    / "ChromatexLab"
    / "Assets.xcassets"
    / "AppIcon.appiconset"
    / "AppIcon.png"
)
APP_ICON_FALLBACKS = (
    _LAB_ROOT / "assets" / "icon.png",
    _LAB_ROOT / "mobile_capture" / "store_assets" / "play-icon-512.png",
    _LAB_ROOT
    / "mobile_capture"
    / "android"
    / "app"
    / "src"
    / "main"
    / "res"
    / "mipmap-xxxhdpi"
    / "ic_launcher_foreground.png",
)

OUT_DIR = Path(__file__).resolve().parent
V2_DIR = OUT_DIR / "v2"
LAYOUT_PATH = OUT_DIR / "target_layout_v2_final.json"
PNG_NAME = "capture_target_v2_final_a4.png"
PDF_NAME = "capture_target_v2_final_a4.pdf"

CORE_GEOMETRY_KEYS = (
    "target_id",
    "status",
    "fabric_window_mm",
    "center_mm",
    "rings_mm",
    "orientation_anchor_mm",
    "patches",
    "overlap_check",
    "png",
    "pdf",
)
GEOMETRY_KEYS = CORE_GEOMETRY_KEYS + ("qr_stamp_mm",)

# Baskı mürekkepleri / dx,dy = v2_final (target_layout_v2_final.json).
PATCHES: list[dict] = [
    {"id": "N0_white", "row": "top", "srgb": (255, 255, 255), "label": "W", "dx": -39.0, "dy": -79.0},
    {"id": "N1_gray25", "row": "top", "srgb": (210, 210, 210), "label": "G25", "dx": -19.5, "dy": -79.0},
    {"id": "N2_gray50", "row": "top", "srgb": (140, 140, 140), "label": "G50", "dx": 0.0, "dy": -79.0},
    {"id": "N3_gray75", "row": "top", "srgb": (70, 70, 70), "label": "G75", "dx": 19.5, "dy": -79.0},
    {"id": "N4_black", "row": "top", "srgb": (20, 20, 20), "label": "K", "dx": 39.0, "dy": -79.0},
    {"id": "R_red", "row": "left", "srgb": (200, 40, 40), "label": "R", "dx": -87.0, "dy": -29.25},
    {"id": "G_green", "row": "left", "srgb": (40, 160, 60), "label": "G", "dx": -87.0, "dy": -9.75},
    {"id": "B_blue", "row": "left", "srgb": (40, 70, 190), "label": "B", "dx": -87.0, "dy": 9.75},
    {"id": "Y_yellow", "row": "left", "srgb": (230, 200, 40), "label": "Y", "dx": -87.0, "dy": 29.25},
    {"id": "C_cyan", "row": "right", "srgb": (40, 170, 190), "label": "C", "dx": 79.0, "dy": -29.25},
    {"id": "M_magenta", "row": "right", "srgb": (180, 40, 120), "label": "M", "dx": 79.0, "dy": -9.75},
    {"id": "O_orange", "row": "right", "srgb": (220, 120, 40), "label": "O", "dx": 79.0, "dy": 9.75},
    {"id": "F_fabric_beige", "row": "right", "srgb": (210, 195, 170), "label": "Fb", "dx": 79.0, "dy": 29.25},
    {"id": "N5_gray40", "row": "bottom", "srgb": (160, 160, 160), "label": "G40", "dx": -39.0, "dy": 92.5},
    {"id": "N6_gray60", "row": "bottom", "srgb": (100, 100, 100), "label": "G60", "dx": -19.5, "dy": 92.5},
    {"id": "S_skin", "row": "bottom", "srgb": (195, 150, 125), "label": "Sk", "dx": 0.0, "dy": 92.5},
    {"id": "P_purple", "row": "bottom", "srgb": (110, 50, 150), "label": "P", "dx": 19.5, "dy": 92.5},
    {"id": "T_teal", "row": "bottom", "srgb": (30, 120, 110), "label": "Te", "dx": 39.0, "dy": 92.5},
]

_V1_OFFSETS_MM: dict[str, tuple[float, float]] = {
    "N0_white": (-34.0, -60.0),
    "N1_gray25": (-17.0, -60.0),
    "N2_gray50": (0.0, -60.0),
    "N3_gray75": (17.0, -60.0),
    "N4_black": (34.0, -60.0),
    "R_red": (-60.0, -25.5),
    "G_green": (-60.0, -8.5),
    "B_blue": (-60.0, 8.5),
    "Y_yellow": (-60.0, 25.5),
    "C_cyan": (60.0, -25.5),
    "M_magenta": (60.0, -8.5),
    "O_orange": (60.0, 8.5),
    "F_fabric_beige": (60.0, 25.5),
    "N5_gray40": (-34.0, 60.0),
    "N6_gray60": (-17.0, 60.0),
    "S_skin": (0.0, 60.0),
    "P_purple": (17.0, 60.0),
    "T_teal": (34.0, 60.0),
}

_BATCH_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def mm_to_px(mm: float) -> int:
    return int(round(mm / 25.4 * DPI))


def stroke_px(mm: float = 0.17) -> int:
    """Yaklaşık 300 DPI'daki 2 px çizgi kalınlığı (~0.17 mm)."""
    return max(2, mm_to_px(mm))


def production_code(prod_date: date, batch: str) -> str:
    return f"CTL|v2f|{prod_date.strftime('%Y%m%d')}|{batch}"


def _geometry_only(meta: dict) -> dict:
    return {k: meta[k] for k in GEOMETRY_KEYS}


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arial.ttf", "Arial.ttf", "DejaVuSans.ttf", "calibri.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _ring(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    inner_half: float,
    outer_half: float,
    fill: tuple[int, int, int],
) -> None:
    o0x, o0y = mm_to_px(cx - outer_half), mm_to_px(cy - outer_half)
    o1x, o1y = mm_to_px(cx + outer_half), mm_to_px(cy + outer_half)
    i0x, i0y = mm_to_px(cx - inner_half), mm_to_px(cy - inner_half)
    i1x, i1y = mm_to_px(cx + inner_half), mm_to_px(cy + inner_half)
    draw.rectangle([o0x, o0y, o1x, o1y], fill=fill)
    draw.rectangle([i0x, i0y, i1x, i1y], fill=(255, 255, 255))


def _app_icon_path() -> Path:
    if APP_ICON.is_file():
        return APP_ICON
    for path in APP_ICON_FALLBACKS:
        if path.is_file():
            return path
    raise FileNotFoundError(
        "Mobil uygulama ikonu yok: " + ", ".join(str(p) for p in (APP_ICON, *APP_ICON_FALLBACKS))
    )


def _require_qrcode():
    try:
        import qrcode
        from qrcode.constants import ERROR_CORRECT_M
    except ImportError as exc:
        raise RuntimeError(
            "QR icin 'qrcode[pil]' gerekli: python -m pip install 'qrcode[pil]'"
        ) from exc
    return qrcode, ERROR_CORRECT_M


def _make_qr_image(payload: str, side_px: int) -> Image.Image:
    qrcode, ERROR_CORRECT_M = _require_qrcode()
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=10,
        border=1,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    raw = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    return raw.resize((side_px, side_px), Image.Resampling.NEAREST)


def _paste_rgba(img: Image.Image, layer: Image.Image, xy: tuple[int, int]) -> None:
    plate = Image.new("RGBA", img.size, (0, 0, 0, 0))
    plate.paste(layer.convert("RGBA"), xy)
    merged = Image.alpha_composite(img.convert("RGBA"), plate)
    img.paste(merged.convert("RGB"))


def _paste_app_icon_left(img: Image.Image) -> None:
    """Sol üst başlık bandı. Ölçü bloğunun (y >= 25 mm) üstünde kalır."""
    icon = Image.open(_app_icon_path()).convert("RGBA")
    side = mm_to_px(ICON_MM)
    icon = icon.resize((side, side), Image.Resampling.LANCZOS)
    x = mm_to_px(MARGIN_MM)
    y = mm_to_px(ICON_Y_MM)
    if y + side > mm_to_px(TITLE_INNER_H_MM):
        raise RuntimeError("Ikon baslik bandinin disina tasiyor")
    _paste_rgba(img, icon, (x, y))


def _paste_qr_stamp(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    *,
    x0_mm: float,
    y0_mm: float,
    payload: str,
    date_label: str,
    font: ImageFont.ImageFont,
) -> tuple[float, float, float, float]:
    """Başlık bandı: ikon Y + sağ yama X. Tarih QR altında ortalı."""
    side = mm_to_px(QR_MM)
    qr_img = _make_qr_image(payload, side)
    x = mm_to_px(x0_mm)
    y = mm_to_px(y0_mm)
    if y0_mm + QR_MM > TITLE_INNER_H_MM:
        raise RuntimeError("QR baslik bandinin disina tasiyor")
    img.paste(qr_img, (x, y))
    bbox = draw.textbbox((0, 0), date_label, font=font)
    tw = bbox[2] - bbox[0]
    tx = x + max(0, (side - tw) // 2)
    ty = y + side + mm_to_px(QR_DATE_GAP_MM)
    date_bottom_mm = y0_mm + QR_MM + QR_DATE_GAP_MM + 2.6
    if date_bottom_mm > TITLE_BAND_MM:
        raise RuntimeError("QR tarih baslik bandinin disina tasiyor")
    draw.text((tx, ty), date_label, fill=(40, 40, 40), font=font)
    return (x0_mm, y0_mm, x0_mm + QR_MM, y0_mm + QR_MM)


def generate(
    *,
    prod_date: date | None = None,
    batch: str = "print",
) -> tuple[Image.Image, dict]:
    assert len(PATCHES) == 18
    if not _BATCH_RE.match(batch):
        raise ValueError("batch sadece A-Za-z0-9._- ve en fazla 32 karakter olmali")
    when = prod_date or date.today()
    code = production_code(when, batch)
    date_label = when.isoformat()

    w_px = mm_to_px(PAGE_W_MM)
    h_px = mm_to_px(PAGE_H_MM)
    img = Image.new("RGB", (w_px, h_px), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font_sm = _font(mm_to_px(2.6))
    font_md = _font(mm_to_px(3.4))
    font_lg = _font(mm_to_px(4.8))
    font_xl = _font(mm_to_px(5.8))
    font_date = _font(mm_to_px(2.4))
    line_w = stroke_px()

    half = WINDOW_MM / 2.0
    half_color = half + RING_COLOR_MM
    half_white = half_color + RING_WHITE_MM
    half_black = half_white + RING_BLACK_MM
    ring_outer = half_black

    notes_h = 26.0
    notes_top = PAGE_H_MM - MARGIN_MM - notes_h
    h_ruler_h = RULER_TICK_MM + 7.0
    top_band = LABEL_MM + PATCH_MM
    bottom_band = PATCH_MM + LABEL_MM
    ruler_to_patch_gap = 1.5
    title_h = 22.0
    block = (
        top_band
        + GAP_MM
        + 2 * ring_outer
        + GAP_MM
        + h_ruler_h
        + ruler_to_patch_gap
        + bottom_band
    )
    block_top = title_h + GAP_MM
    block_bot = notes_top - GAP_MM
    avail = block_bot - block_top
    if block > avail:
        raise RuntimeError(f"Yer yetmiyor: block={block:.1f} avail={avail:.1f}")
    pad = (avail - block) / 2
    y_cursor = block_top + pad

    top_label_y = y_cursor
    y_cursor += top_band + GAP_MM
    ring_top = y_cursor
    cy = ring_top + ring_outer
    cx = PAGE_W_MM / 2.0
    if round(cx, 2) != 105.0 or round(cy, 2) != 134.75:
        raise RuntimeError(f"Merkez v2_final degil: {cx}, {cy}")
    if (round(half, 2), round(half_color, 2), round(half_white, 2), round(half_black, 2)) != (
        50.0,
        55.0,
        61.0,
        69.0,
    ):
        raise RuntimeError("Halka yaricaplari v2_final (50/55/61/69) degil")
    ring_bot = cy + ring_outer
    y_cursor = ring_bot + GAP_MM
    h_ruler_y = y_cursor

    if abs((PATCH_MM + PATCH_GAP_MM) - 19.5) > 1e-9:
        raise RuntimeError("v2 yama adimi 19.5 mm olmali; v1 ara 3 mm")

    v_ruler_x = cx - ring_outer - GAP_MM
    left_patch_x = v_ruler_x - RULER_TICK_MM - GAP_MM - PATCH_MM
    right_patch_x = cx + ring_outer + GAP_MM

    # --- Başlık: sol ikon | metin | QR (ikon Y, sağ yama X) ---
    _paste_app_icon_left(img)
    text_x = mm_to_px(MARGIN_MM + ICON_MM + ICON_TEXT_GAP_MM)
    draw.text(
        (text_x, mm_to_px(7)),
        "ChromaTex Lab — Capture Target v2 FINAL",
        fill=(0, 0, 0),
        font=font_lg,
    )
    draw.text(
        (text_x, mm_to_px(14)),
        "Halka (icten disa): yesil 5mm | beyaz 6mm | siyah 8mm + Sol-Ust Yon Isareti.",
        fill=(80, 80, 80),
        font=font_sm,
    )
    qr_x0 = right_patch_x
    qr_y0 = ICON_Y_MM
    if abs(qr_x0 - (cx + ring_outer + GAP_MM)) > 1e-9:
        raise RuntimeError("QR sag yama sutunu ile hizali degil")
    if abs(qr_y0 - ICON_Y_MM) > 1e-9:
        raise RuntimeError("QR mobil ikon ile ayni Y seviyesinde degil")
    qr_box = _paste_qr_stamp(
        img,
        draw,
        x0_mm=qr_x0,
        y0_mm=qr_y0,
        payload=code,
        date_label=date_label,
        font=font_date,
    )

    _ring(draw, cx, cy, half_white, half_black, (0, 0, 0))
    _ring(draw, cx, cy, half_color, half_white, (255, 255, 255))
    _ring(draw, cx, cy, half, half_color, RING_COLOR_SRGB)

    anchor_x1 = cx - ring_outer - ANCHOR_OFFSET_MM
    anchor_y1 = cy - ring_outer - ANCHOR_OFFSET_MM
    anchor_x0 = anchor_x1 - ANCHOR_SIZE_MM
    anchor_y0 = anchor_y1 - ANCHOR_SIZE_MM
    draw.rectangle(
        [mm_to_px(anchor_x0), mm_to_px(anchor_y0), mm_to_px(anchor_x1), mm_to_px(anchor_y1)],
        fill=(0, 0, 0),
    )

    hx0, hy0 = mm_to_px(cx - half), mm_to_px(cy - half)
    hx1, hy1 = mm_to_px(cx + half), mm_to_px(cy + half)
    draw.rectangle([hx0, hy0, hx1, hy1], fill=(252, 252, 252), outline=(200, 30, 30), width=line_w)
    step = mm_to_px(10)
    for i in range(hx0, hx1, step):
        draw.line([(i, hy0), (min(i + step, hx1), hy1)], fill=(238, 238, 238), width=max(1, line_w // 2))
    inset = max(4, line_w * 2)
    draw.rectangle([hx0 + inset, hy0 + inset, hx1 - inset, hy1 - inset], fill=(253, 253, 253))

    tcx, tcy = (hx0 + hx1) // 2, (hy0 + hy1) // 2
    draw.text((tcx - mm_to_px(34), tcy - mm_to_px(16)), "KUMAS DELIGI", fill=(180, 0, 0), font=font_xl)
    draw.text((tcx - mm_to_px(26), tcy - mm_to_px(5)), "100 x 100 mm", fill=(0, 0, 0), font=font_lg)
    draw.text((tcx - mm_to_px(36), tcy + mm_to_px(8)), "Kesim siniri: yesil ic kenar", fill=(80, 80, 80), font=font_sm)

    ruler_line_y = h_ruler_y + 1.0
    for mm in range(0, int(WINDOW_MM) + 1, 5):
        x = mm_to_px(cx - half + mm)
        y = mm_to_px(ruler_line_y)
        tick = mm_to_px(5 if mm % 10 == 0 else 3)
        draw.line([(x, y), (x, y + tick)], fill=(0, 0, 0), width=line_w)
        if mm % 20 == 0:
            draw.text((x - mm_to_px(1), y + tick + 1), str(mm), fill=(0, 0, 0), font=font_sm)
    draw.line(
        [mm_to_px(cx - half), mm_to_px(ruler_line_y), mm_to_px(cx + half), mm_to_px(ruler_line_y)],
        fill=(0, 0, 0),
        width=line_w,
    )

    ruler_line_x = v_ruler_x
    for mm in range(0, int(WINDOW_MM) + 1, 5):
        x = mm_to_px(ruler_line_x)
        y = mm_to_px(cy - half + mm)
        tick = mm_to_px(5 if mm % 10 == 0 else 3)
        draw.line([(x - tick, y), (x, y)], fill=(0, 0, 0), width=line_w)
        if mm % 20 == 0:
            draw.text((x - tick - mm_to_px(6), y - mm_to_px(1.2)), str(mm), fill=(0, 0, 0), font=font_sm)
    draw.line(
        [mm_to_px(ruler_line_x), mm_to_px(cy - half), mm_to_px(ruler_line_x), mm_to_px(cy + half)],
        fill=(0, 0, 0),
        width=line_w,
    )

    def place(row: str) -> list[tuple[float, float, dict]]:
        out: list[tuple[float, float, dict]] = []
        for p in PATCHES:
            if p["row"] != row:
                continue
            v1 = _V1_OFFSETS_MM[p["id"]]
            if (p["dx"], p["dy"]) == v1:
                raise RuntimeError(f"{p['id']} v1 ofsetinde")
            x_mm = cx + p["dx"] - PATCH_MM / 2.0
            y_mm = cy + p["dy"] - PATCH_MM / 2.0
            out.append((x_mm, y_mm, p))
        return out

    rects: list[tuple[str, float, float, float, float]] = []
    patch_meta_list: list[dict] = []

    for row in ("top", "bottom", "left", "right"):
        for x_mm, y_mm, p in place(row):
            x0, y0 = mm_to_px(x_mm), mm_to_px(y_mm)
            x1, y1 = mm_to_px(x_mm + PATCH_MM), mm_to_px(y_mm + PATCH_MM)
            draw.rectangle([x0, y0, x1, y1], fill=tuple(p["srgb"]), outline=(0, 0, 0), width=line_w)
            if row == "top":
                draw.text((x0 + 2, mm_to_px(top_label_y)), p["label"], fill=(0, 0, 0), font=font_sm)
            else:
                draw.text((x0 + 2, y1 + 1), p["label"], fill=(0, 0, 0), font=font_sm)
            rects.append((p["label"], x_mm, y_mm, x_mm + PATCH_MM, y_mm + PATCH_MM))
            patch_meta_list.append({
                "id": p["id"],
                "label": p["label"],
                "row": row,
                "center_offset_mm": {
                    "dx": round((x_mm + PATCH_MM / 2.0) - cx, 2),
                    "dy": round((y_mm + PATCH_MM / 2.0) - cy, 2),
                },
                "size_mm": PATCH_MM,
            })

    # QR başlık bandında; yama/halka çakışma setine alınmaz.
    all_boxes = rects + [("ANCHOR_TL", anchor_x0, anchor_y0, anchor_x1, anchor_y1)]
    overlaps = []
    for i in range(len(all_boxes)):
        for j in range(i + 1, len(all_boxes)):
            a, b = all_boxes[i], all_boxes[j]
            if a[1] < b[3] - 0.5 and a[3] > b[1] + 0.5 and a[2] < b[4] - 0.5 and a[4] > b[2] + 0.5:
                overlaps.append((a[0], b[0]))

    ring_box = (cx - ring_outer, cy - ring_outer, cx + ring_outer, cy + ring_outer)
    ring_hits = []
    for lab, x0, y0, x1, y1 in all_boxes:
        if x0 < ring_box[2] - 0.5 and x1 > ring_box[0] + 0.5 and y0 < ring_box[3] - 0.5 and y1 > ring_box[1] + 0.5:
            ring_hits.append(lab)

    draw.rectangle(
        [mm_to_px(MARGIN_MM), mm_to_px(notes_top), mm_to_px(PAGE_W_MM - MARGIN_MM), mm_to_px(PAGE_H_MM - MARGIN_MM)],
        outline=(0, 0, 0),
        width=line_w,
    )
    notes = [
        "v2 FINAL — 18 yama (v1/v2 draft ile ayni koordinatlar). Ultra-mat baski onerilir.",
        "Halka (icten disa): yesil 5mm | beyaz 6mm | siyah 8mm (en dis kontur).",
        "Sol-ust siyah kare (7x7mm) otomatik rotasyon ve perspektif hizalama referansidir.",
    ]
    ty = mm_to_px(notes_top + 3)
    for i, line in enumerate(notes):
        draw.text(
            (mm_to_px(MARGIN_MM + 3), ty + i * mm_to_px(5.2)),
            line,
            fill=(0, 0, 0),
            font=font_sm if i else font_md,
        )

    if left_patch_x < MARGIN_MM:
        raise RuntimeError(f"Sol yama sayfa dışına taşıyor: left_patch_x={left_patch_x:.1f}")
    if right_patch_x + PATCH_MM > PAGE_W_MM - MARGIN_MM:
        raise RuntimeError("Sağ yama sayfa dışına taşıyor")
    if overlaps:
        raise RuntimeError(f"Cakisma tespit edildi: {overlaps}")
    if ring_hits:
        raise RuntimeError(f"Halka ile cakisma tespit edildi: {ring_hits}")

    meta = {
        "target_id": "capture_target_v2_final",
        "status": "PRODUCTION_READY",
        "fabric_window_mm": WINDOW_MM,
        "center_mm": {"x": round(cx, 2), "y": round(cy, 2)},
        "rings_mm": {
            "inner_color": RING_COLOR_MM,
            "middle_white": RING_WHITE_MM,
            "outer_black": RING_BLACK_MM,
            "color_srgb": list(RING_COLOR_SRGB),
            "black_outer_half": half_black,
            "black_inner_half": half_white,
            "color_outer_half": half_color,
            "fabric_half": half,
        },
        "orientation_anchor_mm": {
            "corner": "top_left",
            "size": ANCHOR_SIZE_MM,
            "center_offset": {
                "dx": round((anchor_x0 + ANCHOR_SIZE_MM / 2.0) - cx, 2),
                "dy": round((anchor_y0 + ANCHOR_SIZE_MM / 2.0) - cy, 2),
            },
        },
        "qr_stamp_mm": {
            "corner": "title_band_right_patch_x",
            "size": QR_MM,
            "page_mm": {"x": round(qr_box[0], 2), "y": round(qr_box[1], 2)},
            "align": {"icon_y_mm": ICON_Y_MM, "right_patch_x_mm": round(right_patch_x, 2)},
            "center_offset": {
                "dx": round((qr_box[0] + QR_MM / 2.0) - cx, 2),
                "dy": round((qr_box[1] + QR_MM / 2.0) - cy, 2),
            },
        },
        "patches": patch_meta_list,
        "overlap_check": "pass",
        "png": PNG_NAME,
        "pdf": PDF_NAME,
        "production": {
            "code": code,
            "date": date_label,
            "batch": batch,
            "dpi": DPI,
        },
    }
    return img, meta


def _assert_stamp_marks(img: Image.Image, meta: dict) -> None:
    icon_x = mm_to_px(MARGIN_MM) + 8
    icon_y = mm_to_px(ICON_Y_MM) + 8
    if img.getpixel((icon_x, icon_y)) == (255, 255, 255):
        raise RuntimeError("mobil ikon sol baslik bandina basilmadi")
    page = meta["qr_stamp_mm"]["page_mm"]
    if abs(page["y"] - ICON_Y_MM) > 1e-9:
        raise RuntimeError("QR mobil ikon Y seviyesinde degil")
    align_x = meta["qr_stamp_mm"]["align"]["right_patch_x_mm"]
    if abs(page["x"] - align_x) > 1e-9:
        raise RuntimeError("QR sag yama X hizasinda degil")
    qx = mm_to_px(page["x"]) + 16
    qy = mm_to_px(page["y"]) + 16
    if img.getpixel((qx, qy))[0] > 40:
        raise RuntimeError("QR baslik bandina (sag yama X) basilmadi")


def _assert_layout_geometry(meta: dict, *, keys: tuple[str, ...] = GEOMETRY_KEYS) -> None:
    on_disk = json.loads(LAYOUT_PATH.read_text(encoding="utf-8"))
    got = {k: meta[k] for k in keys if k in meta}
    exp = {k: on_disk[k] for k in keys if k in on_disk}
    # Çekirdek anahtarlar her zaman karşılaştırılır; qr_stamp ilk yazımda diskte yok olabilir
    core_got = {k: meta[k] for k in CORE_GEOMETRY_KEYS}
    core_exp = {k: on_disk[k] for k in CORE_GEOMETRY_KEYS if k in on_disk}
    if core_got != core_exp:
        raise RuntimeError("layout core geometry != target_layout_v2_final.json")
    if "qr_stamp_mm" in on_disk and keys is GEOMETRY_KEYS:
        if got.get("qr_stamp_mm") != exp.get("qr_stamp_mm"):
            raise RuntimeError("layout qr_stamp_mm != target_layout_v2_final.json")


def _assert_body_pixels(img: Image.Image, *, require_same_size: bool) -> None:
    png_path = V2_DIR / PNG_NAME
    if not png_path.is_file():
        raise RuntimeError(f"uretim png yok: {png_path}")
    ref = Image.open(png_path).convert("RGB")
    if ref.size != img.size:
        if require_same_size:
            raise RuntimeError(
                f"png boyutu uyusmuyor (disk={ref.size}, render={img.size}); "
                "600 DPI baseline icin: python generate_a4_target_v2_final.py --write"
            )
        return
    y0 = mm_to_px(TITLE_BAND_MM)
    body = ImageChops.difference(
        ref.crop((0, y0, ref.width, ref.height)),
        img.crop((0, y0, img.width, img.height)),
    )
    if body.getbbox() is not None:
        raise RuntimeError(f"pixels below the {TITLE_BAND_MM:g} mm title band != {PNG_NAME}")


def dry_run(*, batch: str = "print", prod_date: date | None = None) -> dict:
    """Geometri + gövde pikseli. Tarih varsayılanı diskteki production (başlık QR)."""
    on_disk = json.loads(LAYOUT_PATH.read_text(encoding="utf-8")) if LAYOUT_PATH.is_file() else {}
    prod = on_disk.get("production") or {}
    use_date = prod_date
    use_batch = batch
    if use_date is None and prod.get("date"):
        use_date = date.fromisoformat(prod["date"])
    if batch == "print" and prod.get("batch"):
        use_batch = prod["batch"]
    img, meta = generate(prod_date=use_date, batch=use_batch)
    _assert_layout_geometry(meta)
    _assert_stamp_marks(img, meta)
    _assert_body_pixels(img, require_same_size=True)
    return {
        "dry_run": "pass",
        "target_id": meta["target_id"],
        "center_mm": meta["center_mm"],
        "rings_mm": meta["rings_mm"],
        "patches": len(meta["patches"]),
        "qr_stamp_mm": meta["qr_stamp_mm"],
        "production": meta["production"],
        "wrote_files": False,
    }


def write_production(
    *,
    batch: str = "print",
    prod_date: date | None = None,
    archive: bool = True,
) -> dict:
    """Çekirdek geometriyi doğrula; 600 DPI png/pdf + layout yaz. QR zorunlu.

    archive=True ise v2/prints/ altına tarihli kopya da yazar.
    """
    _require_qrcode()
    img, meta = generate(prod_date=prod_date, batch=batch)
    _assert_layout_geometry(meta, keys=CORE_GEOMETRY_KEYS)
    _assert_stamp_marks(img, meta)

    V2_DIR.mkdir(parents=True, exist_ok=True)
    png_path = V2_DIR / PNG_NAME
    pdf_path = V2_DIR / PDF_NAME
    img.save(png_path, dpi=(DPI, DPI))
    img.convert("RGB").save(pdf_path, "PDF", resolution=DPI)
    LAYOUT_PATH.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    archive_png = archive_pdf = None
    if archive:
        prints_dir = V2_DIR / "prints"
        prints_dir.mkdir(parents=True, exist_ok=True)
        slug = meta["production"]["code"].replace("|", "_")
        archive_png = prints_dir / f"{slug}.png"
        archive_pdf = prints_dir / f"{slug}.pdf"
        img.save(archive_png, dpi=(DPI, DPI))
        img.convert("RGB").save(archive_pdf, "PDF", resolution=DPI)

    verify_img, verify_meta = generate(
        prod_date=prod_date or date.fromisoformat(meta["production"]["date"]),
        batch=batch,
    )
    _assert_layout_geometry(verify_meta)
    _assert_stamp_marks(verify_img, verify_meta)
    _assert_body_pixels(verify_img, require_same_size=True)
    return {
        "write": "pass",
        "target_id": meta["target_id"],
        "png": str(png_path),
        "pdf": str(pdf_path),
        "archive_png": str(archive_png) if archive_png else None,
        "archive_pdf": str(archive_pdf) if archive_pdf else None,
        "layout": str(LAYOUT_PATH),
        "title": "ChromaTex Lab — Capture Target v2 FINAL",
        "qr_stamp_mm": meta["qr_stamp_mm"],
        "production": meta["production"],
        "wrote_files": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ChromaTex Lab Capture Target v2 FINAL generator")
    parser.add_argument(
        "--write",
        action="store_true",
        help="Geometri gectikten sonra v2/ png+pdf ve layout json yaz (600 DPI)",
    )
    parser.add_argument(
        "--batch",
        default="print",
        help="QR batch slug (varsayilan: print). Ornek: CTL|v2f|YYYYMMDD|<batch>",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Uretim tarihi YYYY-MM-DD (varsayilan: bugun)",
    )
    parser.add_argument(
        "--no-archive",
        action="store_true",
        help="v2/prints/ tarihli kopya yazma",
    )
    args = parser.parse_args(argv)
    prod_date = date.fromisoformat(args.date) if args.date else None
    if args.write:
        result = write_production(
            batch=args.batch,
            prod_date=prod_date,
            archive=not args.no_archive,
        )
    else:
        result = dry_run(batch=args.batch, prod_date=prod_date)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
