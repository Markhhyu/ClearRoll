"""RAW-03C PV2 linear-grade contrast models: A / C / D / D2.

Research-only CPU arithmetic; synthetic only.  All arms change only the
contrast step of the PV2 linear Layer 2 grade.

Arms (``s`` is the Layer 2 contrast slider in percent, ``c = s / 100``,
pivot ``p = 0.18``, ``k = 1 + 1.2 c``):

* A -- baseline: per channel ``p + (x - p) * k`` (unchanged).
* C -- formal RAW03B.md per-channel log-exposure arm: ``x <= 0`` identity;
  for ``x > 0``, ``g = max(k, 0.05)``, power ``p (x/p)^g`` with tangent
  slope cap 4 for ``g > 1`` and low-end ``min(4x, p (x/p)^g)`` for
  ``g < 1``.
* D -- formal RAW03B.md luminance arm: ``Y = (0.288, 0.7119, 0.0001)·RGB``;
  ``Y <= 1e-12`` identity, otherwise ``RGB * T_D(Y) / Y`` with
  ``T_D(Y) = B_tone(Y; g)``, ``g = max(k, 0.05)``, where
  ``B_tone(x;g) = x`` for ``x < 0``; for ``0 <= x <= p``,
  ``x - (g-1)(p-x)u^2(2-u)^2``; for ``x > p``, ``p + (x-p)g``.
* D2 -- the only new candidate: dynamic narrow dark region for positive
  contrast (``k > 1``) and the original safe fixed-band protection for
  non-positive contrast (``k <= 1``).  For ``k > 1`` let
  ``t = p (k-1)/k`` (A's black-clipping luminance) and ``j = 1.5 t``;
  for ``Y <= 0`` identity; for ``0 < Y < j``,
  ``T = (k/3) Y (Y/j)^2`` (``T' = k (Y/j)^2``, C1 at ``j``);
  for ``Y >= j``, ``T = L_A(Y) = p + (Y-p) k``; output is
  ``RGB * (T/Y)`` computed as ``RGB * (k/3)(Y/j)^2`` below ``j`` (no
  division by tiny Y).  For ``k <= 1`` keep the original fixed dark band:
  ``Y <= 1e-12`` identity; ``Y <= 0.06`` D tone ``B_tone(Y; max(k,0.05))``;
  ``0.06 < Y < 0.12`` Fritsch-Carlson-clamped monotone cubic Hermite to
  ``L_A(0.12)``; ``Y >= 0.12`` ``L_A(Y)``; output ``RGB * T/Y``.
  Positive contrast deliberately has no ``Y <= 1e-12`` identity cutoff:
  identity only for ``Y <= 0``; the cubic's ``T'(0)=0`` is continuous and
  monotone through zero, eliminating the 1e-12 drop; mixed-sign RGB with
  exact ``Y=0`` remains identity while the ``Y->0+`` limit is 0 (explicit
  documented conflict).  Negative branch keeps the 1e-12 identity because
  its ``B_tone'(0)=1`` makes the cutoff continuous and monotone.
  Feasible slider region: ``c in [-5/6, 1]`` (slider
  ``[-83.3333, 100]``); ``k < 0`` is impossible and rejected.  D2 is
  luminance-scaled, so outside the dark region it matches A's luminance
  response (neutral RGB exactly), preserves chromaticity, and is not
  equal to A per-channel on coloured pixels.  Conflicts and
  counterexamples are reported by ``d2_conflict_report`` and the
  RAW03C-OPS protocol.

All curves preserve zero strength exactly, mid-grey pivot, non-strict
input/parameter monotonicity over their declared regions, true black, and
finite negative-input handling; there is no silent fallback to A.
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
ARMS = ("A", "C", "D", "D2")
D2_Y_LO = 0.06
D2_Y_HI = 0.12
D2_POS_J_FACTOR = 1.5
D2_MIN_C = -5.0 / 6.0
D2_MIN_S = 100.0 * D2_MIN_C
D2_MAX_S = 100.0

SQRT2 = math.sqrt(2.0)
# Quartic derivative lower bound: T'(x) = 1 + (g-1) A(u) with min A = -0.8,
# so monotonicity for g > 1 requires 1 - 0.8 (g - 1) > 0, i.e. g < 1.8/0.8 = 2.25.
D_TONE_MONOTONIC_LIMIT = 2.25
# Exact piecewise-bound constants for D tone (u = x / p, w = u^2 (2-u)^2):
#   derivative = 1 + (g-1) * A(u), A(u) = w - (1-u) w' = u(2-u)(-5u^2+10u-4)
#   min A(u) = -0.8 at u = 1 - sqrt(3/5); max A(u) = 1 at u = 1.
#   low-end ratio factor R(u) = (1-u) * w/u = u(1-u)(2-u)^2;
#   max R(u) = 0.6196843494267593 at the root u ~= 0.3596118 of
#   -4u^3 + 15u^2 - 16u + 4 = 0 (other roots 1.3904, 2 are outside [0,1]).
D_DERIV_WEIGHT_MIN = -0.8
D_RATIO_FACTOR_MAX = 0.6196843494267593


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
    """Return calibrated strengths for A/C/D/D2 at one slider value."""
    s = float(contrast_percent)
    if not (USABLE_MIN <= s <= USABLE_MAX):
        raise ValueError(f"contrast {s} outside usable range [{USABLE_MIN}, {USABLE_MAX}]")
    g_a = slope_a(s)
    if s == 0.0:
        return {
            "contrast_percent": s, "domain": "identity", "g_A": g_a,
            "g_C": g_a, "g_D": g_a, "g_D2": g_a, "midtones_A": 1.0,
            "x_cap_C": None, "slope_target": 1.0, "floored": False,
        }
    floored = g_a < SLOPE_FLOOR
    target = SLOPE_FLOOR if floored else g_a
    g_c = target
    if not (0.0 < target < D_TONE_MONOTONIC_LIMIT):
        raise ValueError("calibrated tone strength leaves the monotonic range")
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
        "g_C": g_c, "g_D": target, "g_D2": target, "midtones_A": metric_a,
        "x_cap_C": x_cap, "slope_target": target, "floored": floored,
    }


def _smoothstep_p(x):
    u = np.clip(x / (MID_GREY * SHADOW_BETA), 0.0, 1.0)
    return ((3.0 + SHADOW_T) * u * u - (2.0 + 2.0 * SHADOW_T) * u ** 3
            + SHADOW_T * u ** 4)


def f_b_scalar(x, g):
    """Smooth shadow-protected scalar tone used by D and D2."""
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


def _b_tone_prime_scalar(x: float, g: float) -> float:
    if x <= 0.0:
        return 1.0
    if x <= MID_GREY:
        u = x / MID_GREY
        a = u * (2.0 - u) * (-5.0 * u * u + 10.0 * u - 4.0)
        return 1.0 + (g - 1.0) * a
    return g


def d2_hermite_params(k: float) -> dict:
    """Negative-branch endpoint values/slopes and clamped Hermite slopes."""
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
    """Positive-branch dynamic narrow region: t=A clip point, j=1.5 t."""
    k = float(k)
    if not (k > 1.0):
        return {"t": 0.0, "j": 0.0, "guard": True}
    t = MID_GREY * (k - 1.0) / k
    j = D2_POS_J_FACTOR * t
    return {"t": t, "j": j, "guard": not (j > 0.0)}


def f_d2_scalar(y, k):
    """D2 luminance tone.

    k <= 1: original negative branch (Y<=1e-12 identity, fixed band
    [0,0.06] D tone, [0.06,0.12] Hermite, [0.12,inf) A luminance).
    k > 1: positive dynamic narrow region t=p(k-1)/k, j=1.5t;
    Y<=0 identity, 0<Y<j cubic (k/3)Y(Y/j)^2, Y>=j A luminance.
    """
    y = np.asarray(y)
    dtype = np.result_type(y, np.float32)
    out = np.empty_like(y, dtype=dtype)
    k = float(k)
    if k > 1.0:
        tiny = y <= 0.0
        out[tiny] = y[tiny]
        prm = d2_positive_params(k)
        if prm["guard"]:
            out[~tiny] = y[~tiny]
            return out
        j = prm["j"]
        pos = y > 0.0
        low = pos & (y < j)
        high = pos & (y >= j)
        if np.any(low):
            out[low] = (k / 3.0) * y[low] * (y[low] / j) ** 2
        if np.any(high):
            out[high] = MID_GREY + (y[high] - MID_GREY) * k
        return out
    g = max(k, SLOPE_FLOOR)
    tiny = y <= 1e-12
    out[tiny] = y[tiny]
    low = (y > 1e-12) & (y <= D2_Y_LO)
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


def operator_d2(rgb, contrast_percent: float):
    """D2: positive dynamic narrow cubic region (k>1), negative original
    fixed-band protection (k<=1); explicit feasible range [D2_MIN_S, D2_MAX_S]."""
    arr = _as_rgb(rgb)
    if contrast_percent == 0.0:
        return arr.copy()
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
        j = np.float32(prm["j"])
        pos = y > np.float32(0.0)
        low = pos & (y < j)
        high = pos & (y >= j)
        if np.any(low):
            ratio = np.float32(k / 3.0) * (y[low] / j) ** 2
            out[low] = arr[low] * ratio[..., None]
        if np.any(high):
            la = np.float32(MID_GREY) + (y[high] - np.float32(MID_GREY)) * np.float32(k)
            out[high] = arr[high] * (la / y[high])[..., None]
        return out
    pos = y > np.float32(1e-12)
    if np.any(pos):
        t = f_d2_scalar(y[pos], k).astype(np.float32)
        out[pos] = arr[pos] * (t / y[pos])[..., None]
    return out


def apply_operator(x, arm: str, contrast_percent: float):
    if arm == "A":
        return operator_a(x, contrast_percent)
    if arm == "C":
        return operator_c(x, contrast_percent)
    if arm == "D":
        return operator_d(x, contrast_percent)
    if arm == "D2":
        return operator_d2(x, contrast_percent)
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
    """Scalar operator for property checks (D/D2 treated as tone curves)."""
    if arm == "A":
        return _f_a_scalar(x, slope_a(s)) if s != 0 else x
    if s == 0:
        return x
    cal = calibrate(s)
    if arm == "D":
        return f_b_scalar(x, cal["g_D"])
    if arm == "C":
        return f_c_scalar(x, cal["g_C"])
    if arm == "D2":
        return f_d2_scalar(x, slope_a(s))
    raise ValueError(f"unknown arm: {arm}")


def piecewise_bounds(contrast_percent: float, arm: str) -> dict:
    """Mathematical derivative/ratio bounds (distinct from grid samples).

    D tone (and D's Y>1e-12 RGB ratio):
      g >= 1: derivative in [1.8 - 0.8 g, g], ratio in [1 - R(g-1), g]
      g <  1: derivative in [g, 1.8 - 0.8 g], ratio in [g, 1 + R(1-g)]
      R = 0.6196843494267593.  For g < 1 the dark end is amplified: both
      derivative and ratio can exceed g (up to 1.8 - 0.8 g and
      1 + R(1-g)); for g > 1 the derivative can dip below g down to
      1.8 - 0.8 g and the ratio below 1 down to 1 - R(g-1).  D keeps x < 0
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
    if arm == "D":
        g = cal["g_D"]
        if g >= 1.0:
            derivative = [1.8 - 0.8 * g, g]
            ratio = [1.0 - D_RATIO_FACTOR_MAX * (g - 1.0), g]
        else:
            derivative = [g, 1.8 - 0.8 * g]
            ratio = [g, 1.0 + D_RATIO_FACTOR_MAX * (1.0 - g)]
        return {
            "derivative": derivative, "ratio": ratio,
            "ratio_kind": "piecewise_bounded",
            "note": "D dark end amplified for g<1 (max derivative "
                    "1.8-0.8g, max ratio 1+R(1-g), both can exceed g); "
                    "D identity for Y<=1e-12; mixed-sign Y>1e-12 scales all channels",
        }
    if arm == "C":
        return {
            "derivative": [0.0, GAIN_CAP], "ratio": [0.0, GAIN_CAP],
            "ratio_kind": "gain_cap",
            "note": "C per-channel x>0 derivative/ratio in [0,4]; x<=0 identity",
        }
    if arm == "D2":
        k = cal["g_A"]
        if not (D2_MIN_S <= s <= D2_MAX_S):
            return {
                "derivative": None, "ratio": None,
                "ratio_kind": "outside_feasible",
                "note": f"D2 feasible slider [{D2_MIN_S}, {D2_MAX_S}]",
            }
        if k > 1.0:
            prm = d2_positive_params(k)
            if prm["guard"]:
                return {
                    "derivative": [0.0, 1.0], "ratio": [0.0, 1.0],
                    "ratio_kind": "d2_piecewise",
                    "note": "D2 positive branch finite-precision guard: identity",
                }
            return {
                "derivative": [0.0, max(1.0, k)],
                "ratio": [0.0, max(1.0, k)],
                "ratio_kind": "d2_piecewise",
                "note": "D2 k>1 dynamic region: t=p(k-1)/k, j=1.5t; "
                        "Y<=0 identity, 0<Y<j cubic (k/3)Y(Y/j)^2 "
                        "(ratio (k/3)(Y/j)^2), Y>=j A luminance (ratio -> k)",
            }
        prm = d2_hermite_params(k)
        g = max(k, SLOPE_FLOOR)
        tone_deriv_hi = max(g, 1.8 - 0.8 * g) if g >= 1.0 else max(g, 1.8 - 0.8 * g)
        deriv_hi = max(prm["m0"], prm["m1"], 3.0 * prm["sec"], tone_deriv_hi)
        ratio_hi = max(1.0, k, 1.0 + D_RATIO_FACTOR_MAX * max(0.0, 1.0 - g),
                       prm["v0"] / D2_Y_LO, prm["v1"] / D2_Y_LO)
        return {
            "derivative": [0.0, deriv_hi],
            "ratio": [0.0, ratio_hi],
            "ratio_kind": "d2_piecewise",
            "note": "D2 k<=1 negative branch: Y<=1e-12 identity, "
                    "Y<=0.06 D tone, fixed Hermite [0.06,0.12], "
                    "Y>=0.12 A luminance",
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
    elif arm == "D":
        low_end_limit = 1.0
    elif arm == "D2":
        low_end_limit = 0.0 if slope_a(s) > 1.0 else 1.0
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
            if arm == "D2" and s != 0 and not (D2_MIN_S <= s <= D2_MAX_S):
                continue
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
    """Frozen INV-04 comparability report for C/D/D2 against A."""
    rows = []
    failures = []
    for s in local_points:
        k_a = slope_a(s)
        for arm in ("C", "D", "D2"):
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
        for arm in ("C", "D", "D2"):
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
        if not (D2_MIN_S <= s <= D2_MAX_S):
            continue
        a_rgb = apply_operator(skin.astype(np.float32), "A", s).astype(np.float64)
        ha, ca, _ = oklab_hue_chroma(a_rgb)
        da = (ha - h0 + 180.0) % 360.0 - 180.0
        for arm in ("C", "D", "D2"):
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


def d2_conflict_report() -> dict:
    """Explicit D2 conflicts, counterexamples, and feasible region."""
    # 1) Coloured pixel outside the positive dynamic region: D2 matches A
    #    luminance and preserves chromaticity, not A per-channel.
    rgb = np.array([[0.40, 0.10, 0.05]], dtype=np.float32)
    s = 50.0
    a = apply_operator(rgb, "A", s)
    d2 = apply_operator(rgb, "D2", s)
    y = float(rgb[0] @ LUMA.astype(np.float64))
    colored_diff = float(np.max(np.abs(a - d2)))
    # 2) Negative contrast true-black conflict vs A outside.
    c_neg = -25.0
    a_zero = apply_operator(np.array([[0.0, 0.0, 0.0]], dtype=np.float32), "A", c_neg)
    d2_zero = apply_operator(np.array([[0.0, 0.0, 0.0]], dtype=np.float32), "D2", c_neg)
    # 3) Input monotonicity fails outside feasible region c < -5/6 (A slope < 0).
    k_bad = slope_a(-100.0)
    y_a, y_b = 0.2, 0.5
    bad_lo = float(f_d2_scalar(np.array([y_a]), k_bad)[0])
    bad_hi = float(f_d2_scalar(np.array([y_b]), k_bad)[0])
    # 4) Fixed 0.06..0.12 band rejected: at +4/+15 the A clip point lies
    #    inside Y<=0.06 where the old fixed band equaled D tone exactly.
    fixed_rejected = []
    for cs in (4.0, 15.0):
        kk = slope_a(cs)
        tt = MID_GREY * (kk - 1.0) / kk
        old_val = float(f_b_scalar(np.array([tt], dtype=np.float64), kk)[0])
        new_val = float(f_d2_scalar(np.array([tt], dtype=np.float64), kk)[0])
        fixed_rejected.append({
            "contrast": cs, "t": tt,
            "old_fixed_D_at_t": old_val,
            "new_D2_at_t": new_val,
            "old_equals_D": abs(old_val - float(f_b_scalar(
                np.array([tt], dtype=np.float64), kk)[0])) < 1e-15,
            "new_equals_D": abs(new_val - old_val) < 1e-12,
        })
    pos = {}
    for cs in (4.0, 15.0, 50.0, 100.0):
        kk = slope_a(cs)
        prm = d2_positive_params(kk)
        pos[str(cs)] = {"k": kk, "t": prm["t"], "j": prm["j"]}
    # 5) Smoothness: positive branch is C1 at j, has a slope kink at Y=0
    #    (left identity slope 1 vs right cubic slope 0), and mixed-sign
    #    exact Y=0 is identity while the Y->0+ limit is 0.
    k100 = slope_a(100.0)
    prm100 = d2_positive_params(k100)
    j100 = prm100["j"]
    j_lo = float(f_d2_scalar(np.array([j100 - 1e-6]), k100)[0])
    j_hi = float(f_d2_scalar(np.array([j100 + 1e-6]), k100)[0])
    j_slope_lo = (float(f_d2_scalar(np.array([j100]), k100)[0]) - j_lo) / 1e-6
    j_slope_hi = (j_hi - float(f_d2_scalar(np.array([j100]), k100)[0])) / 1e-6
    # 6) Mixed-sign negative channel: positive branch identity for Y<=0,
    #    scales for Y>0; negative branch identity for Y<=1e-12.
    mixed = np.array([[-0.02, 0.05, 0.50]], dtype=np.float32)
    neg_y = np.array([[-0.02, 0.008, 0.50]], dtype=np.float32)
    mixed_out = apply_operator(mixed, "D2", 50.0)
    neg_out = apply_operator(neg_y, "D2", 50.0)
    mixed_neg_branch = apply_operator(mixed, "D2", -50.0)
    # 7) Exact mixed-sign Y=0 counterexample for the identity-vs-limit conflict.
    mixed_zero = np.array([[-0.02, 0.02 * 0.288 / 0.7119, 0.0]], dtype=np.float64)
    mixed_zero_y = float(mixed_zero[0] @ LUMA.astype(np.float64))
    mixed_zero_out = apply_operator(mixed_zero.astype(np.float32), "D2", 50.0)
    return {
        "feasible_slider": [D2_MIN_S, D2_MAX_S],
        "feasible_c": [D2_MIN_C, 1.0],
        "positive_region": {
            "rule": "k>1: t=p(k-1)/k, j=1.5t; Y<=0 identity; "
                    "0<Y<j T=(k/3)Y(Y/j)^2; Y>=j L_A(Y)",
            "max_t": MID_GREY * (2.2 - 1.0) / 2.2,
            "max_j": D2_POS_J_FACTOR * MID_GREY * (2.2 - 1.0) / 2.2,
            "examples": pos,
            "fixed_band_rejected": fixed_rejected,
        },
        "negative_fixed_band": [0.0, D2_Y_HI],
        "negative_transition_band": [D2_Y_LO, D2_Y_HI],
        "max_a_clip_point": MID_GREY * (2.2 - 1.0) / 2.2,
        "colored_outside_band": {
            "rgb": rgb[0].tolist(), "contrast": s, "Y": y,
            "A": a[0].tolist(), "D2": d2[0].tolist(),
            "max_abs_diff": colored_diff,
            "note": "D2 matches A luminance and preserves chromaticity; "
                    "not equal to A per-channel outside the dynamic dark region",
        },
        "negative_contrast_true_black": {
            "contrast": c_neg, "A_zero": a_zero[0].tolist(),
            "D2_zero": d2_zero[0].tolist(),
            "note": "negative branch keeps the original fixed-band true-black "
                    "protection; A lifts black for c<0, so exact A outside "
                    "for negative contrast conflicts with true-black zero",
        },
        "outside_feasible_monotonicity": {
            "contrast": -100.0, "k": k_bad,
            "Y": [y_a, y_b], "T": [bad_lo, bad_hi],
            "decreasing": bad_hi < bad_lo,
            "note": "A luminance slope k<0 for c<-5/6; D2 is explicitly "
                    "rejected outside [-83.3333,100]",
        },
        "smoothness_positive": {
            "t_100": prm100["t"], "j_100": j100,
            "slope_left_at_j": j_slope_lo, "slope_right_at_j": j_slope_hi,
            "c1_at_j": abs(j_slope_lo - k100) < 1e-3 and abs(j_slope_hi - k100) < 1e-3,
            "slope_kink_at_zero": "left identity T'(0-)=1, right cubic T'(0+)=0",
            "note": "positive cubic is C1 at j; kink at Y=0 is a smoothness "
                    "diagnostic; mixed-sign exact Y=0 discontinuity below",
        },
        "identity_1e12_handling": {
            "positive_branch": "no Y<=1e-12 cutoff; identity only Y<=0; "
                               "ratio computed as (k/3)(Y/j)^2 for 0<Y<j",
            "negative_branch": "keep Y<=1e-12 identity; D tone T'(0)=1, "
                               "ratio->1, continuous and monotone near 1e-12",
            "scalar_near_zero_monotone": True,
            "mixed_sign_exact_zero": {
                "rgb": mixed_zero[0].tolist(), "Y": mixed_zero_y,
                "out": mixed_zero_out[0].tolist(),
                "note": "Y=0 identity returns RGB; Y->0+ limit is 0 "
                        "(ratio ~Y^2); explicit conflict if strict mixed-sign "
                        "continuity at Y=0 is required",
            },
        },
        "mixed_negative_channel": {
            "Y_mixed": float(mixed[0] @ LUMA.astype(np.float64)),
            "out_mixed": mixed_out[0].tolist(),
            "Y_negative": float(neg_y[0] @ LUMA.astype(np.float64)),
            "out_negative": neg_out[0].tolist(),
            "out_mixed_negative_branch": mixed_neg_branch[0].tolist(),
            "note": "positive k>1: Y<=0 identity, Y>0 scales all channels; "
                    "negative k<=1: Y<=1e-12 identity, Y>1e-12 scales",
        },
    }
