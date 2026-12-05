"""Real-to-Target-Camera physical sensor simulator for ChromaTex Lab.

Takes camera-independent, X-Rite D65 color-normalized Golden Fabric ROIs
(e.g., 96x96 mm, 512x512 px from `export_curated.py`) and simulates how a
specific target quality-control camera (industrial area-scan, line-scan,
STEVAL mono, or another mobile device) would capture those exact fabrics
under its optical resolution (px/mm), lens MTF/defocus, line-speed motion
blur, illuminant CCT/gradient, sensor shot+read noise, and ISP tone curve.

Zero OpenCV dependency (NumPy + SciPy + Pillow only) for full portability
between Windows workstations and the Linux Dataset Hub server.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage

try:
    from color_norm import linear_to_srgb, srgb_to_linear
except ImportError:
    from dataset_hub.color_norm import linear_to_srgb, srgb_to_linear  # type: ignore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@dataclass(frozen=True)
class TargetCameraSpec:
    """Physical optical, illumination, and sensor specification of a target camera."""

    name: str
    sensor_width_px: int = 2448
    sensor_height_px: int = 2048
    pixel_um: float = 3.45
    focal_length_mm: float = 12.0
    f_stop: float = 4.0
    working_distance_mm: float = 300.0
    shutter_us: float = 250.0
    iso: float = 100.0
    line_speed_mms: float = 0.0
    motion_angle_deg: float = 90.0
    light_cct_k: float = 6500.0
    light_angle_deg: float = 45.0
    light_gradient_strength: float = 0.06
    vignette_strength: float = 0.05
    defocus_mm: float = 0.0
    lens_mtf_sigma_px: float = 0.35
    exposure_gain: float = 1.0
    target_luma: float | None = None
    shot_noise_scale: float = 0.007
    read_noise_std: float = 0.003
    isp_contrast: float = 1.0
    isp_sharpen: float = 0.0
    is_monochrome: bool = False
    tilt_deg: float = 0.0
    jpeg_quality: int | None = None
    target_px_per_mm_override: float | None = None
    output_size_px: int = 512

    @property
    def px_per_mm(self) -> float:
        if self.target_px_per_mm_override is not None and self.target_px_per_mm_override > 0:
            return float(self.target_px_per_mm_override)
        pixel_mm = max(self.pixel_um / 1000.0, 1e-6)
        wd = max(self.working_distance_mm, 1.0)
        return float(self.focal_length_mm / (wd * pixel_mm))

    @property
    def motion_blur_px(self) -> float:
        return float(abs(self.line_speed_mms) * (self.shutter_us / 1_000_000.0) * self.px_per_mm)

    @property
    def defocus_coc_px(self) -> float:
        if abs(self.defocus_mm) < 1e-4:
            return 0.0
        wd = max(self.working_distance_mm, self.focal_length_mm + 1.0)
        obj_d = max(wd + self.defocus_mm, 1.0)
        coc_mm = (
            (self.focal_length_mm**2)
            * abs(self.defocus_mm)
            / (max(self.f_stop, 0.5) * max(wd - self.focal_length_mm, 1.0) * obj_d)
        )
        return float(coc_mm / max(self.pixel_um / 1000.0, 1e-6))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["computed_px_per_mm"] = round(self.px_per_mm, 3)
        d["computed_motion_blur_px"] = round(self.motion_blur_px, 3)
        d["computed_defocus_coc_px"] = round(self.defocus_coc_px, 3)
        return d


TARGET_CAMERA_PRESETS: dict[str, TargetCameraSpec] = {
    "FSM:GO IMX900 3.2MP (76° M12 Color, Pregius S)": TargetCameraSpec(
        name="FSM:GO IMX900 3.2MP (76° M12 Color, Pregius S)",
        sensor_width_px=2064,
        sensor_height_px=1552,
        pixel_um=2.25,
        focal_length_mm=2.97,
        f_stop=2.2,
        working_distance_mm=180.0,
        shutter_us=200.0,
        iso=100.0,
        line_speed_mms=200.0,
        motion_angle_deg=90.0,
        light_cct_k=5500.0,
        light_gradient_strength=0.05,
        vignette_strength=0.07,
        lens_mtf_sigma_px=0.32,
        shot_noise_scale=0.006,
        read_noise_std=0.003,
        is_monochrome=False,
    ),
    "Basler ace2 5MP (Kalite Kontrol RGB)": TargetCameraSpec(
        name="Basler ace2 5MP (Kalite Kontrol RGB)",
        sensor_width_px=2448,
        sensor_height_px=2048,
        pixel_um=3.45,
        focal_length_mm=12.0,
        f_stop=4.0,
        working_distance_mm=320.0,
        shutter_us=250.0,
        iso=100.0,
        line_speed_mms=180.0,
        motion_angle_deg=90.0,
        light_cct_k=5500.0,
        light_gradient_strength=0.05,
        vignette_strength=0.04,
        lens_mtf_sigma_px=0.30,
        shot_noise_scale=0.006,
        read_noise_std=0.003,
        is_monochrome=False,
    ),
    "STEVAL-16GZMAI1 (VD16GZ Mono)": TargetCameraSpec(
        name="STEVAL-16GZMAI1 (VD16GZ Mono)",
        sensor_width_px=1124,
        sensor_height_px=1364,
        pixel_um=2.61,
        focal_length_mm=2.8,
        f_stop=1.6,
        working_distance_mm=170.0,
        shutter_us=120.0,
        iso=120.0,
        line_speed_mms=250.0,
        motion_angle_deg=0.0,
        light_cct_k=5000.0,
        light_gradient_strength=0.10,
        vignette_strength=0.08,
        lens_mtf_sigma_px=0.45,
        shot_noise_scale=0.010,
        read_noise_std=0.006,
        is_monochrome=True,
    ),
    "Hikrobot 5MP Line-Scan (Kumaş Kontrol Mono)": TargetCameraSpec(
        name="Hikrobot 5MP Line-Scan (Kumaş Kontrol Mono)",
        sensor_width_px=4096,
        sensor_height_px=2048,
        pixel_um=3.45,
        focal_length_mm=16.0,
        f_stop=4.0,
        working_distance_mm=400.0,
        shutter_us=150.0,
        iso=100.0,
        line_speed_mms=350.0,
        motion_angle_deg=90.0,
        light_cct_k=6000.0,
        light_gradient_strength=0.04,
        vignette_strength=0.03,
        lens_mtf_sigma_px=0.28,
        shot_noise_scale=0.006,
        read_noise_std=0.003,
        is_monochrome=True,
    ),
    "Lenovo Tab M10 (Android Saha)": TargetCameraSpec(
        name="Lenovo Tab M10 (Android Saha)",
        sensor_width_px=3264,
        sensor_height_px=2448,
        pixel_um=1.118,
        focal_length_mm=2.48,
        f_stop=2.0,
        working_distance_mm=240.0,
        shutter_us=10000.0,
        iso=180.0,
        line_speed_mms=0.0,
        light_cct_k=5200.0,
        light_gradient_strength=0.08,
        vignette_strength=0.06,
        lens_mtf_sigma_px=0.55,
        shot_noise_scale=0.011,
        read_noise_std=0.006,
        isp_contrast=0.96,
        isp_sharpen=0.15,
        is_monochrome=False,
        jpeg_quality=92,
    ),
    "iPhone 14 Pro (iOS Saha)": TargetCameraSpec(
        name="iPhone 14 Pro (iOS Saha)",
        sensor_width_px=4032,
        sensor_height_px=3024,
        pixel_um=2.454,
        focal_length_mm=6.86,
        f_stop=1.78,
        working_distance_mm=190.0,
        shutter_us=8000.0,
        iso=60.0,
        line_speed_mms=0.0,
        light_cct_k=6500.0,
        light_gradient_strength=0.05,
        vignette_strength=0.03,
        lens_mtf_sigma_px=0.25,
        shot_noise_scale=0.005,
        read_noise_std=0.002,
        isp_contrast=1.08,
        isp_sharpen=0.40,
        is_monochrome=False,
        jpeg_quality=94,
    ),
}


def spec_from_camera_profile(
    cam: Any,
    *,
    working_distance_mm: float = 250.0,
    focal_length_mm: float | None = None,
    f_stop: float | None = None,
    shutter_us: float = 250.0,
    line_speed_mms: float = 0.0,
    light_cct_k: float = 5500.0,
    is_monochrome: bool = False,
) -> TargetCameraSpec:
    """Build a TargetCameraSpec directly from a `profiles.CameraProfile`."""
    f_mm = float(focal_length_mm or getattr(cam, "fixed_focal_length_mm", None) or 12.0)
    f_num = float(f_stop or getattr(cam, "fixed_f_stop", None) or 4.0)
    return TargetCameraSpec(
        name=str(getattr(cam, "name", "Custom Camera")),
        sensor_width_px=int(getattr(cam, "width_px", 2448)),
        sensor_height_px=int(getattr(cam, "height_px", 2048)),
        pixel_um=float(getattr(cam, "pixel_um", 3.45)),
        focal_length_mm=f_mm,
        f_stop=f_num,
        working_distance_mm=float(working_distance_mm),
        shutter_us=float(shutter_us),
        line_speed_mms=float(line_speed_mms),
        light_cct_k=float(light_cct_k),
        is_monochrome=bool(is_monochrome),
    )


def _cct_to_rgb_gain(cct_k: float, ref_cct_k: float = 6500.0) -> np.ndarray:
    """Compute linear RGB chromatic shift from D65 reference to target CCT (Kelvin)."""

    def _kelvin_rgb(k: float) -> np.ndarray:
        t = float(np.clip(k, 2000.0, 12000.0)) / 100.0
        if t <= 66.0:
            r = 255.0
            g = 99.4708025861 * math.log(max(t, 1.0)) - 161.1195681661
            b = 0.0 if t <= 19.0 else 138.5177312231 * math.log(t - 10.0) - 305.0447927307
        else:
            r = 329.698727446 * ((t - 60.0) ** -0.1332047592)
            g = 288.1221695283 * ((t - 60.0) ** -0.0755148492)
            b = 255.0
        srgb = np.clip(np.array([r, g, b], dtype=np.float64) / 255.0, 0.05, 1.0)
        return srgb_to_linear(srgb[None, :])[0]

    target = _kelvin_rgb(cct_k)
    ref = _kelvin_rgb(ref_cct_k)
    gain = target / np.maximum(ref, 1e-6)
    # Preserve luminance energy so CCT shift doesn't change overall brightness
    luma_w = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)
    gain /= max(float(np.dot(gain, luma_w)), 1e-6)
    return gain.astype(np.float32)


def _apply_directional_motion_blur(
    img: np.ndarray, blur_px: float, angle_deg: float
) -> np.ndarray:
    """Apply linear directional motion blur kernel in linear light."""
    if blur_px < 0.35:
        return img
    length = max(3, int(round(blur_px * 1.5)) | 1)
    length = min(length, 41)
    rad = math.radians(angle_deg)
    half = length // 2
    kernel = np.zeros((length, length), dtype=np.float32)
    samples = max(length * 3, 15)
    ts = np.linspace(-0.5 * blur_px, 0.5 * blur_px, samples)
    dx = np.cos(rad) * ts
    dy = np.sin(rad) * ts
    xs = np.clip(np.round(half + dx).astype(int), 0, length - 1)
    ys = np.clip(np.round(half + dy).astype(int), 0, length - 1)
    for x, y in zip(xs, ys):
        kernel[y, x] += 1.0
    s = float(kernel.sum())
    if s <= 0:
        return img
    kernel /= s
    out = np.empty_like(img)
    for c in range(img.shape[2]):
        out[:, :, c] = ndimage.convolve(img[:, :, c], kernel, mode="nearest")
    return out


def _apply_mild_tilt(img: np.ndarray, tilt_deg: float) -> np.ndarray:
    """Apply subtle foreshortening (vertical cosine compression) for tilted camera mount."""
    if abs(tilt_deg) < 1.0:
        return img
    h, w, _ = img.shape
    cos_t = max(math.cos(math.radians(min(abs(tilt_deg), 35.0))), 0.65)
    # Mild projective-like vertical stretch/crop keeping center
    ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)
    # Subtle depth gradient top->bottom
    warp_y = (ys * (1.0 + 0.12 * math.sin(math.radians(tilt_deg)) * ys)) * cos_t
    src_y = np.clip((warp_y * 0.5 + 0.5) * (h - 1), 0.0, h - 1.0)
    idx_y = np.broadcast_to(src_y[:, None], (h, w))
    idx_x = np.broadcast_to(np.arange(w, dtype=np.float32)[None, :], (h, w))
    out = np.empty_like(img)
    for c in range(img.shape[2]):
        out[:, :, c] = ndimage.map_coordinates(
            img[:, :, c], [idx_y, idx_x], order=1, mode="nearest"
        )
    return out


def simulate_real_to_target_camera(
    golden_roi: np.ndarray | Image.Image | Path,
    spec: TargetCameraSpec,
    *,
    source_span_mm: float = 96.0,
    seed: int = 42,
    return_pil: bool = False,
) -> tuple[np.ndarray | Image.Image, dict[str, Any]]:
    """Transform a calibrated Golden Fabric ROI into a target-camera simulated capture.

    Parameters
    ----------
    golden_roi : np.ndarray (H,W,3 float [0..1] or uint8) | PIL.Image | Path
        Camera-independent, X-Rite D65 normalized fabric ROI.
    spec : TargetCameraSpec
        Target camera optical, illumination, speed, noise, and ISP parameters.
    source_span_mm : float
        Physical width/height of `golden_roi` in mm (default 96.0 mm from `target_rectify.py`).
    seed : int
        RNG seed for reproducible sensor shot+read noise.
    return_pil : bool
        If True, returns a `PIL.Image.Image` instead of float32 array.
    """
    if isinstance(golden_roi, (str, Path)):
        with Image.open(golden_roi) as im:
            pil_src = im.convert("RGB")
    elif isinstance(golden_roi, Image.Image):
        pil_src = golden_roi.convert("RGB")
    else:
        arr = np.asarray(golden_roi)
        if arr.dtype != np.uint8:
            arr = np.round(np.clip(arr, 0.0, 1.0) * 255.0).astype(np.uint8)
        pil_src = Image.fromarray(arr, mode="RGB")

    src_w, src_h = pil_src.size
    src_px_per_mm = src_w / max(source_span_mm, 1e-3)
    target_px_per_mm = spec.px_per_mm

    # 1. Optical spatial sampling: resample to the target camera's exact native pixel grid
    #    for this physical 96x96 mm fabric window so Nyquist / optical resolution loss is real.
    native_roi_px = int(np.clip(round(source_span_mm * target_px_per_mm), 48, 2048))
    if native_roi_px != src_w:
        resample = Image.Resampling.LANCZOS if native_roi_px < src_w else Image.Resampling.BICUBIC
        pil_native = pil_src.resize((native_roi_px, native_roi_px), resample)
    else:
        pil_native = pil_src

    srgb = np.asarray(pil_native, dtype=np.float32) / 255.0

    # 2. Convert to linear radiometric light
    h, w, _ = srgb.shape
    lin = srgb_to_linear(srgb.reshape(-1, 3)).reshape(h, w, 3).astype(np.float32)

    # 3. Optional tilt foreshortening
    if abs(spec.tilt_deg) >= 1.0:
        lin = _apply_mild_tilt(lin, spec.tilt_deg)

    # 4. Target illuminant spectrum (CCT) + spatial gradient + optical vignetting
    cct_gain = _cct_to_rgb_gain(spec.light_cct_k, ref_cct_k=6500.0)
    lin = lin * cct_gain[None, None, :]

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx / max(w - 1, 1)) * 2.0 - 1.0
    ny = (yy / max(h - 1, 1)) * 2.0 - 1.0
    ill_field = np.ones((h, w), dtype=np.float32)
    if spec.light_gradient_strength > 1e-4:
        rad = math.radians(spec.light_angle_deg)
        grad = nx * math.cos(rad) + ny * math.sin(rad)
        ill_field *= np.clip(1.0 + spec.light_gradient_strength * grad, 0.5, 1.5)
    if spec.vignette_strength > 1e-4:
        r2 = nx * nx + ny * ny
        ill_field *= np.clip(1.0 - spec.vignette_strength * 0.5 * r2, 0.4, 1.0)
    lin = lin * ill_field[..., None]

    # 5. Lens optical MTF + Defocus Circle of Confusion blur (in native target sensor pixels)
    coc_sigma = spec.defocus_coc_px / 2.355
    total_opt_sigma = math.hypot(max(spec.lens_mtf_sigma_px, 0.0), coc_sigma)
    if total_opt_sigma > 0.15:
        for c in range(3):
            lin[:, :, c] = ndimage.gaussian_filter(lin[:, :, c], sigma=total_opt_sigma)

    # 6. Machine / conveyor line-speed motion blur (in native target sensor pixels)
    blur_px = spec.motion_blur_px
    if blur_px >= 0.35:
        lin = _apply_directional_motion_blur(lin, blur_px, spec.motion_angle_deg)

    # 7. Exposure gain / Auto-Exposure target luma
    if spec.target_luma is not None and spec.target_luma > 0:
        cur_srgb = linear_to_srgb(np.clip(lin, 0.0, 4.0).reshape(-1, 3)).reshape(h, w, 3)
        cur_luma = float(np.mean(cur_srgb))
        # Solve approximate linear gain for target sRGB luma (gamma ~ 2.2)
        gain_lin = (float(spec.target_luma) / max(cur_luma, 1e-3)) ** 2.2
        gain_lin = float(np.clip(gain_lin, 0.25, 4.0))
        lin = lin * gain_lin
        applied_gain = gain_lin
    else:
        lin = lin * float(spec.exposure_gain)
        applied_gain = float(spec.exposure_gain)

    # 8. Sensor noise: Poisson-like shot noise + ISO-scaled Gaussian read noise
    rng = np.random.default_rng(seed)
    iso_ratio = max(spec.iso / 100.0, 0.25)
    if spec.shot_noise_scale > 0 or spec.read_noise_std > 0:
        shot_std = spec.shot_noise_scale * math.sqrt(iso_ratio) * np.sqrt(np.clip(lin, 0.0, 2.0))
        read_std = spec.read_noise_std * iso_ratio
        noise = rng.normal(0.0, 1.0, size=lin.shape).astype(np.float32) * np.hypot(
            shot_std, read_std
        )
        lin = np.clip(lin + noise, 0.0, 1.0)
    else:
        lin = np.clip(lin, 0.0, 1.0)

    # 9. Monochrome sensor conversion (e.g. STEVAL VD16GZ / Basler Mono)
    if spec.is_monochrome:
        mono = (
            0.2126 * lin[:, :, 0] + 0.7152 * lin[:, :, 1] + 0.0722 * lin[:, :, 2]
        ).astype(np.float32)
        lin = np.stack([mono, mono, mono], axis=2)

    # 10. Linear -> sRGB + ISP contrast curve & unsharp mask
    out_srgb = linear_to_srgb(lin.reshape(-1, 3)).reshape(h, w, 3).astype(np.float32)
    if abs(spec.isp_contrast - 1.0) > 1e-3:
        out_srgb = np.clip(0.5 + (out_srgb - 0.5) * float(spec.isp_contrast), 0.0, 1.0)
    if spec.isp_sharpen > 1e-3:
        blurred = np.empty_like(out_srgb)
        for c in range(3):
            blurred[:, :, c] = ndimage.gaussian_filter(out_srgb[:, :, c], sigma=1.0)
        out_srgb = np.clip(out_srgb + float(spec.isp_sharpen) * (out_srgb - blurred), 0.0, 1.0)

    # 11. Resize back to standardized ML input size if requested (preserving simulated optical loss!)
    out_u8 = np.round(np.clip(out_srgb, 0.0, 1.0) * 255.0).astype(np.uint8)
    out_pil = Image.fromarray(out_u8, mode="RGB")
    if spec.output_size_px and out_pil.size[0] != spec.output_size_px:
        out_pil = out_pil.resize(
            (spec.output_size_px, spec.output_size_px), Image.Resampling.BICUBIC
        )

    # 12. Optional JPEG compression cycle
    if spec.jpeg_quality is not None:
        buf = io.BytesIO()
        out_pil.save(buf, format="JPEG", quality=int(np.clip(spec.jpeg_quality, 30, 100)))
        buf.seek(0)
        out_pil = Image.open(buf).convert("RGB")

    sim_meta = {
        "target_camera": spec.name,
        "source_px_per_mm": round(src_px_per_mm, 3),
        "target_px_per_mm": round(target_px_per_mm, 3),
        "native_roi_px": native_roi_px,
        "output_size_px": out_pil.size[0],
        "optical_blur_sigma_px": round(total_opt_sigma, 3),
        "motion_blur_px": round(blur_px, 3),
        "applied_exposure_gain": round(applied_gain, 3),
        "light_cct_k": spec.light_cct_k,
        "is_monochrome": spec.is_monochrome,
        "seed": seed,
    }
    if return_pil:
        return out_pil, sim_meta
    return np.asarray(out_pil, dtype=np.float32) / 255.0, sim_meta


def _jitter_spec(
    base: TargetCameraSpec, rng: np.random.Generator, variant_idx: int
) -> tuple[TargetCameraSpec, int, bool]:
    """Sample realistic operating-envelope jitter around `base` for training augmentation."""
    if variant_idx == 0:
        return base, 0, False
    cct = float(np.clip(base.light_cct_k + rng.uniform(-450.0, 450.0), 2800.0, 9000.0))
    speed = max(0.0, base.line_speed_mms * float(rng.uniform(0.75, 1.25)))
    exp = float(np.clip(base.exposure_gain * rng.uniform(0.88, 1.12), 0.5, 1.8))
    grad = float(np.clip(base.light_gradient_strength + rng.uniform(-0.03, 0.05), 0.0, 0.22))
    grad_ang = float(rng.uniform(0.0, 360.0))
    defocus = float(base.defocus_mm + rng.uniform(-2.5, 2.5))
    iso = max(50.0, base.iso * float(rng.uniform(0.8, 1.35)))
    tilt = float(np.clip(base.tilt_deg + rng.uniform(-3.0, 3.0), -15.0, 15.0))
    d = asdict(base)
    d.update(
        light_cct_k=round(cct, 1),
        line_speed_mms=round(speed, 1),
        exposure_gain=round(exp, 3),
        light_gradient_strength=round(grad, 3),
        light_angle_deg=round(grad_ang, 1),
        defocus_mm=round(defocus, 2),
        iso=round(iso, 1),
        tilt_deg=round(tilt, 2),
    )
    rot_k = int(rng.integers(0, 4))
    hflip = bool(rng.integers(0, 2))
    return TargetCameraSpec(**d), rot_k, hflip


def generate_target_camera_dataset(
    curated_dir: Path,
    out_dir: Path,
    spec: TargetCameraSpec,
    *,
    train_variants: int = 5,
    eval_variants: int = 1,
    seed: int = 42,
) -> dict[str, Any]:
    """Generate a leak-free, ML-ready synthetic target-camera dataset from Golden ROIs.

    Preserves the exact `train` / `val` / `test` split from `curated_dir/splits.json`
    so the same physical fabric never leaks across splits. Output plugs directly into
    `ml/train_classifier.py`.
    """
    curated_dir = Path(curated_dir)
    out_dir = Path(out_dir)
    roi_out = out_dir / "roi_images"
    roi_out.mkdir(parents=True, exist_ok=True)

    manifest_path = curated_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Curated manifest bulunamadı: {manifest_path}")
    src_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    src_samples = src_manifest.get("samples") or []

    splits_path = curated_dir / "splits.json"
    src_splits = (
        json.loads(splits_path.read_text(encoding="utf-8"))
        if splits_path.exists()
        else {"train": [], "val": [], "test": []}
    )
    id_to_split: dict[str, str] = {}
    for split_name in ("train", "val", "test"):
        for rid in src_splits.get(split_name, []):
            id_to_split[rid] = split_name

    rng = np.random.default_rng(seed)
    new_samples: list[dict[str, Any]] = []
    new_splits: dict[str, list[str]] = {"train": [], "val": [], "test": []}
    class_counts: dict[str, int] = {}
    binary_counts: dict[str, int] = {"normal": 0, "defect": 0}

    for idx, sample in enumerate(src_samples):
        rid = str(sample.get("id") or sample.get("record_id") or f"sample_{idx:04d}")
        split_name = sample.get("split") or id_to_split.get(rid, "train")
        roi_rel = sample.get("roi_image") or f"roi_images/{rid}.png"
        roi_path = curated_dir / roi_rel
        if not roi_path.exists():
            continue

        n_var = max(1, int(train_variants)) if split_name == "train" else max(1, int(eval_variants))
        with Image.open(roi_path) as base_im:
            base_pil = base_im.convert("RGB")

        for v in range(n_var):
            v_spec, rot_k, hflip = _jitter_spec(spec, rng, v)
            im_in = base_pil
            if rot_k:
                im_in = im_in.rotate(90 * rot_k)
            if hflip:
                im_in = im_in.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

            sim_pil, sim_meta = simulate_real_to_target_camera(
                im_in,
                v_spec,
                seed=int(seed + idx * 100 + v),
                return_pil=True,
            )
            out_id = f"{rid}__v{v:02d}"
            out_file = roi_out / f"{out_id}.png"
            assert isinstance(sim_pil, Image.Image)
            sim_pil.save(out_file, format="PNG")

            new_rec = dict(sample)
            new_rec["id"] = out_id
            new_rec["record_id"] = out_id
            new_rec["source_record_id"] = rid
            new_rec["variant_index"] = v
            new_rec["split"] = split_name
            new_rec["roi_image"] = f"roi_images/{out_id}.png"
            new_rec["target_camera_sim"] = sim_meta
            new_samples.append(new_rec)
            new_splits.setdefault(split_name, []).append(out_id)

            lbl = str(new_rec.get("label") or "unknown")
            class_counts[lbl] = class_counts.get(lbl, 0) + 1
            blbl = str(new_rec.get("binary_label") or "normal")
            binary_counts[blbl] = binary_counts.get(blbl, 0) + 1

    out_manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generator": "real_to_target_camera_sim_v1",
        "source_curated_dir": str(curated_dir),
        "target_camera_spec": spec.to_dict(),
        "train_variants": train_variants,
        "eval_variants": eval_variants,
        "count": len(new_samples),
        "source_count": len(src_samples),
        "class_counts": class_counts,
        "binary_counts": binary_counts,
        "split_counts": {k: len(v) for k, v in new_splits.items()},
        "samples": new_samples,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(out_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "splits.json").write_text(
        json.dumps(new_splits, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "target_camera_spec.json").write_text(
        json.dumps(spec.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return out_manifest


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Real-to-Target-Camera synthetic dataset generator from Golden Fabric ROIs"
    )
    p.add_argument("--curated-dir", type=Path, required=True, help="Curated Golden ROI export dir")
    p.add_argument("--out-dir", type=Path, required=True, help="Output target-camera dataset dir")
    p.add_argument(
        "--preset",
        type=str,
        default="FSM:GO IMX900 3.2MP (76° M12 Color, Pregius S)",
        choices=list(TARGET_CAMERA_PRESETS.keys()),
    )
    p.add_argument("--train-variants", type=int, default=5)
    p.add_argument("--eval-variants", type=int, default=1)
    p.add_argument("--seed", type=int, default=42)
    return p.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    spec = TARGET_CAMERA_PRESETS[args.preset]
    summary = generate_target_camera_dataset(
        args.curated_dir,
        args.out_dir,
        spec,
        train_variants=args.train_variants,
        eval_variants=args.eval_variants,
        seed=args.seed,
    )
    print(
        json.dumps(
            {
                "generator": summary["generator"],
                "target_camera": spec.name,
                "source_count": summary["source_count"],
                "generated_count": summary["count"],
                "split_counts": summary["split_counts"],
                "binary_counts": summary["binary_counts"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
