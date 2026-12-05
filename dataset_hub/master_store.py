"""Master ROI pipeline (100x100 mm crop + 18-patch 3x3 CCM) and pre-training gallery store.

Original capture files in ``inbox/`` are left unchanged. Derived images are written beside them.
All derived 512x512 master PNGs and 256x256 thumbs are written under ``MASTER_DIR``.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from calibration_store import get_batch
from color_norm import normalize_roi_color
from db import PROJECT, db_session, init_db
from export_curated import normalize_label
from hub_store import (
    ensure_index,
    exclude_from_curated,
    get_record,
    include_in_curated,
    update_record,
)
from qc import _analyze_roi_stats
from target_rectify import rectify_v2_target
from thresholds import load_thresholds
from validators import sanitize_record_id

MASTER_DIR: Path = PROJECT / "data" / "master_rois"
PIPELINE_VERSION = "v2_roi512_m2_ccm3x3"
DEFAULT_ROI_SIZE_PX = 512
DEFAULT_INNER_MARGIN_MM = 2.0
MAX_SKEW_WARN = 1.25
MASTER_PAGE_SIZE = 24

GATE_REASON_LABELS: dict[str, str] = {
    "curated_excluded": "Eğitim kümesinden çıkarıldı",
    "not_train_eligible": "Eğitime uygun değil",
    "image_missing": "Ham görüntü bulunamadı",
    "non_v2_batch": "v2 dışı kalibrasyon batch",
    "calibration_missing": "Kalibrasyon ölçümü eksik",
    "target_not_found": "A4 v2 hedefi bulunamadı",
    "color_norm_failed": "18-yama renk normalizasyonu başarısız",
    "delta_e_warn": "Yüksek renk hatası (ΔE00)",
    "low_sharpness": "Düşük netlik (LapVar)",
    "high_skew": "Yüksek perspektif eğikliği",
    "uncertain_label": "Etiket belirsiz",
}

_NORMAL_SQL = "lower(trim(COALESCE(r.label, ''))) IN ('normal_kumas', 'normal', 'temiz')"
_UNCERTAIN_SQL = "(trim(COALESCE(r.label, '')) = '' OR lower(trim(r.label)) = 'belirsiz')"
_DEFECT_SQL = (
    "trim(COALESCE(r.label, '')) != '' "
    "AND lower(trim(r.label)) NOT IN ('normal_kumas', 'normal', 'temiz', 'belirsiz')"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _thumb_dir() -> Path:
    return MASTER_DIR / "thumbs"


def _evaluate_gates(
    *,
    train_eligible: bool,
    curated_excluded: bool,
    label: str | None,
    hub_flags: list[str] | set[str] | None,
    image_exists: bool,
    is_v2_batch: bool,
    has_valid_calibration: bool,
    target_found: bool,
    color_norm_ok: bool,
    delta_e_after: float | None,
    roi_sharpness: float | None,
    perspective_skew: float | None,
    thresholds: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Evaluate hard fails, exclusions, and soft warnings into (gate_status, gate_reasons)."""
    th = thresholds or load_thresholds()
    flags = {str(f) for f in (hub_flags or []) if f}

    hard_fails: list[str] = []
    if not image_exists:
        hard_fails.append("image_missing")
    if not is_v2_batch:
        hard_fails.append("non_v2_batch")
    if not has_valid_calibration or "calibration_missing" in flags:
        hard_fails.append("calibration_missing")
    if image_exists and is_v2_batch and has_valid_calibration and not target_found:
        hard_fails.append("target_not_found")
    if target_found and has_valid_calibration and not color_norm_ok:
        hard_fails.append("color_norm_failed")

    excl_reasons: list[str] = []
    if curated_excluded:
        excl_reasons.append("curated_excluded")
    if not train_eligible:
        excl_reasons.append("not_train_eligible")

    soft_warns: list[str] = []
    de_thresh = float(th.get("delta_e_warn", 8.0))
    if delta_e_after is not None and float(delta_e_after) > de_thresh:
        soft_warns.append("delta_e_warn")
    min_sharp = float(th.get("min_sharpness", 60.0))
    if roi_sharpness is not None and float(roi_sharpness) < min_sharp:
        soft_warns.append("low_sharpness")
    if perspective_skew is not None and float(perspective_skew) > MAX_SKEW_WARN:
        soft_warns.append("high_skew")
    _, bin_label = normalize_label(label)
    if bin_label == "uncertain":
        soft_warns.append("uncertain_label")

    if hard_fails:
        return "failed", hard_fails + excl_reasons + soft_warns
    if excl_reasons:
        return "excluded", excl_reasons + soft_warns
    if soft_warns:
        return "warn", soft_warns
    return "passed", []


