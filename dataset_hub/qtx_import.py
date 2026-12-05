"""Datacolor/X-Rite QTX spektrometre dosyası → Lab / spektrum / yama eşleme.

QTX: [STANDARD_DATA N] / [BATCH_DATA N] blokları, FIELD=VALUE satırları.
Spektrum (STD_R / BAT_R) varsa D65 + 10° gözlemci ile CIE Lab hesaplanır
ve wavelengths + reflectance JSON olarak batch yamasına yazılır.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import json
from functools import lru_cache

import numpy as np

from db import PATCH_ORDER

SECTION_RE = re.compile(r"^\[(STANDARD_DATA|BATCH_DATA)\s+(\d+)\]\s*$", re.I)
_CIE_JSON = Path(__file__).resolve().parent / "cie_d65_10nm.json"


@lru_cache(maxsize=1)
def _cie_tables() -> dict[str, Any]:
    data = json.loads(_CIE_JSON.read_text(encoding="utf-8"))
    wls = sorted(int(k) for k in data["cmf10"] if k in data["d65"])
    xbar = np.array([data["cmf10"][str(w)][0] for w in wls], dtype=np.float64)
    ybar = np.array([data["cmf10"][str(w)][1] for w in wls], dtype=np.float64)
    zbar = np.array([data["cmf10"][str(w)][2] for w in wls], dtype=np.float64)
    d65 = np.array([data["d65"][str(w)] for w in wls], dtype=np.float64)
    return {
        "wl": np.array(wls, dtype=np.float64),
        "xbar": xbar,
        "ybar": ybar,
        "zbar": zbar,
        "d65": d65,
        "white": np.array(data.get("white_xyz_10_d65") or [94.811, 100.0, 107.304], dtype=np.float64),
    }
NAME_ALIASES: dict[str, str] = {}
for patch_id, label, _group, _sort in PATCH_ORDER:
    NAME_ALIASES[label.upper()] = patch_id
    NAME_ALIASES[patch_id.upper()] = patch_id
    NAME_ALIASES[patch_id.replace("_", " ").upper()] = patch_id
# common spectrometer names
NAME_ALIASES.update(
    {
        "WHITE": "N0_white",
        "WHT": "N0_white",
        "BLACK": "N4_black",
        "BLK": "N4_black",
        "RED": "R_red",
        "GREEN": "G_green",
        "BLUE": "B_blue",
        "YELLOW": "Y_yellow",
        "CYAN": "C_cyan",
        "MAGENTA": "M_magenta",
        "ORANGE": "O_orange",
        "SKIN": "S_skin",
        "PURPLE": "P_purple",
        "TEAL": "T_teal",
        "FABRIC": "F_fabric_beige",
        "FB": "F_fabric_beige",
        "GRAY25": "N1_gray25",
        "GREY25": "N1_gray25",
        "GRAY50": "N2_gray50",
        "GREY50": "N2_gray50",
        "GRAY75": "N3_gray75",
        "GREY75": "N3_gray75",
        "GRAY40": "N5_gray40",
        "GREY40": "N5_gray40",
        "GRAY60": "N6_gray60",
        "GREY60": "N6_gray60",
        "TE": "T_teal",
        "SK": "S_skin",
        # one-per-patch SpektraRead / Ci7x filenames
        "G40": "N5_gray40",
        "G60": "N6_gray60",
    }
)


def _f_lab(t: float) -> float:
    return t ** (1.0 / 3.0) if t > (6 / 29) ** 3 else (t * (29 / 6) ** 2) / 3 + 4 / 29


def spectrum_to_lab(
    wavelengths: np.ndarray,
    reflectance: np.ndarray,
) -> tuple[float, float, float]:
    """%R spektrum → CIE Lab (D65, 10°). reflectance 0–100 veya 0–1."""
    r = np.asarray(reflectance, dtype=np.float64)
    wl = np.asarray(wavelengths, dtype=np.float64)
    if r.size == 0:
        return 0.0, 0.0, 0.0
    if r.max() > 1.5:
        r = r / 100.0
    r = np.clip(r, 0.0, 2.0)

    tab = _cie_tables()
    grid = tab["wl"]
    r_i = np.interp(grid, wl, r, left=float(r[0]), right=float(r[-1]))
    w = tab["d65"] * r_i
    k = 100.0 / float(np.sum(tab["d65"] * tab["ybar"]))
    X = k * float(np.sum(w * tab["xbar"]))
    Y = k * float(np.sum(w * tab["ybar"]))
    Z = k * float(np.sum(w * tab["zbar"]))
    Xn, Yn, Zn = tab["white"]
    fx, fy, fz = _f_lab(X / Xn), _f_lab(Y / Yn), _f_lab(Z / Zn)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b = 200.0 * (fy - fz)
    return float(round(L, 2)), float(round(a, 2)), float(round(b, 2))


def parse_qtx_text(text: str) -> list[dict[str, Any]]:
    """QTX metninden standard (+batch) kayıtları çıkar."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    samples: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    current_fields: dict[str, str] = {}

    def flush() -> None:
        nonlocal current, current_fields
        if current is None:
            return
        current["fields"] = dict(current_fields)
        samples.append(current)
        current = None
        current_fields = {}

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = SECTION_RE.match(line)
        if m:
            flush()
            current = {
                "section": m.group(1).upper(),
                "index": int(m.group(2)),
            }
            current_fields = {}
            continue
        if current is None:
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip().upper()
        val = val.strip().rstrip(",")
        current_fields[key] = val
    flush()
    return samples


