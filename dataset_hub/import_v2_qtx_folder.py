"""One-shot: klasördeki QTX dosyalarını (1 dosya = 1 yama) kalibrasyon batch'ine yaz.

Örnek:
  python import_v2_qtx_folder.py
  python import_v2_qtx_folder.py --folder ..\\calibration_target\\spektraread\\v2_final \\
      --batch Target_v2_Final_2026-11-17 --activate
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from calibration_store import create_batch, get_batch, set_active_batch
from qtx_import import import_qtx_into_batch, parse_qtx_file, resolve_patch_id

DEFAULT_FOLDER = (
    Path(__file__).resolve().parent.parent
    / "calibration_target"
    / "spektraread"
    / "v2_final"
)
DEFAULT_BATCH = "Target_v2_Final_2026-11-17"


def _with_filename_fallback(path: Path, measurements: list[dict]) -> list[dict]:
    """BAT_NAME/STD_NAME eşleşmezse dosya adını (W.qtx → W) dene."""
    stem_pid = resolve_patch_id(path.stem)
    out = []
    for m in measurements:
        if not m.get("patch_id") and stem_pid:
            m = {**m, "patch_id": stem_pid, "name": m.get("name") or path.stem}
        out.append(m)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import per-patch QTX folder into a batch")
    ap.add_argument("--folder", type=Path, default=DEFAULT_FOLDER)
    ap.add_argument("--batch", default=DEFAULT_BATCH)
    ap.add_argument("--activate", action="store_true", help="Set active_batch_id after full import")
    ap.add_argument("--create", action="store_true", help="Create batch if missing")
    ap.add_argument(
        "--notes",
        default="v2_final SpektraRead Ci7x one-per-patch QTX",
    )
    args = ap.parse_args(argv)

    folder: Path = args.folder
    if not folder.is_dir():
        print(f"folder yok: {folder}", file=sys.stderr)
        return 1

    batch = get_batch(args.batch)
    if not batch:
        if not args.create:
            print(f"batch yok: {args.batch} ( --create ile oluşturun )", file=sys.stderr)
            return 1
        res = create_batch(
            args.batch,
            target_id="capture_target_v2_final",
            instrument="X-Rite Ci7x",
            illuminant="D65",
            observer="10",
            notes=args.notes,
            measured_at="2026-11-17",
        )
        if not res.get("ok"):
            print(res, file=sys.stderr)
            return 1
        print(f"batch oluşturuldu: {args.batch}")
        batch = get_batch(args.batch)

    files = sorted(folder.glob("*.qtx"))
    if not files:
        print(f"*.qtx yok: {folder}", file=sys.stderr)
        return 1

    all_ms: list[dict] = []
    for path in files:
        ms = _with_filename_fallback(path, parse_qtx_file(path))
        print(
            f"  {path.name}: {len(ms)} ölçüm "
            f"→ {[ (m.get('name'), m.get('patch_id'), m.get('L')) for m in ms ]}"
        )
        all_ms.extend(ms)

    result = import_qtx_into_batch(args.batch, all_ms, prefer_standards=True)
    print(
        f"import ok={result.get('ok')} count={result.get('count')} "
        f"unmatched={result.get('unmatched')}"
    )

    verified = get_batch(args.batch)
    patches = verified.get("patches") or []
    with_l = [p for p in patches if p.get("L") is not None]
    with_sp = [p for p in patches if p.get("spectrum_json")]
    print(f"verify: {len(with_l)}/{len(patches)} Lab · {len(with_sp)}/{len(patches)} spectrum")
    for p in patches:
        n_pts = p.get("refl_points")
        print(
            f"  {p['patch_id']:18} {p.get('label'):4} "
            f"L={p.get('L')} a={p.get('a')} b={p.get('b')} "
            f"R×{n_pts or 0}"
        )

    full = len(with_l) == len(patches) == 18 and len(with_sp) == 18
    if args.activate:
        set_active_batch(args.batch)
        print(f"active_batch_id → {args.batch}")
    else:
        print("not: aktif batch değiştirilmedi (aktif yapmak için --activate ekleyin)")
    if len(with_sp) != 18:
        print(f"uyarı: spectrum {len(with_sp)}/18")

    return 0 if result.get("ok") and full else 1


if __name__ == "__main__":
    raise SystemExit(main())
