"""Sahne kaydı ve parti_no doğrulama."""

from __future__ import annotations

import re
from typing import Any

PARTI_NO_RE = re.compile(r"^[A-Za-z]\d{7}-\d{2}$")
RECORD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
CLIENT_TYPES = frozenset({"android", "ios", "pc_webcam", "other"})

REQUIRED_TOP = ("record_id", "calibration_batch_id", "label", "fabric_state")


def sanitize_record_id(value: str | None) -> str | None:
    """Path traversal koruması: record_id yalnızca güvenli tek-segment karakterler içermeli."""
    text = str(value or "").strip()
    if not text or text in (".", "..") or "/" in text or "\\" in text:
        return None
    if not RECORD_ID_RE.match(text):
        return None
    return text


def sanitize_filename(name: str | None, default: str = "capture.jpg") -> str:
    """Yalnızca güvenli dosya adı (basename); yol bileşenlerini ve geçersiz karakterleri temizler."""
    raw = str(name or "").replace("\\", "/").split("/")[-1].strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", raw)
    if not cleaned or cleaned in (".", "..") or cleaned.startswith("."):
        return default
    return cleaned[:128]


def validate_parti_no(value: str | None) -> tuple[bool, str | None]:
    """Boş izinli; doluysa parti_no şablonu zorunlu."""
    if value is None:
        return True, None
    text = str(value).strip()
    if not text:
        return True, None
    if not PARTI_NO_RE.match(text):
        return False, "parti_no şablonu: X9999999-99 (örn. P1234567-01, T1234567-01)"
    return True, None


def normalize_parti_no(value: str | None) -> str:
    return (value or "").strip().upper() if value else ""


def validate_record_fields(
    record: dict[str, Any],
    *,
    known_batch_ids: set[str] | None = None,
    catalog: dict[str, set[str]] | None = None,
    require_batch: bool = False,
) -> dict[str, Any]:
    """Dönüş: {ok, errors[], warnings[], flags[]}."""
    errors: list[str] = []
    warnings: list[str] = []
    flags: list[str] = []

    for key in REQUIRED_TOP:
        if not record.get(key):
            errors.append(f"eksik alan: {key}")

    codes = record.get("fabric_codes") or {}
    parti = codes.get("parti_no") if isinstance(codes, dict) else None
    ok_parti, parti_err = validate_parti_no(parti)
    if not ok_parti and parti_err:
        errors.append(parti_err)

    batch_id = record.get("calibration_batch_id")
    if known_batch_ids is not None and batch_id:
        if batch_id not in known_batch_ids:
            if require_batch:
                errors.append(f"calibration_batch_id yok: {batch_id}")
            else:
                warnings.append(f"bilinmeyen calibration_batch_id: {batch_id}")
                flags.append("calibration_missing")

    if catalog:
        checks = [
            ("fabric_state", record.get("fabric_state")),
            ("label", record.get("label")),
            ("fabric_type", record.get("fabric_type")),
            ("fabric_color", record.get("fabric_color")),
        ]
        for kind, val in checks:
            if not val:
                continue
            allowed = catalog.get(kind) or set()
            if allowed and val not in allowed:
                warnings.append(f"katalog uyumsuz {kind}={val}")
                flags.append("catalog_mismatch")

    capture = record.get("capture") or {}
    client_type = capture.get("client_type") or record.get("client_type")
    if client_type and client_type not in CLIENT_TYPES:
        warnings.append(f"bilinmeyen client_type: {client_type}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "flags": sorted(set(flags)),
    }


def ensure_client_type(record: dict[str, Any], default: str = "android") -> dict[str, Any]:
    capture = dict(record.get("capture") or {})
    if not capture.get("client_type"):
        capture["client_type"] = default
    record = dict(record)
    record["capture"] = capture
    return record
