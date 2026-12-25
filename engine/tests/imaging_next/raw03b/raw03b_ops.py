"""RAW-03B PV2 linear-grade contrast operator models and calibration.

Research-only CPU arithmetic.  Everything here is synthetic: the four arms
change only the contrast step of the PV2 linear Layer 2 grade; the other
steps stay identical to the baseline shader.

Arms (``s`` is the Layer 2 contrast slider in percent, pivot ``p = 0.18``):

* A -- current PV2 linear contrast: ``f(x) = p + (x - p) * g`` with
  ``g = 1 + 1.2 * s / 100`` (unchanged baseline).
* B -- smooth shadow protection: identity for ``x < 0``; for
  ``0 <= x <= p``, ``x - (g - 1) * (p - x) * (4u**2 - 4u**3 + u**4)``
  with ``u = clamp(x / p, 0, 1)`` (equivalently ``u**2 * (2 - u)**2``);
  for ``x > p`` the same linear arm as A.
* C -- per-channel log exposure domain (formal RAW03B.md arm C, not
  luminance-scaled): identity for ``x <= 0``; for ``x > 0`` the power
  curve ``p * (x / p) ** g`` with a tangent-slope cap of
  ``GAIN_CAP = 4`` at the high end when ``g > 1`` (``x_cap =
  p * (4 / g) ** (1 / (g - 1))``, linear beyond with slope 4), and the
  low-end ``min(4x, p * (x / p) ** g)`` cap when ``g < 1`` (``x_cap =
  p * 4 ** (1 / (g - 1))``, ``4x`` below it).  Per channel, so negative
  channels stay negative and low-Y blue is never divided by Y.
* D -- zone luminance: the scalar tone curve of B applied to the linear
  ProPhoto luminance ``Y``; for ``Y > 1e-12`` the pixel is scaled by
  ``T(Y) / Y`` (including any negative channel, so mixed-sign pixels with
  positive Y are scaled as a whole), for ``Y <= 1e-12`` it is identity.

For every non-zero slider value in the full slider range ``s in [-100, 100]``
the B/C/D strength is ``g = max(1 + 1.2 * s / 100, 0.05)`` so the mid-grey
local slope and +/-0.05 EV log slope match A's ``k_A`` for
``c in [-0.50, 1.00]`` (and the +/-0.5 EV band stays within 5 % for
``c in [-0.30, 0.50]``).  Mid-grey stays fixed, zero strength is exact
identity, negative inputs and zero are preserved by B/C/D, and the scalar
curves are continuous and monotonic (input and parameter monotonicity are
non-strict).  B/D derivatives and RGB ratios are *not* bounded by ``g``:
under negative contrast the dark end is amplified (see ``piecewise_bounds``
and ``scalar_properties``); C's positive-channel derivative and RGB ratio
are bounded by ``GAIN_CAP = 4``.  The negative-contrast bright-channel
ceiling ``max(in, 1.5)`` is verified on the frozen blue counterexample
``(0, 0, 1)`` and tested samples, not claimed as a universal domain bound.
There is no silent fallback to A.
"""

from __future__ import annotations

import math

import numpy as np

MID_GREY = 0.18
SLOPE_GAIN = 1.2
GAIN_CAP = 4.0
USABLE_MIN = -100.0
USABLE_MAX = 100.0
SLOPE_FLOOR = 0.05
SHADOW_BETA = 1.0
SHADOW_T = 1.0
LUMA = np.array([0.2880, 0.7119, 0.0001], dtype=np.float32)  # engine PV2 Y row
ARMS = ("A", "B", "C", "D")

SQRT2 = math.sqrt(2.0)
_A = SQRT2 - 1.0
_U = 1.0 / SQRT2
_SMOOTH_HALF = 3.0 * _U * _U - 2.0 * _U * _U * _U
_C = (1.0 - _U) * _SMOOTH_HALF
_B = _U + _C
B_MONOTONIC_LIMIT = 1.0 + 1.0 / 0.6875  # min derivative of B stays > 0 below this
# Exact piecewise-bound constants for B/D (u = x / p, w = u^2 (2-u)^2):
#   derivative = 1 + (g-1) * A(u), A(u) = w - (1-u) w' = u(2-u)(-5u^2+10u-4)
#   min A(u) = -0.8 at u = 1 - sqrt(3/5); max A(u) = 1 at u = 1.
#   low-end ratio factor R(u) = (1-u) * w/u = u(1-u)(2-u)^2;
#   max R(u) = 0.6196843494267593 at the root u ~= 0.3596118 of
#   -4u^3 + 15u^2 - 16u + 4 = 0 (other roots 1.3904, 2 are outside [0,1]).
B_DERIV_WEIGHT_MIN = -0.8
B_RATIO_FACTOR_MAX = 0.6196843494267593


