"""RAW-03D low-light trace: frozen A / D2 operators, recipes and 16-bit zero model.

Research-only CPU arithmetic; synthetic/desensitized only.  A is the baseline
PV2 linear contrast; D2 is the frozen RAW-03C dynamic narrow-region operator
(no D3, no tuning).  The CPU model is exact for A/D2 and the pack shader's
CCTF/16-bit quantization on neutral/grayscale input.  Colour-space values use
a documented linear approximation without CAM16 gamut compression; film
50D+2383 values are authoritative only from the out-of-tree stage dumps.
"""
from __future__ import annotations

import math

import numpy as np

MID_GREY = 0.18
SLOPE_GAIN = 1.2
SLOPE_FLOOR = 0.05
LUMA = np.array([0.2880, 0.7119, 0.0001], dtype=np.float32)  # engine PV2 Y row
ARMS = ("A", "D2")
D2_Y_LO = 0.06
D2_Y_HI = 0.12
D2_POS_J_FACTOR = 1.5
D2_EPS = 1e-12
D2_MIN_C = -5.0 / 6.0
D2_MIN_S = 100.0 * D2_MIN_C
D2_MAX_S = 100.0
CCTF_MODES = {0: "sRGB", 1: "gamma1.8", 2: "gamma256_563", 3: "rec709"}

# Static linear ProPhoto RGB (D50) -> sRGB (D65) approximation, row-normalized
# to preserve neutral/grayscale exactly.  No CAM16 gamut compression here;
# the authoritative colour stage comes from the instrumented convert dump.
_PP = np.array([
    [0.7976749, 0.1351917, 0.0313534],
    [0.2880402, 0.7118741, 0.0000857],
    [0.0000000, 0.0000000, 0.8252100],
], dtype=np.float64)
_BRADFORD = np.array([
    [0.9555766, -0.0230393, 0.0631636],
    [-0.0282894, 1.0099416, 0.0210077],
    [0.0122982, -0.0204830, 1.3299098],
], dtype=np.float64)
_XYZ_SRGB = np.array([
    [3.2404542, -1.5371385, -0.4985314],
    [-0.9692660, 1.8760108, 0.0415560],
    [0.0556434, -0.2040259, 1.0572252],
], dtype=np.float64)
PROPHOTO_TO_SRGB = (_XYZ_SRGB @ _BRADFORD @ _PP)
PROPHOTO_TO_SRGB = PROPHOTO_TO_SRGB / PROPHOTO_TO_SRGB.sum(axis=1, keepdims=True)

BASE_ADJUSTMENTS = {
    "enabled": True, "exposure": 0.0, "contrast": 0.0, "brightness": 0.0,
    "highlights": 0.0, "shadows": 0.0, "blackPoint": 0.0, "whitePoint": 0.0,
    "saturation": 0.0, "temperature": 0.0, "tint": 0.0,
}
RESTORE4_ADJUSTMENTS = {
    **BASE_ADJUSTMENTS, "exposure": 0.18, "contrast": 4.0,
    "brightness": 13.0, "highlights": -45.0, "shadows": 1.0,
}
PURE15_ADJUSTMENTS = {**BASE_ADJUSTMENTS, "contrast": 15.0}
FILM_OPEN = {
    "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383",
    "grain_seed": 211, "auto_exposure": False, "exposure_compensation_ev": 0,
    "grain_active": False, "halation_active": False, "glare_active": False,
    "print_grain_amount": 0, "scan_film": False, "film_format_mm": 36,
    "grain_sublayers_active": False, "halation_renormalize": False,
    "filter_shift_scale": 40, "scanner_unsharp_amount": 0,
    "preview_long_edge": 2560, "digital_intermediate": False,
}
RECIPES = {
    "zero": {"no_film": True, "adjustments": dict(BASE_ADJUSTMENTS)},
    "restore4": {"no_film": True, "adjustments": dict(RESTORE4_ADJUSTMENTS)},
    "pure15": {"no_film": True, "adjustments": dict(PURE15_ADJUSTMENTS)},
    "film50d2383": {"no_film": False, "adjustments": dict(BASE_ADJUSTMENTS),
                    "open_params": dict(FILM_OPEN)},
}