def _parse_floats(csv: str) -> list[float]:
    out = []
    for part in csv.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(float(part))
        except ValueError:
            continue
    return out


def sample_to_measurement(sample: dict[str, Any]) -> dict[str, Any] | None:
    fields = sample.get("fields") or {}
    section = sample.get("section")
    if section == "STANDARD_DATA":
        name = fields.get("STD_NAME") or fields.get("NAME") or ""
        prefix = "STD_"
    elif section == "BATCH_DATA":
        name = fields.get("BAT_NAME") or fields.get("STD_NAME") or ""
        prefix = "BAT_"
    else:
        return None
    name = str(name).strip()
    if not name:
        return None

    # Direct Lab if present (bazı iMatch exportları)
    lab_keys = [
        (f"{prefix}LAB_L", f"{prefix}LAB_A", f"{prefix}LAB_B"),
        (f"{prefix}L", f"{prefix}A", f"{prefix}B"),
        ("LAB_L", "LAB_A", "LAB_B"),
        ("L*", "A*", "B*"),
    ]
    L = a = b = None
    for lk, ak, bk in lab_keys:
        if lk in fields and ak in fields and bk in fields:
            try:
                L, a, b = float(fields[lk]), float(fields[ak]), float(fields[bk])
                break
            except ValueError:
                pass

    X = Y = Z = None
    for xk, yk, zk in (
        (f"{prefix}X", f"{prefix}Y", f"{prefix}Z"),
        ("X", "Y", "Z"),
    ):
        if xk in fields and yk in fields and zk in fields:
            try:
                X, Y, Z = float(fields[xk]), float(fields[yk]), float(fields[zk])
                break
            except ValueError:
                pass

    spectrum = None
    wavelengths = None
    refl_low = None
    refl_interval = None
    refl_points = None
    r_key = f"{prefix}R"
    if r_key in fields:
        refl = _parse_floats(fields[r_key])
        points = int(float(fields.get(f"{prefix}REFLPOINTS") or len(refl) or 0)) or len(refl)
        interval = float(fields.get(f"{prefix}REFLINTERVAL") or 10)
        low = float(fields.get(f"{prefix}REFLLOW") or 360)
        refl = refl[:points]
        wavelengths = [low + i * interval for i in range(len(refl))]
        spectrum = refl
        refl_low = low
        refl_interval = interval
        refl_points = len(refl)
        if L is None and len(refl) >= 5:
            L, a, b = spectrum_to_lab(np.array(wavelengths), np.array(refl))

    patch_id = resolve_patch_id(name)
    return {
        "name": name,
        "section": section,
        "patch_id": patch_id,
        "L": L,
        "a": a,
        "b": b,
        "X": X,
        "Y": Y,
        "Z": Z,
        "wavelengths": wavelengths,
        "spectrum": spectrum,
        "refl_low": refl_low,
        "refl_interval": refl_interval,
        "refl_points": refl_points,
        "instrument": fields.get(f"{prefix}INST_TYPE") or fields.get(f"{prefix}INSTRUMENT"),
        "viewing": fields.get(f"{prefix}VIEWING"),
        "serial": fields.get(f"{prefix}INSTRUMENT_SERIAL_NO"),
    }