def slope_a(contrast_percent: float) -> float:
    """Baseline A slope for a contrast slider value in percent."""
    return 1.0 + SLOPE_GAIN * float(contrast_percent) / 100.0


def _f_a_scalar(x, g):
    return MID_GREY + (x - MID_GREY) * g


def midtone_metric_a(g: float) -> float:
    """A's log2 contrast across the +/-0.5 EV midtone band (stops/stop)."""
    lo = MID_GREY / SQRT2
    hi = MID_GREY * SQRT2
    flo = MID_GREY + (lo - MID_GREY) * g
    fhi = MID_GREY + (hi - MID_GREY) * g
    if not (flo > 0.0 and fhi > 0.0):
        raise ValueError("A is non-positive inside the midtone band")
    return math.log2(fhi / flo)


def calibrate(contrast_percent: float) -> dict:
    """Return the calibrated strengths for A/B/C/D at one slider value."""
    s = float(contrast_percent)
    if not (USABLE_MIN <= s <= USABLE_MAX):
        raise ValueError(f"contrast {s} outside usable range [{USABLE_MIN}, {USABLE_MAX}]")
    g_a = slope_a(s)
    if s == 0.0:
        return {
            "contrast_percent": s, "domain": "identity", "g_A": g_a,
            "g_B": g_a, "g_C": g_a, "g_D": g_a, "midtones_A": 1.0,
            "x_cap_C": None, "slope_target": 1.0, "floored": False,
        }
    floored = g_a < SLOPE_FLOOR
    target = SLOPE_FLOOR if floored else g_a
    g_b = target
    g_c = target
    if not (0.0 < g_b < B_MONOTONIC_LIMIT):
        raise ValueError("calibrated B strength leaves the monotonic range")
    if not (0.0 < g_c < GAIN_CAP):
        raise ValueError("calibrated C strength leaves the gain cap")
    if g_c > 1.0:
        x_cap = MID_GREY * math.exp(
            max(-690.0, min(690.0, math.log(GAIN_CAP / g_c) / (g_c - 1.0))))
    elif g_c < 1.0:
        x_cap = MID_GREY * math.exp(max(-690.0, min(690.0,
            math.log(GAIN_CAP) / (g_c - 1.0))))
    else:
        x_cap = MID_GREY
    metric_a = midtone_metric_a(g_a) if g_a > 0.0 else None
    return {
        "contrast_percent": s, "domain": "calibrated", "g_A": g_a,
        "g_B": g_b, "g_C": g_c, "g_D": g_b, "midtones_A": metric_a,
        "x_cap_C": x_cap, "slope_target": target, "floored": floored,
    }


def _smoothstep_p(x):
    u = np.clip(x / (MID_GREY * SHADOW_BETA), 0.0, 1.0)
    return ((3.0 + SHADOW_T) * u * u - (2.0 + 2.0 * SHADOW_T) * u ** 3
            + SHADOW_T * u ** 4)


def f_b_scalar(x, g):
    """Smooth shadow-protected scalar curve used by B and by D's tone."""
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


def _tone_d_scalar(x, g):
    return f_b_scalar(x, g)


