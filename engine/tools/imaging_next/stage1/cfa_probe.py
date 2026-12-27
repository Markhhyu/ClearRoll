"""CR396-STAGE1 R2: synthetic CFA-to-common-linear-grid probe.

This is a closed synthetic mechanism probe.  It is not a real RAW decoder, not
a substitute for real sensor data and never signs a real highlight error.
It checks the frozen R2 failure conditions: active-area CFA parity, per-channel
black/white levels, short-exposure clipping, demosaic support across occlusion,
long-exposure no-signal, common mask/denominator and A/A availability.
"""

import math

import numpy as np

FORMAT = "cr396-stage1-cfa-probe-v1"
SLOT_NAMES = ("R", "Gr", "Gb", "B")
CHANNEL_RGB = np.array([0, 1, 1, 2], dtype=np.int8)
PATTERNS = {
    "RGGB": ((0, 1), (2, 3)),
    "GRBG": ((1, 0), (3, 2)),
    "GBRG": ((2, 3), (0, 1)),
    "BGGR": ((3, 2), (1, 0)),
}
DEFAULT_BLACK = np.array([512.0, 520.0, 528.0, 536.0])
DEFAULT_WHITE = np.array([4095.0, 4080.0, 4090.0, 4100.0])
BORDER = 2
NEIGHBORS = (
    (-1, 0),
    (1, 0),
    (0, -1),
    (0, 1),
    (-1, -1),
    (-1, 1),
    (1, -1),
    (1, 1),
)
ORTHOGONAL = ((-1, 0), (1, 0), (0, -1), (0, 1))
DIAGONAL = ((-1, -1), (-1, 1), (1, -1), (1, 1))


def _pattern_name(slots):
    for name, pattern in PATTERNS.items():
        grid = np.array(pattern)
        if (
            slots.shape[0] >= 2
            and slots.shape[1] >= 2
            and np.array_equal(slots[:2, :2], grid)
        ):
            return name
    raise ValueError("unrecognized Bayer pattern")


def slot_grid(pattern, top_margin, left_margin, height, width):
    pat = np.array(PATTERNS[pattern])
    y, x = np.mgrid[0:height, 0:width]
    return pat[(y + top_margin) % 2, (x + left_margin) % 2].astype(np.int8)


def make_scene(height=64, width=96):
    y, x = np.mgrid[0:height, 0:width]
    yn = y / (height - 1)
    xn = x / (width - 1)
    scene = np.empty((height, width, 3), dtype=np.float64)
    scene[..., 0] = 0.10 + 0.18 * xn + 0.08 * yn
    scene[..., 1] = 0.08 + 0.16 * (1.0 - yn) + 0.06 * xn
    scene[..., 2] = 0.06 + 0.12 * yn + 0.06 * (1.0 - xn)
    texture = 0.03 * np.sin(2.0 * np.pi * 6.0 * xn)
    scene += texture[..., None] * np.array([1.0, 0.7, 0.5])
    scene[8:20, 8:24, :] = 0.18
    white_texture = 0.75 + 0.04 * np.sin(2.0 * np.pi * 10.0 * xn[8:20, 40:56])
    scene[8:20, 40:56, :] = white_texture[..., None]
    scene[28:36, 40:52, :] = np.array([1.02, 0.35, 0.25])
    scene[40:56, 8:24, :] = 0.03
    scene[56:62, 8:24, :] = 0.0
    scene[40:52, 60:80, :] = 0.80
    scene[24:34, 64:80, :] = 0.30
    return np.clip(scene, 0.0, 1.2)


def make_regions(height=64, width=96):
    regions = np.zeros((height, width), dtype=np.int16)
    regions[8:20, 8:24] = 1  # midgray
    regions[8:20, 40:56] = 2  # white texture / long no signal
    regions[28:36, 40:52] = 3  # red highlight, short R clips
    regions[40:56, 8:24] = 4  # shadow
    regions[56:62, 8:24] = 5  # black patch
    regions[40:52, 60:80] = 6  # long no signal
    regions[24:34, 64:80] = 7  # occlusion / illumination mismatch
    return regions


REGION_NAMES = {
    0: "base",
    1: "midgray",
    2: "white_texture",
    3: "red_highlight",
    4: "shadow",
    5: "black",
    6: "long_no_signal",
    7: "occlusion",
}
REGION_WEIGHTS = {
    0: 1.0,
    1: 1.0,
    2: 2.0,
    3: 0.0,
    4: 1.0,
    5: 0.0,
    6: 0.0,
    7: 0.0,
}