def slope_a(contrast_percent: float) -> float:
    return 1.0 + SLOPE_GAIN * float(contrast_percent) / 100.0


def _f_a_scalar(x, g):
    return MID_GREY + (x - MID_GREY) * g


def _smoothstep_p(x):
    u = np.clip(x / MID_GREY, 0.0, 1.0)
    return u * u * (2.0 - u) * (2.0 - u)


def f_b_scalar(x, g):
    """Frozen D2 negative-branch / D tone B curve."""
    x = np.asarray(x)
    out = np.empty_like(x, dtype=np.result_type(x, np.float32))
    neg = x < 0.0
    low = (x >= 0.0) & (x <= MID_GREY)
    high = x > MID_GREY
    out[neg] = x[neg]
    if np.any(low):
        xl = x[low]
        out[low] = xl - (g - 1.0) * (MID_GREY - xl) * _smoothstep_p(xl)
    if np.any(high):
        out[high] = MID_GREY + (x[high] - MID_GREY) * g
    return out


def _b_tone_prime_scalar(x: float, g: float) -> float:
    if x <= 0.0:
        return 1.0
    if x <= MID_GREY:
        u = x / MID_GREY
        a = u * (2.0 - u) * (-5.0 * u * u + 10.0 * u - 4.0)
        return 1.0 + (g - 1.0) * a
    return g


def d2_hermite_params(k: float) -> dict:
    g = max(float(k), SLOPE_FLOOR)
    v0 = float(f_b_scalar(np.array([D2_Y_LO], dtype=np.float64), g)[0])
    v1 = float(MID_GREY + (D2_Y_HI - MID_GREY) * float(k))
    m0 = max(0.0, _b_tone_prime_scalar(D2_Y_LO, g))
    m1 = max(0.0, float(k))
    sec = (v1 - v0) / (D2_Y_HI - D2_Y_LO)
    if not (sec > 0.0):
        raise ValueError("D2 transition has non-positive secant")
    a0, a1 = m0 / sec, m1 / sec
    clamped = a0 * a0 + a1 * a1 > 9.0
    if clamped:
        tau = 3.0 / math.sqrt(a0 * a0 + a1 * a1)
        c0, c1 = tau * a0 * sec, tau * a1 * sec
    else:
        c0, c1 = m0, m1
    return {"g": g, "v0": v0, "v1": v1, "m0": m0, "m1": m1,
            "sec": sec, "c0": c0, "c1": c1, "clamped": clamped}


def d2_positive_params(k: float) -> dict:
    k = float(k)
    if not (k > 1.0):
        return {"t": 0.0, "j": 0.0, "guard": True}
    t = MID_GREY * (k - 1.0) / k
    j = D2_POS_J_FACTOR * t
    return {"t": t, "j": j, "guard": not (j > D2_EPS)}


def d2_positive_seam(k: float) -> float:
    prm = d2_positive_params(k)
    if prm["guard"]:
        return 0.0
    t, j = prm["t"], prm["j"]
    if j > D2_EPS:
        y_seam = (3.0 * D2_EPS * j * j / k) ** (1.0 / 3.0)
        if y_seam < j:
            return y_seam
    return max(j, t + D2_EPS / k)