def f_c_scalar(x, g):
    """Per-channel log-exposure curve with tangent slope cap 4."""
    x = np.asarray(x)
    g = float(g)
    dtype = np.result_type(x, np.float32)
    out = np.empty_like(x, dtype=dtype)
    if not (g > 0.0):
        raise ValueError("f_c_scalar requires g > 0")
    neg = x < 0.0
    zero = x == 0.0
    pos = x > 0.0
    out[neg] = x[neg]
    out[zero] = 0.0
    if np.any(pos):
        xp = x[pos]
        if abs(g - 1.0) < 1e-9:
            out[pos] = xp
        elif g > 1.0:
            xc = MID_GREY * np.exp(np.clip(np.log(GAIN_CAP / g) / (g - 1.0), -690.0, 690.0))
            below = xp <= xc
            vals = np.empty_like(xp)
            vals[below] = MID_GREY * np.power(xp[below] / MID_GREY, g)
            if np.any(~below):
                cap = MID_GREY * (xc / MID_GREY) ** g
                vals[~below] = cap + GAIN_CAP * (xp[~below] - xc)
            out[pos] = vals
        else:
            # g < 1: low-end min(4x, p*(x/p)^g): 4x below xc, power above.
            xc = MID_GREY * np.exp(np.clip(np.log(GAIN_CAP) / (g - 1.0), -690.0, 690.0))
            below = xp <= xc
            vals = np.empty_like(xp)
            vals[below] = GAIN_CAP * xp[below]
            if np.any(~below):
                vals[~below] = MID_GREY * np.power(xp[~below] / MID_GREY, g)
            out[pos] = vals
    return out


def _as_rgb(rgb):
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.shape[-1] != 3:
        raise ValueError("RGB array must end in three channels")
    return arr


def operator_a(x, contrast_percent: float):
    arr = np.asarray(x, dtype=np.float32)
    if contrast_percent == 0.0:
        return arr.copy()
    g = np.float32(slope_a(contrast_percent))
    p = np.float32(MID_GREY)
    return (p + (arr - p) * g).astype(np.float32)


def operator_b(x, contrast_percent: float):
    """Per-channel B; under g<1 the dark end is amplified (see piecewise_bounds)."""
    arr = np.asarray(x, dtype=np.float32)
    if contrast_percent == 0.0:
        return arr.copy()
    g = np.float32(calibrate(contrast_percent)["g_B"])
    return f_b_scalar(arr, g).astype(np.float32)


def operator_c(rgb, contrast_percent: float):
    arr = _as_rgb(rgb)
    if contrast_percent == 0.0:
        return arr.copy()
    g = np.float32(calibrate(contrast_percent)["g_C"])
    return f_c_scalar(arr, g).astype(np.float32)


def operator_d(rgb, contrast_percent: float):
    """Luminance-scaled D: identity only for Y <= 1e-12; for Y > 1e-12
    every channel (including a negative channel in a mixed-sign pixel) is
    scaled by T_D(Y)/Y.  For g<1 that ratio can exceed 1 in the dark end."""
    arr = _as_rgb(rgb)
    if contrast_percent == 0.0:
        return arr.copy()
    g = np.float32(calibrate(contrast_percent)["g_D"])
    y = np.tensordot(arr, LUMA, axes=([-1], [0])).astype(np.float32)
    out = arr.copy()
    pos = y > np.float32(1e-12)
    if np.any(pos):
        t = f_b_scalar(y[pos], g).astype(np.float32)
        out[pos] = arr[pos] * (t / y[pos])[..., None]
    return out


def apply_operator(x, arm: str, contrast_percent: float):
    if arm == "A":
        return operator_a(x, contrast_percent)
    if arm == "B":
        return operator_b(x, contrast_percent)
    if arm == "C":
        return operator_c(x, contrast_percent)
    if arm == "D":
        return operator_d(x, contrast_percent)
    raise ValueError(f"unknown arm: {arm}")


def _tone_position(y):
    x = np.clip(y, 0.0, 1.0).astype(np.float32)
    return np.where(x <= np.float32(MID_GREY),
                    np.float32(0.5) * x / np.float32(MID_GREY),
                    np.float32(0.5) + np.float32(0.5) * (x - np.float32(MID_GREY))
                    / np.float32(1.0 - MID_GREY))


DEFAULT_ADJUSTMENTS = {
    "enabled": True, "exposure": 0.0, "contrast": 0.0, "brightness": 0.0,
    "highlights": 0.0, "shadows": 0.0, "blackPoint": 0.0, "whitePoint": 0.0,
    "saturation": 0.0, "temperature": 0.0, "tint": 0.0,
}


def grade_model(rgb, adjustments: dict | None, arm: str):
    """Mirror the PV2 linear grade global steps for synthetic comparison.

    Supports the global controls used by the synthetic recipes (exposure,
    contrast, brightness, highlights, shadows, black/white point, saturation,
    temperature, tint).  Color balance, HSL mixer, curves and vignette must
    stay neutral/zero in these fixtures; this model does not implement them.
    """
    arr = _as_rgb(rgb)
    a = dict(DEFAULT_ADJUSTMENTS)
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


