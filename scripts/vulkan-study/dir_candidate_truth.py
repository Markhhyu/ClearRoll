"""Offline algebraic truth, synthetic fixtures and comparisons for CR-65D-80D7.

Pure standard library; no GPU, compiler, network or private data.  The fused
candidate computes, per float element:

    delta = d1 - d1_flat        (rounded to float32)
    d_eff = d_in + delta        (rounded to float32)

which is bit-for-bit the same FP32 arithmetic as the baseline's two
``spk_lincomb3`` passes (``1*d1 + (-1)*d1_flat`` then ``1*d_in + 1*edge``).
Reassociating to ``(d_in + d1) - d1_flat`` is a different FP32 value.

The fixtures and ``dir_stage_proxy`` / ``pixel_proxy`` are offline synthetic
truth aids for tests; real GPU readback of d_eff, DIR output and final pixels
is performed by the research measurement owner.  The comparisons validate
finiteness here independently of any GPU readback ``isfinite`` path and reject
NaN, +/-Inf and non-finite float32 conversions on either side.
"""

from __future__ import annotations

import math
import struct

FLOAT_TOLERANCE = 3e-5
COUNT_TOLERANCE = 1.0
COUNT_OUTLIER_FRACTION = 1e-5
UINT16_MAX = 65535.0
ONE_CODE = 1.0 / UINT16_MAX

# A normal-magnitude rounding trap: reassociation differs by one float32 ULP
# (about 4.77e-7 at 4.85) but stays below 3e-5.
ASSOC_TRAP_NORMAL = (
    1.9981143474578857,
    1.64223313331604,
    -1.2096933126449585,
)
# A larger-magnitude rounding trap: reassociation differs by 9.765625e-4,
# which exceeds the 3e-5 float bar.
ASSOC_TRAP_LARGE = (
    4802.154296875,
    4739.13720703125,
    282.7568359375,
)


def f32(value: float) -> float:
    """Round a Python float to IEEE-754 binary32 and return it as a float."""
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def f32_bits(value: float) -> bytes:
    """Return the four little-endian IEEE-754 binary32 bytes of value."""
    return struct.pack("<f", float(value))


def _finite_f32(value: float) -> float | None:
    """Return a finite binary32 value, or None for NaN/Inf/out-of-range input."""
    try:
        raw = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(raw):
        return None
    try:
        rounded = f32(raw)
    except (OverflowError, struct.error):
        return None
    return rounded if math.isfinite(rounded) else None


def baseline_value(d_in: float, d1: float, d1_flat: float) -> float:
    """Two-kernel baseline: lincomb(d1, d1_flat, 1, -1) then lincomb(d_in, edge, 1, 1)."""
    one = f32(1.0)
    neg = f32(-1.0)
    d_in, d1, d1_flat = f32(d_in), f32(d1), f32(d1_flat)
    edge = f32(f32(one * d1) + f32(neg * d1_flat))
    return f32(f32(one * d_in) + f32(one * edge))


def candidate_value(d_in: float, d1: float, d1_flat: float) -> float:
    """Fused candidate: d_in + (d1 - d1_flat), subtract then add in FP32."""
    d_in, d1, d1_flat = f32(d_in), f32(d1), f32(d1_flat)
    delta = f32(d1 - d1_flat)
    return f32(d_in + delta)


def reassociated_value(d_in: float, d1: float, d1_flat: float) -> float:
    """Wrong operand order: (d_in + d1) - d1_flat (not the frozen candidate)."""
    d_in, d1, d1_flat = f32(d_in), f32(d1), f32(d1_flat)
    s = f32(d_in + d1)
    return f32(s - d1_flat)


def _elementwise(a, b, c, fn):
    if not (len(a) == len(b) == len(c)):
        raise ValueError("input arrays must have equal length")
    return [fn(x, y, z) for x, y, z in zip(a, b, c)]


def baseline_dir_eff(d_in, d1, d1_flat) -> list[float]:
    return _elementwise(d_in, d1, d1_flat, baseline_value)


def candidate_dir_eff(d_in, d1, d1_flat) -> list[float]:
    return _elementwise(d_in, d1, d1_flat, candidate_value)


def reassociated_dir_eff(d_in, d1, d1_flat) -> list[float]:
    return _elementwise(d_in, d1, d1_flat, reassociated_value)