def build_raw(
    scene,
    exposure,
    *,
    actual_black=DEFAULT_BLACK,
    actual_white=DEFAULT_WHITE,
    raw_pattern="RGGB",
    top_margin=0,
    left_margin=0,
    noise_seed=None,
    occlusion_mask=None,
    occlusion_scale=0.6,
):
    height, width = scene.shape[:2]
    slots = slot_grid(raw_pattern, top_margin, left_margin, height, width)
    rgb = CHANNEL_RGB[slots]
    effective = scene
    if occlusion_mask is not None:
        effective = scene.copy()
        effective[occlusion_mask] *= occlusion_scale
    signal = effective[np.arange(height)[:, None], np.arange(width)[None, :], rgb]
    signal = signal * float(exposure)
    span = actual_white[slots] - actual_black[slots]
    codes = actual_black[slots] + signal * span
    if noise_seed is not None:
        rng = np.random.default_rng(noise_seed)
        codes = codes + rng.normal(0.0, 1.5, size=codes.shape)
    codes = np.clip(codes, 0.0, actual_white[slots])
    return codes


def _shift(array, dy, dx):
    padded = np.pad(array, 1, mode="edge")
    h, w = array.shape
    return padded[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w]


def _shift_bool(mask, dy, dx):
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    h, w = mask.shape
    return padded[1 + dy : 1 + dy + h, 1 + dx : 1 + dx + w]


def dilate(mask, radius=1):
    result = np.zeros_like(mask, dtype=bool)
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    h, w = mask.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            result |= padded[
                radius + dy : radius + dy + h, radius + dx : radius + dx + w
            ]
    return result


def erode(mask, radius=1):
    result = np.ones_like(mask, dtype=bool)
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    h, w = mask.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            result &= padded[
                radius + dy : radius + dy + h, radius + dx : radius + dx + w
            ]
    return result


def crop(array, border=BORDER):
    if border == 0:
        return array
    return array[border:-border, border:-border]


def parity_check(raw_pattern, top_margin, left_margin, declared_pattern):
    actual = slot_grid(raw_pattern, top_margin, left_margin, 2, 2)
    declared = slot_grid(declared_pattern, 0, 0, 2, 2)
    mismatch = not np.array_equal(actual, declared)
    return {
        "actual_slots": [SLOT_NAMES[int(v)] for v in actual.ravel()],
        "declared_slots": [SLOT_NAMES[int(v)] for v in declared.ravel()],
        "mismatch": mismatch,
        "effective_pattern": _pattern_name(
            slot_grid(raw_pattern, top_margin, left_margin, 2, 2)
        ),
        "reason": "cfa_origin_parity_mismatch" if mismatch else None,
    }


def demosaic(
    raw,
    *,
    declared_black=DEFAULT_BLACK,
    declared_white=DEFAULT_WHITE,
    declared_pattern="RGGB",
):
    """Bilinear demosaic with declared metadata; returns linear RGB (H,W,3)."""
    height, width = raw.shape
    slots = slot_grid(declared_pattern, 0, 0, height, width)
    span = declared_white[slots] - declared_black[slots]
    norm = (raw - declared_black[slots]) / span
    out = np.zeros((height, width, 3), dtype=np.float64)
    for channel in range(3):
        own = CHANNEL_RGB[slots] == channel
        total = np.zeros((height, width), dtype=np.float64)
        count = np.zeros((height, width), dtype=np.float64)
        for dy, dx in NEIGHBORS:
            nval = _shift(norm, dy, dx)
            nslot = _shift(slots, dy, dx)
            mask = CHANNEL_RGB[nslot] == channel
            total += np.where(mask, nval, 0.0)
            count += mask.astype(np.float64)
        avg = np.where(count > 0, total / np.maximum(count, 1.0), 0.0)
        out[..., channel] = np.where(own, norm, avg)
    return out


def clip_site_mask(raw, declared_white, slots):
    return raw >= (declared_white[slots] - 1e-6)


def support_offsets(site):
    """Offsets actually read by this bilinear demosaic for one CFA site type."""
    if site in (1, 2):
        return ((0, 0),) + ORTHOGONAL
    return ((0, 0),) + ORTHOGONAL + DIAGONAL