def f_d2_scalar(y, k):
    """Frozen RAW-03C D2 luminance tone (positive dynamic + negative fixed band)."""
    y = np.asarray(y)
    dtype = np.result_type(y, np.float32)
    out = np.empty_like(y, dtype=dtype)
    k = float(k)
    if k > 1.0:
        tiny = y <= D2_EPS
        out[tiny] = y[tiny]
        prm = d2_positive_params(k)
        if prm["guard"]:
            out[~tiny] = y[~tiny]
            return out
        t = prm["t"]
        j = prm["j"]
        pos = y > D2_EPS
        low = pos & (y < j)
        high = pos & (y >= j)
        if np.any(low):
            out[low] = np.maximum(
                D2_EPS, (k / 3.0) * y[low] * (y[low] / j) ** 2)
        if np.any(high):
            out[high] = np.maximum(D2_EPS, k * (y[high] - t))
        return out
    g = max(k, SLOPE_FLOOR)
    tiny = y <= D2_EPS
    out[tiny] = y[tiny]
    low = (y > D2_EPS) & (y <= D2_Y_LO)
    if np.any(low):
        out[low] = f_b_scalar(y[low], g)
    high = y >= D2_Y_HI
    if np.any(high):
        out[high] = MID_GREY + (y[high] - MID_GREY) * k
    mid = (y > D2_Y_LO) & (y < D2_Y_HI)
    if np.any(mid):
        prm = d2_hermite_params(k)
        h = D2_Y_HI - D2_Y_LO
        t = (y[mid] - D2_Y_LO) / h
        out[mid] = ((2.0 * t ** 3 - 3.0 * t ** 2 + 1.0) * prm["v0"]
                    + (t ** 3 - 2.0 * t ** 2 + t) * h * prm["c0"]
                    + (-2.0 * t ** 3 + 3.0 * t ** 2) * prm["v1"]
                    + (t ** 3 - t ** 2) * h * prm["c1"])
    return out


def _as_rgb(rgb):
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.shape[-1] != 3:
        raise ValueError("RGB array must end in three channels")
    return arr


def operator_a(rgb, contrast_percent: float):
    arr = _as_rgb(rgb)
    if contrast_percent == 0.0:
        return arr.copy()
    g = np.float32(slope_a(contrast_percent))
    p = np.float32(MID_GREY)
    return (p + (arr - p) * g).astype(np.float32)


def operator_d2(rgb, contrast_percent: float):
    """Frozen RAW-03C D2; feasible slider [-83.3333, 100], k<0 rejected."""
    arr = _as_rgb(rgb)
    if contrast_percent == 0.0:
        return arr.copy()
    if slope_a(contrast_percent) < 0.0:
        raise ValueError(
            f"D2 k<0 impossible: contrast {contrast_percent} outside "
            f"feasible range [{D2_MIN_S}, {D2_MAX_S}]")
    if not (D2_MIN_S <= contrast_percent <= D2_MAX_S):
        raise ValueError(
            f"D2 contrast {contrast_percent} outside feasible range "
            f"[{D2_MIN_S}, {D2_MAX_S}]")
    k = slope_a(contrast_percent)
    y = np.tensordot(arr, LUMA, axes=([-1], [0])).astype(np.float32)
    out = arr.copy()
    if k > 1.0:
        prm = d2_positive_params(k)
        if prm["guard"]:
            return out
        t = np.float32(prm["t"])
        j = np.float32(prm["j"])
        pos = y > np.float32(D2_EPS)
        low = pos & (y < j)
        high = pos & (y >= j)
        if np.any(low):
            ratio = np.maximum(
                np.float32(D2_EPS) / y[low],
                np.float32(k / 3.0) * (y[low] / j) ** 2)
            out[low] = arr[low] * ratio[..., None]
        if np.any(high):
            torig = np.float32(k) * (y[high] - t)
            ratio = np.maximum(np.float32(D2_EPS), torig) / y[high]
            out[high] = arr[high] * ratio[..., None]
        return out
    pos = y > np.float32(D2_EPS)
    if np.any(pos):
        tone = f_d2_scalar(y[pos], k).astype(np.float32)
        out[pos] = arr[pos] * (tone / y[pos])[..., None]
    return out


def apply_operator(rgb, arm: str, contrast_percent: float):
    if arm == "A":
        return operator_a(rgb, contrast_percent)
    if arm == "D2":
        return operator_d2(rgb, contrast_percent)
    raise ValueError(f"unknown arm: {arm}")


def _tone_position(y):
    x = np.clip(y, 0.0, 1.0).astype(np.float32)
    return np.where(x <= np.float32(MID_GREY),
                    np.float32(0.5) * x / np.float32(MID_GREY),
                    np.float32(0.5) + np.float32(0.5) * (x - np.float32(MID_GREY))
                    / np.float32(1.0 - MID_GREY))