def wrong_channel_dir_eff(d_in, d1, d1_flat) -> list[float]:
    """Counterexample: fused values with each RGB triple rotated (B, R, G)."""
    values = candidate_dir_eff(d_in, d1, d1_flat)
    if len(values) % 3:
        raise ValueError("interleaved RGB array length must be a multiple of 3")
    out = list(values)
    for i in range(0, len(out), 3):
        out[i], out[i + 1], out[i + 2] = out[i + 2], out[i], out[i + 1]
    return out


def _channel_split(values):
    return {
        "R": values[0::3],
        "G": values[1::3],
        "B": values[2::3],
    }


def compare_raw(
    got,
    want,
    *,
    float_tol: float = FLOAT_TOLERANCE,
    count_tol: float = COUNT_TOLERANCE,
    outlier_fraction: float = COUNT_OUTLIER_FRACTION,
) -> dict:
    """Compare raw float values against the frozen float/outlier thresholds.

    ``max_abs_float`` and the >1-code fraction are reported globally and per
    RGB channel; ``bitwise_equal`` compares binary32 bit patterns.  Any
    non-finite value on either side rejects the comparison.
    """
    if len(got) != len(want):
        return {
            "ok": False,
            "error": "shape_mismatch",
            "length_got": len(got),
            "length_want": len(want),
        }
    rounded_got = [_finite_f32(x) for x in got]
    rounded_want = [_finite_f32(x) for x in want]
    non_finite_got = sum(v is None for v in rounded_got)
    non_finite_want = sum(v is None for v in rounded_want)
    if non_finite_got or non_finite_want:
        return {
            "ok": False,
            "error": "non_finite",
            "non_finite_got": non_finite_got,
            "non_finite_want": non_finite_want,
            "length_got": len(got),
            "length_want": len(want),
        }
    g = [v for v in rounded_got if v is not None]
    w = [v for v in rounded_want if v is not None]
    diffs = [abs(x - y) for x, y in zip(g, w)]
    limit = count_tol * ONE_CODE
    overs = [d > limit for d in diffs]
    count_over = sum(overs)
    fraction = count_over / len(diffs) if diffs else 0.0
    max_abs = max(diffs) if diffs else 0.0
    per_channel = {}
    for name, values in _channel_split(diffs).items():
        over_values = _channel_split(overs)[name]
        c_max = max(values) if values else 0.0
        c_over = sum(over_values)
        c_frac = c_over / len(values) if values else 0.0
        per_channel[name] = {
            "max_abs_float": c_max,
            "outlier_count": c_over,
            "outlier_fraction": c_frac,
        }
    ok = bool(diffs) and max_abs <= float_tol and fraction <= outlier_fraction
    return {
        "ok": ok,
        "max_abs_float": max_abs,
        "outlier_count": count_over,
        "outlier_fraction": fraction,
        "bitwise_equal": all(f32_bits(x) == f32_bits(y) for x, y in zip(g, w)),
        "per_channel": per_channel,
    }


def to_counts(value: float) -> int:
    """parity_upstream.py's 16-bit conversion: clip to [0,1], multiply, round half up.

    Raises ValueError instead of silently masking NaN/Inf/out-of-range values.
    """
    v = _finite_f32(value)
    if v is None:
        raise ValueError("to_counts requires a finite float32 value")
    clamped = min(max(v, 0.0), 1.0)
    return math.floor(clamped * UINT16_MAX + 0.5)