def long_no_signal_mask(long_raw, declared_white, slots):
    saturated = long_raw >= (declared_white[slots] - 1e-6)
    result = np.zeros_like(saturated)
    for site in range(4):
        all_saturated = np.ones_like(saturated)
        for dy, dx in support_offsets(site):
            values = saturated if (dy, dx) == (0, 0) else _shift_bool(saturated, dy, dx)
            all_saturated &= values
        result |= (slots == site) & all_saturated
    return result


def measure_black_bias(raw, declared_black, slots, black_mask):
    biases = []
    for site in range(4):
        positions = (slots == site) & black_mask
        values = raw[positions]
        if values.size == 0:
            biases.append(None)
            continue
        biases.append(float(np.median(values) - declared_black[site]))
    numeric = [abs(v) for v in biases if v is not None]
    return {
        "per_site_bias_codes": biases,
        "max_abs_bias_codes": max(numeric) if numeric else None,
    }


def green_imbalance(norm, slots, mask):
    gr = norm[(slots == 1) & mask]
    gb = norm[(slots == 2) & mask]
    if gr.size == 0 or gb.size == 0:
        return None
    return float(np.mean(gr) - np.mean(gb))


def weights_from_regions(regions, weights=REGION_WEIGHTS):
    out = np.zeros(regions.shape, dtype=np.float64)
    for label, weight in weights.items():
        out[regions == label] = weight
    return out