def _get_batch_cached(
    batch_id: str | None,
    batch_cache: dict[str, dict[str, Any] | None] | None,
) -> dict[str, Any] | None:
    bid = str(batch_id or "").strip()
    if not bid:
        return None
    if batch_cache is not None and bid in batch_cache:
        return batch_cache[bid]
    batch = get_batch(bid)
    if batch_cache is not None:
        batch_cache[bid] = batch
    return batch


def _count_measured_patches(batch: dict[str, Any] | None) -> int:
    if not isinstance(batch, dict):
        return 0
    patches = batch.get("patches") or []
    count = 0
    if isinstance(patches, list):
        for p in patches:
            if (
                isinstance(p, dict)
                and p.get("L") is not None
                and p.get("a") is not None
                and p.get("b") is not None
            ):
                count += 1
    elif isinstance(patches, dict):
        for p in patches.values():
            if (
                isinstance(p, dict)
                and p.get("L") is not None
                and p.get("a") is not None
                and p.get("b") is not None
            ):
                count += 1
    return count


def _is_v2_batch(batch_id: str | None, batch: dict[str, Any] | None) -> bool:
    bid = str(batch_id or "").strip()
    if not bid:
        return False
    if "v2" in bid.lower():
        return True
    return isinstance(batch, dict) and batch.get("target_id") == "capture_target_v2_final"


