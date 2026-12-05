"""Locate the published v2 FINAL target layout.

A local ``calibration_target/target_layout_v2_final.json`` is used when it
is installed beside this package. Otherwise the file is retrieved from
the ChromaTex Lab repository into ``.card_cache/``.
"""

from __future__ import annotations

from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
CANONICAL_LAYOUT = (
    "https://raw.githubusercontent.com/berkhangulerci-ux/chromatex-lab/main/"
    "calibration_target/target_layout_v2_final.json"
)


def layout_file() -> Path | None:
    sibling = ROOT.parent / "calibration_target" / "target_layout_v2_final.json"
    if sibling.is_file():
        return sibling
    cache = ROOT / ".card_cache" / "target_layout_v2_final.json"
    if cache.is_file():
        return cache
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(CANONICAL_LAYOUT, timeout=20) as resp:
            cache.write_bytes(resp.read())
    except OSError:
        return None
    return cache if cache.is_file() else None
