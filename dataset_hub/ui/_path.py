"""Streamlit sayfalarından dataset_hub kökünü import path'e ekle."""

from __future__ import annotations

import sys
from pathlib import Path

HUB_ROOT = Path(__file__).resolve().parents[1]
# Her zaman en başa koy (ui/ veya eski cwd gölgelemesin)
if str(HUB_ROOT) in sys.path:
    sys.path.remove(str(HUB_ROOT))
sys.path.insert(0, str(HUB_ROOT))
