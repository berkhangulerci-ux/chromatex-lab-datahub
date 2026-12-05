"""QC eşikleri (JSON)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from db import ROOT

THRESHOLDS_PATH = ROOT / "thresholds.json"

DEFAULTS: dict[str, Any] = {
    "min_center_luma_std": 12.0,
    "min_sharpness": 60.0,
    "edge_luma_min": 110.0,
    "edge_luma_max": 220.0,
    "edge_spread_max": 55.0,
    "gate_min_std": 8.0,
    "gate_min_sharp": 11.0,
    "gate_dark": 70.0,
    "gate_bright": 235.0,
    "delta_e_warn": 8.0,
}


def load_thresholds() -> dict[str, Any]:
    if THRESHOLDS_PATH.exists():
        data = json.loads(THRESHOLDS_PATH.read_text(encoding="utf-8"))
        merged = dict(DEFAULTS)
        merged.update(data)
        return merged
    return dict(DEFAULTS)


def save_thresholds(data: dict[str, Any]) -> None:
    merged = dict(DEFAULTS)
    merged.update(data)
    THRESHOLDS_PATH.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8"
    )
