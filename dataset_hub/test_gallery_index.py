"""Galeri indeksi, sayfalama ve dönüş. Canlı inbox'a yazmaz."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

import db
import hub_store


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def _record(folder: Path, rid: str, *, operator: str, label: str, created: str, eligible: bool, orient: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 20), (12, 40, 80)).save(folder / "cap.jpg", format="JPEG", quality=85)
    rec = {
        "record_id": rid,
        "created_at": created,
        "operator": operator,
        "label": label,
        "fabric_state": "ham",
        "fabric_type": "Suprem",
        "fabric_color": "Ekru",
        "calibration_batch_id": "batch-test",
        "train_eligible": eligible,
        "fabric_codes": {"parti_no": "P1234567-01"},
        "capture": {"client_type": "android", "image_file": "cap.jpg"},
        "stored_image": "cap.jpg",
        "hub_qc": {"target_rectify": {"orientation_rot_deg": orient, "found": True}},
    }
    (folder / "record.json").write_text(json.dumps(rec), encoding="utf-8")


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hub-gallery-"))
    db.DB_PATH = tmp / "hub.sqlite"
    db._INITIALIZED_PATHS.discard(db.DB_PATH)
    hub_store.INBOX = tmp / "inbox"
    now = datetime.now(timezone.utc)
    recent = now.isoformat()
    old = (now - timedelta(days=10)).isoformat()
    inbox = hub_store.INBOX
    _record(inbox / "20261130" / "new-ok", "new-ok", operator="Ayşe", label="normal_kumas", created=recent, eligible=True, orient=0)
    _record(inbox / "20261130" / "new-bad", "new-bad", operator="", label="delik", created=recent, eligible=False, orient=90)
    _record(inbox / "20261101" / "old-one", "old-one", operator="Ayşe", label="normal_kumas", created=old, eligible=False, orient=0)

    n = hub_store.rebuild_index()
    if n != 3:
        _fail(f"rebuild {n}")
    if not hub_store.index_is_built():
        _fail("built flag")
    jpeg = inbox / "20261130" / "new-ok" / "cap.jpg"
    before = jpeg.read_bytes()
    hub_store.ensure_index()
    if jpeg.read_bytes() != before:
        _fail("ensure rewrote jpeg")

    yeniler, total_new = hub_store.query_records_page(album="yeniler", limit=48, offset=0)
    if total_new != 2 or {it["record_id"] for it in yeniler} != {"new-ok", "new-bad"}:
        _fail(f"yeniler {total_new} {[it['record_id'] for it in yeniler]}")
    page, total = hub_store.query_records_page(album="tumu", limit=1, offset=0)
    if total != 3 or len(page) != 1:
        _fail(f"page {len(page)} / {total}")
    bad, nbad = hub_store.query_records_page(album="hatalilar", limit=48, offset=0)
    if nbad != 1 or bad[0]["record_id"] != "new-bad":
        _fail("hatalilar")
    mine, nmine = hub_store.query_records_page(album="benimkiler", operator="Ayşe", limit=48, offset=0)
    if nmine != 2:
        _fail(f"benimkiler {nmine}")
    empty, nempty = hub_store.query_records_page(album="benimkiler", operator="__empty__", limit=48, offset=0)
    if nempty != 1 or empty[0]["record_id"] != "new-bad":
        _fail("operatörsüz")
    turned, nturn = hub_store.query_records_page(album="dondur", limit=48, offset=0)
    if nturn != 1 or turned[0]["orientation_rot_deg"] != 90:
        _fail("dondur")
    if hub_store.count_catalog_usage("label", "delik") != 1:
        _fail("catalog count")
    summary = hub_store.stats()
    if summary["total"] != 3 or summary["train_eligible"] != 1:
        _fail(f"stats {summary}")

    hub_store.ensure_thumbs(page)
    if not Path(str(page[0]["thumb_path"])).is_file():
        _fail("thumb")
    if jpeg.read_bytes() != before and page[0]["record_id"] == "new-ok":
        _fail("thumb rewrote original")

    src = inbox / "20261130" / "new-bad" / "cap.jpg"
    res = hub_store.rotate_record("new-bad", 90)
    if not res.get("ok"):
        _fail(f"rotate {res}")
    backup = inbox / "20261130" / "new-bad" / "as_uploaded.jpg"
    if not backup.is_file() or not src.is_file():
        _fail("backup missing")
    with Image.open(backup) as im:
        if im.size != (40, 20):
            _fail(f"backup size {im.size}")
    with Image.open(src) as im:
        if im.size != (20, 40):
            _fail(f"rotated size {im.size}")
    again = hub_store.rotate_record("new-bad", 90)
    if not again.get("ok"):
        _fail(again)
    with Image.open(backup) as im:
        if im.size != (40, 20):
            _fail("backup overwritten")

    side = tmp / "side.jpg"
    raw = Image.new("RGB", (30, 10), (200, 0, 0))
    exif = raw.getexif()
    exif[274] = 6
    raw.save(side, format="JPEG", quality=90, exif=exif)
    if not hub_store.bake_exif_upright(side):
        _fail("bake did nothing")
    with Image.open(side) as im:
        if im.size != (10, 30):
            _fail(f"baked size {im.size}")
    if hub_store.bake_exif_upright(side):
        _fail("second bake rewrote")

    got = hub_store.get_record("old-one")
    if not got or "record" not in got or got["operator"] != "Ayşe":
        _fail("get_record")
    print("gallery index OK", tmp)


if __name__ == "__main__":
    main()