def _atomic_save_image(im: Image.Image, dest: Path, *, fmt: str, **save_kwargs: Any) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        im.save(tmp, format=fmt, **save_kwargs)
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _parse_reasons(raw_json: str | None) -> list[str]:
    if not raw_json:
        return []
    try:
        data = json.loads(raw_json)
        return [str(x) for x in data] if isinstance(data, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _enrich_master_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    reasons = _parse_reasons(data.get("gate_reasons_json"))
    canon_label, bin_label = normalize_label(data.get("label"))
    return {
        "record_id": data["record_id"],
        "pipeline_version": data.get("pipeline_version") or "",
        "source_mtime": data.get("source_mtime"),
        "calibration_batch_id": data.get("calibration_batch_id") or "",
        "gate_status": data.get("gate_status") or "failed",
        "gate_reasons": reasons,
        "master_path": data.get("master_path"),
        "master_thumb_path": data.get("master_thumb_path"),
        "roi_size_px": int(data.get("roi_size_px") or DEFAULT_ROI_SIZE_PX),
        "inner_margin_mm": float(data.get("inner_margin_mm") or DEFAULT_INNER_MARGIN_MM),
        "px_per_mm": data.get("px_per_mm"),
        "perspective_skew": data.get("perspective_skew"),
        "orientation_rot_deg": int(data.get("orientation_rot_deg") or 0),
        "patches_used": int(data.get("patches_used") or 0),
        "patches_total": int(data.get("patches_total") or 18),
        "delta_e_before": data.get("delta_e_before"),
        "delta_e_after": data.get("delta_e_after"),
        "delta_e_max_after": data.get("delta_e_max_after"),
        "delta_e_warn": bool(data.get("delta_e_warn")),
        "roi_sharpness": data.get("roi_sharpness"),
        "roi_luma": data.get("roi_luma"),
        "roi_luma_std": data.get("roi_luma_std"),
        "roi_quad_spread": data.get("roi_quad_spread"),
        "color_norm_ok": bool(data.get("color_norm_ok")),
        "target_found": bool(data.get("target_found")),
        "processed_at": data.get("processed_at") or "",
        "day": data.get("day"),
        "created_at": data.get("created_at"),
        "created_sort": data.get("created_sort"),
        "operator": data.get("operator") or "",
        "label": data.get("label"),
        "canonical_label": canon_label,
        "binary_label": bin_label,
        "fabric_type": data.get("fabric_type"),
        "fabric_color": data.get("fabric_color"),
        "fabric_state": data.get("fabric_state"),
        "parti_no": data.get("parti_no") or "",
        "train_eligible": bool(data.get("train_eligible")),
        "curated_excluded": bool(data.get("curated_excluded")),
        "client_type": data.get("client_type"),
        "label_note": data.get("label_note") or "",
        "folder": data.get("folder"),
        "image_path": data.get("image_path"),
        "thumb_path": data.get("thumb_path"),
    }


def process_record_master(
    record_id: str,
    *,
    force: bool = False,
    roi_size_px: int = DEFAULT_ROI_SIZE_PX,
    inner_margin_mm: float = DEFAULT_INNER_MARGIN_MM,
    batch_cache: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Run gate checks, 100x100 mm ROI crop, and 18-patch 3x3 CCM normalization for one record."""
    safe_rid = sanitize_record_id(record_id)
    if not safe_rid:
        return {"ok": False, "error": "geçersiz record_id", "record_id": record_id}

    item = get_record(safe_rid)
    if not item:
        return {"ok": False, "error": "kayıt yok", "record_id": safe_rid}

    rec = item["record"]
    img_str = item.get("image_path")
    img_path = Path(str(img_str)) if img_str else None
    image_exists = bool(img_path and img_path.is_file())
    source_mtime = float(img_path.stat().st_mtime) if image_exists and img_path is not None else None
    batch_id = str(rec.get("calibration_batch_id") or "").strip()

    init_db()
    if not force:
        with db_session() as conn:
            existing = conn.execute(
                "SELECT * FROM master_images WHERE record_id = ?", (safe_rid,)
            ).fetchone()
        if existing is not None:
            ex = dict(existing)
            same_ver = ex.get("pipeline_version") == PIPELINE_VERSION
            same_batch = (ex.get("calibration_batch_id") or "") == batch_id
            ex_mtime = ex.get("source_mtime")
            same_mtime = (
                (source_mtime is None and ex_mtime is None)
                or (
                    source_mtime is not None
                    and ex_mtime is not None
                    and abs(float(source_mtime) - float(ex_mtime)) < 0.01
                )
            )
            files_ok = True
            if ex.get("color_norm_ok"):
                mp = ex.get("master_path")
                tp = ex.get("master_thumb_path")
                files_ok = bool(mp and Path(str(mp)).is_file() and tp and Path(str(tp)).is_file())
            if same_ver and same_batch and same_mtime and files_ok:
                refreshed = refresh_master_gates(safe_rid, batch_cache=batch_cache)
                if refreshed is not None:
                    return {
                        "ok": True,
                        "skipped": True,
                        "record_id": safe_rid,
                        "gate_status": refreshed["gate_status"],
                        "gate_reasons": refreshed["gate_reasons"],
                        "master_path": refreshed.get("master_path"),
                        "delta_e_after": refreshed.get("delta_e_after"),
                    }

    batch = _get_batch_cached(batch_id, batch_cache)
    measured_patches = _count_measured_patches(batch)
    has_valid_calibration = measured_patches >= 6
    is_v2_batch = _is_v2_batch(batch_id, batch)

    target_found = False
    color_norm_ok = False
    px_per_mm: float | None = None
    perspective_skew: float | None = None
    orientation_rot_deg = 0
    patches_used = 0
    patches_total = 18
    delta_e_before: float | None = None
    delta_e_after: float | None = None
    delta_e_max_after: float | None = None
    delta_e_warn = False
    roi_sharpness: float | None = None
    roi_luma: float | None = None
    roi_luma_std: float | None = None
    roi_quad_spread: float | None = None
    master_path_str: str | None = None
    master_thumb_str: str | None = None

    if image_exists and img_path is not None and is_v2_batch and has_valid_calibration:
        with Image.open(img_path) as raw_im:
            rect = rectify_v2_target(
                raw_im,
                roi_size_px=roi_size_px,
                inner_margin_mm=inner_margin_mm,
                return_roi=True,
            )
            target_found = bool(rect.found and rect.roi_image is not None)
            if rect.found:
                px_per_mm = round(float(rect.px_per_mm), 3)
                perspective_skew = round(float(rect.perspective_skew), 4)
                orientation_rot_deg = int(rect.orientation_rot_deg or 0)

            if target_found:
                cnorm = normalize_roi_color(raw_im, rect, batch, allow_offset=False)
                patches_used = int(cnorm.patches_used or 0)
                patches_total = int(cnorm.patches_total or 18)
                if cnorm.ok and cnorm.normalized_roi is not None:
                    color_norm_ok = True
                    delta_e_before = round(float(cnorm.delta_e_before), 2)
                    delta_e_after = round(float(cnorm.delta_e_after), 2)
                    delta_e_max_after = round(float(cnorm.delta_e_max_after), 2)
                    delta_e_warn = bool(cnorm.delta_e_warn)

                    roi_stats = _analyze_roi_stats(cnorm.normalized_roi)
                    roi_sharpness = float(roi_stats["sharpness"])
                    roi_luma = float(roi_stats["luma"])
                    roi_luma_std = float(roi_stats["luma_std"])
                    roi_quad_spread = float(roi_stats["quad_spread"])

                    master_dest = MASTER_DIR / f"{safe_rid}.png"
                    thumb_dest = _thumb_dir() / f"{safe_rid}.jpg"
                    _atomic_save_image(cnorm.normalized_roi, master_dest, fmt="PNG")
                    thumb_im = cnorm.normalized_roi.convert("RGB").copy()
                    thumb_im.thumbnail((256, 256))
                    _atomic_save_image(thumb_im, thumb_dest, fmt="JPEG", quality=90)
                    master_path_str = str(master_dest)
                    master_thumb_str = str(thumb_dest)

    th = load_thresholds()
    gate_status, gate_reasons = _evaluate_gates(
        train_eligible=bool(rec.get("train_eligible")),
        curated_excluded=bool(item.get("curated_excluded")),
        label=rec.get("label"),
        hub_flags=rec.get("hub_flags"),
        image_exists=image_exists,
        is_v2_batch=is_v2_batch,
        has_valid_calibration=has_valid_calibration,
        target_found=target_found,
        color_norm_ok=color_norm_ok,
        delta_e_after=delta_e_after,
        roi_sharpness=roi_sharpness,
        perspective_skew=perspective_skew,
        thresholds=th,
    )

    now = _now()
    with db_session() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO master_images(
                record_id, pipeline_version, source_mtime, calibration_batch_id,
                gate_status, gate_reasons_json, master_path, master_thumb_path,
                roi_size_px, inner_margin_mm, px_per_mm, perspective_skew,
                orientation_rot_deg, patches_used, patches_total,
                delta_e_before, delta_e_after, delta_e_max_after, delta_e_warn,
                roi_sharpness, roi_luma, roi_luma_std, roi_quad_spread,
                color_norm_ok, target_found, processed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                safe_rid,
                PIPELINE_VERSION,
                source_mtime,
                batch_id,
                gate_status,
                json.dumps(gate_reasons, ensure_ascii=False),
                master_path_str,
                master_thumb_str,
                int(roi_size_px),
                float(inner_margin_mm),
                px_per_mm,
                perspective_skew,
                orientation_rot_deg,
                patches_used,
                patches_total,
                delta_e_before,
                delta_e_after,
                delta_e_max_after,
                1 if delta_e_warn else 0,
                roi_sharpness,
                roi_luma,
                roi_luma_std,
                roi_quad_spread,
                1 if color_norm_ok else 0,
                1 if target_found else 0,
                now,
            ),
        )

    return {
        "ok": True,
        "skipped": False,
        "record_id": safe_rid,
        "gate_status": gate_status,
        "gate_reasons": gate_reasons,
        "master_path": master_path_str,
        "master_thumb_path": master_thumb_str,
        "delta_e_after": delta_e_after,
        "color_norm_ok": color_norm_ok,
        "target_found": target_found,
    }


def refresh_master_gates(
    record_id: str,
    *,
    batch_cache: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any] | None:
    """Recompute gate_status and gate_reasons for an already-processed record."""
    safe_rid = sanitize_record_id(record_id)
    if not safe_rid:
        return None
    init_db()
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM master_images WHERE record_id = ?", (safe_rid,)
        ).fetchone()
    if row is None:
        return None

    item = get_record(safe_rid)
    if not item:
        return None
    rec = item["record"]
    batch_id = str(rec.get("calibration_batch_id") or "").strip()
    if batch_id != (row["calibration_batch_id"] or ""):
        res = process_record_master(safe_rid, force=True, batch_cache=batch_cache)
        if not res.get("ok"):
            return None
        return get_master(safe_rid)

    batch = _get_batch_cached(batch_id, batch_cache)
    has_valid_calibration = _count_measured_patches(batch) >= 6
    is_v2_batch = _is_v2_batch(batch_id, batch)
    img_str = item.get("image_path")
    image_exists = bool(img_str and Path(str(img_str)).is_file())
    th = load_thresholds()
    de_after = row["delta_e_after"]
    de_warn = bool(de_after is not None and float(de_after) > float(th.get("delta_e_warn", 8.0)))

    gate_status, gate_reasons = _evaluate_gates(
        train_eligible=bool(rec.get("train_eligible")),
        curated_excluded=bool(item.get("curated_excluded")),
        label=rec.get("label"),
        hub_flags=rec.get("hub_flags"),
        image_exists=image_exists,
        is_v2_batch=is_v2_batch,
        has_valid_calibration=has_valid_calibration,
        target_found=bool(row["target_found"]),
        color_norm_ok=bool(row["color_norm_ok"]),
        delta_e_after=de_after,
        roi_sharpness=row["roi_sharpness"],
        perspective_skew=row["perspective_skew"],
        thresholds=th,
    )

    with db_session() as conn:
        conn.execute(
            """
            UPDATE master_images
            SET gate_status = ?, gate_reasons_json = ?, delta_e_warn = ?
            WHERE record_id = ?
            """,
            (
                gate_status,
                json.dumps(gate_reasons, ensure_ascii=False),
                1 if de_warn else 0,
                safe_rid,
            ),
        )
    return get_master(safe_rid)


def prepare_all_masters(
    *,
    force: bool = False,
    limit: int | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Process pending (or all when force=True) indexed records into Master ROIs."""
    ensure_index()
    init_db()

    with db_session() as conn:
        conn.execute(
            "DELETE FROM master_images WHERE record_id NOT IN (SELECT record_id FROM records_index)"
        )
        rows = conn.execute(
            """
            SELECT r.record_id, r.calibration_batch_id,
                   m.pipeline_version, m.calibration_batch_id AS m_batch,
                   m.color_norm_ok, m.master_path, m.master_thumb_path
            FROM records_index r
            LEFT JOIN master_images m ON m.record_id = r.record_id
            ORDER BY r.created_sort DESC, r.record_id DESC
            """
        ).fetchall()

    pending_ids: list[str] = []
    skipped_count = 0
    for row in rows:
        rid = str(row["record_id"])
        if force:
            pending_ids.append(rid)
            continue
        needs = (
            row["pipeline_version"] != PIPELINE_VERSION
            or (row["m_batch"] or "") != (row["calibration_batch_id"] or "")
        )
        if not needs and row["color_norm_ok"]:
            mp = row["master_path"]
            tp = row["master_thumb_path"]
            if not (mp and Path(str(mp)).is_file() and tp and Path(str(tp)).is_file()):
                needs = True
        if needs:
            pending_ids.append(rid)
        else:
            skipped_count += 1

    if limit is not None and limit >= 0:
        pending_ids = pending_ids[: int(limit)]

    batch_cache: dict[str, dict[str, Any] | None] = {}
    counts = {"passed": 0, "warn": 0, "failed": 0, "excluded": 0}
    processed = 0
    errors: list[dict[str, str]] = []
    total_pending = len(pending_ids)

    for idx, rid in enumerate(pending_ids, start=1):
        if on_progress is not None:
            on_progress(idx, total_pending, rid)
        try:
            res = process_record_master(rid, force=force, batch_cache=batch_cache)
            if res.get("ok"):
                if res.get("skipped"):
                    skipped_count += 1
                else:
                    processed += 1
                    gs = str(res.get("gate_status") or "failed")
                    counts[gs] = counts.get(gs, 0) + 1
            else:
                errors.append({"record_id": rid, "error": str(res.get("error") or "hata")})
        except Exception as exc:  # noqa: BLE001
            errors.append({"record_id": rid, "error": str(exc)})

    return {
        "ok": len(errors) == 0,
        "total": len(rows),
        "processed": processed,
        "skipped": skipped_count,
        "passed": counts["passed"],
        "warn": counts["warn"],
        "failed": counts["failed"],
        "excluded": counts["excluded"],
        "errors": errors,
    }


def delete_master_artifacts(record_id: str) -> None:
    """Remove master_images row and derived PNG/thumb files (never touches raw inbox images)."""
    safe_rid = sanitize_record_id(record_id)
    init_db()
    with db_session() as conn:
        conn.execute("DELETE FROM master_images WHERE record_id = ?", (record_id,))
    if not safe_rid:
        return
    for p in (MASTER_DIR / f"{safe_rid}.png", _thumb_dir() / f"{safe_rid}.jpg"):
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass


_MASTER_SELECT = """
SELECT m.*,
       r.day, r.created_at, r.created_sort, r.operator, r.label,
       r.fabric_type, r.fabric_color, r.fabric_state, r.parti_no,
       r.train_eligible, r.client_type, r.label_note,
       r.folder, r.image_path, r.thumb_path,
       CASE WHEN e.record_id IS NULL THEN 0 ELSE 1 END AS curated_excluded
FROM master_images m
INNER JOIN records_index r ON r.record_id = m.record_id
LEFT JOIN curated_exclusions e ON e.record_id = r.record_id
"""


def get_master(record_id: str) -> dict[str, Any] | None:
    ensure_index()
    init_db()
    with db_session() as conn:
        row = conn.execute(
            _MASTER_SELECT + " WHERE m.record_id = ?", (record_id,)
        ).fetchone()
    if row is None:
        return None
    return _enrich_master_row(row)


def query_master_page(
    *,
    shelf: str = "passed",
    labels: list[str] | None = None,
    binary_class: str | None = None,
    fabric_type: str | None = None,
    fabric_color: str | None = None,
    fabric_state: str | None = None,
    batch_id: str | None = None,
    operator: str | None = None,
    search: str | None = None,
    max_delta_e: float | None = None,
    only_non_catalog_labels: bool = False,
    catalog_active_labels: set[str] | list[str] | None = None,
    sort_by: str = "newest",
    limit: int | None = MASTER_PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Query joined master_images + records_index with shelf, label, and metric filters."""
    ensure_index()
    init_db()

    clauses: list[str] = []
    params: list[Any] = []

    if shelf == "passed":
        clauses.append("m.gate_status = 'passed'")
    elif shelf == "warn":
        clauses.append("m.gate_status = 'warn'")
    elif shelf == "ready":
        clauses.append("m.gate_status IN ('passed', 'warn')")
    elif shelf == "defects":
        clauses.append(f"m.gate_status IN ('passed', 'warn') AND ({_DEFECT_SQL})")
    elif shelf == "normals":
        clauses.append(f"m.gate_status IN ('passed', 'warn') AND ({_NORMAL_SQL})")
    elif shelf == "failed":
        clauses.append("m.gate_status IN ('failed', 'excluded')")

    clean_labels = [str(lb) for lb in (labels or []) if lb]
    if clean_labels:
        placeholders = ", ".join("?" for _ in clean_labels)
        clauses.append(f"r.label IN ({placeholders})")
        params.extend(clean_labels)

    if binary_class == "normal":
        clauses.append(f"({_NORMAL_SQL})")
    elif binary_class == "defect":
        clauses.append(f"({_DEFECT_SQL})")
    elif binary_class == "uncertain":
        clauses.append(f"({_UNCERTAIN_SQL})")

    if fabric_type:
        clauses.append("r.fabric_type = ?")
        params.append(fabric_type)
    if fabric_color:
        clauses.append("r.fabric_color = ?")
        params.append(fabric_color)
    if fabric_state:
        clauses.append("r.fabric_state = ?")
        params.append(fabric_state)
    if batch_id:
        clauses.append("r.calibration_batch_id = ?")
        params.append(batch_id)
    if operator:
        if operator == "__empty__":
            clauses.append("trim(COALESCE(r.operator, '')) = ''")
        else:
            clauses.append("r.operator = ?")
            params.append(operator)
    if search and search.strip():
        q = f"%{search.strip()}%"
        clauses.append(
            "(r.record_id LIKE ? OR COALESCE(r.parti_no, '') LIKE ? "
            "OR COALESCE(r.label_note, '') LIKE ? OR COALESCE(r.label, '') LIKE ?)"
        )
        params.extend([q, q, q, q])
    if max_delta_e is not None and float(max_delta_e) > 0:
        clauses.append("m.delta_e_after IS NOT NULL AND m.delta_e_after <= ?")
        params.append(float(max_delta_e))
    if only_non_catalog_labels:
        active_set = sorted({str(x) for x in (catalog_active_labels or []) if x})
        if active_set:
            placeholders = ", ".join("?" for _ in active_set)
            clauses.append(
                f"(trim(COALESCE(r.label, '')) = '' OR r.label NOT IN ({placeholders}))"
            )
            params.extend(active_set)
        else:
            clauses.append("trim(COALESCE(r.label, '')) = ''")

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""

    order_map = {
        "newest": "r.created_sort DESC, r.record_id DESC",
        "delta_e_desc": "COALESCE(m.delta_e_after, -1.0) DESC, r.created_sort DESC",
        "sharpness_asc": "CASE WHEN m.roi_sharpness IS NULL THEN 1 ELSE 0 END ASC, m.roi_sharpness ASC, r.created_sort DESC",
        "label_asc": "LOWER(COALESCE(r.label, '')) ASC, r.created_sort DESC",
    }
    order_sql = order_map.get(sort_by, order_map["newest"])

    with db_session() as conn:
        total = int(
            conn.execute(
                "SELECT COUNT(*) AS n "
                "FROM master_images m "
                "INNER JOIN records_index r ON r.record_id = m.record_id "
                "LEFT JOIN curated_exclusions e ON e.record_id = r.record_id"
                + where_sql,
                params,
            ).fetchone()["n"]
        )
        sql = _MASTER_SELECT + where_sql + f" ORDER BY {order_sql}"
        page_params = list(params)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            page_params.extend([int(limit), int(offset)])
        rows = conn.execute(sql, page_params).fetchall()

    return [_enrich_master_row(r) for r in rows], total


def master_stats() -> dict[str, Any]:
    """Return aggregate gate counts, ready defect/normal split, and mean ΔE00."""
    ensure_index()
    init_db()
    with db_session() as conn:
        total_indexed = int(
            conn.execute("SELECT COUNT(*) AS n FROM records_index").fetchone()["n"]
        )
        row = conn.execute(
            f"""
            SELECT
              COUNT(*) AS processed,
              SUM(CASE WHEN m.gate_status = 'passed' THEN 1 ELSE 0 END) AS passed,
              SUM(CASE WHEN m.gate_status = 'warn' THEN 1 ELSE 0 END) AS warn,
              SUM(CASE WHEN m.gate_status IN ('passed', 'warn') THEN 1 ELSE 0 END) AS ready,
              SUM(CASE WHEN m.gate_status = 'failed' THEN 1 ELSE 0 END) AS failed,
              SUM(CASE WHEN m.gate_status = 'excluded' THEN 1 ELSE 0 END) AS excluded,
              SUM(CASE WHEN m.gate_status IN ('passed', 'warn') AND ({_DEFECT_SQL}) THEN 1 ELSE 0 END) AS defects_ready,
              SUM(CASE WHEN m.gate_status IN ('passed', 'warn') AND ({_NORMAL_SQL}) THEN 1 ELSE 0 END) AS normals_ready,
              AVG(CASE WHEN m.gate_status IN ('passed', 'warn') AND m.delta_e_after IS NOT NULL THEN m.delta_e_after END) AS mean_de
            FROM master_images m
            INNER JOIN records_index r ON r.record_id = m.record_id
            """
        ).fetchone()
        pending = int(
            conn.execute(
                """
                SELECT COUNT(*) AS n
                FROM records_index r
                LEFT JOIN master_images m ON m.record_id = r.record_id
                WHERE m.record_id IS NULL
                   OR m.pipeline_version != ?
                   OR COALESCE(m.calibration_batch_id, '') != COALESCE(r.calibration_batch_id, '')
                """,
                (PIPELINE_VERSION,),
            ).fetchone()["n"]
        )
        lbl_rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(trim(r.label), ''), '?') AS k, COUNT(*) AS n
            FROM master_images m
            INNER JOIN records_index r ON r.record_id = m.record_id
            WHERE m.gate_status IN ('passed', 'warn')
            GROUP BY k
            ORDER BY n DESC
            """
        ).fetchall()

    processed = int(row["processed"] or 0)
    mean_de = row["mean_de"]
    return {
        "total_indexed": total_indexed,
        "processed": processed,
        "pending": pending,
        "passed": int(row["passed"] or 0),
        "warn": int(row["warn"] or 0),
        "ready": int(row["ready"] or 0),
        "failed": int(row["failed"] or 0),
        "excluded": int(row["excluded"] or 0),
        "defects_ready": int(row["defects_ready"] or 0),
        "normals_ready": int(row["normals_ready"] or 0),
        "mean_delta_e_after": round(float(mean_de), 2) if mean_de is not None else None,
        "by_label_ready": {str(r["k"]): int(r["n"]) for r in lbl_rows},
    }


def bulk_update_labels(
    record_ids: list[str],
    *,
    label: str | None = None,
    fabric_type: str | None = None,
    fabric_color: str | None = None,
    fabric_state: str | None = None,
    action: str | None = None,
) -> dict[str, Any]:
    """Apply label/catalog metadata updates or curated include/exclude in bulk."""
    patch: dict[str, Any] = {}
    if label is not None and label != "":
        patch["label"] = label
    if fabric_type is not None and fabric_type != "":
        patch["fabric_type"] = fabric_type
    if fabric_color is not None and fabric_color != "":
        patch["fabric_color"] = fabric_color
    if fabric_state is not None and fabric_state != "":
        patch["fabric_state"] = fabric_state

    updated = 0
    errors: list[dict[str, str]] = []
    for rid in record_ids:
        if patch:
            res = update_record(rid, patch)
            if not res.get("ok"):
                errors.append({"record_id": rid, "error": str(res.get("error") or "güncellenemedi")})
                continue
        if action == "exclude":
            res = exclude_from_curated(rid, reason="master_gallery")
            if not res.get("ok"):
                errors.append({"record_id": rid, "error": str(res.get("error") or "çıkarılamadı")})
                continue
        elif action == "include":
            res = include_in_curated(rid)
            if not res.get("ok"):
                errors.append({"record_id": rid, "error": str(res.get("error") or "alınamadı")})
                continue

        existing = get_master(rid)
        if existing is None or (action == "include" and not existing.get("master_path")):
            process_record_master(rid, force=False)
        else:
            refresh_master_gates(rid)
        updated += 1

    return {"ok": len(errors) == 0, "updated": updated, "errors": errors}
