"""Dataset Hub e2e: API + store + validation.

  python e2e_hub_test.py [--base http://127.0.0.1:8787]
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import uuid
from pathlib import Path

import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402


def _req(method: str, url: str, *, data: bytes | None = None, headers: dict | None = None, timeout: float = 30):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, body, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def wait_ready(base: str, tries: int = 40) -> None:
    for i in range(tries):
        try:
            code, body, _ = _req("GET", f"{base}/")
            if code == 200:
                print(f"API ready: {json.loads(body)}")
                return
        except Exception as exc:  # noqa: BLE001
            print(f"  wait {i+1}/{tries}: {exc}")
        time.sleep(0.5)
    raise SystemExit("API not ready")


def multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    boundary = f"----HubE2E{uuid.uuid4().hex}"
    lines: list[bytes] = []
    for name, value in fields.items():
        lines.append(f"--{boundary}".encode())
        lines.append(f'Content-Disposition: form-data; name="{name}"'.encode())
        lines.append(b"")
        lines.append(value.encode("utf-8"))
    for name, (filename, content, ctype) in files.items():
        lines.append(f"--{boundary}".encode())
        lines.append(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"'.encode()
        )
        lines.append(f"Content-Type: {ctype}".encode())
        lines.append(b"")
        lines.append(content)
    lines.append(f"--{boundary}--".encode())
    lines.append(b"")
    return b"\r\n".join(lines), f"multipart/form-data; boundary={boundary}"


def make_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (40, 90, 60)).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def assert_true(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def run(base: str) -> None:
    print("=== E2E Dataset Hub ===")
    wait_ready(base)
    passed = 0

    # 1) root + active calibration
    code, body, _ = _req("GET", f"{base}/")
    assert_true(code == 200, f"root {code}")
    root = json.loads(body)
    assert_true(root.get("service") == "dataset-hub", "service name")
    code, body, _ = _req("GET", f"{base}/calibration/active")
    assert_true(code == 200, "active calib")
    active = json.loads(body)
    batch_id = active.get("batch_id")
    assert_true(bool(batch_id), "active batch_id")
    print(f"[OK] active batch={batch_id}")
    passed += 1

    # 2) catalog
    code, body, _ = _req("GET", f"{base}/catalog")
    assert_true(code == 200, "catalog")
    cat = json.loads(body)
    assert_true("label" in cat.get("items", {}), "catalog labels")
    print(f"[OK] catalog kinds={list(cat['items'].keys())}")
    passed += 1

    # 3) upload happy path (pc_webcam + valid parti)
    record_id = str(uuid.uuid4())
    record = {
        "record_id": record_id,
        "created_at": "2026-11-17T15:00:00+0300",
        "operator": "e2e",
        "device_id": "e2e-pc",
        "calibration_batch_id": batch_id,
        "fabric_window_mm": 100,
        "train_eligible": False,
        "fabric_state": "ham",
        "label": "normal_kumas",
        "fabric_type": "Suprem",
        "fabric_color": "Ekru",
        "fabric_codes": {
            "orgu_kodu": "E2E",
            "sip_no": "",
            "isemri_no": "",
            "makina_no": "M1",
            "parti_no": "P1234567-01",
        },
        "capture": {
            "client_type": "pc_webcam",
            "device": {"device_id": "e2e-pc", "model": "E2E"},
            "camera": {},
            "light": {},
            "image_file": "e2e.jpg",
            "purpose": "scene_capture",
        },
    }
    payload, ctype = multipart(
        {"record_json": json.dumps(record)},
        {"image": ("e2e.jpg", make_jpeg(), "image/jpeg")},
    )
    code, body, _ = _req(
        "POST",
        f"{base}/upload",
        data=payload,
        headers={"Content-Type": ctype},
    )
    assert_true(code == 200, f"upload {code} {body[:200]}")
    up = json.loads(body)
    assert_true(up.get("ok") is True, f"upload ok {up}")
    assert_true(up.get("record_id") == record_id, "record_id match")
    print(f"[OK] upload {record_id}")
    passed += 1

    # 4) records list + get + image
    code, body, _ = _req("GET", f"{base}/records")
    assert_true(code == 200, "records list")
    listing = json.loads(body)
    assert_true(listing.get("count", 0) >= 1, "records count")
    ids = {r["record_id"] for r in listing.get("records", [])}
    assert_true(record_id in ids, "uploaded in list")
    code, body, _ = _req("GET", f"{base}/records/{record_id}")
    assert_true(code == 200, "record get")
    code, body, _ = _req("GET", f"{base}/records/{record_id}/image")
    assert_true(code == 200 and len(body) > 100, "record image")
    print("[OK] records list/get/image")
    passed += 1

    # 5) patch meta + exclude/include
    patch = json.dumps({"train_eligible": True, "label_note": "e2e"}).encode()
    code, body, _ = _req(
        "PATCH",
        f"{base}/records/{record_id}",
        data=patch,
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200, f"patch {body}")
    assert_true(json.loads(body).get("ok") is True, "patch ok")
    code, body, _ = _req(
        "PATCH",
        f"{base}/records/{record_id}",
        data=json.dumps(
            {
                "fabric_codes": {
                    "orgu_kodu": "ORG-E2E",
                    "sip_no": "SIP-1",
                    "isemri_no": "IE-1",
                    "makina_no": "M-42",
                    "parti_no": "P1234567-01",
                }
            }
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200 and json.loads(body).get("ok"), f"fabric_codes patch {body}")
    code, body, _ = _req("GET", f"{base}/records/{record_id}")
    saved_codes = (json.loads(body).get("record") or {}).get("fabric_codes") or {}
    assert_true(saved_codes.get("makina_no") == "M-42", f"makina_no {saved_codes}")
    assert_true(saved_codes.get("orgu_kodu") == "ORG-E2E", f"orgu {saved_codes}")
    assert_true(saved_codes.get("sip_no") == "SIP-1", f"sip {saved_codes}")
    assert_true(saved_codes.get("isemri_no") == "IE-1", f"isemri {saved_codes}")
    assert_true(saved_codes.get("parti_no") == "P1234567-01", f"parti {saved_codes}")
    code, body, _ = _req(
        "POST",
        f"{base}/records/{record_id}/exclude",
        data=b"{}",
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200 and json.loads(body).get("ok"), "exclude")
    code, body, _ = _req("POST", f"{base}/records/{record_id}/include")
    assert_true(code == 200 and json.loads(body).get("ok"), "include")
    code, body, _ = _req("GET", f"{base}/records/{record_id}")
    assert_true(json.loads(body).get("train_eligible") is True, "include restores train_eligible")
    print("[OK] patch fabric_codes (makina/örgü/sipariş/iş emri/parti) + exclude/include")
    passed += 1

    # 6) bad parti_no & path traversal rejected
    bad = dict(record)
    bad["record_id"] = str(uuid.uuid4())
    bad["fabric_codes"] = dict(record["fabric_codes"])
    bad["fabric_codes"]["parti_no"] = "BAD"
    payload, ctype = multipart(
        {"record_json": json.dumps(bad)},
        {"image": ("bad.jpg", make_jpeg(), "image/jpeg")},
    )
    code, body, _ = _req(
        "POST",
        f"{base}/upload",
        data=payload,
        headers={"Content-Type": ctype},
    )
    assert_true(code == 400, f"bad parti expected 400 got {code}")

    trav = dict(record)
    trav["record_id"] = "../../evil"
    payload, ctype = multipart(
        {"record_json": json.dumps(trav)},
        {"image": ("../../evil.jpg", make_jpeg(), "image/jpeg")},
    )
    code, body, _ = _req(
        "POST",
        f"{base}/upload",
        data=payload,
        headers={"Content-Type": ctype},
    )
    assert_true(code == 400, f"path traversal expected 400 got {code}")
    print("[OK] invalid parti_no & path traversal rejected")
    passed += 1

    # 7) catalog add + delete + parti_prefixes route + platform version check
    tmp_value = f"e2e_{uuid.uuid4().hex[:8]}"
    code, body, _ = _req(
        "POST",
        f"{base}/catalog/label",
        data=json.dumps({"value": tmp_value, "display_name": "E2E Tmp"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200 and json.loads(body).get("ok"), f"catalog add {body}")
    code, body, _ = _req("DELETE", f"{base}/catalog/label/{tmp_value}")
    assert_true(code == 200 and json.loads(body).get("ok"), f"catalog del {body}")
    code, body, _ = _req(
        "POST",
        f"{base}/catalog/parti_prefixes",
        data=json.dumps({"prefix": "P", "meaning": "Üretim partisi", "active": True}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200 and json.loads(body).get("ok"), f"parti_prefixes route {body}")
    code, body, _ = _req("GET", f"{base}/app/version?client_type=ios")
    ios_ver = json.loads(body)
    assert_true(code == 200 and ios_ver.get("ota_supported") is False, f"ios version {ios_ver}")
    print("[OK] catalog add/delete + parti_prefixes + ios version")
    passed += 1

    # 8) create draft calibration batch + patch Lab
    new_batch = f"e2e_batch_{uuid.uuid4().hex[:8]}"
    code, body, _ = _req(
        "POST",
        f"{base}/calibration/batches",
        data=json.dumps({"batch_id": new_batch, "printer": "E2E", "instrument": "test"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200 and json.loads(body).get("ok"), f"create batch {body}")
    patches = [
        {"patch_id": "N0_white", "label": "W", "L": 90.0, "a": 1.0, "b": -2.0},
        {"patch_id": "N4_black", "label": "K", "L": 20.0, "a": 0.0, "b": 0.0},
    ]
    code, body, _ = _req(
        "POST",
        f"{base}/calibration/batches/{new_batch}/patches",
        data=json.dumps(patches).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200, f"patches {body}")
    code, body, _ = _req("GET", f"{base}/calibration/batches/{new_batch}")
    assert_true(code == 200, "get batch")
    got = json.loads(body)
    assert_true(len(got.get("patches") or []) >= 2, "patches present")
    # restore active original + cleanup e2e batch
    code, body, _ = _req(
        "POST",
        f"{base}/calibration/active",
        data=json.dumps({"batch_id": batch_id}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert_true(code == 200, "restore active")
    code, body, _ = _req("DELETE", f"{base}/calibration/batches/{new_batch}?force=true")
    assert_true(code == 200 and json.loads(body).get("ok"), f"cleanup batch {body}")
    print(f"[OK] calibration batch {new_batch} (cleaned up)")
    passed += 1

    # 9) delete e2e record (cleanup)
    code, body, _ = _req("DELETE", f"{base}/records/{record_id}")
    assert_true(code == 200 and json.loads(body).get("ok"), f"delete {body}")
    code, body, _ = _req("GET", f"{base}/records/{record_id}")
    assert_true(code == 404, "deleted gone")
    print("[OK] delete record cleanup")
    passed += 1

    # 10) streamlit port check (optional)
    try:
        code, body, _ = _req("GET", "http://127.0.0.1:8788/", timeout=5)
        assert_true(code == 200, f"streamlit {code}")
        print("[OK] Streamlit UI :8788 responding")
        passed += 1
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] Streamlit not checked: {exc}")

    print(f"\nPASSED {passed} checks")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8787")
    args = ap.parse_args()
    run(args.base)