def grade_model(rgb, adjustments: dict | None, arm: str):
    """Mirror PV2 linear grade global steps for no-film A/D2 CPU probes."""
    arr = _as_rgb(rgb)
    a = dict(BASE_ADJUSTMENTS)
    if adjustments:
        a.update({k: v for k, v in adjustments.items() if k in a})
    if not a["enabled"]:
        return arr.copy()
    t = float(a["temperature"]) / 100.0
    tint = float(a["tint"]) / 100.0
    wb = np.array([1.0 + 0.18 * t, 1.0 - 0.12 * tint, 1.0 - 0.18 * t],
                  dtype=np.float32)
    gain = np.float32(math.pow(2.0, float(a["exposure"])))
    arr = (arr * (wb * gain)).astype(np.float32)
    contrast = np.float32(float(a["contrast"]) / 100.0)
    if contrast != np.float32(0.0):
        if arm == "A":
            arr = (np.float32(MID_GREY) + (arr - np.float32(MID_GREY))
                   * (np.float32(1.0) + contrast * np.float32(1.2))).astype(np.float32)
        else:
            arr = apply_operator(arr, arm, float(a["contrast"]))
    brightness = np.float32(float(a["brightness"]) / 100.0)
    if brightness != np.float32(0.0):
        exponent = np.float32(1.0 / (1.0 + float(brightness) * 0.8))
        arr = (np.sign(arr) * np.power(np.abs(arr), exponent)).astype(np.float32)
    shadow_w = np.float32(1.0) - _tone_position(
        np.tensordot(arr, LUMA, axes=([-1], [0])))
    highlight_w = np.float32(1.0) - shadow_w
    shadows = np.float32(float(a["shadows"]) / 100.0) * np.float32(0.25) * shadow_w * shadow_w
    highlights = np.float32(float(a["highlights"]) / 100.0) * np.float32(0.25) * highlight_w * highlight_w
    arr = (arr + shadows[..., None] * (np.float32(1.0) - arr)).astype(np.float32)
    arr = (arr + highlights[..., None] * np.where(highlights[..., None] > 0.0,
                                                  np.float32(1.0) - arr, arr)).astype(np.float32)
    black = np.float32(float(a["blackPoint"]) / 100.0)
    white = np.float32(float(a["whitePoint"]) / 100.0)
    arr = ((arr - black) / np.maximum(np.float32(1.0) - black - white,
                                      np.float32(0.05))).astype(np.float32)
    y = np.tensordot(arr, LUMA, axes=([-1], [0])).astype(np.float32)
    saturation = np.float32(1.0 + float(a["saturation"]) / 100.0)
    if saturation != np.float32(1.0):
        arr = (y[..., None] + (arr - y[..., None]) * saturation).astype(np.float32)
    return arr


def linear_color_transform(rgb):
    """Static linear approximation of target color stage (no gamut compress)."""
    arr = np.asarray(rgb, dtype=np.float64)
    return (arr @ PROPHOTO_TO_SRGB.T).astype(np.float32)


def encode_cctf(x, mode: int = 0):
    """Mirror spk_view_pack.comp encode() for target CCTF modes 0..3."""
    x = np.asarray(x, dtype=np.float64)
    mode = int(mode)
    if mode == 0:
        return np.where(x <= 0.0031308, 12.92 * x,
                        1.055 * np.power(np.maximum(x, 0.0), 1.0 / 2.4) - 0.055)
    if mode == 1:
        return np.where(x < 1.0 / 512.0, 16.0 * x,
                        np.power(np.maximum(x, 0.0), 1.0 / 1.8))
    if mode == 2:
        return np.where(x < 0.0, np.nan,
                        np.power(np.maximum(x, 0.0), 256.0 / 563.0))
    if mode == 3:
        alpha, beta = 1.099, 0.018
        return np.where(x < beta, 4.5 * x,
                        alpha * np.power(np.maximum(x, 0.0), 0.45) - (alpha - 1.0))
    raise ValueError(f"unsupported target_cctf_mode: {mode}")


