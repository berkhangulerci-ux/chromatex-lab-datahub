"""Read the one published calibration card from chromatex-lab.

This repository does not ship a second copy of the card. If a sibling
``calibration_target`` folder is already on disk, that file is used.
Otherwise the geometry JSON is fetched from the canonical repository
into ``.card_cache/``, which is not part of this repo.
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