def resolve_patch_id(name: str) -> str | None:
    key = re.sub(r"\s+", " ", name.strip().upper())
    if not key:
        return None
    if key in NAME_ALIASES:
        return NAME_ALIASES[key]
    # try tokens separated by whitespace / underscore / dash / slash
    for token in re.split(r"[\s_\-/]+", key):
        if token in NAME_ALIASES:
            return NAME_ALIASES[token]
    # substring match ONLY for descriptive aliases (>=3 chars) so 1-2 letter labels
    # like W, K, R, G, B, M, Sk, Te never falsely match unrelated words ("SAMPLE", "HİÇBİRİ").
    for alias, pid in NAME_ALIASES.items():
        if len(alias) >= 3 and alias in key:
            return pid
    return None


def _decode_qtx_bytes(data: bytes) -> str:
    """QTX çoğu zaman UTF-8; Color iMatch TR exportları CP1254 olabilir."""
    for enc in ("utf-8-sig", "utf-8", "cp1254", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_qtx_file(path: Path | str) -> list[dict[str, Any]]:
    text = _decode_qtx_bytes(Path(path).read_bytes())
    return [m for s in parse_qtx_text(text) if (m := sample_to_measurement(s)) is not None]


def parse_qtx_bytes(data: bytes) -> list[dict[str, Any]]:
    text = _decode_qtx_bytes(data)
    return [m for s in parse_qtx_text(text) if (m := sample_to_measurement(s)) is not None]


def import_qtx_into_batch(
    batch_id: str,
    measurements: list[dict[str, Any]],
    *,
    prefer_standards: bool = True,
) -> dict[str, Any]:
    """Ölçümleri batch yamalarına yaz. STD tercih edilir."""
    from calibration_store import get_batch, upsert_patch

    batch = get_batch(batch_id)
    if not batch:
        return {"ok": False, "error": "batch yok"}

    # Prefer STANDARD_DATA when both exist for same patch
    by_patch: dict[str, dict[str, Any]] = {}
    unmatched: list[str] = []
    for m in measurements:
        pid = m.get("patch_id")
        if not pid:
            unmatched.append(m.get("name") or "?")
            continue
        if m.get("L") is None:
            unmatched.append(f"{m.get('name')} (Lab yok)")
            continue
        prev = by_patch.get(pid)
        if prev and prefer_standards:
            if prev.get("section") == "STANDARD_DATA" and m.get("section") != "STANDARD_DATA":
                continue
        by_patch[pid] = m

    applied = []
    for pid, m in by_patch.items():
        spectrum = m.get("spectrum")
        wavelengths = m.get("wavelengths")
        upsert_kwargs: dict[str, Any] = {
            "L": float(m["L"]),
            "a": float(m["a"]),
            "b": float(m["b"]),
        }
        if m.get("X") is not None and m.get("Y") is not None and m.get("Z") is not None:
            upsert_kwargs.update(
                {"X": float(m["X"]), "Y": float(m["Y"]), "Z": float(m["Z"])}
            )
        if spectrum is not None:
            upsert_kwargs.update(
                {
                    "wavelengths": wavelengths,
                    "spectrum": spectrum,
                    "refl_low": m.get("refl_low"),
                    "refl_interval": m.get("refl_interval"),
                    "refl_points": m.get("refl_points") or len(spectrum),
                    "spectrum_viewing": m.get("viewing"),
                    "spectrum_instrument": m.get("instrument"),
                }
            )
        upsert_patch(batch_id, pid, **upsert_kwargs)
        applied.append(
            {
                "patch_id": pid,
                "name": m.get("name"),
                "L": m["L"],
                "a": m["a"],
                "b": m["b"],
                "spectrum_points": len(spectrum) if spectrum is not None else 0,
            }
        )

    # mark measured if any applied (never downgrade an active batch)
    if applied:
        from db import db_session, init_db

        init_db()
        with db_session() as conn:
            conn.execute(
                """
                UPDATE calibration_batches
                SET status = CASE WHEN status = 'active' THEN 'active' ELSE 'measured' END,
                    source = ?
                WHERE batch_id = ?
                """,
                ("qtx_import", batch_id),
            )

    return {
        "ok": len(applied) > 0,
        "applied": applied,
        "unmatched": unmatched,
        "count": len(applied),
    }
