"""Onaylı kayıtları ML eğitimine hazır capture_real klasörüne aktarır.

Özellikler:
  - Etiket normalizasyonu (sahadaki yazım farklarını kanonik sınıflara + binary normal/defect'e eşler)
  - A4 v2 FINAL ROI kırpımı (target_rectify) + 18-yama WB/CCM renk normalizasyonu (color_norm)
  - belirsiz / hub_flags / curated_excluded / target_not_found filtreleri
  - Leakage-korumalı grup bazlı train/val/test split (parti_no || device_id+gün)
  - Kayıtlar hub inbox klasöründen okunur
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from calibration_store import get_active_batch_id, get_batch
from color_norm import normalize_roi_color
from db import PROJECT, ROOT
from hub_store import image_path, list_records, load_record
from target_rectify import rectify_v2_target
from validators import sanitize_record_id

DEFAULT_OUT = PROJECT / "data" / "capture_real"

# Saha etiket normalizasyon haritası (küçük harf + normalize Türkçe)
_LABEL_ALIASES: dict[str, str] = {
    "normal_kumas": "normal_kumas",
    "normal": "normal_kumas",
    "temiz": "normal_kumas",
    "yag_lekesi": "yag_lekesi",
    "yag izi": "yag_lekesi",
    "yağ izi": "yag_lekesi",
    "yağ lekesi": "yag_lekesi",
    "kirik_igne": "kirik_igne",
    "kırık iğne": "kirik_igne",
    "bozuk igne": "kirik_igne",
    "bozuk iğne": "kirik_igne",
    "kacik_ilmek": "kacik_ilmek",
    "kaçık ilmek": "kacik_ilmek",
    "likra kacigi": "likra_kacigi",
    "likra kaçığı": "likra_kacigi",
    "likra kacagi": "likra_kacigi",
    "furnisor kacigi": "furnisor_kacigi",
    "furnisör kaçığı": "furnisor_kacigi",
    "furnisor kacagi": "furnisor_kacigi",
    "delik": "delik",
    "hata_var": "hata_var",
    "diger": "diger",
    "diğer": "diger",
    "belirsiz": "belirsiz",
    "polyester on yuzde gorunuyur": "polyester_on_yuz",
    "polyester ön yüzde görünüyor": "polyester_on_yuz",
    "iplik duzgunsuzlugu": "iplik_duzgunsuzlugu",
    "iplik düzgünsüzlüğü": "iplik_duzgunsuzlugu",
}

_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def normalize_label(raw_label: str | None) -> tuple[str, str]:
    """Ham etiketi (canonical_label, binary_label) çiftine çevirir.

    binary_label: 'normal' | 'defect' | 'uncertain'
    """
    raw = str(raw_label or "").strip()
    if not raw:
        return "belirsiz", "uncertain"
    key = raw.lower()
    if key in _LABEL_ALIASES:
        canon = _LABEL_ALIASES[key]
    else:
        folded = re.sub(r"\s+", " ", raw.translate(_TR_FOLD).lower()).strip()
        if folded in _LABEL_ALIASES:
            canon = _LABEL_ALIASES[folded]
        else:
            canon = re.sub(r"[^a-z0-9]+", "_", folded).strip("_") or "diger"

    if canon == "normal_kumas":
        return canon, "normal"
    if canon == "belirsiz":
        return canon, "uncertain"
    return canon, "defect"


def _session_group_key(sample: dict[str, Any], bucket_minutes: int = 30) -> str:
    """Opsiyonel oturum gruplaması (parti_no'dan bağımsız): cihaz + 30 dk zaman penceresi."""
    dev = str(sample.get("device_id") or sample.get("client_type") or "unknown").strip()
    ts = str(sample.get("created_at") or "").strip()
    day = str(sample.get("day") or ts[:10] or "nodate").strip()
    bucket = "00"
    if len(ts) >= 16 and ts[10:11] in ("T", " "):
        try:
            hh = int(ts[11:13])
            mm = int(ts[14:16])
            bucket = f"{(hh * 60 + mm) // max(1, bucket_minutes):02d}"
        except ValueError:
            bucket = "00"
    return f"session:{dev}:{day}:{bucket}"


def assign_splits(
    samples: list[dict[str, Any]],
    *,
    split_mode: str = "stratified",
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    seed: int = 42,
) -> dict[str, list[str]]:
    """Train/val/test split atar (parti_no'dan bağımsız).

    split_mode:
      - 'stratified' (varsayılan): Her örnek bağımsız kabul edilir; kanonik etiket +
        binary_label bazında katmanlı (stratified) ve deterministik bölünür.
      - 'session': Cihaz + 30 dk çekim oturumu bazında grup bölmesi yapar.
    """
    split_ids: dict[str, list[str]] = {"train": [], "val": [], "test": []}

    if split_mode == "session":
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for s in samples:
            gk = _session_group_key(s)
            s["group_key"] = gk
            groups[gk].append(s)

        def _sort_key(item: tuple[str, list[dict[str, Any]]]) -> tuple[int, str]:
            gk, lst = item
            h = hashlib.sha256(f"{seed}:{gk}".encode("utf-8")).hexdigest()
            return (-len(lst), h)

        ordered_groups = sorted(groups.items(), key=_sort_key)
        total_n = len(samples)
        targets = {
            "train": max(1, int(round(total_n * (1.0 - val_ratio - test_ratio)))),
            "val": int(round(total_n * val_ratio)),
            "test": int(round(total_n * test_ratio)),
        }
        counts = {"train": 0, "val": 0, "test": 0}
        bin_counts = {sp: Counter() for sp in ("train", "val", "test")}

        for _, grp in ordered_groups:
            grp_def = sum(1 for s in grp if s.get("binary_label") == "defect")
            grp_norm = len(grp) - grp_def
            best_split = "train"
            best_score = -1e9
            for sp in ("train", "val", "test"):
                tgt = max(1, targets[sp])
                rem_frac = (tgt - counts[sp]) / float(tgt)
                minority_bonus = 0.0
                if sp in ("val", "test") and targets[sp] > 0:
                    if grp_def > 0 and bin_counts[sp]["defect"] == 0:
                        minority_bonus += 0.35
                    if grp_norm > 0 and bin_counts[sp]["normal"] == 0:
                        minority_bonus += 0.35
                score = rem_frac + minority_bonus
                if score > best_score:
                    best_score = score
                    best_split = sp
            for s in grp:
                s["split"] = best_split
                split_ids[best_split].append(s["id"])
            counts[best_split] += len(grp)
            bin_counts[best_split]["defect"] += grp_def
            bin_counts[best_split]["normal"] += grp_norm
        return split_ids

    # Varsayılan: 'stratified' (her örnek bağımsız, etiket + binary_label dengeli)
    strata: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for s in samples:
        s["group_key"] = f"sample:{s['id']}"
        strata[(str(s.get("binary_label") or ""), str(s.get("label") or ""))].append(s)

    for key in sorted(strata.keys()):
        bucket = sorted(
            strata[key],
            key=lambda x: hashlib.sha256(f"{seed}:{x['id']}".encode("utf-8")).hexdigest(),
        )
        n = len(bucket)
        n_test = int(round(n * test_ratio)) if n >= 3 and test_ratio > 0 else 0
        n_val = int(round(n * val_ratio)) if n >= 2 and val_ratio > 0 else 0
        if n_val + n_test >= n:
            n_test = 1 if n >= 3 and test_ratio > 0 else 0
            n_val = 1 if n >= 2 and val_ratio > 0 else 0
        for idx, s in enumerate(bucket):
            if idx < n_val:
                sp = "val"
            elif idx < n_val + n_test:
                sp = "test"
            else:
                sp = "train"
            s["split"] = sp
            split_ids[sp].append(s["id"])

    return split_ids


def _load_batch_lookup(source_cache_dir: Path | None) -> dict[str, dict[str, Any]]:
    """calibration_batch_id -> batch dict haritası (DB veya yerel önbellekten)."""
    batches: dict[str, dict[str, Any]] = {}
    if source_cache_dir is not None:
        act_path = source_cache_dir / "calibration_active.json"
        if act_path.exists():
            act = json.loads(act_path.read_text(encoding="utf-8"))
            bid = act.get("batch_id")
            b = act.get("batch") or act
            if bid:
                batches[str(bid)] = b
        all_path = source_cache_dir / "calibration_batches.json"
        if all_path.exists():
            data = json.loads(all_path.read_text(encoding="utf-8"))
            for b in data.get("batches") or []:
                bid = b.get("batch_id")
                if bid and str(bid) not in batches:
                    batches[str(bid)] = b
        return batches

    active_id = get_active_batch_id()
    if active_id:
        b = get_batch(active_id)
        if b:
            batches[active_id] = b
    return batches


def export_curated(
    out_dir: Path | None = None,
    *,
    source_cache_dir: Path | None = None,
    roi_size_px: int = 512,
    inner_margin_mm: float = 2.0,
    apply_color_norm: bool = True,
    require_v2_roi: bool = True,
    include_uncertain: bool = False,
    blocking_flags: tuple[str, ...] = ("target_not_found", "calibration_missing"),
    split_mode: str = "stratified",
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    seed: int = 42,
) -> dict[str, Any]:
    dest = out_dir or DEFAULT_OUT
    images_dir = dest / "images"
    roi_dir = dest / "roi_images"
    meta_dir = dest / "meta"
    images_dir.mkdir(parents=True, exist_ok=True)
    roi_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)

    batch_lookup = _load_batch_lookup(source_cache_dir)

    # Kaynak kayıtları inbox klasöründen yükle
    raw_entries: list[tuple[dict[str, Any], Path]] = []
    if source_cache_dir is not None:
        full_path = source_cache_dir / "records_full.json"
        summary_path = source_cache_dir / "records.json"
        recs_by_id: dict[str, dict[str, Any]] = {}
        if full_path.exists():
            for item in json.loads(full_path.read_text(encoding="utf-8")):
                rid = item.get("record_id")
                rec = item.get("record") or item
                if rid:
                    recs_by_id[str(rid)] = rec
        summary_list = json.loads(summary_path.read_text(encoding="utf-8")).get("records") or []
        for it in summary_list:
            rid = sanitize_record_id(str(it.get("record_id") or ""))
            if not rid:
                continue
            img_p = source_cache_dir / "images" / f"{rid}.jpg"
            if not img_p.exists():
                continue
            rec = dict(recs_by_id.get(rid) or it)
            rec.setdefault("day", it.get("day"))
            rec.setdefault("curated_excluded", it.get("curated_excluded", False))
            rec.setdefault("client_type", it.get("client_type"))
            raw_entries.append((rec, img_p))
    else:
        for it in list_records():
            folder = Path(it["folder"])
            rec = load_record(folder)
            rec.setdefault("day", it.get("day"))
            rec.setdefault("curated_excluded", it.get("curated_excluded", False))
            img_p = image_path(folder, rec)
            if img_p is not None:
                raw_entries.append((rec, img_p))

    samples: list[dict[str, Any]] = []
    exported_ids: list[str] = []
    skipped: Counter[str] = Counter()
    color_stats = {"ok": 0, "fallback": 0, "warn": 0, "de_before": [], "de_after": []}

    for rec, img_p in raw_entries:
        rid = sanitize_record_id(str(rec.get("record_id") or ""))
        if not rid:
            skipped["invalid_id"] += 1
            continue
        if not rec.get("train_eligible"):
            skipped["not_train_eligible"] += 1
            continue
        if rec.get("curated_excluded"):
            skipped["curated_excluded"] += 1
            continue

        canon_label, bin_label = normalize_label(rec.get("label"))
        if bin_label == "uncertain" and not include_uncertain:
            skipped["uncertain_label"] += 1
            continue

        flags = set(rec.get("hub_flags") or [])
        if any(bf in flags for bf in blocking_flags):
            skipped["blocking_hub_flag"] += 1
            continue

        batch_id = str(rec.get("calibration_batch_id") or "")
        if require_v2_roi and "v2" not in batch_id.lower():
            skipped["non_v2_batch"] += 1
            continue

        # A4 v2 FINAL ROI tespiti + kırpım
        with Image.open(img_p) as raw_im:
            rect = rectify_v2_target(
                raw_im,
                roi_size_px=roi_size_px,
                inner_margin_mm=inner_margin_mm,
                return_roi=True,
            )
            if not rect.found or rect.roi_image is None:
                if require_v2_roi:
                    skipped["target_not_found"] += 1
                    continue
                roi_to_save = None
                cnorm_dict = None
            else:
                roi_to_save = rect.roi_image
                cnorm_dict = None
                if apply_color_norm:
                    batch = batch_lookup.get(batch_id)
                    if batch is None and source_cache_dir is None and batch_id:
                        batch = get_batch(batch_id)
                        if batch:
                            batch_lookup[batch_id] = batch
                    cnorm = normalize_roi_color(raw_im, rect, batch)
                    cnorm_dict = cnorm.to_dict()
                    if cnorm.ok and cnorm.normalized_roi is not None:
                        roi_to_save = cnorm.normalized_roi
                        color_stats["ok"] += 1
                        color_stats["de_before"].append(cnorm.delta_e_before)
                        color_stats["de_after"].append(cnorm.delta_e_after)
                        if cnorm.delta_e_warn:
                            color_stats["warn"] += 1
                    else:
                        color_stats["fallback"] += 1

        ext = img_p.suffix or ".jpg"
        target_img = images_dir / f"{rid}{ext}"
        shutil.copy2(img_p, target_img)

        roi_rel: str | None = None
        if roi_to_save is not None:
            roi_path = roi_dir / f"{rid}.png"
            roi_to_save.save(roi_path, format="PNG")
            roi_rel = f"roi_images/{rid}.png"

        rec_out = dict(rec)
        rec_out["export_rectify"] = rect.to_dict()
        if cnorm_dict is not None:
            rec_out["export_color_norm"] = cnorm_dict
        (meta_dir / f"{rid}.json").write_text(
            json.dumps(rec_out, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        capture_obj = rec.get("capture") if isinstance(rec.get("capture"), dict) else {}
        fabric_codes = rec.get("fabric_codes") if isinstance(rec.get("fabric_codes"), dict) else {}
        client_type = rec.get("client_type") or capture_obj.get("client_type") or "unknown"
        device_id = rec.get("device_id") or (
            capture_obj.get("device", {}).get("device_id")
            if isinstance(capture_obj.get("device"), dict)
            else ""
        )
        parti_no = rec.get("parti_no") or fabric_codes.get("parti_no") or ""

        samples.append(
            {
                "id": rid,
                "image": f"images/{rid}{ext}",
                "roi_image": roi_rel,
                "raw_label": rec.get("label"),
                "label": canon_label,
                "binary_label": bin_label,
                "fabric_state": rec.get("fabric_state") or "",
                "fabric_type": rec.get("fabric_type") or "",
                "fabric_color": rec.get("fabric_color") or "",
                "parti_no": parti_no,
                "client_type": client_type,
                "device_id": device_id or "",
                "day": rec.get("day") or "",
                "created_at": rec.get("created_at") or "",
                "calibration_batch_id": batch_id,
                "px_per_mm": round(rect.px_per_mm, 3) if rect.found else 0.0,
                "perspective_skew": round(rect.perspective_skew, 4) if rect.found else 0.0,
                "color_norm_ok": bool(cnorm_dict and cnorm_dict.get("ok")),
                "delta_e_after": cnorm_dict.get("delta_e_after") if cnorm_dict else None,
            }
        )
        exported_ids.append(rid)

    split_ids = assign_splits(
        samples, split_mode=split_mode, val_ratio=val_ratio, test_ratio=test_ratio, seed=seed
    )

    # Aktif kalibrasyon batch'ini de kaydet (geriye dönük uyumluluk)
    if batch_lookup:
        first_bid = next(iter(batch_lookup))
        b = batch_lookup[first_bid]
        (dest / "calibration_batch.json").write_text(
            json.dumps(
                {
                    "batch_id": b.get("batch_id", first_bid),
                    "target_id": b.get("target_id"),
                    "patches": b.get("patches"),
                    "instrument": b.get("instrument"),
                    "illuminant": b.get("illuminant"),
                    "exported_at": datetime.now(timezone.utc).isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    splits_payload = {
        "seed": seed,
        "val_ratio": val_ratio,
        "test_ratio": test_ratio,
        "counts": {k: len(v) for k, v in split_ids.items()},
        "splits": split_ids,
    }
    (dest / "splits.json").write_text(
        json.dumps(splits_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    color_summary = {
        "normalized_ok": color_stats["ok"],
        "fallback_uncalibrated": color_stats["fallback"],
        "delta_e_warn_count": color_stats["warn"],
        "mean_delta_e_before": round(
            sum(color_stats["de_before"]) / len(color_stats["de_before"]), 2
        )
        if color_stats["de_before"]
        else None,
        "mean_delta_e_after": round(
            sum(color_stats["de_after"]) / len(color_stats["de_after"]), 2
        )
        if color_stats["de_after"]
        else None,
    }

    manifest = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "count": len(exported_ids),
        "record_ids": exported_ids,
        "out_dir": str(dest),
        "hub_root": str(ROOT),
        "roi_size_px": roi_size_px,
        "inner_margin_mm": inner_margin_mm,
        "skipped": dict(skipped),
        "label_counts": dict(Counter(s["label"] for s in samples)),
        "binary_counts": dict(Counter(s["binary_label"] for s in samples)),
        "split_counts": {k: len(v) for k, v in split_ids.items()},
        "color_norm_summary": color_summary,
        "samples": samples,
    }
    (dest / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest
