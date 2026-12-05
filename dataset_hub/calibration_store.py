"""Kalibrasyon batch CRUD + aktif batch."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from db import PATCH_ORDER, db_session, get_meta, init_db, set_meta


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_batches() -> list[dict[str, Any]]:
    init_db()
    with db_session() as conn:
        active = get_meta(conn, "active_batch_id")
        rows = conn.execute(
            "SELECT * FROM calibration_batches ORDER BY created_at DESC"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_active"] = d["batch_id"] == active
            cnt = conn.execute(
                "SELECT COUNT(*) AS c FROM calibration_patches WHERE batch_id = ?",
                (d["batch_id"],),
            ).fetchone()["c"]
            d["patch_count"] = cnt
            out.append(d)
        return out


def get_batch(batch_id: str) -> dict[str, Any] | None:
    init_db()
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM calibration_batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["is_active"] = get_meta(conn, "active_batch_id") == batch_id
        patches = conn.execute(
            """
            SELECT * FROM calibration_patches WHERE batch_id = ?
            ORDER BY sort_order, patch_id
            """,
            (batch_id,),
        ).fetchall()
        d["patches"] = [dict(p) for p in patches]
        if d.get("layout_json"):
            try:
                d["layout"] = json.loads(d["layout_json"])
            except json.JSONDecodeError:
                d["layout"] = None
        return d


def known_batch_ids() -> set[str]:
    return {b["batch_id"] for b in list_batches()}


def get_active_batch_id() -> str | None:
    init_db()
    with db_session() as conn:
        return get_meta(conn, "active_batch_id")


def set_active_batch(batch_id: str) -> dict[str, Any]:
    init_db()
    with db_session() as conn:
        row = conn.execute(
            "SELECT batch_id FROM calibration_batches WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "error": "batch yok"}
        set_meta(conn, "active_batch_id", batch_id)
        conn.execute(
            "UPDATE calibration_batches SET status = 'measured' WHERE status = 'active'"
        )
        conn.execute(
            "UPDATE calibration_batches SET status = 'active' WHERE batch_id = ?",
            (batch_id,),
        )
    return {"ok": True, "batch_id": batch_id}


def create_batch(
    batch_id: str,
    *,
    target_id: str = "capture_target_v2_final",
    printer: str = "",
    paper: str = "A4",
    measured_at: str = "",
    instrument: str = "",
    illuminant: str = "D65",
    observer: str = "10",
    notes: str = "",
    copy_patch_template: bool = True,
) -> dict[str, Any]:
    from db import load_target_layout_json

    batch_id = batch_id.strip()
    if not batch_id:
        return {"ok": False, "error": "batch_id gerekli"}
    target_id = (target_id or "capture_target_v2_final").strip()
    layout_json = load_target_layout_json(target_id)
    init_db()
    with db_session() as conn:
        exists = conn.execute(
            "SELECT 1 FROM calibration_batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if exists:
            return {"ok": False, "error": "batch zaten var"}
        conn.execute(
            """
            INSERT INTO calibration_batches(
                batch_id, target_id, printer, paper, measured_at, instrument,
                illuminant, observer, source, scale_note, status, notes, layout_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'manual_entry', '', 'draft', ?, ?, ?)
            """,
            (
                batch_id,
                target_id,
                printer,
                paper,
                measured_at or _now()[:10],
                instrument,
                illuminant,
                observer,
                notes,
                layout_json,
                _now(),
            ),
        )
        if copy_patch_template:
            for patch_id, label, group, sort in PATCH_ORDER:
                conn.execute(
                    """
                    INSERT INTO calibration_patches(
                        batch_id, patch_id, label, group_name, sort_order, L, a, b
                    ) VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL)
                    """,
                    (batch_id, patch_id, label, group, sort),
                )
    return {"ok": True, "batch_id": batch_id}


def upsert_patch(
    batch_id: str,
    patch_id: str,
    *,
    L: float | None = None,
    a: float | None = None,
    b: float | None = None,
    X: float | None = None,
    Y: float | None = None,
    Z: float | None = None,
    label: str | None = None,
    wavelengths: list[float] | None = None,
    spectrum: list[float] | None = None,
    refl_low: float | None = None,
    refl_interval: float | None = None,
    refl_points: int | None = None,
    spectrum_viewing: str | None = None,
    spectrum_instrument: str | None = None,
) -> dict[str, Any]:
    init_db()
    wl_json = json.dumps(wavelengths) if wavelengths is not None else None
    sp_json = json.dumps(spectrum) if spectrum is not None else None
    # Only overwrite spectrum columns when a spectrum payload is provided (Lab-only edits keep existing).
    write_spectrum = spectrum is not None
    with db_session() as conn:
        row = conn.execute(
            "SELECT 1 FROM calibration_batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if not row:
            return {"ok": False, "error": "batch yok"}
        existing = conn.execute(
            "SELECT * FROM calibration_patches WHERE batch_id = ? AND patch_id = ?",
            (batch_id, patch_id),
        ).fetchone()
        if existing:
            if write_spectrum:
                conn.execute(
                    """
                    UPDATE calibration_patches
                    SET L = ?, a = ?, b = ?,
                        X = COALESCE(?, X), Y = COALESCE(?, Y), Z = COALESCE(?, Z),
                        label = COALESCE(?, label),
                        wavelengths_json = ?, spectrum_json = ?,
                        refl_low = ?, refl_interval = ?, refl_points = ?,
                        spectrum_viewing = ?, spectrum_instrument = ?
                    WHERE batch_id = ? AND patch_id = ?
                    """,
                    (
                        L, a, b, X, Y, Z, label,
                        wl_json, sp_json,
                        refl_low, refl_interval, refl_points,
                        spectrum_viewing, spectrum_instrument,
                        batch_id, patch_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE calibration_patches
                    SET L = ?, a = ?, b = ?,
                        X = COALESCE(?, X), Y = COALESCE(?, Y), Z = COALESCE(?, Z),
                        label = COALESCE(?, label)
                    WHERE batch_id = ? AND patch_id = ?
                    """,
                    (L, a, b, X, Y, Z, label, batch_id, patch_id),
                )
        else:
            conn.execute(
                """
                INSERT INTO calibration_patches(
                    batch_id, patch_id, label, group_name, sort_order,
                    L, a, b, X, Y, Z,
                    wavelengths_json, spectrum_json,
                    refl_low, refl_interval, refl_points,
                    spectrum_viewing, spectrum_instrument
                ) VALUES (?, ?, ?, 'other', 99, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id, patch_id, label or patch_id,
                    L, a, b, X, Y, Z,
                    wl_json, sp_json,
                    refl_low, refl_interval, refl_points,
                    spectrum_viewing, spectrum_instrument,
                ),
            )
    return {"ok": True}


def is_batch_empty(batch_id: str) -> bool:
    """Hiç Lab (L) dolu yama yoksa boş sayılır (yeni oluşturulan draft)."""
    init_db()
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS c FROM calibration_patches
            WHERE batch_id = ? AND L IS NOT NULL
            """,
            (batch_id,),
        ).fetchone()
        return int(row["c"] or 0) == 0


