"""Inbox sahne kayıtları: listele, oku, güncelle, sil, curated çıkar.

Galeri sorguları `records_index` üzerinden sayfalanır. Inbox ağacı yalnızca
indeks boşken veya Laboratuvar “indeksi yenile” ile okunur.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps

from db import ROOT, db_session, get_meta, init_db, set_meta
from validators import normalize_parti_no, validate_parti_no

INBOX = ROOT / "inbox"
IST = ZoneInfo("Europe/Istanbul")
PAGE_SIZE = 48
FIELD_KIND = {
    "fabric_state": "fabric_state",
    "label": "label",
    "fabric_type": "fabric_type",
    "fabric_color": "fabric_color",
}
_DEFECT_SKIP = ("normal_kumas", "belirsiz")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_record_dirs() -> list[Path]:
    if not INBOX.exists():
        return []
    dirs: list[Path] = []
    for day in sorted(INBOX.iterdir()):
        if not day.is_dir():
            continue
        for folder in day.iterdir():
            if folder.is_dir() and (folder / "record.json").exists():
                dirs.append(folder)
    return dirs


def load_record(folder: Path) -> dict[str, Any]:
    return json.loads((folder / "record.json").read_text(encoding="utf-8"))


def save_record(folder: Path, record: dict[str, Any]) -> None:
    target = folder / "record.json"
    tmp = folder / "record.json.tmp"
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def _indexed_folder(record_id: str) -> Path | None:
    try:
        init_db()
        with db_session() as conn:
            row = conn.execute(
                "SELECT folder FROM records_index WHERE record_id = ?",
                (record_id,),
            ).fetchone()
    except Exception:
        return None
    if not row or not row["folder"]:
        return None
    folder = Path(str(row["folder"]))
    if (folder / "record.json").is_file():
        return folder
    return None


def find_record_folder(record_id: str) -> Path | None:
    """Mevcut record_id klasörünü indeks veya gün klasörleri içinde bul."""
    if not record_id:
        return None
    indexed = _indexed_folder(record_id)
    if indexed is not None:
        return indexed
    if not INBOX.exists():
        return None
    for day in sorted(INBOX.iterdir(), reverse=True):
        if not day.is_dir():
            continue
        direct = day / record_id
        if direct.is_dir() and (direct / "record.json").exists():
            return direct
    for folder in list_record_dirs():
        try:
            rec = load_record(folder)
        except (json.JSONDecodeError, OSError):
            continue
        if str(rec.get("record_id") or folder.name) == record_id:
            return folder
    return None


def _sidecar_name(name: str) -> bool:
    low = name.lower()
    return low == "thumb.jpg" or low.startswith("as_uploaded")


def image_path(folder: Path, record: dict[str, Any] | None = None) -> Path | None:
    rec = record or load_record(folder)
    name = rec.get("stored_image") or (rec.get("capture") or {}).get("image_file")
    folder_resolved = folder.resolve()
    if name and not _sidecar_name(Path(str(name)).name):
        candidate = (folder / Path(str(name)).name).resolve()
        if candidate.is_relative_to(folder_resolved) and candidate.is_file():
            return candidate
    pictures = (
        sorted(folder.glob("*.jpg"))
        + sorted(folder.glob("*.jpeg"))
        + sorted(folder.glob("*.png"))
    )
    for path in pictures:
        if not _sidecar_name(path.name):
            return path
    return None


def _created_sort(value: str | None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) >= 5 and text[-5] in "+-" and text[-3] != ":":
        text = text[:-2] + ":" + text[-2:]
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _yeniler_bounds() -> tuple[str, str]:
    now = datetime.now(IST)
    start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = start_today - timedelta(days=1)
    end = start_today + timedelta(days=1)
    fmt = "%Y-%m-%dT%H:%M:%S"
    return (
        start.astimezone(timezone.utc).strftime(fmt),
        end.astimezone(timezone.utc).strftime(fmt),
    )


def bake_exif_upright(path: Path) -> bool:
    """EXIF yönü 1 değilse pikseli dikler. Yön zaten düzse dosyaya yazmaz."""
    path = Path(path)
    if not path.is_file():
        return False
    tmp = path.with_name(path.name + ".upright.tmp")
    try:
        with Image.open(path) as im:
            try:
                orient = int(im.getexif().get(274, 1) or 1)
            except Exception:
                orient = 1
            if orient == 1:
                return False
            upright = ImageOps.exif_transpose(im)
            upright.load()
            suffix = path.suffix.lower()
            if suffix in {".jpg", ".jpeg"}:
                upright.convert("RGB").save(tmp, format="JPEG", quality=92)
            else:
                upright.save(tmp, format=im.format or "PNG")
        os.replace(tmp, path)
        return True
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_thumb(image: Path, folder: Path) -> Path | None:
    """240 px küçük resim. Orijinal dosyayı değiştirmez."""
    image = Path(image)
    if not image.is_file():
        return None
    dest = folder / "thumb.jpg"
    tmp = folder / "thumb.jpg.tmp"
    try:
        with Image.open(image) as im:
            frame = ImageOps.exif_transpose(im).convert("RGB")
            frame.thumbnail((240, 240))
            frame.save(tmp, format="JPEG", quality=80)
        os.replace(tmp, dest)
        return dest
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _orientation_of(record: dict[str, Any]) -> int:
    qc = record.get("hub_qc") or {}
    rect = qc.get("target_rectify") or {}
    try:
        return int(rect.get("orientation_rot_deg") or 0)
    except (TypeError, ValueError):
        return 0


def _index_tuple(folder: Path, record: dict[str, Any]) -> tuple[Any, ...]:
    codes = record.get("fabric_codes") if isinstance(record.get("fabric_codes"), dict) else {}
    capture = record.get("capture") if isinstance(record.get("capture"), dict) else {}
    img = image_path(folder, record)
    thumb = folder / "thumb.jpg"
    created = str(record.get("created_at") or record.get("received_at") or "")
    return (
        str(record.get("record_id") or folder.name),
        folder.parent.name,
        created,
        _created_sort(created),
        str(record.get("operator") or "").strip(),
        record.get("label"),
        record.get("fabric_type"),
        record.get("fabric_color"),
        record.get("fabric_state"),
        (codes.get("parti_no") or "") if isinstance(codes, dict) else "",
        record.get("calibration_batch_id"),
        1 if record.get("train_eligible") else 0,
        capture.get("client_type"),
        _orientation_of(record),
        record.get("label_note") or "",
        str(folder),
        str(img) if img else None,
        str(thumb) if thumb.is_file() else None,
    )


def upsert_record_index(folder: Path, record: dict[str, Any] | None = None) -> None:
    folder = Path(folder)
    rec = record if record is not None else load_record(folder)
    init_db()
    with db_session() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO records_index(
                record_id, day, created_at, created_sort, operator, label,
                fabric_type, fabric_color, fabric_state, parti_no,
                calibration_batch_id, train_eligible, client_type,
                orientation_rot_deg, label_note, folder, image_path, thumb_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            _index_tuple(folder, rec),
        )


def _drop_index_row(record_id: str) -> None:
    init_db()
    with db_session() as conn:
        conn.execute("DELETE FROM records_index WHERE record_id = ?", (record_id,))


def index_is_built() -> bool:
    init_db()
    with db_session() as conn:
        return get_meta(conn, "records_index_built") == "1"


def rebuild_index() -> int:
    """JSON alanlarından indeks kurar. Görüntü dosyalarını silmez ve yeniden kodlamaz."""
    init_db()
    seen: set[str] = set()
    last_day = ""
    with db_session() as conn:
        for folder in list_record_dirs():
            try:
                rec = load_record(folder)
            except (json.JSONDecodeError, OSError):
                continue
            row = _index_tuple(folder, rec)
            seen.add(str(row[0]))
            last_day = max(last_day, str(row[1] or ""))
            conn.execute(
                """
                INSERT OR REPLACE INTO records_index(
                    record_id, day, created_at, created_sort, operator, label,
                    fabric_type, fabric_color, fabric_state, parti_no,
                    calibration_batch_id, train_eligible, client_type,
                    orientation_rot_deg, label_note, folder, image_path, thumb_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
        existing = [r["record_id"] for r in conn.execute("SELECT record_id FROM records_index")]
        for rid in existing:
            if rid not in seen:
                conn.execute("DELETE FROM records_index WHERE record_id = ?", (rid,))
        set_meta(conn, "records_index_built", "1")
        set_meta(conn, "records_index_count", str(len(seen)))
        set_meta(conn, "records_index_last_day", last_day)
    return len(seen)


def ensure_index() -> int:
    if index_is_built():
        return 0
    return rebuild_index()


def _row_item(row: Any) -> dict[str, Any]:
    data = dict(row)
    return {
        "record_id": data["record_id"],
        "folder": data["folder"],
        "day": data.get("day"),
        "image_path": data.get("image_path"),
        "thumb_path": data.get("thumb_path"),
        "train_eligible": bool(data.get("train_eligible")),
        "curated_excluded": bool(data.get("curated_excluded")),
        "label": data.get("label"),
        "fabric_type": data.get("fabric_type"),
        "fabric_color": data.get("fabric_color"),
        "fabric_state": data.get("fabric_state"),
        "calibration_batch_id": data.get("calibration_batch_id"),
        "parti_no": data.get("parti_no"),
        "created_at": data.get("created_at"),
        "created_sort": data.get("created_sort"),
        "client_type": data.get("client_type"),
        "operator": data.get("operator") or "",
        "label_note": data.get("label_note") or "",
        "orientation_rot_deg": int(data.get("orientation_rot_deg") or 0),
    }


_SELECT = """
SELECT r.*, CASE WHEN e.record_id IS NULL THEN 0 ELSE 1 END AS curated_excluded
FROM records_index r
LEFT JOIN curated_exclusions e ON e.record_id = r.record_id
"""


def _where(
    *,
    batch_id: str | None = None,
    label: str | None = None,
    fabric_type: str | None = None,
    fabric_color: str | None = None,
    fabric_state: str | None = None,
    train_eligible: bool | None = None,
    parti_no: str | None = None,
    excluded_only: bool | None = None,
    album: str | None = None,
    operator: str | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if batch_id:
        clauses.append("r.calibration_batch_id = ?")
        params.append(batch_id)
    if label:
        clauses.append("r.label = ?")
        params.append(label)
    if fabric_type:
        clauses.append("r.fabric_type = ?")
        params.append(fabric_type)
    if fabric_color:
        clauses.append("r.fabric_color = ?")
        params.append(fabric_color)
    if fabric_state:
        clauses.append("r.fabric_state = ?")
        params.append(fabric_state)
    if train_eligible is not None:
        clauses.append("r.train_eligible = ?")
        params.append(1 if train_eligible else 0)
    if parti_no:
        clauses.append("instr(upper(COALESCE(r.parti_no, '')), upper(?)) > 0")
        params.append(parti_no.strip())
    if excluded_only is True:
        clauses.append("e.record_id IS NOT NULL")
    elif excluded_only is False:
        clauses.append("e.record_id IS NULL")
    if album == "yeniler":
        start, end = _yeniler_bounds()
        clauses.append("r.created_sort >= ? AND r.created_sort < ?")
        params.extend([start, end])
    elif album == "hatalilar":
        clauses.append(
            "r.label IS NOT NULL AND trim(r.label) != '' AND r.label NOT IN (?, ?)"
        )
        params.extend(list(_DEFECT_SKIP))
    elif album == "arsiv":
        clauses.append("r.train_eligible = 0")
    elif album == "dondur":
        clauses.append("r.orientation_rot_deg IN (90, 180, 270)")
    elif album == "benimkiler":
        if not operator or operator == "__empty__":
            clauses.append("trim(COALESCE(r.operator, '')) = ''")
        else:
            clauses.append("r.operator = ?")
            params.append(operator)
    sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return sql, params


def query_records_page(
    *,
    batch_id: str | None = None,
    label: str | None = None,
    fabric_type: str | None = None,
    fabric_color: str | None = None,
    fabric_state: str | None = None,
    train_eligible: bool | None = None,
    parti_no: str | None = None,
    excluded_only: bool | None = None,
    album: str | None = None,
    operator: str | None = None,
    limit: int | None = PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    ensure_index()
    where, params = _where(
        batch_id=batch_id,
        label=label,
        fabric_type=fabric_type,
        fabric_color=fabric_color,
        fabric_state=fabric_state,
        train_eligible=train_eligible,
        parti_no=parti_no,
        excluded_only=excluded_only,
        album=album,
        operator=operator,
    )
    init_db()
    with db_session() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) AS n FROM records_index r LEFT JOIN curated_exclusions e ON e.record_id = r.record_id{where}", params).fetchone()["n"]
        )
        sql = _SELECT + where + " ORDER BY r.created_sort DESC, r.record_id DESC"
        page_params = list(params)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            page_params.extend([int(limit), int(offset)])
        rows = conn.execute(sql, page_params).fetchall()
    return [_row_item(r) for r in rows], total


def list_operators() -> list[str]:
    ensure_index()
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT operator FROM records_index
            WHERE trim(COALESCE(operator, '')) != ''
            ORDER BY operator
            """
        ).fetchall()
    return [str(r["operator"]) for r in rows]


def album_counts(*, operator: str | None = None) -> dict[str, int]:
    ensure_index()
    start, end = _yeniler_bounds()
    if not operator or operator == "__empty__":
        mine_sql = "SUM(CASE WHEN trim(COALESCE(operator, '')) = '' THEN 1 ELSE 0 END)"
        mine_params: list[Any] = []
    else:
        mine_sql = "SUM(CASE WHEN operator = ? THEN 1 ELSE 0 END)"
        mine_params = [operator]
    with db_session() as conn:
        row = conn.execute(
            f"""
            SELECT
              COUNT(*) AS tumu,
              SUM(CASE WHEN created_sort >= ? AND created_sort < ? THEN 1 ELSE 0 END) AS yeniler,
              SUM(CASE WHEN label IS NOT NULL AND trim(label) != '' AND label NOT IN (?, ?) THEN 1 ELSE 0 END) AS hatalilar,
              SUM(CASE WHEN train_eligible = 0 THEN 1 ELSE 0 END) AS arsiv,
              SUM(CASE WHEN orientation_rot_deg IN (90, 180, 270) THEN 1 ELSE 0 END) AS dondur,
              {mine_sql} AS benimkiler
            FROM records_index
            """,
            [start, end, *_DEFECT_SKIP, *mine_params],
        ).fetchone()
    return {key: int(row[key] or 0) for key in ("tumu", "yeniler", "hatalilar", "arsiv", "dondur", "benimkiler")}


def ensure_thumbs(items: list[dict[str, Any]]) -> None:
    """Görünen sayfadaki eksik küçük resimleri yazar. Orijinal JPEG'e dokunmaz."""
    for it in items:
        folder = Path(str(it.get("folder") or ""))
        thumb = folder / "thumb.jpg"
        if thumb.is_file():
            it["thumb_path"] = str(thumb)
            continue
        src = it.get("image_path")
        if not src or not Path(str(src)).is_file():
            continue
        written = write_thumb(Path(str(src)), folder)
        if written is None:
            continue
        it["thumb_path"] = str(written)
        init_db()
        with db_session() as conn:
            conn.execute(
                "UPDATE records_index SET thumb_path = ? WHERE record_id = ?",
                (str(written), it["record_id"]),
            )


def search_records(text: str, *, limit: int = 30, record_id: str | None = None) -> list[dict[str, Any]]:
    ensure_index()
    text = (text or "").strip()
    with db_session() as conn:
        if text:
            like = f"%{text}%"
            rows = conn.execute(
                _SELECT
                + """
                WHERE r.record_id LIKE ? OR r.operator LIKE ? OR COALESCE(r.parti_no, '') LIKE ?
                   OR COALESCE(r.label, '') LIKE ?
                ORDER BY r.created_sort DESC
                LIMIT ?
                """,
                (like, like, like, like, int(limit)),
            ).fetchall()
            return [_row_item(r) for r in rows]
        rows = conn.execute(
            _SELECT + " ORDER BY r.created_sort DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        items = [_row_item(r) for r in rows]
        if record_id and all(it["record_id"] != record_id for it in items):
            one = conn.execute(_SELECT + " WHERE r.record_id = ?", (record_id,)).fetchone()
            if one:
                items.insert(0, _row_item(one))
        return items


def list_records(
    *,
    batch_id: str | None = None,
    label: str | None = None,
    fabric_type: str | None = None,
    fabric_color: str | None = None,
    train_eligible: bool | None = None,
    parti_no: str | None = None,
    excluded_only: bool | None = None,
) -> list[dict[str, Any]]:
    items, _total = query_records_page(
        batch_id=batch_id,
        label=label,
        fabric_type=fabric_type,
        fabric_color=fabric_color,
        train_eligible=train_eligible,
        parti_no=parti_no,
        excluded_only=excluded_only,
        limit=None,
        offset=0,
    )
    return items


def get_record(record_id: str) -> dict[str, Any] | None:
    ensure_index()
    init_db()
    with db_session() as conn:
        row = conn.execute(_SELECT + " WHERE r.record_id = ?", (record_id,)).fetchone()
    folder: Path | None
    if row:
        folder = Path(str(row["folder"]))
        if not (folder / "record.json").is_file():
            folder = find_record_folder(record_id)
    else:
        folder = find_record_folder(record_id)
    if folder is None or not (folder / "record.json").is_file():
        return None
    try:
        rec = load_record(folder)
    except (json.JSONDecodeError, OSError):
        return None
    if row is None or not (Path(str(row["folder"])) / "record.json").is_file():
        upsert_record_index(folder, rec)
        with db_session() as conn:
            row = conn.execute(_SELECT + " WHERE r.record_id = ?", (record_id,)).fetchone()
    if row is None:
        return None
    item = _row_item(row)
    img = image_path(folder, rec)
    item["image_path"] = str(img) if img else None
    item["record"] = rec
    item["folder"] = str(folder)
    return item


def update_record(record_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    folder = find_record_folder(record_id)
    if not folder:
        return {"ok": False, "error": "kayıt yok"}
    rec = load_record(folder)
    if "fabric_codes" in patch and isinstance(patch["fabric_codes"], dict):
        if "parti_no" in patch["fabric_codes"]:
            parti_norm = normalize_parti_no(patch["fabric_codes"].get("parti_no"))
            ok_p, err_p = validate_parti_no(parti_norm)
            if not ok_p:
                return {"ok": False, "error": err_p or "geçersiz parti_no"}
    for key in (
        "fabric_state",
        "label",
        "fabric_type",
        "fabric_color",
        "label_note",
        "operator",
        "calibration_batch_id",
        "train_eligible",
        "hub_qc",
        "hub_rotation_deg",
    ):
        if key in patch:
            rec[key] = patch[key]
    if "fabric_codes" in patch and isinstance(patch["fabric_codes"], dict):
        codes = dict(rec.get("fabric_codes") or {})
        incoming = dict(patch["fabric_codes"])
        if "parti_no" in incoming:
            incoming["parti_no"] = normalize_parti_no(incoming.get("parti_no"))
        codes.update(incoming)
        rec["fabric_codes"] = codes
    if "hub_flags" in patch:
        rec["hub_flags"] = patch["hub_flags"]
    rec["hub_updated_at"] = _now()
    save_record(folder, rec)
    try:
        upsert_record_index(folder, rec)
    except Exception:
        pass
    try:
        from master_store import refresh_master_gates

        refresh_master_gates(record_id)
    except Exception:
        pass
    return {"ok": True, "record": rec}


def delete_record(record_id: str) -> dict[str, Any]:
    folder = find_record_folder(record_id)
    if not folder:
        return {"ok": False, "error": "kayıt yok"}
    try:
        shutil.rmtree(folder)
    except OSError as exc:
        return {"ok": False, "error": f"klasör silinemedi: {exc}"}
    init_db()
    with db_session() as conn:
        conn.execute("DELETE FROM curated_exclusions WHERE record_id = ?", (record_id,))
        conn.execute("DELETE FROM records_index WHERE record_id = ?", (record_id,))
    try:
        from master_store import delete_master_artifacts

        delete_master_artifacts(record_id)
    except Exception:
        pass
    return {"ok": True, "deleted": record_id}


def exclude_from_curated(record_id: str, reason: str = "") -> dict[str, Any]:
    folder = find_record_folder(record_id)
    if not folder:
        return {"ok": False, "error": "kayıt yok"}
    # Soft: train_eligible false + exclusion table
    update_record(record_id, {"train_eligible": False})
    init_db()
    with db_session() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO curated_exclusions(record_id, excluded_at, reason)
            VALUES (?, ?, ?)
            """,
            (record_id, _now(), reason),
        )
    try:
        from master_store import refresh_master_gates

        refresh_master_gates(record_id)
    except Exception:
        pass
    return {"ok": True, "action": "excluded", "record_id": record_id}


def include_in_curated(record_id: str) -> dict[str, Any]:
    folder = find_record_folder(record_id)
    if not folder:
        return {"ok": False, "error": "kayıt yok"}
    update_record(record_id, {"train_eligible": True})
    init_db()
    with db_session() as conn:
        conn.execute("DELETE FROM curated_exclusions WHERE record_id = ?", (record_id,))
    try:
        from master_store import refresh_master_gates

        refresh_master_gates(record_id)
    except Exception:
        pass
    return {"ok": True, "action": "included", "record_id": record_id}


def _excluded_ids() -> set[str]:
    init_db()
    with db_session() as conn:
        rows = conn.execute("SELECT record_id FROM curated_exclusions").fetchall()
        return {r["record_id"] for r in rows}


def count_catalog_usage(kind: str, value: str) -> int:
    field = FIELD_KIND.get(kind)
    if not field:
        return 0
    ensure_index()
    with db_session() as conn:
        row = conn.execute(
            f"SELECT COUNT(*) AS n FROM records_index WHERE {field} = ?",
            (value,),
        ).fetchone()
    return int(row["n"] if row else 0)


def stats(items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if items is not None:
        by_label: dict[str, int] = {}
        by_client: dict[str, int] = {}
        eligible = 0
        for it in items:
            by_label[it.get("label") or "?"] = by_label.get(it.get("label") or "?", 0) + 1
            ct = it.get("client_type") or "unknown"
            by_client[ct] = by_client.get(ct, 0) + 1
            if it.get("train_eligible") and not it.get("curated_excluded"):
                eligible += 1
        return {
            "total": len(items),
            "train_eligible": eligible,
            "excluded": sum(1 for i in items if i.get("curated_excluded")),
            "by_label": by_label,
            "by_client": by_client,
        }
    ensure_index()
    with db_session() as conn:
        total = int(conn.execute("SELECT COUNT(*) AS n FROM records_index").fetchone()["n"])
        eligible = int(
            conn.execute(
                """
                SELECT COUNT(*) AS n FROM records_index r
                WHERE r.train_eligible = 1
                  AND NOT EXISTS (
                    SELECT 1 FROM curated_exclusions e WHERE e.record_id = r.record_id
                  )
                """
            ).fetchone()["n"]
        )
        excluded = int(
            conn.execute(
                """
                SELECT COUNT(*) AS n FROM curated_exclusions e
                WHERE EXISTS (SELECT 1 FROM records_index r WHERE r.record_id = e.record_id)
                """
            ).fetchone()["n"]
        )
        labels = conn.execute(
            """
            SELECT COALESCE(NULLIF(trim(label), ''), '?') AS k, COUNT(*) AS n
            FROM records_index GROUP BY k
            """
        ).fetchall()
        clients = conn.execute(
            """
            SELECT COALESCE(NULLIF(trim(client_type), ''), 'unknown') AS k, COUNT(*) AS n
            FROM records_index GROUP BY k
            """
        ).fetchall()
    return {
        "total": total,
        "train_eligible": eligible,
        "excluded": excluded,
        "by_label": {str(r["k"]): int(r["n"]) for r in labels},
        "by_client": {str(r["k"]): int(r["n"]) for r in clients},
    }


def _as_uploaded_path(image: Path) -> Path:
    return image.with_name(f"as_uploaded{image.suffix.lower() or '.jpg'}")


def rotate_record(record_id: str, degrees_ccw: int) -> dict[str, Any]:
    """Gösterilen JPEG'i saat yönünün tersine döndürür. İlk seferde as_uploaded kopyası kalır."""
    degrees = int(degrees_ccw) % 360
    if degrees not in (90, 180, 270):
        return {"ok": False, "error": "dönüş 90, 180 veya 270 olmalı"}
    folder = find_record_folder(record_id)
    if folder is None:
        return {"ok": False, "error": "kayıt yok"}
    rec = load_record(folder)
    img = image_path(folder, rec)
    if img is None:
        return {"ok": False, "error": "görüntü yok"}
    backup = _as_uploaded_path(img)
    if not backup.exists():
        shutil.copy2(img, backup)
    tmp = img.with_name(img.name + ".rot.tmp")
    try:
        with Image.open(img) as im:
            frame = ImageOps.exif_transpose(im).convert("RGB")
            turned = frame.rotate(degrees, expand=True)
            turned.save(tmp, format="JPEG", quality=92)
        os.replace(tmp, img)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    prior = int(rec.get("hub_rotation_deg") or 0)
    rec["hub_rotation_deg"] = (prior + degrees) % 360
    rec["hub_rotated_at"] = _now()
    try:
        from qc import analyze_image

        rec["hub_qc"] = analyze_image(img)
        rec.pop("hub_qc_error", None)
    except Exception as exc:  # noqa: BLE001
        rec["hub_qc_error"] = str(exc)
    rec["hub_updated_at"] = _now()
    save_record(folder, rec)
    write_thumb(img, folder)
    upsert_record_index(folder, rec)
    return {
        "ok": True,
        "record_id": record_id,
        "hub_rotation_deg": rec["hub_rotation_deg"],
        "orientation_rot_deg": _orientation_of(rec),
        "as_uploaded": str(backup),
    }
