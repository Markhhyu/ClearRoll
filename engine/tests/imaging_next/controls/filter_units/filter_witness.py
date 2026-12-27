"""Offline B2 diagnostics. No renderer, profile data or pass/fail overrides."""

import math
from itertools import combinations, pairwise

import numpy as np

# The order and strict RGB16 threshold are the historical R4 contract.
HEADS = ("custom", "durst_digital_light", "edmund_optics", "thorlabs")
THRESHOLD = 5


def measure(off: np.ndarray, moved: np.ndarray) -> dict:
    """Compare two (4,H,W,3) uint16 renders in HEADS order, code values only.

    original_all_pairs_over_5 reproduces the historical *shifted-frame*
    criterion alone. It says nothing about node identity or the other R4 gates.
    """
    for frame in (off, moved):
        if type(frame) is not np.ndarray or frame.dtype != np.uint16:
            raise TypeError("RGB16 frames must be uint16 arrays")
        if frame.ndim != 4 or frame.shape[0] != len(HEADS) or frame.shape[-1] != 3 or not frame.size:
            raise ValueError("expected four nonempty H x W RGB frames")
    if off.shape != moved.shape:
        raise ValueError("before and after shapes must match exactly")

    # A difference of signed responses can span [-131070, 131070].
    base = off.astype(np.int32)
    shifted = moved.astype(np.int32)
    change = shifted - base
    own = {head: int(np.abs(change[i]).max()) for i, head in enumerate(HEADS)}

    def pair_max(values):
        return {
            HEADS[i] + "|" + HEADS[j]: int(np.abs(values[i] - values[j]).max())
            for i, j in combinations(range(len(HEADS)), 2)
        }

    zero = pair_max(base)
    raw = pair_max(shifted)
    response = pair_max(change)
    return {
        "heads": list(HEADS),
        "pairs": list(raw),
        "self_max_rgb16": own,
        "off_pair_max_rgb16": zero,
        "raw_pair_max_rgb16": raw,
        "response_pair_max_rgb16": response,
        "original_all_pairs_over_5": min(raw.values()) > THRESHOLD,
        "diagnostic": {
            "identical_at_rest": max(zero.values()) == 0,
            "all_heads_respond": min(own.values()) > 0,
            "all_pairs_distinct": min(response.values()) > 0,
            "all_pairs_over_5": min(response.values()) > THRESHOLD,
        },
    }


def _column(values):
    # Scale BEFORE differencing or squaring. Preserve the original resolution
    # at subnormal magnitudes. All reported differences/products are scaled.
    peak = max(values)
    scale = peak or 1.0
    s = [v / scale for v in values]
    tol = 2 * (64 * math.ulp(scale) / scale)  # two samples per difference
    d1, d2, d3 = d = [b - a for a, b in pairwise(s)]
    bound = tol * (abs(d1) + 2 * abs(d2) + abs(d3)) + 2 * tol**2
    evidence = {
        "scale": scale,
        "differences": d,
        "difference_tolerance": tol,
        "d2_squared": d2**2,
        "d1_d3": d1 * d3,
        "product_tolerance": bound,
        "step_cc": None,
        "step_cc_interval": None,
    }

    def result(status, reason):
        return dict(evidence, status=status, reason=reason)

    if min(d) < -tol and max(d) > tol:
        return result("FAIL", "sign_reversal")
    if abs(d2**2 - d1 * d3) > bound:
        return result("FAIL", "non_geometric_differences")
    # A + B*q**i with A,B >= 0 is convex and log-convex. In particular a
    # nonzero linear ramp can pass the product test without being physical.
    if min(d2 - d1, d3 - d2) < -2 * tol:
        return result("FAIL", "negative_curvature")
    if any(s[i] * s[i + 2] - s[i + 1] ** 2 < -2 * tol for i in range(2)):
        return result("FAIL", "negative_intercept")
    if min(map(abs, d)) <= tol:
        return result("INDETERMINATE", "unresolved_difference")

    # Intersect both adjacent ratio intervals before taking logarithms.
    a, b, c = map(abs, d)
    lo = max((b - tol) / (a + tol), (c - tol) / (b + tol))
    hi = min((b + tol) / (a - tol), (c + tol) / (b - tol))
    if lo > hi:
        return result("FAIL", "inconsistent_ratios")
    if lo <= 1 <= hi:
        return result("INDETERMINATE", "unresolved_step")
    if (lo > 1) != (d1 > 0):
        return result("FAIL", "wrong_attenuation_sign")
    interval = [-100 * math.log10(hi), -100 * math.log10(lo)]
    evidence.update(step_cc=sum(interval) / 2, step_cc_interval=interval)
    return result("PASS", "resolved")


def single_axis(samples: np.ndarray) -> dict:
    """Check (4,N) float64 linear light or raw exposures at equal signed steps.

    From core/spectral.cpp color_enlarger, one axis at fixed head and other
    controls gives S[i] = A + B*q**i, q = 10**(-step_cc/100), A,B >= 0.
    This also holds for fixed nonnegative spectral weights. Never pass
    normalised gains, joint M/Y sweeps, LUT coordinates or encoded pixels.

    Per-sample error budget is 64 ulps of the column maximum. Intervals are
    numerical bounds for this diagnostic, not measurement confidence limits.
    Flat columns supply no step. Resolved columns must agree on one signed CC
    step, and no weak column may contradict that step.
    """
    if type(samples) is not np.ndarray or samples.dtype != np.float64:
        raise TypeError("linear samples must be a float64 array")
    if samples.ndim != 2 or samples.shape[0] != 4 or not samples.size:
        raise ValueError("expected four rows and at least one column")
    if not np.isfinite(samples).all() or np.any(samples < 0):
        raise ValueError("linear samples must be finite and nonnegative")

    columns = [_column(col.tolist()) for col in samples.T]
    intervals = [c["step_cc_interval"] for c in columns if c["status"] == "PASS"]
    report = {
        "columns": columns,
        "resolved_columns": len(intervals),
        "step_cc": None,
        "step_cc_interval": None,
    }
    if any(c["status"] == "FAIL" for c in columns):
        return dict(report, status="FAIL", reason="invalid_column")
    if not intervals:
        return dict(report, status="INDETERMINATE", reason="no_resolved_column")
    lo = max(i[0] for i in intervals)
    hi = min(i[1] for i in intervals)
    if lo > hi:
        return dict(report, status="FAIL", reason="inconsistent_steps")
    q_min, q_max = 10 ** (-hi / 100), 10 ** (-lo / 100)
    for col in columns:
        if col["status"] != "INDETERMINATE":
            continue
        d = col["differences"]
        tol = col["difference_tolerance"]
        for a, b in pairwise(d):
            left, right = sorted((a * q_min, a * q_max))
            error = (1 + q_max) * tol
            if b < left - error or b > right + error:
                return dict(report, status="FAIL", reason="inconsistent_weak_column")
    return dict(report, status="PASS", reason="resolved", step_cc=(lo + hi) / 2, step_cc_interval=[lo, hi])