def delete_batch(batch_id: str, *, force: bool = False) -> dict[str, Any]:
    """Boş / draft batch sil. Dolu ölçümler force=False iken engellenir. Aktif silinemez."""
    init_db()
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM calibration_batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if not row:
            return {"ok": False, "error": "batch yok"}
        active = get_meta(conn, "active_batch_id")
        if active == batch_id:
            return {"ok": False, "error": "aktif batch silinemez — önce başka batch aktif yapın"}
        status = row["status"] or ""
        filled = conn.execute(
            """
            SELECT COUNT(*) AS c FROM calibration_patches
            WHERE batch_id = ? AND L IS NOT NULL
            """,
            (batch_id,),
        ).fetchone()["c"]
        empty = int(filled or 0) == 0
        if not force and not empty and status not in ("draft",):
            return {
                "ok": False,
                "error": "Lab dolu batch silinemez (sadece boş/draft)",
                "empty": empty,
                "status": status,
            }
        conn.execute("DELETE FROM calibration_patches WHERE batch_id = ?", (batch_id,))
        conn.execute("DELETE FROM calibration_batches WHERE batch_id = ?", (batch_id,))
    return {"ok": True, "deleted": batch_id, "empty": empty}


def save_patches_bulk(batch_id: str, patches: list[dict[str, Any]]) -> dict[str, Any]:
    missing = []
    for p in patches:
        pid = p.get("patch_id")
        if not pid:
            continue
        L, a, b = p.get("L"), p.get("a"), p.get("b")
        if L is None or a is None or b is None:
            missing.append(pid)
            continue
        upsert_patch(batch_id, pid, L=float(L), a=float(a), b=float(b), label=p.get("label"))
    init_db()
    with db_session() as conn:
        if not missing:
            conn.execute(
                """
                UPDATE calibration_batches
                SET status = CASE WHEN status = 'active' THEN 'active' ELSE 'measured' END
                WHERE batch_id = ?
                """,
                (batch_id,),
            )
    return {"ok": len(missing) == 0, "missing": missing}


def lab_to_srgb(L: float, a: float, b: float) -> tuple[int, int, int]:
    """Kabaca Lab → sRGB (görüntüleme swatch için; D65 10° referans beyazı)."""
    # Lab → XYZ (D65 10°)
    fy = (L + 16.0) / 116.0
    fx = a / 500.0 + fy
    fz = fy - b / 200.0

    def f_inv(t: float) -> float:
        t3 = t * t * t
        return t3 if t3 > 0.008856 else (t - 16.0 / 116.0) / 7.787

    xr, yr, zr = f_inv(fx), f_inv(fy), f_inv(fz)
    X, Y, Z = xr * 94.811, yr * 100.0, zr * 107.304
    # XYZ → linear sRGB
    r = 3.2406 * X / 100 - 1.5372 * Y / 100 - 0.4986 * Z / 100
    g = -0.9689 * X / 100 + 1.8758 * Y / 100 + 0.0415 * Z / 100
    bl = 0.0557 * X / 100 - 0.2040 * Y / 100 + 1.0570 * Z / 100

    def compand(c: float) -> int:
        c = max(0.0, min(1.0, c))
        if c <= 0.0031308:
            v = 12.92 * c
        else:
            v = 1.055 * (c ** (1 / 2.4)) - 0.055
        return int(round(max(0.0, min(1.0, v)) * 255))

    return compand(r), compand(g), compand(bl)
