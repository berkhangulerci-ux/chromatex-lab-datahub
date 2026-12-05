"""Ön tanımlar CRUD + referans bütünlüğü."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from db import db_session, init_db
from hub_store import count_catalog_usage


KIND_LABELS = {
    "fabric_state": "Kumaş durumu",
    "label": "Etiket",
    "fabric_type": "Kumaş cinsi",
    "fabric_color": "Kumaş rengi",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_kinds() -> list[str]:
    return list(KIND_LABELS.keys())


def list_items(kind: str, *, active_only: bool = False) -> list[dict[str, Any]]:
    init_db()
    with db_session() as conn:
        sql = "SELECT * FROM catalog_items WHERE kind = ?"
        params: list[Any] = [kind]
        if active_only:
            sql += " AND active = 1"
        sql += " ORDER BY sort_order, value"
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def active_values_map() -> dict[str, set[str]]:
    init_db()
    out: dict[str, set[str]] = {k: set() for k in KIND_LABELS}
    with db_session() as conn:
        rows = conn.execute(
            "SELECT kind, value FROM catalog_items WHERE active = 1"
        ).fetchall()
        for r in rows:
            out.setdefault(r["kind"], set()).add(r["value"])
    return out


def add_item(kind: str, value: str, display_name: str | None = None) -> dict[str, Any]:
    if kind not in KIND_LABELS:
        return {"ok": False, "error": f"geçersiz katalog türü: {kind}"}
    value = value.strip()
    if not value:
        return {"ok": False, "error": "value boş olamaz"}
    display = (display_name or value).strip()
    init_db()
    with db_session() as conn:
        exists = conn.execute(
            "SELECT 1 FROM catalog_items WHERE kind = ? AND value = ?",
            (kind, value),
        ).fetchone()
        if exists:
            return {"ok": False, "error": f"zaten var: {value}"}
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS m FROM catalog_items WHERE kind = ?",
            (kind,),
        ).fetchone()["m"]
        conn.execute(
            """
            INSERT INTO catalog_items(kind, value, display_name, active, sort_order, updated_at)
            VALUES (?, ?, ?, 1, ?, ?)
            """,
            (kind, value, display, int(max_order) + 1, _now()),
        )
    return {"ok": True, "value": value}


def rename_display(kind: str, value: str, display_name: str) -> dict[str, Any]:
    display_name = display_name.strip()
    if not display_name:
        return {"ok": False, "error": "display_name boş"}
    init_db()
    with db_session() as conn:
        cur = conn.execute(
            """
            UPDATE catalog_items SET display_name = ?, updated_at = ?
            WHERE kind = ? AND value = ?
            """,
            (display_name, _now(), kind, value),
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "bulunamadı"}
    return {"ok": True}


def set_active(kind: str, value: str, active: bool) -> dict[str, Any]:
    init_db()
    with db_session() as conn:
        cur = conn.execute(
            """
            UPDATE catalog_items SET active = ?, updated_at = ?
            WHERE kind = ? AND value = ?
            """,
            (1 if active else 0, _now(), kind, value),
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "bulunamadı"}
    return {"ok": True, "active": active}


def delete_item(kind: str, value: str, *, force_deactivate: bool = True) -> dict[str, Any]:
    """Kullanımda ise hard delete yok; pasifleştir."""
    usage = count_catalog_usage(kind, value)
    if usage > 0:
        if force_deactivate:
            set_active(kind, value, False)
            return {
                "ok": True,
                "action": "deactivated",
                "usage": usage,
                "message": f"{usage} kayıt kullanıyor — silinmedi, pasifleştirildi",
            }
        return {
            "ok": False,
            "error": f"{usage} kayıt kullanıyor; silinemez",
            "usage": usage,
        }
    init_db()
    with db_session() as conn:
        conn.execute(
            "DELETE FROM catalog_items WHERE kind = ? AND value = ?",
            (kind, value),
        )
    return {"ok": True, "action": "deleted", "usage": 0}


def list_parti_prefixes(*, active_only: bool = True) -> list[dict[str, Any]]:
    init_db()
    with db_session() as conn:
        sql = "SELECT * FROM catalog_parti_prefixes"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY sort_order, prefix"
        return [dict(r) for r in conn.execute(sql).fetchall()]


def upsert_parti_prefix(prefix: str, meaning: str, active: bool = True) -> dict[str, Any]:
    prefix = prefix.strip().upper()[:1]
    if not prefix.isalpha():
        return {"ok": False, "error": "prefix tek harf olmalı"}
    init_db()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO catalog_parti_prefixes(prefix, meaning, active, sort_order)
            VALUES (?, ?, ?, 99)
            ON CONFLICT(prefix) DO UPDATE SET meaning = excluded.meaning, active = excluded.active
            """,
            (prefix, meaning.strip(), 1 if active else 0),
        )
    return {"ok": True, "prefix": prefix}
