"""SQLite omurga: kalibrasyon, katalog, hub_meta."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "hub.sqlite"
PROJECT = ROOT.parent
PATCHES_MEASURED = PROJECT / "calibration_target" / "patches_measured.json"
TARGET_LAYOUT_V1 = PROJECT / "calibration_target" / "target_layout_v1.json"
TARGET_LAYOUT_V2_FINAL = PROJECT / "calibration_target" / "target_layout_v2_final.json"
TARGET_LAYOUT = TARGET_LAYOUT_V1

_INIT_LOCK = threading.Lock()
_INITIALIZED_PATHS: set[Path] = set()


def load_target_layout_json(target_id: str) -> str | None:
    """Hedef kimliğine göre target_layout JSON metnini döndür."""
    candidates = {
        "capture_target_v2_final": TARGET_LAYOUT_V2_FINAL,
        "capture_target_v1": TARGET_LAYOUT_V1,
    }
    if target_id == "capture_target_v2_final":
        from card_source import layout_file

        path = layout_file()
        if path is not None and path.is_file():
            return path.read_text(encoding="utf-8")
        return None
    path = candidates.get(target_id)
    if path and path.exists():
        return path.read_text(encoding="utf-8")
    return None

SCHEMA = """
CREATE TABLE IF NOT EXISTS hub_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS calibration_batches (
    batch_id TEXT PRIMARY KEY,
    target_id TEXT,
    printer TEXT,
    paper TEXT,
    measured_at TEXT,
    instrument TEXT,
    illuminant TEXT,
    observer TEXT,
    source TEXT,
    scale_note TEXT,
    status TEXT NOT NULL DEFAULT 'measured',
    notes TEXT,
    layout_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS calibration_patches (
    batch_id TEXT NOT NULL,
    patch_id TEXT NOT NULL,
    label TEXT,
    group_name TEXT,
    sort_order INTEGER DEFAULT 0,
    L REAL,
    a REAL,
    b REAL,
    X REAL,
    Y REAL,
    Z REAL,
    wavelengths_json TEXT,
    spectrum_json TEXT,
    refl_low REAL,
    refl_interval REAL,
    refl_points INTEGER,
    spectrum_viewing TEXT,
    spectrum_instrument TEXT,
    PRIMARY KEY (batch_id, patch_id),
    FOREIGN KEY (batch_id) REFERENCES calibration_batches(batch_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS catalog_items (
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    display_name TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, value)
);

CREATE TABLE IF NOT EXISTS catalog_parti_prefixes (
    prefix TEXT PRIMARY KEY,
    meaning TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS curated_exclusions (
    record_id TEXT PRIMARY KEY,
    excluded_at TEXT NOT NULL,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS records_index (
    record_id TEXT PRIMARY KEY,
    day TEXT,
    created_at TEXT,
    created_sort TEXT,
    operator TEXT,
    label TEXT,
    fabric_type TEXT,
    fabric_color TEXT,
    fabric_state TEXT,
    parti_no TEXT,
    calibration_batch_id TEXT,
    train_eligible INTEGER NOT NULL DEFAULT 0,
    client_type TEXT,
    orientation_rot_deg INTEGER NOT NULL DEFAULT 0,
    label_note TEXT,
    folder TEXT NOT NULL,
    image_path TEXT,
    thumb_path TEXT
);

CREATE INDEX IF NOT EXISTS idx_records_created_sort ON records_index(created_sort);
CREATE INDEX IF NOT EXISTS idx_records_label ON records_index(label);
CREATE INDEX IF NOT EXISTS idx_records_operator ON records_index(operator);

CREATE TABLE IF NOT EXISTS master_images (
    record_id TEXT PRIMARY KEY,
    pipeline_version TEXT NOT NULL,
    source_mtime REAL,
    calibration_batch_id TEXT,
    gate_status TEXT NOT NULL,
    gate_reasons_json TEXT NOT NULL,
    master_path TEXT,
    master_thumb_path TEXT,
    roi_size_px INTEGER NOT NULL DEFAULT 512,
    inner_margin_mm REAL NOT NULL DEFAULT 2.0,
    px_per_mm REAL,
    perspective_skew REAL,
    orientation_rot_deg INTEGER NOT NULL DEFAULT 0,
    patches_used INTEGER NOT NULL DEFAULT 0,
    patches_total INTEGER NOT NULL DEFAULT 18,
    delta_e_before REAL,
    delta_e_after REAL,
    delta_e_max_after REAL,
    delta_e_warn INTEGER NOT NULL DEFAULT 0,
    roi_sharpness REAL,
    roi_luma REAL,
    roi_luma_std REAL,
    roi_quad_spread REAL,
    color_norm_ok INTEGER NOT NULL DEFAULT 0,
    target_found INTEGER NOT NULL DEFAULT 0,
    processed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_master_gate_status ON master_images(gate_status);
"""

CATALOG_SEED: dict[str, list[tuple[str, str]]] = {
    "fabric_state": [
        ("ham", "Ham"),
        ("boyali", "Boyalı"),
        ("yari_islem", "Yarı işlem"),
    ],
    "label": [
        ("normal_kumas", "Normal kumaş"),
        ("hata_var", "Hata var"),
        ("delik", "Delik"),
        ("yag_lekesi", "Yağ lekesi"),
        ("kirik_igne", "İğne kırık"),
        ("kacik_ilmek", "Kaçık ilmek"),
        ("diger", "Diğer"),
        ("belirsiz", "Belirsiz"),
    ],
    "fabric_type": [
        ("Suprem", "Süprem"),
        ("Lycra suprem", "Likra süprem"),
        ("Ribana", "Ribana"),
        ("Lycra ribana", "Likra ribana"),
        ("Interlok", "Interlok"),
        ("Pike", "Pike"),
        ("2 iplik", "2 iplik"),
        ("3 iplik / Futter", "3 iplik / Futter"),
        ("Vanize", "Vanize"),
        ("Kaskorse", "Kaskorse"),
        ("Jakar", "Jakar"),
        ("Diger", "Diğer"),
    ],
    "fabric_color": [
        ("Ekru", "Ekru"),
        ("Beyaz", "Beyaz"),
        ("Kirik beyaz", "Kırık beyaz"),
        ("Siyah", "Siyah"),
        ("Antrasit", "Antrasit"),
        ("Gri", "Gri"),
        ("Lacivert", "Lacivert"),
        ("Kirmizi", "Kırmızı"),
        ("Bordo", "Bordo"),
        ("Yesil", "Yeşil"),
        ("Mavi", "Mavi"),
        ("Bej", "Bej"),
        ("Diger", "Diğer"),
    ],
}

PARTI_PREFIX_SEED = [
    ("P", "Üretim partisi", 0),
    ("T", "Tamir partisi", 1),
]

PATCH_ORDER = [
    ("N0_white", "W", "neutral", 0),
    ("N1_gray25", "G25", "neutral", 1),
    ("N2_gray50", "G50", "neutral", 2),
    ("N3_gray75", "G75", "neutral", 3),
    ("N4_black", "K", "neutral", 4),
    ("N5_gray40", "G40", "neutral", 5),
    ("N6_gray60", "G60", "neutral", 6),
    ("R_red", "R", "color", 10),
    ("G_green", "G", "color", 11),
    ("B_blue", "B", "color", 12),
    ("Y_yellow", "Y", "color", 13),
    ("C_cyan", "C", "color", 14),
    ("M_magenta", "M", "color", 15),
    ("O_orange", "O", "color", 16),
    ("F_fabric_beige", "Fb", "color", 17),
    ("S_skin", "Sk", "color", 18),
    ("P_purple", "P", "color", 19),
    ("T_teal", "Te", "color", 20),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# Additive columns for existing DBs (CREATE TABLE IF NOT EXISTS does not alter).
_SPECTRUM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("wavelengths_json", "TEXT"),
    ("spectrum_json", "TEXT"),
    ("refl_low", "REAL"),
    ("refl_interval", "REAL"),
    ("refl_points", "INTEGER"),
    ("spectrum_viewing", "TEXT"),
    ("spectrum_instrument", "TEXT"),
)


def _ensure_spectrum_columns(conn: sqlite3.Connection) -> None:
    """ALTER TABLE ADD COLUMN for spectrum fields if missing (null OK on old rows)."""
    existing = {
        row[1] for row in conn.execute("PRAGMA table_info(calibration_patches)").fetchall()
    }
    for name, col_type in _SPECTRUM_COLUMNS:
        if name not in existing:
            conn.execute(
                f"ALTER TABLE calibration_patches ADD COLUMN {name} {col_type}"
            )


def init_db(db_path: Path | None = None, *, force: bool = False) -> Path:
    path = (db_path or DB_PATH).resolve()
    if not force and path in _INITIALIZED_PATHS and path.exists():
        return path
    with _INIT_LOCK:
        if not force and path in _INITIALIZED_PATHS and path.exists():
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        with db_session(path) as conn:
            conn.executescript(SCHEMA)
            _ensure_spectrum_columns(conn)
            _seed_catalog(conn)
            _seed_parti_prefixes(conn)
            _seed_v1_calibration(conn)
        _INITIALIZED_PATHS.add(path)
    return path


def _seed_catalog(conn: sqlite3.Connection) -> None:
    now = _now()
    for kind, items in CATALOG_SEED.items():
        for i, (value, display) in enumerate(items):
            conn.execute(
                """
                INSERT OR IGNORE INTO catalog_items(kind, value, display_name, active, sort_order, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (kind, value, display, i, now),
            )


def _seed_parti_prefixes(conn: sqlite3.Connection) -> None:
    for prefix, meaning, order in PARTI_PREFIX_SEED:
        conn.execute(
            """
            INSERT OR IGNORE INTO catalog_parti_prefixes(prefix, meaning, active, sort_order)
            VALUES (?, ?, 1, ?)
            """,
            (prefix, meaning, order),
        )


def _seed_v1_calibration(conn: sqlite3.Connection) -> None:
    if not PATCHES_MEASURED.exists():
        return
    data = json.loads(PATCHES_MEASURED.read_text(encoding="utf-8"))
    batch_id = data.get("batch_id")
    if not batch_id:
        return
    exists = conn.execute(
        "SELECT 1 FROM calibration_batches WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    if exists:
        # Ensure active pointer exists
        row = conn.execute(
            "SELECT value FROM hub_meta WHERE key = 'active_batch_id'"
        ).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO hub_meta(key, value) VALUES ('active_batch_id', ?)",
                (batch_id,),
            )
        return

    layout_json = None
    if TARGET_LAYOUT.exists():
        layout_json = TARGET_LAYOUT.read_text(encoding="utf-8")

    conn.execute(
        """
        INSERT INTO calibration_batches(
            batch_id, target_id, printer, paper, measured_at, instrument,
            illuminant, observer, source, scale_note, status, notes, layout_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
        """,
        (
            batch_id,
            "capture_target_v1",
            data.get("printer"),
            data.get("paper"),
            data.get("measured_at"),
            data.get("instrument"),
            data.get("illuminant_for_lab"),
            data.get("observer"),
            data.get("source"),
            data.get("scale_note"),
            "seeded from patches_measured.json",
            layout_json,
            _now(),
        ),
    )

    patches: dict[str, Any] = data.get("patches") or {}
    order_map = {pid: (label, group, sort) for pid, label, group, sort in PATCH_ORDER}
    for patch_id, pdata in patches.items():
        lab = pdata.get("lab") or {}
        xyz = pdata.get("xyz") or {}
        label, group, sort = order_map.get(
            patch_id, (pdata.get("label") or patch_id, "other", 99)
        )
        conn.execute(
            """
            INSERT INTO calibration_patches(
                batch_id, patch_id, label, group_name, sort_order, L, a, b, X, Y, Z
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                patch_id,
                label,
                group,
                sort,
                lab.get("L"),
                lab.get("a"),
                lab.get("b"),
                (xyz or {}).get("X") if isinstance(xyz, dict) else None,
                (xyz or {}).get("Y") if isinstance(xyz, dict) else None,
                (xyz or {}).get("Z") if isinstance(xyz, dict) else None,
            ),
        )

    conn.execute(
        "INSERT OR REPLACE INTO hub_meta(key, value) VALUES ('active_batch_id', ?)",
        (batch_id,),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM hub_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO hub_meta(key, value) VALUES (?, ?)",
        (key, value),
    )


if __name__ == "__main__":
    path = init_db()
    print(f"DB ready: {path}")