def _grid(lo=-0.5, hi=2.0, n=25001):
    return np.linspace(lo, hi, n, dtype=np.float64)


def _arm_scalar(x, arm, s):
    """Scalar operator for property checks (D treated as its tone curve)."""
    if arm == "A":
        return _f_a_scalar(x, slope_a(s)) if s != 0 else x
    if s == 0:
        return x
    cal = calibrate(s)
    if arm in ("B", "D"):
        return f_b_scalar(x, cal["g_B"])
    return f_c_scalar(x, cal["g_C"])


def piecewise_bounds(contrast_percent: float, arm: str) -> dict:
    """Mathematical derivative/ratio bounds (distinct from grid samples).

    B/D scalar tone (and D's Y>1e-12 RGB ratio):
      g >= 1: derivative in [1.8 - 0.8 g, g], ratio in [1 - R(g-1), g]
      g <  1: derivative in [g, 1.8 - 0.8 g], ratio in [g, 1 + R(1-g)]
      R = 0.6196843494267593.  For g < 1 the dark end is amplified: both
      derivative and ratio can exceed g (up to 1.8 - 0.8 g and
      1 + R(1-g)); for g > 1 the derivative can dip below g down to
      1.8 - 0.8 g and the ratio below 1 down to 1 - R(g-1).  B keeps x < 0
      identity (ratio 1); D keeps Y <= 1e-12 identity and scales all
      channels for Y > 1e-12.
    C (per-channel, x > 0): derivative and ratio in [0, 4] (0 as x -> 0+
    for g > 1 or x -> infinity for g < 1; 4 at the tangent/low cap); x < 0
    is identity.
    A: derivative is the constant g_A (negative for c < -0.8333); ratio is
    g_A + p(1-g_A)/x, unbounded in absolute value as x -> 0 for g_A != 1.
    """
    s = float(contrast_percent)
    cal = calibrate(s)
    if s == 0.0:
        return {
            "derivative": [1.0, 1.0], "ratio": [1.0, 1.0],
            "ratio_kind": "identity",
            "note": "contrast=0 exact identity",
        }
    if arm == "A":
        g_a = cal["g_A"]
        return {
            "derivative": [g_a, g_a], "ratio": None,
            "ratio_kind": "unbounded",
            "note": "A derivative constant g_A; ratio g_A+p(1-g_A)/x "
                    "is unbounded as x->0 for g_A != 1 (grid max is sampled only)",
        }
    if arm in ("B", "D"):
        g = cal["g_B"]
        if g >= 1.0:
            derivative = [1.8 - 0.8 * g, g]
            ratio = [1.0 - B_RATIO_FACTOR_MAX * (g - 1.0), g]
        else:
            derivative = [g, 1.8 - 0.8 * g]
            ratio = [g, 1.0 + B_RATIO_FACTOR_MAX * (1.0 - g)]
        return {
            "derivative": derivative, "ratio": ratio,
            "ratio_kind": "piecewise_bounded",
            "note": "B/D dark end amplified for g<1 (max derivative "
                    "1.8-0.8g, max ratio 1+R(1-g), both can exceed g); "
                    "D identity for Y<=1e-12; mixed-sign Y>1e-12 scales all channels",
        }
    if arm == "C":
        return {
            "derivative": [0.0, GAIN_CAP], "ratio": [0.0, GAIN_CAP],
            "ratio_kind": "gain_cap",
            "note": "C per-channel x>0 derivative/ratio in [0,4]; x<=0 identity",
        }
    raise ValueError(f"unknown arm: {arm}")


