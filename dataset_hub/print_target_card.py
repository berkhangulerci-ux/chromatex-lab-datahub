"""Data Hub — Capture Target v2 FINAL baskı kartı üretimi.

Kalibrasyon UI ve CLI bu modülü çağırır; geometri
`calibration_target/generate_a4_target_v2_final.py` içindedir.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path
from typing import Any

_HUB = Path(__file__).resolve().parent
_LAB = _HUB.parent
_CAL = _LAB / "calibration_target"
_GEN = _CAL / "generate_a4_target_v2_final.py"
CARD_PAGE = (
    "https://github.com/berkhangulerci-ux/chromatex-lab/blob/main/"
    "calibration_target/v2/capture_target_v2_final_a4.pdf"
)


def generator_available() -> bool:
    return _GEN.is_file()


def _load_generator():
    if not _GEN.is_file():
        raise FileNotFoundError(f"v2 üreteç yok: {_GEN}")
    spec = importlib.util.spec_from_file_location("generate_a4_target_v2_final", _GEN)
    if spec is None or spec.loader is None:
        raise ImportError(f"üreteç yüklenemedi: {_GEN}")
    mod = importlib.util.module_from_spec(spec)
    # Aynı ada ikinci yükleme çakışmasın
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def card_paths() -> dict[str, Path]:
    gen = _load_generator()
    return {
        "dir": gen.V2_DIR,
        "png": gen.V2_DIR / gen.PNG_NAME,
        "pdf": gen.V2_DIR / gen.PDF_NAME,
        "layout": gen.LAYOUT_PATH,
        "prints": gen.V2_DIR / "prints",
    }


def current_production() -> dict[str, Any] | None:
    layout = card_paths()["layout"]
    if not layout.is_file():
        return None
    import json

    data = json.loads(layout.read_text(encoding="utf-8"))
    return data.get("production")


def list_print_archives(limit: int = 20) -> list[dict[str, str]]:
    prints = card_paths()["prints"]
    if not prints.is_dir():
        return []
    pdfs = sorted(prints.glob("CTL_v2f_*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    out: list[dict[str, str]] = []
    for pdf in pdfs[:limit]:
        png = pdf.with_suffix(".png")
        parts = pdf.stem.split("_")
        if len(parts) >= 4 and parts[0] == "CTL" and parts[1] == "v2f":
            code = f"CTL|v2f|{parts[2]}|{'_'.join(parts[3:])}"
        else:
            code = pdf.stem
        out.append(
            {
                "code": code,
                "pdf": str(pdf),
                "png": str(png) if png.is_file() else "",
                "name": pdf.name,
            }
        )
    return out


def create_print_card(
    *,
    batch: str = "print",
    prod_date: date | None = None,
    archive: bool = True,
) -> dict[str, Any]:
    """Yeni tarihli v2 FINAL kartı üretir (600 DPI, QR damgası)."""
    gen = _load_generator()
    return gen.write_production(batch=batch, prod_date=prod_date, archive=archive)