def weighted_error(recon, reference, mask, weights, min_denominator):
    if type(min_denominator) not in (int, float) or not math.isfinite(min_denominator):
        raise ValueError("invalid_min_denominator")
    if min_denominator <= 0:
        raise ValueError("invalid_min_denominator")
    if not isinstance(recon, np.ndarray) or not isinstance(reference, np.ndarray):
        raise TypeError("invalid_arrays")
    if not isinstance(mask, np.ndarray) or mask.dtype != bool:
        raise ValueError("invalid_mask")
    if mask.shape != recon.shape[:2] or reference.shape != recon.shape:
        raise ValueError("shape mismatch")
    if not isinstance(weights, np.ndarray) or weights.shape != mask.shape:
        raise ValueError("shape mismatch")
    try:
        weights_f = np.asarray(weights, dtype=np.float64)
        recon_f = np.asarray(recon[mask], dtype=np.float64)
        ref_f = np.asarray(reference[mask], dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_dtype") from exc
    if not np.isfinite(weights_f).all() or np.any(weights_f[mask] <= 0):
        raise ValueError("invalid_weight")
    if not (np.isfinite(recon_f).all() and np.isfinite(ref_f).all()):
        raise ValueError("nonfinite samples")
    weight_column = weights_f[mask, None]
    numerator = float(np.sum(weight_column * np.abs(recon_f - ref_f)))
    denominator = float(np.sum(weight_column * np.abs(ref_f)))
    if not math.isfinite(numerator) or not math.isfinite(denominator):
        raise ValueError("nonfinite_result")
    if denominator < float(min_denominator):
        raise ValueError("zero_or_below_min_denominator")
    error = numerator / denominator
    if not math.isfinite(error):
        raise ValueError("nonfinite_result")
    return {
        "error": error,
        "numerator": numerator,
        "denominator": denominator,
        "valid_pixels": int(mask.sum()),
    }


def check_artifacts(recon, mask):
    values = recon[mask]
    if values.size == 0:
        return {"checked": 0, "finite": True, "non_negative": True}
    return {
        "checked": int(values.size),
        "finite": bool(np.isfinite(values).all()),
        "non_negative": bool(np.all(values >= -1e-9)),
    }


def _rmse(a, b, mask):
    diff = a[mask] - b[mask]
    return float(np.sqrt(np.mean(diff * diff)))


def probe_results():
    """Deterministic synthetic R2 probe with quantitative counterexample checks."""
    height, width = 64, 96
    scene = make_scene(height, width)
    regions = make_regions(height, width)
    occlusion = regions == 7
    short_raw = build_raw(scene, 1.0, noise_seed=101)
    long_raw = build_raw(
        scene, 2.0, noise_seed=202, occlusion_mask=occlusion, occlusion_scale=0.6
    )
    slots = slot_grid("RGGB", 0, 0, height, width)
    short_recon = demosaic(short_raw)
    long_recon = demosaic(long_raw)
    short_norm = (short_raw - DEFAULT_BLACK[slots]) / (
        DEFAULT_WHITE[slots] - DEFAULT_BLACK[slots]
    )

    border = np.zeros((height, width), dtype=bool)
    border[BORDER : height - BORDER, BORDER : width - BORDER] = True
    short_clip_site = clip_site_mask(short_raw, DEFAULT_WHITE, slots)
    short_clip_support = dilate(short_clip_site, 1)
    occlusion_support = dilate(occlusion, 1)
    no_long_signal = long_no_signal_mask(long_raw, DEFAULT_WHITE, slots)
    geometric_mask = border & ~short_clip_support & ~occlusion_support & ~no_long_signal
    region_weights_full = weights_from_regions(regions)
    positive_weight = region_weights_full > 0
    score_mask = geometric_mask & positive_weight
    artifact_only = border & ~short_clip_support & ~occlusion_support & no_long_signal
    naive_mask = border & ~occlusion & ~no_long_signal

    scene_c = crop(scene)
    regions_c = crop(regions)
    short_c = crop(short_recon)
    long_c = crop(long_recon)
    border_c = crop(border)
    geometric_c = crop(geometric_mask)
    score_c = crop(score_mask)
    artifact_c = crop(artifact_only)
    naive_c = crop(naive_mask)
    short_clip_site_c = crop(short_clip_site)
    short_clip_support_c = crop(short_clip_support)
    occlusion_c = crop(occlusion)
    occlusion_support_c = crop(occlusion_support)
    no_long_c = crop(no_long_signal)

    baseline_short_rmse = _rmse(short_c, scene_c, border_c)
    baseline_long_rmse = _rmse(long_c, scene_c, border_c)

    # Counterexample 1: active-area origin shifted by one pixel (odd left margin).
    shifted_short = build_raw(scene, 1.0, noise_seed=101, left_margin=1)
    shifted_parity = parity_check("RGGB", 0, 1, "RGGB")
    effective_pattern = shifted_parity["effective_pattern"]
    wrong_recon = demosaic(shifted_short, declared_pattern="RGGB")
    right_recon = demosaic(shifted_short, declared_pattern=effective_pattern)
    shift_wrong_rmse = _rmse(crop(wrong_recon), scene_c, border_c)
    shift_right_rmse = _rmse(crop(right_recon), scene_c, border_c)

    # Counterexample 2: only the Gr black level changes (declared stays old).
    bad_black = DEFAULT_BLACK.copy()
    bad_black[1] = 584.0
    bad_short = build_raw(scene, 1.0, actual_black=bad_black, noise_seed=101)
    bad_slots = slots
    bad_norm = (bad_short - DEFAULT_BLACK[bad_slots]) / (
        DEFAULT_WHITE[bad_slots] - DEFAULT_BLACK[bad_slots]
    )
    black_mask = regions == 5
    black_bias = measure_black_bias(bad_short, DEFAULT_BLACK, bad_slots, black_mask)
    midgray_mask = regions == 1
    bad_green_imbalance = green_imbalance(bad_norm, bad_slots, midgray_mask)
    good_norm = short_norm
    good_green_imbalance = green_imbalance(good_norm, slots, midgray_mask)
    bad_recon = demosaic(bad_short)
    bad_midgray_err = _rmse(crop(bad_recon), scene_c, crop(midgray_mask))
    good_midgray_err = _rmse(short_c, scene_c, crop(midgray_mask))

    # Counterexample 3: short exposure single-channel clipping.
    clip_site_count = int((short_clip_site_c).sum())
    clip_support_count = int((short_clip_support_c).sum())
    naive_clip_points = int((naive_c & short_clip_support_c).sum())
    score_clip_points = int((score_c & short_clip_support_c).sum())
    red_mask_c = regions_c == 3
    red_short_error = float(np.mean(np.abs(short_c[red_mask_c] - scene_c[red_mask_c])))
    clean_error = float(np.mean(np.abs(short_c[score_c] - scene_c[score_c])))

    # Counterexample 4: demosaic support crosses occlusion boundary.
    occlusion_pixels = int(occlusion_c.sum())
    occlusion_support_pixels = int(occlusion_support_c.sum())
    occlusion_ring = occlusion_support_c & ~occlusion_c
    naive_ring_points = int((naive_c & occlusion_ring).sum())
    score_ring_points = int((score_c & occlusion_ring).sum())
    mismatch = np.abs(long_c - 2.0 * short_c).max(axis=2)
    ring_error = (
        float(np.mean(mismatch[occlusion_ring])) if occlusion_ring.any() else None
    )
    clean_error_pair = float(np.mean(mismatch[score_c])) if score_c.any() else None

    # Counterexample 5: long exposure has no signal; only artifacts are checked.
    no_long_pixels = int(no_long_c.sum())
    artifact_pixels = int(artifact_c.sum())
    artifact_check = check_artifacts(long_c, artifact_c)
    bad_artifact = long_c.copy()
    if artifact_c.any():
        ys, xs = np.nonzero(artifact_c)
        bad_artifact[ys[0], xs[0], 0] = np.nan
    bad_artifact_check = check_artifacts(bad_artifact, artifact_c)

    weights = weights_from_regions(regions_c)
    baseline_metric = weighted_error(long_c, 2.0 * short_c, score_c, weights, 1.0)
    zero_region = np.zeros_like(score_c)
    zero_denominator_rejected = False
    try:
        weighted_error(long_c, 2.0 * short_c, zero_region, weights, 1.0)
    except ValueError as exc:
        zero_denominator_rejected = str(exc) == "zero_or_below_min_denominator"

    # A/A: same seed reproduces bit-identically; another seed yields nonzero noise.
    repeat_short = build_raw(scene, 1.0, noise_seed=101)
    other_short = build_raw(scene, 1.0, noise_seed=303)
    aa_same = float(np.max(np.abs(repeat_short - short_raw)))
    aa_other = float(np.mean(np.abs(other_short - short_raw)))

    return {
        "format": FORMAT,
        "scene_shape": [height, width],
        "baseline": {
            "short_rmse_vs_synthetic_scene": baseline_short_rmse,
            "long_rmse_vs_synthetic_scene": baseline_long_rmse,
            "weighted_common_error": baseline_metric["error"],
            "valid_pixels": baseline_metric["valid_pixels"],
            "denominator": baseline_metric["denominator"],
            "green_imbalance": good_green_imbalance,
            "midgray_rmse": good_midgray_err,
            "aa_same_seed_max_abs_code_diff": aa_same,
            "aa_other_seed_mean_abs_code_diff": aa_other,
        },
        "origin_shift_one_pixel": {
            "parity": shifted_parity,
            "wrong_declared_rmse": shift_wrong_rmse,
            "correct_effective_rmse": shift_right_rmse,
            "detected": shifted_parity["mismatch"],
        },
        "green_black_level_changed": {
            "declared_black": DEFAULT_BLACK.tolist(),
            "actual_black": bad_black.tolist(),
            "measured_bias": black_bias,
            "green_imbalance": bad_green_imbalance,
            "baseline_green_imbalance": good_green_imbalance,
            "midgray_rmse": bad_midgray_err,
            "baseline_midgray_rmse": good_midgray_err,
            "detected": bool(
                black_bias["max_abs_bias_codes"] is not None
                and black_bias["max_abs_bias_codes"] > 2.0
            ),
        },
        "short_single_channel_clip": {
            "clipped_site_pixels": clip_site_count,
            "support_excluded_pixels": clip_support_count,
            "naive_mask_contaminated_pixels": naive_clip_points,
            "score_mask_contaminated_pixels": score_clip_points,
            "red_highlight_mean_abs_error": red_short_error,
            "clean_mean_abs_error": clean_error,
        },
        "occlusion_support": {
            "occlusion_pixels": occlusion_pixels,
            "support_excluded_pixels": occlusion_support_pixels,
            "ring_pixels": int(occlusion_ring.sum()),
            "naive_mask_ring_pixels": naive_ring_points,
            "score_mask_ring_pixels": score_ring_points,
            "ring_long_short_mismatch": ring_error,
            "clean_long_short_mismatch": clean_error_pair,
        },
        "long_no_signal": {
            "no_signal_pixels": no_long_pixels,
            "artifact_only_pixels": artifact_pixels,
            "artifact_check": artifact_check,
            "injected_nonfinite_check": bad_artifact_check,
            "zero_denominator_rejected": zero_denominator_rejected,
        },
        "mask_counts": {
            "border_valid": int(border_c.sum()),
            "geometric_valid": int(geometric_c.sum()),
            "positive_weight_valid": int(score_c.sum()),
            "zero_weight_geometric": int((geometric_c & ~crop(positive_weight)).sum()),
            "score_valid": int(score_c.sum()),
            "artifact_only": int(artifact_c.sum()),
            "naive_valid": int(naive_c.sum()),
        },
        "normalization_note": (
            "Synthetic probe divides each CFA site by its per-slot (white-black) span. "
            "Actual R raw_decoder.cpp:974-989 uses uniform maximum-black for scale while "
            "recording per-slot black/white separately; this difference is an open real-input gap."
        ),
    }


def _shift_scene(scene, dx):
    """Bilinear horizontal shift of a synthetic scene (for geometry-gap probe)."""
    padded = np.pad(scene, ((0, 0), (1, 1), (0, 0)), mode="edge")
    left = padded[:, 0:-2, :]
    right = padded[:, 1:-1, :]
    frac = dx - math.floor(dx)
    return (1.0 - frac) * left + frac * right


def secondary_drift_probe():
    """Independent synthetic checks for motion occlusion, illumination and geometry."""
    height, width = 48, 64
    scene = make_scene(height, width)
    slots = slot_grid("RGGB", 0, 0, height, width)
    border = np.zeros((height, width), dtype=bool)
    border[BORDER : height - BORDER, BORDER : width - BORDER] = True
    midgray = np.zeros((height, width), dtype=bool)
    midgray[8:20, 8:24] = True

    short_raw = build_raw(scene, 1.0, noise_seed=501)
    short_recon = demosaic(short_raw)
    short_c = crop(short_recon)
    border_c = crop(border)

    # 1. Motion occlusion: a block differs in the long exposure.
    motion_scene = scene.copy()
    motion_scene[24:32, 36:48, :] = 0.05
    long_motion_raw = build_raw(motion_scene, 2.0, noise_seed=502)
    long_motion_recon = crop(demosaic(long_motion_raw))
    motion_mask = np.zeros((height, width), dtype=bool)
    motion_mask[24:32, 36:48] = True
    motion_support = dilate(motion_mask, 1)
    motion_c = crop(motion_mask)
    motion_support_c = crop(motion_support)
    motion_mismatch = np.abs(long_motion_recon - 2.0 * short_c).max(axis=2)
    motion_score = border_c & ~motion_support_c

    # 2. Illumination drift: long exposure is 10% brighter than the locked ratio.
    drift_scene = scene * 1.1
    long_drift_raw = build_raw(drift_scene, 2.0, noise_seed=503)
    drift_norm = (long_drift_raw - DEFAULT_BLACK[slots]) / (
        DEFAULT_WHITE[slots] - DEFAULT_BLACK[slots]
    )
    short_norm = (short_raw - DEFAULT_BLACK[slots]) / (
        DEFAULT_WHITE[slots] - DEFAULT_BLACK[slots]
    )
    midgray_ratio = float(np.mean(drift_norm[midgray]) / np.mean(short_norm[midgray]))
    illumination_detected = abs(midgray_ratio - 2.0) > 0.01

    # 3. Geometric error: high-frequency scene, long exposure shifted by half a pixel.
    _y, x = np.mgrid[0:height, 0:width]
    geo_scene = scene + (0.08 * np.sin(2.0 * np.pi * 8.0 * x / width))[
        ..., None
    ] * np.array([1.0, 0.8, 0.6])
    geo_short_c = crop(demosaic(build_raw(geo_scene, 1.0, noise_seed=505)))
    geo_clean_c = crop(demosaic(build_raw(geo_scene, 2.0, noise_seed=506)))
    long_geo_recon = crop(
        demosaic(build_raw(_shift_scene(geo_scene, 0.5), 2.0, noise_seed=504))
    )
    clean_mismatch = float(np.mean(np.abs(geo_clean_c - 2.0 * geo_short_c)))
    geo_mismatch = float(np.mean(np.abs(long_geo_recon - 2.0 * geo_short_c)))
    geometry_detected = geo_mismatch > clean_mismatch * 1.5

    return {
        "format": FORMAT,
        "motion_occlusion": {
            "occlusion_pixels": int(motion_c.sum()),
            "support_excluded_pixels": int(motion_support_c.sum()),
            "naive_contaminated_pixels": int((border_c & motion_c).sum()),
            "score_contaminated_pixels": int((motion_score & motion_c).sum()),
            "occluded_mismatch": float(np.mean(motion_mismatch[motion_c])),
            "clean_mismatch": float(np.mean(motion_mismatch[motion_score])),
            "detected": int((motion_score & motion_c).sum()) == 0,
        },
        "illumination_drift": {
            "declared_ratio": 2.0,
            "midgray_measured_ratio": midgray_ratio,
            "detected": illumination_detected,
        },
        "geometric_error": {
            "shift_pixels": 0.5,
            "clean_long_short_mismatch": clean_mismatch,
            "shifted_long_short_mismatch": geo_mismatch,
            "detected": geometry_detected,
        },
    }