def scalar_properties(contrast_percent: float, arm: str) -> dict:
    """Numerical grid samples plus mathematical piecewise bounds."""
    s = float(contrast_percent)
    grid = _grid()
    f = _arm_scalar(grid, arm, s)
    dx = grid[1] - grid[0]
    diffs = np.diff(f) / dx
    p = MID_GREY
    fp = float(_arm_scalar(np.array([p]), arm, s)[0])
    f0 = float(_arm_scalar(np.array([0.0]), arm, s)[0])
    eps = 1e-6
    feps = float(_arm_scalar(np.array([eps]), arm, s)[0])
    low_end_secant = (feps - f0) / eps
    if s == 0.0:
        low_end_limit = 1.0
    elif arm == "A":
        low_end_limit = slope_a(s)
    elif arm in ("B", "D"):
        low_end_limit = 1.0
    else:
        g_c = calibrate(s)["g_C"]
        if g_c > 1.0:
            low_end_limit = 0.0
        elif g_c < 1.0:
            low_end_limit = GAIN_CAP
        else:
            low_end_limit = 1.0
    neg = grid < 0.0
    neg_err = float(np.max(np.abs(f[neg] - grid[neg]))) if np.any(neg) else 0.0
    pos = grid > 0.0
    ratio = float(np.max(np.abs(f[pos]) / grid[pos])) if np.any(pos) else 0.0
    bounds = piecewise_bounds(s, arm)
    ratio_bound = bounds["ratio_kind"]
    lo = p / SQRT2
    hi = p * SQRT2
    flo, fhi = _arm_scalar(np.array([lo, hi]), arm, s)
    metric = math.log2(float(fhi / flo)) if flo > 0 and fhi > 0 else None
    identity = None
    if s == 0.0:
        identity = float(np.max(np.abs(f - grid)))
    return {
        "arm": arm, "contrast_percent": s,
        "pivot_error": abs(fp - p), "zero_value": f0,
        "negative_identity_error": neg_err,
        "min_secant": float(np.min(diffs)),
        "max_secant": float(np.max(diffs)),
        "low_end_true_derivative": float(low_end_limit),
        "low_end_secant_at_1e-6": float(low_end_secant),
        "max_true_derivative": float(np.max(diffs)),
        "max_rgb_ratio": ratio,
        "sampled_max_true_derivative": float(np.max(diffs)),
        "sampled_max_rgb_ratio": ratio,
        "math_derivative_bounds": bounds["derivative"],
        "math_ratio_bounds": bounds["ratio"],
        "bounds_note": bounds["note"],
        "rgb_ratio_bound_kind": ratio_bound,
        "rgb_ratio_bounded": bool(ratio_bound != "unbounded"),
        "midtones": metric,
        "identity_at_zero": identity,
        "finite": bool(np.all(np.isfinite(f))),
    }


def chromaticity_report(contrast_percent: float, arm: str) -> dict:
    """Measure neutral preservation, hue shift and chroma ratio on colors."""
    colors = []
    for v in (0.001, 0.005, 0.01, 0.02, 0.05, 0.09, 0.18, 0.36, 0.6, 0.9):
        colors.append((v, v, v))
    base = [
        (0.18, 0.18, 0.18), (0.05, 0.05, 0.05), (0.01, 0.01, 0.01),
        (0.4, 0.1, 0.1), (0.1, 0.4, 0.1), (0.1, 0.1, 0.4),
        (0.4, 0.3, 0.1), (0.1, 0.4, 0.3), (0.3, 0.1, 0.4),
        (0.5, 0.25, 0.1), (0.25, 0.5, 0.2), (0.2, 0.25, 0.55),
        (0.7, 0.6, 0.5), (0.02, 0.015, 0.01),
    ]
    rgb = np.asarray(base, dtype=np.float32)
    out = apply_operator(rgb, arm, contrast_percent)
    neutral = np.asarray(colors, dtype=np.float32)
    nout = apply_operator(neutral, arm, contrast_percent)
    neutral_spread = float(np.max(np.max(nout, axis=1) - np.min(nout, axis=1)))
    # Chromaticity ratios (R/Y, G/Y, B/Y) for Y>0; D should preserve them.
    yin = np.tensordot(rgb, LUMA, axes=([-1], [0]))
    yout = np.tensordot(out, LUMA, axes=([-1], [0]))
    pos = (yin > 1e-6) & (yout > 1e-6)
    ratio_err = 0.0
    hue_shift = 0.0
    chroma_ratio = 0.0
    if np.any(pos):
        cin = rgb[pos] / yin[pos, None]
        cout = out[pos] / yout[pos, None]
        ratio_err = float(np.max(np.abs(cout - cin)))
        # HSV-style hue in RGB and chroma proxy (max-min)/max.
        def hsv(r):
            mx = np.max(r, axis=-1)
            mn = np.min(r, axis=-1)
            d = mx - mn
            hue = np.zeros_like(mx)
            nz = d > 1e-9
            idx = np.argmax(r, axis=-1)
            r_, g_, b_ = r[..., 0], r[..., 1], r[..., 2]
            with np.errstate(divide="ignore", invalid="ignore"):
                h0 = 60.0 * ((g_ - b_) / d)
                h1 = 60.0 * ((b_ - r_) / d + 2.0)
                h2 = 60.0 * ((r_ - g_) / d + 4.0)
            hue = np.where(idx == 0, h0, np.where(idx == 1, h1, h2))
            hue = np.where(nz, np.mod(hue, 360.0), 0.0)
            chroma = np.where(mx > 1e-9, d / np.maximum(mx, 1e-9), 0.0)
            return hue, chroma
        h_in, c_in = hsv(rgb[pos])
        h_out, c_out = hsv(out[pos])
        dh = np.abs(h_out - h_in)
        dh = np.minimum(dh, 360.0 - dh)
        # Ignore near-neutral colours whose hue is unstable.
        stable = c_in > 0.05
        if np.any(stable):
            hue_shift = float(np.max(dh[stable]))
            chroma_ratio = float(np.max(np.abs(c_out[stable] - c_in[stable])
                                        / np.maximum(c_in[stable], 1e-9)))
    return {
        "arm": arm, "contrast_percent": float(contrast_percent),
        "neutral_channel_spread": neutral_spread,
        "chromaticity_ratio_max_abs_error": ratio_err,
        "hue_shift_max_deg": hue_shift,
        "chroma_relative_shift_max": chroma_ratio,
    }