def parity_metrics(
    got,
    want,
    *,
    float_tol: float = FLOAT_TOLERANCE,
    count_tol: float = COUNT_TOLERANCE,
    outlier_fraction: float = COUNT_OUTLIER_FRACTION,
) -> dict:
    """Mirror parity_upstream.py: got/ want are normalized display floats.

    Both are quantized to 16-bit counts for the >1-code outlier fraction; the
    worst float error is ``|got_count / 65535 - clip(want, 0, 1)|``.
    Non-finite values on either side reject the comparison.
    """
    if len(got) != len(want):
        return {
            "ok": False,
            "error": "shape_mismatch",
            "length_got": len(got),
            "length_want": len(want),
        }
    rounded_got = [_finite_f32(x) for x in got]
    rounded_want = [_finite_f32(x) for x in want]
    non_finite_got = sum(v is None for v in rounded_got)
    non_finite_want = sum(v is None for v in rounded_want)
    if non_finite_got or non_finite_want:
        return {
            "ok": False,
            "error": "non_finite",
            "non_finite_got": non_finite_got,
            "non_finite_want": non_finite_want,
            "length_got": len(got),
            "length_want": len(want),
        }
    g = [v for v in rounded_got if v is not None]
    w = [v for v in rounded_want if v is not None]
    a = [to_counts(x) for x in g]
    b = [to_counts(x) for x in w]
    deltas = [abs(x - y) for x, y in zip(a, b)]
    overs = [d > count_tol for d in deltas]
    count_over = sum(overs)
    fraction = count_over / len(deltas) if deltas else 0.0
    float_deltas = [
        abs(f32(count / UINT16_MAX) - min(max(f32(value), 0.0), 1.0)) for count, value in zip(a, w)
    ]
    worst_float = max(float_deltas) if float_deltas else 0.0
    per_channel = {}
    for name, values in _channel_split(deltas).items():
        c_over = sum(1 for d in values if d > count_tol)
        c_frac = c_over / len(values) if values else 0.0
        c_float = max(
            (
                abs(f32(a[i] / UINT16_MAX) - min(max(f32(w[i]), 0.0), 1.0))
                for i in range("RGB".index(name), len(a), 3)
            ),
            default=0.0,
        )
        per_channel[name] = {
            "max_abs_float": c_float,
            "outlier_count": c_over,
            "outlier_fraction": c_frac,
        }
    ok = bool(deltas) and worst_float <= float_tol and fraction <= outlier_fraction
    return {
        "ok": ok,
        "max_abs_float": worst_float,
        "max_count_delta": max(deltas) if deltas else 0,
        "outlier_count": count_over,
        "outlier_fraction": fraction,
        "bitwise_equal": all(f32_bits(x) == f32_bits(y) for x, y in zip(g, w)),
        "per_channel": per_channel,
    }


def color_edge_fixture() -> dict:
    """Non-constant colored edges with distinct RGB channels and colored flats."""
    width, height = 9, 5
    d_in, d1, d1_flat = [], [], []
    flat_rgb = (0.12, 0.37, 0.61)
    for y in range(height):
        for x in range(width):
            if 1 <= x <= 3 and 1 <= y <= 2:
                rgb = flat_rgb
            else:
                step = 1.0 if x < 5 else -1.0
                rgb = (
                    0.08 + 0.13 * x + 0.07 * y,
                    0.55 - 0.09 * x + 0.11 * y,
                    0.22 + 0.05 * x + 0.17 * step,
                )
            for c, value in enumerate(rgb):
                idx = y * width + x
                d_in.append(f32(0.20 + 0.90 * value + 0.01 * (c - 1) + 0.002 * ((idx + c) % 7 - 3)))
                d1.append(f32(0.45 + 0.55 * value + 0.003 * ((idx + c) % 5)))
                d1_flat.append(f32(0.43 + 0.55 * value + 0.001 * c))
    return {
        "kind": "color_edges",
        "width": width,
        "height": height,
        "d_in": d_in,
        "d1": d1,
        "d1_flat": d1_flat,
    }


def neutral_counterexample_fixture() -> dict:
    """Neutral spatial edges (R=G=B per pixel) where a channel rotation is hidden."""
    width, height = 7, 4
    d_in, d1, d1_flat = [], [], []
    for y in range(height):
        for x in range(width):
            v = 0.10 + 0.11 * x + 0.04 * y if x < 4 else 0.65 - 0.06 * (x - 4)
            for _c in range(3):
                d_in.append(f32(0.20 + 0.80 * v))
                d1.append(f32(0.50 + 0.40 * v))
                d1_flat.append(f32(0.48 + 0.40 * v))
    return {
        "kind": "neutral_counterexample",
        "width": width,
        "height": height,
        "d_in": d_in,
        "d1": d1,
        "d1_flat": d1_flat,
    }


def dir_stage_proxy(d_eff) -> list[float]:
    """Deterministic per-channel-sensitive offline proxy for the downstream DIR stage."""
    out = []
    for i, v in enumerate(d_eff):
        c = i % 3
        out.append(f32(f32(0.35 + 0.40 * f32(v)) + 0.07 * (c + 1)))
    return out


def pixel_proxy(dir_out) -> list[float]:
    """Deterministic normalized [0,1] offline proxy for final output pixels."""
    out = []
    for i, v in enumerate(dir_out):
        x = f32(0.25 + 0.18 * f32(v) + 0.01 * (i % 3))
        out.append(f32(min(max(x, 0.0), 1.0)))
    return out
