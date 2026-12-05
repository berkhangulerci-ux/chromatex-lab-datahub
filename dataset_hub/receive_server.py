"""Dataset Hub API: upload + kalibrasyon + katalog + records + OTA.

  python receive_server.py
Tablet / istemciler: http://<PC_IP>:8787
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
import uvicorn

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from calibration_store import (  # noqa: E402
    create_batch,
    delete_batch,
    get_active_batch_id,
    get_batch,
    known_batch_ids,
    list_batches,
    save_patches_bulk,
    set_active_batch,
    upsert_patch,
)
from catalog_store import (  # noqa: E402
    active_values_map,
    add_item,
    delete_item,
    list_items,
    list_kinds,
    list_parti_prefixes,
    rename_display,
    set_active,
    upsert_parti_prefix,
)
from db import init_db  # noqa: E402
from hub_store import (  # noqa: E402
    bake_exif_upright,
    delete_record,
    exclude_from_curated,
    find_record_folder,
    get_record,
    include_in_curated,
    list_records,
    stats,
    update_record,
    upsert_record_index,
    write_thumb,
)
from apk_release import invalidate_apk_cache, resolve_latest_apk  # noqa: E402
from master_store import (  # noqa: E402
    MASTER_PAGE_SIZE,
    get_master,
    master_stats,
    prepare_all_masters,
    process_record_master,
    query_master_page,
)
from qc import analyze_image as run_image_qc  # noqa: E402
from validators import (  # noqa: E402
    ensure_client_type,
    normalize_parti_no,
    sanitize_filename,
    sanitize_record_id,
    validate_record_fields,
)

INBOX = ROOT / "inbox"
DEVICES = ROOT / "devices.json"
RELEASES = ROOT / "releases"
VERSION_FILE = RELEASES / "version.json"
APK_FILE = RELEASES / "chromatex-lab-latest.apk"

MAX_IMAGE_BYTES = 50 * 1024 * 1024
MAX_APK_BYTES = 150 * 1024 * 1024
MAX_QTX_BYTES = 20 * 1024 * 1024
_DEVICES_LOCK = threading.Lock()

INBOX.mkdir(parents=True, exist_ok=True)
RELEASES.mkdir(parents=True, exist_ok=True)
init_db()

app = FastAPI(title="Dataset Hub", version="1.1.0")


def _check_admin_key(request: Request) -> JSONResponse | None:
    """HUB_API_KEY env tanımlıysa yönetim/silme/OTA uçlarında X-Hub-Key doğrulaması yapar.
    Tanımlı değilse yerel fabrika LAN kullanımı için sürtünmesiz (açık) kalır.
    """
    expected = (os.environ.get("HUB_API_KEY") or "").strip()
    if not expected:
        return None
    supplied = (
        request.headers.get("X-Hub-Key")
        or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    )
    if not supplied or not secrets.compare_digest(supplied, expected):
        return JSONResponse({"ok": False, "error": "yetkisiz (X-Hub-Key gerekli)"}, status_code=401)
    return None


async def _read_json(request: Request) -> tuple[dict | list | None, JSONResponse | None]:
    try:
        return await request.json(), None
    except Exception as exc:  # noqa: BLE001
        return None, JSONResponse({"ok": False, "error": f"geçersiz JSON: {exc}"}, status_code=400)


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        finally:
            s.close()
    except OSError:
        pass
    # Air-gapped / internetsiz fabrika LAN fallback
    try:
        _, _, addrs = socket.gethostbyname_ex(socket.gethostname())
        for ip in addrs:
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def load_devices() -> dict:
    with _DEVICES_LOCK:
        if DEVICES.exists():
            try:
                return json.loads(DEVICES.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return {"devices": {}}
        return {"devices": {}}


def save_devices(data: dict) -> None:
    with _DEVICES_LOCK:
        tmp = DEVICES.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, DEVICES)


def _update_device(device_id: str, fields: dict) -> int:
    with _DEVICES_LOCK:
        data = {"devices": {}}
        if DEVICES.exists():
            try:
                data = json.loads(DEVICES.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {"devices": {}}
        devices = data.setdefault("devices", {})
        prev = devices.get(device_id, {})
        prev.update({k: v for k, v in fields.items() if v is not None})
        prev["device_id"] = device_id
        now = datetime.now(timezone.utc).isoformat()
        prev.setdefault("first_seen_at", now)
        devices[device_id] = prev
        tmp = DEVICES.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, DEVICES)
        return len(devices)


def default_version() -> dict:
    return {
        "version_code": 73,
        "version_name": "0.5.21",
        "notes": "Dataset Hub v1",
        "download_path": "/app/download",
    }


@app.get("/")
def root():
    ver = json.loads(VERSION_FILE.read_text(encoding="utf-8-sig")) if VERSION_FILE.exists() else default_version()
    return {
        "service": "dataset-hub",
        "upload": "/upload",
        "devices": "/devices",
        "calibration": "/calibration/active",
        "catalog": "/catalog",
        "records": "/records",
        "app_version": ver,
        "active_batch_id": get_active_batch_id(),
        "hint": f"Sunucu: http://{lan_ip()}:8787",
        "ui_hint": "streamlit run ui/app.py --server.port 8788",
        "inbox": str(INBOX),
    }


@app.post("/upload")
async def upload(
    record_json: str = Form(...),
    image: UploadFile = File(...),
):
    try:
        record = json.loads(record_json)
    except json.JSONDecodeError as exc:
        return JSONResponse(
            {"ok": False, "error": f"record_json JSON degil: {exc}"},
            status_code=400,
        )
    if not isinstance(record, dict):
        return JSONResponse({"ok": False, "error": "record_json nesne olmalı"}, status_code=400)

    if isinstance(record.get("fabric_codes"), dict) and "parti_no" in record["fabric_codes"]:
        record["fabric_codes"]["parti_no"] = normalize_parti_no(record["fabric_codes"].get("parti_no"))

    record = ensure_client_type(record, default="android")
    validation = validate_record_fields(
        record,
        known_batch_ids=known_batch_ids(),
        catalog=active_values_map(),
    )
    if not validation["ok"]:
        return JSONResponse(
            {"ok": False, "error": "; ".join(validation["errors"]), "validation": validation},
            status_code=400,
        )
    if validation["flags"]:
        record["hub_flags"] = validation["flags"]
        record["hub_warnings"] = validation["warnings"]

    raw_rid = record.get("record_id") or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    record_id = sanitize_record_id(str(raw_rid))
    if not record_id:
        return JSONResponse(
            {"ok": False, "error": "geçersiz record_id (yalnızca A-Z, 0-9, . _ -)"},
            status_code=400,
        )
    record["record_id"] = record_id

    try:
        payload = await image.read(MAX_IMAGE_BYTES + 1)
        if not payload:
            return JSONResponse({"ok": False, "error": "bos image"}, status_code=400)
        if len(payload) > MAX_IMAGE_BYTES:
            return JSONResponse(
                {"ok": False, "error": f"image çok büyük (max {MAX_IMAGE_BYTES // (1024 * 1024)} MB)"},
                status_code=413,
            )

        existing_folder = find_record_folder(record_id)
        if existing_folder is not None:
            dest = existing_folder
        else:
            day = datetime.now().strftime("%Y%m%d")
            dest = (INBOX / day / record_id).resolve()
            if not dest.is_relative_to(INBOX.resolve()):
                return JSONResponse({"ok": False, "error": "geçersiz hedef yol"}, status_code=400)
            dest.mkdir(parents=True, exist_ok=True)

        image_name = sanitize_filename(image.filename, default="capture.jpg")
        img_target = (dest / image_name).resolve()
        if not img_target.is_relative_to(dest.resolve()):
            return JSONResponse({"ok": False, "error": "geçersiz dosya adı"}, status_code=400)
        img_target.write_bytes(payload)
        try:
            bake_exif_upright(img_target)
        except Exception as exc:  # noqa: BLE001
            record["hub_exif_error"] = str(exc)

        record["received_at"] = datetime.now(timezone.utc).isoformat()
        record["stored_image"] = image_name
        if "client_train_eligible" not in record:
            record["client_train_eligible"] = record.get("train_eligible")

        qc_result: dict | None = None
        try:
            qc_result = run_image_qc(img_target, run_target_rectify=True)
            record["hub_qc"] = qc_result
            batch_id_str = str(record.get("calibration_batch_id") or "").lower()
            rect_info = qc_result.get("target_rectify") or {}
            if ("v2" in batch_id_str) and not rect_info.get("found"):
                flags = list(record.get("hub_flags") or [])
                if "target_not_found" not in flags:
                    flags.append("target_not_found")
                record["hub_flags"] = flags
        except Exception as qc_exc:  # noqa: BLE001
            record["hub_qc_error"] = str(qc_exc)

        rec_tmp = dest / "record.json.tmp"
        rec_tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(rec_tmp, dest / "record.json")
        try:
            write_thumb(img_target, dest)
            upsert_record_index(dest, record)
        except Exception as exc:  # noqa: BLE001
            print(f"INDEX WARN {record_id}: {exc}")

        master_info: dict | None = None
        try:
            master_info = process_record_master(record_id, force=True)
        except Exception as m_exc:  # noqa: BLE001
            print(f"MASTER WARN {record_id}: {m_exc}")

        capture_obj = record.get("capture") if isinstance(record.get("capture"), dict) else {}
        device_obj = capture_obj.get("device") if isinstance(capture_obj.get("device"), dict) else {}
        device_id = record.get("device_id") or device_obj.get("device_id")
        if device_id:
            _update_device(
                str(device_id),
                {
                    "last_upload_at": datetime.now(timezone.utc).isoformat(),
                    "last_record_id": record_id,
                    "client_type": capture_obj.get("client_type"),
                },
            )

        print(f"UPLOAD OK {record_id} bytes={len(payload)} -> {dest}")
        return JSONResponse(
            {
                "ok": True,
                "record_id": record_id,
                "path": str(dest),
                "validation": validation,
                "qc": qc_result,
                "master": master_info,
            }
        )
    except Exception as exc:  # noqa: BLE001
        print(f"UPLOAD FAIL: {exc}")
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)


# --- Devices / OTA (tablet) ---

@app.post("/devices/register")
async def register_device(request: Request):
    payload, err = await _read_json(request)
    if err or not isinstance(payload, dict):
        return err or JSONResponse({"ok": False, "error": "JSON nesne gerekli"}, status_code=400)
    device_id = str(payload.get("device_id") or "").strip()
    if not device_id:
        return JSONResponse({"ok": False, "error": "device_id required"}, status_code=400)
    fields = dict(payload)
    fields["last_seen_at"] = datetime.now(timezone.utc).isoformat()
    count = _update_device(device_id, fields)
    return {"ok": True, "device_id": device_id, "count": count}


@app.get("/devices")
def list_devices():
    data = load_devices()
    devices = sorted(
        data.get("devices", {}).values(),
        key=lambda d: d.get("last_seen_at") or "",
        reverse=True,
    )
    return {"count": len(devices), "devices": devices}


@app.get("/app/version")
def app_version(client_type: str = "android", force: bool = False):
    if client_type.strip().lower() == "ios":
        return {
            "platform": "ios",
            "ota_supported": False,
            "version_code": 0,
            "version_name": "",
            "notes": "iOS güncellemeleri TestFlight / App Store üzerinden dağıtılır.",
            "source": "ios_store",
        }
    info = resolve_latest_apk(refresh=True, force_refresh=force)
    if info.ok:
        return {"platform": "android", "ota_supported": True, **info.version_payload()}
    if VERSION_FILE.exists():
        return {
            "platform": "android",
            "ota_supported": True,
            **json.loads(VERSION_FILE.read_text(encoding="utf-8-sig")),
        }
    return {
        "platform": "android",
        "ota_supported": True,
        **default_version(),
        "source": "none",
        "message": info.message,
    }


@app.get("/app/download")
def app_download(force: bool = False):
    info = resolve_latest_apk(refresh=True, force_refresh=force)
    apk_path = Path(info.apk_path) if info.apk_path else APK_FILE
    if not info.ok or not apk_path.is_file():
        return JSONResponse(
            {
                "ok": False,
                "error": info.message or f"APK yok: {apk_path}",
                "source": info.source,
            },
            status_code=404,
        )
    ver = (info.version_name or "latest").strip() or "latest"
    safe_ver = "".join(c if c.isalnum() or c in "._-" else "_" for c in ver)
    download_name = f"chromatex-lab-{safe_ver}.apk"
    return FileResponse(
        apk_path,
        media_type="application/vnd.android.package-archive",
        filename=download_name,
    )


@app.get("/app/apk_info")
def app_apk_info(force: bool = False):
    """UI / ops: how the current APK was resolved (GitHub vs local)."""
    return resolve_latest_apk(refresh=True, force_refresh=force).to_dict()


@app.post("/app/publish")
async def publish_apk(
    request: Request,
    apk: UploadFile = File(...),
    version_code: int = Form(...),
    version_name: str = Form(...),
    notes: str = Form(""),
):
    auth_err = _check_admin_key(request)
    if auth_err:
        return auth_err
    raw = await apk.read(MAX_APK_BYTES + 1)
    if not raw:
        return JSONResponse({"ok": False, "error": "boş APK"}, status_code=400)
    if len(raw) > MAX_APK_BYTES:
        return JSONResponse({"ok": False, "error": "APK çok büyük"}, status_code=413)
    tmp_apk = APK_FILE.with_suffix(".apk.tmp")
    tmp_apk.write_bytes(raw)
    os.replace(tmp_apk, APK_FILE)
    meta = {
        "version_code": version_code,
        "version_name": version_name,
        "notes": notes,
        "download_path": "/app/download",
        "published_at": datetime.now(timezone.utc).isoformat(),
    }
    VERSION_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    invalidate_apk_cache()
    return {"ok": True, "meta": meta, "apk_size": APK_FILE.stat().st_size}


# --- Calibration ---

@app.get("/calibration/batches")
def api_list_batches():
    return {"batches": list_batches()}


@app.get("/calibration/batches/{batch_id}")
def api_get_batch(batch_id: str):
    batch = get_batch(batch_id)
    if not batch:
        return JSONResponse({"ok": False, "error": "yok"}, status_code=404)
    return batch


@app.post("/calibration/batches")
async def api_create_batch(request: Request):
    body, err = await _read_json(request)
    if err or not isinstance(body, dict):
        return err or JSONResponse({"ok": False, "error": "JSON nesne gerekli"}, status_code=400)
    return create_batch(
        body.get("batch_id", ""),
        target_id=body.get("target_id", "capture_target_v2_final"),
        printer=body.get("printer", ""),
        paper=body.get("paper", "A4"),
        measured_at=body.get("measured_at", ""),
        instrument=body.get("instrument", ""),
        illuminant=body.get("illuminant", "D65"),
        observer=body.get("observer", "10"),
        notes=body.get("notes", ""),
    )


@app.delete("/calibration/batches/{batch_id}")
def api_delete_batch(batch_id: str, request: Request, force: bool = False):
    auth_err = _check_admin_key(request)
    if auth_err:
        return auth_err
    return delete_batch(batch_id, force=force)


@app.post("/calibration/batches/{batch_id}/import_qtx")
async def api_import_qtx(batch_id: str, file: UploadFile = File(...)):
    from qtx_import import import_qtx_into_batch, parse_qtx_bytes

    raw = await file.read(MAX_QTX_BYTES + 1)
    if not raw:
        return JSONResponse({"ok": False, "error": "boş dosya"}, status_code=400)
    if len(raw) > MAX_QTX_BYTES:
        return JSONResponse({"ok": False, "error": "QTX dosyası çok büyük"}, status_code=413)
    try:
        measurements = parse_qtx_bytes(raw)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    result = import_qtx_into_batch(batch_id, measurements)
    result["filename"] = file.filename
    result["parsed"] = len(measurements)
    return result


@app.get("/calibration/active")
def api_active():
    bid = get_active_batch_id()
    batch = get_batch(bid) if bid else None
    return {"batch_id": bid, "batch": batch}


@app.post("/calibration/active")
async def api_set_active(request: Request):
    body, err = await _read_json(request)
    if err or not isinstance(body, dict):
        return err or JSONResponse({"ok": False, "error": "JSON nesne gerekli"}, status_code=400)
    return set_active_batch(str(body.get("batch_id") or ""))


@app.post("/calibration/batches/{batch_id}/patches")
async def api_patches(batch_id: str, request: Request):
    body, err = await _read_json(request)
    if err or body is None:
        return err or JSONResponse({"ok": False, "error": "JSON gerekli"}, status_code=400)
    if isinstance(body, list):
        return save_patches_bulk(batch_id, body)
    if not isinstance(body, dict) or not body.get("patch_id"):
        return JSONResponse({"ok": False, "error": "patch_id gerekli"}, status_code=400)
    return upsert_patch(
        batch_id,
        body["patch_id"],
        L=body.get("L"),
        a=body.get("a"),
        b=body.get("b"),
        X=body.get("X"),
        Y=body.get("Y"),
        Z=body.get("Z"),
        label=body.get("label"),
    )


# --- Catalog ---

@app.get("/catalog")
def api_catalog():
    return {
        "kinds": list_kinds(),
        "items": {k: list_items(k) for k in list_kinds()},
        "parti_prefixes": list_parti_prefixes(active_only=False),
    }


@app.post("/catalog/parti_prefixes")
async def api_parti_prefix(request: Request):
    body, err = await _read_json(request)
    if err or not isinstance(body, dict):
        return err or JSONResponse({"ok": False, "error": "JSON nesne gerekli"}, status_code=400)
    return upsert_parti_prefix(
        body.get("prefix", ""),
        body.get("meaning", ""),
        active=bool(body.get("active", True)),
    )


@app.post("/catalog/{kind}")
async def api_catalog_add(kind: str, request: Request):
    body, err = await _read_json(request)
    if err or not isinstance(body, dict):
        return err or JSONResponse({"ok": False, "error": "JSON nesne gerekli"}, status_code=400)
    return add_item(kind, body.get("value", ""), body.get("display_name"))


@app.patch("/catalog/{kind}/{value}")
async def api_catalog_patch(kind: str, value: str, request: Request):
    body, err = await _read_json(request)
    if err or not isinstance(body, dict):
        return err or JSONResponse({"ok": False, "error": "JSON nesne gerekli"}, status_code=400)
    res: dict | None = None
    if "display_name" in body:
        res = rename_display(kind, value, body["display_name"])
        if not res.get("ok"):
            return res
    if "active" in body:
        res = set_active(kind, value, bool(body["active"]))
        if not res.get("ok"):
            return res
    if res is not None:
        return res
    return {"ok": False, "error": "display_name veya active gerekli"}


@app.delete("/catalog/{kind}/{value}")
def api_catalog_delete(kind: str, value: str, request: Request):
    auth_err = _check_admin_key(request)
    if auth_err:
        return auth_err
    return delete_item(kind, value)


# --- Records ---

@app.get("/records")
def api_records(
    batch_id: str | None = None,
    label: str | None = None,
    fabric_type: str | None = None,
):
    all_items = list_records()
    filtered = [
        it
        for it in all_items
        if (not batch_id or it.get("calibration_batch_id") == batch_id)
        and (not label or it.get("label") == label)
        and (not fabric_type or it.get("fabric_type") == fabric_type)
    ]
    slim = [{k: v for k, v in it.items() if k != "record"} for it in filtered]
    return {"count": len(slim), "records": slim, "stats": stats(all_items)}


@app.get("/records/{record_id}")
def api_record(record_id: str):
    item = get_record(record_id)
    if not item:
        return JSONResponse({"ok": False, "error": "yok"}, status_code=404)
    return item


@app.get("/records/{record_id}/image")
def api_record_image(record_id: str):
    item = get_record(record_id)
    if not item or not item.get("image_path"):
        return JSONResponse({"ok": False, "error": "image yok"}, status_code=404)
    return FileResponse(item["image_path"])


@app.patch("/records/{record_id}")
async def api_patch_record(record_id: str, request: Request):
    body, err = await _read_json(request)
    if err or not isinstance(body, dict):
        return err or JSONResponse({"ok": False, "error": "JSON nesne gerekli"}, status_code=400)
    res = update_record(record_id, body)
    if not res.get("ok"):
        status = 404 if res.get("error") == "kayıt yok" else 400
        return JSONResponse(res, status_code=status)
    return res


@app.delete("/records/{record_id}")
def api_delete_record(record_id: str, request: Request):
    auth_err = _check_admin_key(request)
    if auth_err:
        return auth_err
    return delete_record(record_id)


@app.post("/records/{record_id}/exclude")
async def api_exclude(record_id: str, request: Request):
    body = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        parsed, err = await _read_json(request)
        if err:
            return err
        body = parsed if isinstance(parsed, dict) else {}
    return exclude_from_curated(record_id, reason=str((body or {}).get("reason") or ""))


@app.post("/records/{record_id}/include")
def api_include(record_id: str):
    return include_in_curated(record_id)


# --- Master ROI Gallery ---

@app.get("/master")
def api_master_list(
    shelf: str = "passed",
    label: str | None = None,
    fabric_type: str | None = None,
    fabric_color: str | None = None,
    fabric_state: str | None = None,
    batch_id: str | None = None,
    search: str | None = None,
    limit: int = MASTER_PAGE_SIZE,
    offset: int = 0,
):
    items, total = query_master_page(
        shelf=shelf,
        labels=[label] if label else None,
        fabric_type=fabric_type,
        fabric_color=fabric_color,
        fabric_state=fabric_state,
        batch_id=batch_id,
        search=search,
        limit=limit,
        offset=offset,
    )
    return {"total": total, "count": len(items), "items": items, "stats": master_stats()}


@app.post("/master/prepare")
def api_master_prepare(force: bool = False):
    return prepare_all_masters(force=force)


@app.get("/master/{record_id}")
def api_master_item(record_id: str):
    safe_rid = sanitize_record_id(record_id)
    if not safe_rid:
        return JSONResponse({"ok": False, "error": "geçersiz record_id"}, status_code=400)
    item = get_master(safe_rid)
    if not item:
        return JSONResponse({"ok": False, "error": "yok"}, status_code=404)
    return item


@app.get("/master/{record_id}/image")
def api_master_image(record_id: str):
    safe_rid = sanitize_record_id(record_id)
    if not safe_rid:
        return JSONResponse({"ok": False, "error": "geçersiz record_id"}, status_code=400)
    item = get_master(safe_rid)
    mp = item.get("master_path") if item else None
    if not mp or not Path(str(mp)).is_file():
        return JSONResponse({"ok": False, "error": "master image yok"}, status_code=404)
    return FileResponse(mp, media_type="image/png")


if __name__ == "__main__":
    if not VERSION_FILE.exists():
        VERSION_FILE.write_text(json.dumps(default_version(), indent=2), encoding="utf-8")
    apk_base = ROOT.parent / "mobile_capture" / "android" / "app" / "build" / "outputs" / "apk"
    for candidate in (
        apk_base / "kiosk" / "release" / "app-kiosk-release.apk",
        apk_base / "kiosk" / "debug" / "app-kiosk-debug.apk",
    ):
        if candidate.exists() and not APK_FILE.exists():
            shutil.copy2(candidate, APK_FILE)
            print(f"APK kopyalandi: {APK_FILE}")
            break
    init_db()
    ip = lan_ip()
    print(f"Dataset Hub API: http://{ip}:8787")
    print(f"UI: streamlit run ui/app.py --server.port 8788")
    print(f"DB: {ROOT / 'hub.sqlite'}")
    uvicorn.run(app, host="0.0.0.0", port=8787)