def property_report(contrasts=(-100, -75, -50, -30, -25, -10, 0, 4, 15, 25, 50, 100)) -> dict:
    arms = {}
    for arm in ARMS:
        rows = []
        for s in contrasts:
            props = scalar_properties(s, arm)
            if s != 0:
                props["chromaticity"] = chromaticity_report(s, arm)
            rows.append(props)
        arms[arm] = rows
    calibration = [calibrate(s) for s in contrasts]
    return {"calibration": calibration, "arms": arms}


def local_slope(arm: str, contrast_percent: float, dx: float = 1e-3) -> float:
    """Neutral finite-difference slope at mid-grey (INV-04)."""
    m = MID_GREY
    f = _arm_scalar(np.array([m + dx, m - dx], dtype=np.float64), arm, contrast_percent)
    return float((f[0] - f[1]) / (2.0 * dx))


def log_slope_h(arm: str, contrast_percent: float, h: float = 0.05) -> float:
    """Neutral +/-h EV log slope at mid-grey (INV-04)."""
    m = MID_GREY
    x = np.array([m * (2.0 ** h), m * (2.0 ** -h)], dtype=np.float64)
    f = _arm_scalar(x, arm, contrast_percent)
    if not (f[0] > 0.0 and f[1] > 0.0):
        return float("nan")
    return float(math.log2(f[0] / f[1]) / (2.0 * h))


def band_log_slope(arm: str, contrast_percent: float) -> float:
    """Neutral +/-0.5 EV band log slope around mid-grey (INV-04)."""
    lo = MID_GREY / SQRT2
    hi = MID_GREY * SQRT2
    f = _arm_scalar(np.array([hi, lo], dtype=np.float64), arm, contrast_percent)
    if not (f[0] > 0.0 and f[1] > 0.0):
        return float("nan")
    return float(math.log2(f[0] / f[1]))


def invariant04_report(
    local_points=(-50, -25, -10, 4, 15, 25, 50, 100),
    band_points=(-30, -25, -20, -15, -10, -5, 0, 4, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50),
) -> dict:
    """Frozen INV-04 comparability report for B/C/D against A."""
    rows = []
    failures = []
    for s in local_points:
        k_a = slope_a(s)
        for arm in ("B", "C", "D"):
            local = local_slope(arm, s)
            gamma = log_slope_h(arm, s)
            rel_local = abs(local - k_a) / k_a
            rel_gamma = abs(gamma - k_a) / k_a
            anti_cheat = not (s > 0 and local < 0.98 * k_a)
            ok = rel_local <= 0.02 and rel_gamma <= 0.02 and anti_cheat
            if not ok:
                failures.append(f"INV-04 {arm} s={s}: local={local} gamma={gamma} kA={k_a}")
            rows.append({
                "contrast_percent": s, "arm": arm, "k_A": k_a,
                "local_slope": local, "log_slope_005ev": gamma,
                "rel_local": rel_local, "rel_log": rel_gamma,
                "anti_cheat_ok": anti_cheat, "ok": ok,
            })
    band_rows = []
    for s in band_points:
        band_a = band_log_slope("A", s)
        for arm in ("B", "C", "D"):
            band = band_log_slope(arm, s)
            rel = abs(band - band_a) / abs(band_a)
            ok = rel <= 0.05
            if not ok:
                failures.append(f"INV-04 band {arm} s={s}: {band} vs A {band_a}")
            band_rows.append({
                "contrast_percent": s, "arm": arm,
                "band_A": band_a, "band_arm": band, "rel": rel, "ok": ok,
            })
    return {"ok": not failures, "failures": failures,
            "local": rows, "band": band_rows}