def quantize16(linear, mode: int = 0):
    """Return (uint16 code, encoded float) mirroring spk_view_pack.comp."""
    enc = encode_cctf(linear, mode)
    finite = np.where(np.isnan(enc), 0.0, enc)
    code = np.floor(np.clip(finite, 0.0, 1.0) * 65535.0 + 0.5).astype(np.int64)
    return code, enc


def classify_zero(linear_value: float, mode: int = 0) -> str:
    """Distinguish negative/float clipping from 16-bit quantization zero."""
    v = float(linear_value)
    if math.isnan(v):
        return "nan_clip"
    if v < 0.0:
        return "negative_clip"
    if v == 0.0:
        return "true_zero"
    code, enc = quantize16(np.array([v]), mode)
    if math.isnan(float(enc[0])) or float(enc[0]) <= 0.0:
        return "negative_clip"
    return "quantization_zero" if int(code[0]) == 0 else "nonzero"


def min_resolvable_input(mode: int = 0) -> float:
    """Smallest positive linear FP32 input that rounds to code >= 1."""
    target = 0.5 / 65535.0
    if mode == 0:
        # sRGB linear segment 12.92 x at this tiny threshold.
        return target / 12.92
    if mode == 1:
        return target / 16.0
    if mode == 2:
        return target ** (563.0 / 256.0)
    if mode == 3:
        return target / 4.5
    raise ValueError(f"unsupported target_cctf_mode: {mode}")


def recipe_adjustments(name: str) -> dict:
    if name not in RECIPES:
        raise KeyError(name)
    return dict(RECIPES[name]["adjustments"])


def recipe_no_film(name: str) -> bool:
    if name not in RECIPES:
        raise KeyError(name)
    return bool(RECIPES[name]["no_film"])


def trace_pixel(rgb_linear, recipe: str, arm: str, *, mode: int = 0,
                color: bool = True, film_stages: dict | None = None) -> dict:
    """Trace one linear FP32 RGB sample through the available stages.

    For no-film recipes: linear_in -> grade(A/D2) -> convert(static linear
    color) -> encode/quantize16.  For film50d2383, exact film_in /
    film_negative / linear_in / grade / convert / out16 values must come
    from stage dumps; if film_stages is supplied it is traced directly.
    """
    if recipe not in RECIPES:
        raise KeyError(recipe)
    if arm not in ARMS:
        raise ValueError(f"unknown arm: {arm}")
    if not recipe_no_film(recipe):
        if film_stages is None:
            return {"recipe": recipe, "arm": arm, "requires_stage_dump": True}
        lin = np.asarray(film_stages["linear_in"], dtype=np.float32)
        grade_in = lin
        grade = apply_operator(grade_in, arm, float(RECIPES[recipe]["adjustments"]["contrast"]))
        convert = linear_color_transform(grade) if color else grade
        stages = {
            "film_in": np.asarray(film_stages.get("film_in", grade_in), dtype=np.float32),
            "film_negative": np.asarray(film_stages.get("film_negative", grade_in), dtype=np.float32),
            "linear_in": lin, "grade": grade, "convert": convert,
        }
    else:
        lin = np.asarray(rgb_linear, dtype=np.float32)
        adj = RECIPES[recipe]["adjustments"]
        grade = grade_model(lin, adj, arm)
        convert = linear_color_transform(grade) if color else grade
        stages = {"linear_in": lin, "grade": grade, "convert": convert}
    code, enc = quantize16(convert, mode)
    stages["out16_code"] = code
    stages["encoded"] = enc
    stages["first_zero"] = {}
    for name in ("linear_in", "grade", "convert"):
        arr = np.asarray(stages[name])
        if np.any(arr <= 0.0):
            stages["first_zero"][name] = "negative_or_zero"
            break
    if np.all(code == 0) and not stages["first_zero"]:
        stages["first_zero"]["quantize"] = "quantization_zero"
    return stages
