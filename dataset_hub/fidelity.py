"""Gerçek capture ↔ sentetik / Lab referans fidelity metrikleri."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from calibration_store import get_active_batch_id, get_batch, lab_to_srgb
from db import PROJECT

SIM_PATH = PROJECT
if str(SIM_PATH) not in sys.path:
    sys.path.insert(0, str(SIM_PATH))


def image_stats(path: Path) -> dict[str, Any]:
    with Image.open(path) as raw_im:
        im = raw_im.convert("RGB")
        size = list(im.size)
        arr = np.asarray(im, dtype=np.float32) / 255.0
    gray = arr.mean(axis=2)
    hist, _ = np.histogram(gray, bins=32, range=(0.0, 1.0), density=True)
    return {
        "mean_rgb": [float(x) for x in arr.mean(axis=(0, 1))],
        "std_rgb": [float(x) for x in arr.std(axis=(0, 1))],
        "luma_mean": float(gray.mean()),
        "luma_std": float(gray.std()),
        "hist": hist.tolist(),
        "size": size,
    }


def hist_l1(a: list[float], b: list[float]) -> float:
    aa = np.asarray(a, dtype=np.float64)
    bb = np.asarray(b, dtype=np.float64)
    n = min(len(aa), len(bb))
    return float(np.abs(aa[:n] - bb[:n]).sum())


def compare_real_synthetic(real_path: Path, synthetic_rgb: np.ndarray | None = None) -> dict[str, Any]:
    real = image_stats(real_path)
    out: dict[str, Any] = {"real": real, "synthetic": None, "metrics": {}}
    if synthetic_rgb is None:
        # Try physics simulator with defaults
        try:
            from physics import simulate_sensor_frame  # type: ignore
            from profiles import (  # type: ignore
                CAMERA_PROFILES,
                FABRIC_COLORS,
                KNIT_PROFILES,
                MACHINE_PROFILES,
            )

            cam = next(iter(CAMERA_PROFILES.values()))
            machine = next(iter(MACHINE_PROFILES.values()))
            knit = next(iter(KNIT_PROFILES.values()))
            color_name = next(iter(FABRIC_COLORS.keys()))
            result = simulate_sensor_frame(
                machine=machine,
                camera=cam,
                diameter_in=32.0,
                gauge_e=machine.default_gauge_e,
                rpm=machine.speed_factor / 32.0,
                fabric_color=color_name,
                angle_deg=0.0,
                working_distance_mm=170.0,
                tilt_deg=15.0,
                shutter_us=80.0,
                light_angle_deg=35.0,
                f_stop=cam.fixed_f_stop or 1.6,
                focal_length_mm=cam.fixed_focal_length_mm or 2.8,
                knit_profile=knit,
                elapsed_s=0.0,
            )
            if hasattr(result, "rgb"):
                synthetic_rgb = np.asarray(result.rgb)
            elif isinstance(result, tuple):
                synthetic_rgb = np.asarray(result[0])
            else:
                synthetic_rgb = np.asarray(result)
        except Exception as exc:  # noqa: BLE001
            out["metrics"]["sim_error"] = str(exc)
            return out

    if synthetic_rgb.max() > 1.5:
        syn = synthetic_rgb.astype(np.float32) / 255.0
    else:
        syn = synthetic_rgb.astype(np.float32)
    if syn.ndim == 2:
        syn = np.stack([syn] * 3, axis=-1)
    syn_u8 = (np.clip(syn, 0, 1) * 255).astype(np.uint8)
    syn_im = Image.fromarray(syn_u8)
    # temp-less stats
    arr = syn.astype(np.float32)
    gray = arr.mean(axis=2)
    hist, _ = np.histogram(gray, bins=32, range=(0.0, 1.0), density=True)
    syn_stats = {
        "mean_rgb": [float(x) for x in arr.mean(axis=(0, 1))],
        "std_rgb": [float(x) for x in arr.std(axis=(0, 1))],
        "luma_mean": float(gray.mean()),
        "luma_std": float(gray.std()),
        "hist": hist.tolist(),
        "size": list(syn_im.size),
    }
    out["synthetic"] = syn_stats
    out["synthetic_image"] = syn_im
    out["metrics"] = {
        "luma_mean_delta": abs(real["luma_mean"] - syn_stats["luma_mean"]),
        "luma_std_delta": abs(real["luma_std"] - syn_stats["luma_std"]),
        "hist_l1": hist_l1(real["hist"], syn_stats["hist"]),
        "rgb_mean_l1": float(
            np.abs(np.asarray(real["mean_rgb"]) - np.asarray(syn_stats["mean_rgb"])).sum()
        ),
    }
    return out


def neutral_scale_reference() -> list[dict[str, Any]]:
    batch_id = get_active_batch_id()
    if not batch_id:
        return []
    batch = get_batch(batch_id)
    if not batch:
        return []
    out = []
    for p in batch.get("patches") or []:
        if p.get("group_name") != "neutral":
            continue
        L, a, b = p.get("L"), p.get("a"), p.get("b")
        if L is None:
            continue
        rgb = lab_to_srgb(float(L), float(a or 0), float(b or 0))
        out.append(
            {
                "patch_id": p["patch_id"],
                "label": p.get("label"),
                "L": L,
                "a": a,
                "b": b,
                "srgb": rgb,
            }
        )
    return out