_HSL_RGB_TO_LMS = np.array([
    [0.7177822757, 0.3450091771, -0.0629534383],
    [0.2766661774, 0.6618871788, 0.0614572849],
    [0.1095779438, 0.1946031207, 0.6961222764],
], dtype=np.float64)
_HSL_LMS_TO_LAB = np.array([
    [0.2104542553, 0.7936177850, -0.0040720468],
    [1.9779984951, -2.4285922050, 0.4505937099],
    [0.0259040371, 0.7827717662, -0.8086757660],
], dtype=np.float64)


def oklab_hue_chroma(rgb):
    """Oklab hue (degrees) and chroma using the engine's D50->D65 matrices."""
    arr = np.asarray(rgb, dtype=np.float64)
    lms = arr @ _HSL_RGB_TO_LMS.T
    lms_c = np.sign(lms) * np.abs(lms) ** (1.0 / 3.0)
    lab = lms_c @ _HSL_LMS_TO_LAB.T
    chroma = np.sqrt(lab[..., 1] ** 2 + lab[..., 2] ** 2)
    hue = np.degrees(np.arctan2(lab[..., 2], lab[..., 1])) % 360.0
    return hue, chroma, lab[..., 0]


def invariant07_report(contrasts=None) -> dict:
    """Skin/colour hue and chroma audit around contrast=0 (INV-07)."""
    if contrasts is None:
        contrasts = tuple(s / 2.0 for s in range(-60, 101))
    skin_chromas = [
        np.array([1.0, 0.62, 0.42]), np.array([1.0, 0.55, 0.35]),
        np.array([1.0, 0.72, 0.52]), np.array([0.85, 0.50, 0.32]),
    ]
    levels = (0.01, 0.02, 0.04, 0.08, 0.12, 0.18, 0.25, 0.40)
    skin = []
    for chroma in skin_chromas:
        base_y = float(chroma @ LUMA.astype(np.float64))
        for level in levels:
            skin.append(chroma * (level / base_y))
    skin = np.asarray(skin, dtype=np.float64)
    h0, c0, _ = oklab_hue_chroma(skin)
    rows = []
    failures = []
    for s in contrasts:
        a_rgb = apply_operator(skin.astype(np.float32), "A", s).astype(np.float64)
        ha, ca, _ = oklab_hue_chroma(a_rgb)
        da = (ha - h0 + 180.0) % 360.0 - 180.0
        for arm in ("B", "C", "D"):
            out = apply_operator(skin.astype(np.float32), arm, s).astype(np.float64)
            h, c, _ = oklab_hue_chroma(out)
            dh = (h - h0 + 180.0) % 360.0 - 180.0
            delta_vs_a = (h - ha + 180.0) % 360.0 - 180.0
            max_abs = float(np.max(np.abs(dh)))
            max_vs_a = float(np.max(np.abs(delta_vs_a)))
            max_degrade = float(np.max(np.abs(dh) - np.abs(da)))
            chroma_ratio = float(np.max(c / np.maximum(c0, 1e-12)))
            ok = max_abs <= 12.0 and max_degrade <= 3.0
            if not ok:
                failures.append(f"INV-07 {arm} s={s}: hue={max_abs} degrade={max_degrade}")
            rows.append({
                "contrast_percent": s, "arm": arm,
                "max_abs_hue_shift_deg": max_abs,
                "max_hue_vs_A_deg": max_vs_a,
                "max_hue_degradation_vs_A_deg": max_degrade,
                "max_chroma_ratio": chroma_ratio,
                "ok": ok,
            })
    return {"ok": not failures, "failures": failures, "rows": rows}
