"""Core definitions, metrics, verdicts, and recomputation checks for R4-02/R4-04.

Pure Python standard library at import time; accepts NumPy arrays when NumPy is
available. Measures enlarger dichroic filter head response across two isolated
printing paths (default minilab table vs reference optical) while strictly
separating resting base tint, zero-referenced signed response, and 6-pair
differences, and preserving the original default +0.4 > 5 RGB16 criterion.
"""
from __future__ import annotations

from array import array
import hashlib
import itertools
import json
import math
import sys
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "imaging-next-r4-filter-heads-v1"
EVIDENCE_SCHEMA_VERSION = "imaging-next-r4-filter-heads-worker-v1"

FILM_STOCK = "kodak_vision3_50d"
PRINT_STOCK = "kodak_2383"
STOCK_PAIR_KEY = f"{FILM_STOCK}|{PRINT_STOCK}"

PATCH_HEIGHT = 64
PATCH_WIDTH = 64
PATCH_CHANNELS = 3
PATCH_SHAPE = (PATCH_HEIGHT, PATCH_WIDTH, PATCH_CHANNELS)
PATCH_PIXEL_COUNT = PATCH_HEIGHT * PATCH_WIDTH
FRAME_BYTE_SIZE = PATCH_PIXEL_COUNT * PATCH_CHANNELS * 2
PATCH_RGB = (0.35, 0.18, 0.08)

BASE_COLOR: dict[str, Any] = {
    "film_stock": FILM_STOCK,
    "print_stock": PRINT_STOCK,
    "grain_active": False,
    "glare_active": False,
    "halation_active": False,
    "auto_exposure": False,
    "input_color_space": "ProPhoto RGB",
    "input_cctf_decoding": False,
    "output_color_space": "Display P3",
    "output_cctf_encoding": True,
}

HEADS: tuple[str, ...] = (
    "custom",
    "durst_digital_light",
    "edmund_optics",
    "thorlabs",
)
HEAD_PAIRS: tuple[tuple[str, str], ...] = tuple(itertools.combinations(HEADS, 2))
CHANNELS: tuple[str, ...] = ("R", "G", "B")

PATH_DEFAULT = "default_minilab"
PATH_OPTICAL = "reference_optical"
PATHS: tuple[str, ...] = (PATH_DEFAULT, PATH_OPTICAL)

CONDITIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "zero",
        "m_filter_shift": 0.0,
        "y_filter_shift": 0.0,
        "role": "baseline",
        "diagnostic_only": False,
    },
    {
        "id": "my_plus_0p4",
        "m_filter_shift": 0.4,
        "y_filter_shift": 0.4,
        "role": "original_criterion",
        "diagnostic_only": False,
    },
    {
        "id": "m_plus_0p05",
        "m_filter_shift": 0.05,
        "y_filter_shift": 0.0,
        "role": "diagnostic_small_m_pos",
        "diagnostic_only": True,
    },
    {
        "id": "m_minus_0p05",
        "m_filter_shift": -0.05,
        "y_filter_shift": 0.0,
        "role": "diagnostic_small_m_neg",
        "diagnostic_only": True,
    },
    {
        "id": "y_plus_0p05",
        "m_filter_shift": 0.0,
        "y_filter_shift": 0.05,
        "role": "diagnostic_small_y_pos",
        "diagnostic_only": True,
    },
    {
        "id": "y_minus_0p05",
        "m_filter_shift": 0.0,
        "y_filter_shift": -0.05,
        "role": "diagnostic_small_y_neg",
        "diagnostic_only": True,
    },
)
CONDITION_BY_ID: dict[str, dict[str, Any]] = {c["id"]: c for c in CONDITIONS}
CONDITION_IDS: tuple[str, ...] = tuple(c["id"] for c in CONDITIONS)
ZERO_CONDITION = "zero"
ORIGINAL_CONDITION = "my_plus_0p4"
NONZERO_CONDITIONS: tuple[str, ...] = tuple(c["id"] for c in CONDITIONS if c["id"] != ZERO_CONDITION)
DIAGNOSTIC_CONDITIONS: tuple[str, ...] = tuple(c["id"] for c in CONDITIONS if c["diagnostic_only"])

SYMMETRY_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("m_0p05", "m_plus_0p05", "m_minus_0p05"),
    ("y_0p05", "y_plus_0p05", "y_minus_0p05"),
)

CANONICAL_RENDER_ORDER: tuple[tuple[str, str], ...] = tuple(
    (cond_id, head) for cond_id in CONDITION_IDS for head in HEADS
)

ORIGINAL_DIFF_THRESHOLD_RGB16 = 5

DEFAULT_REQUIRED_NODE = "printing.minilab"
DEFAULT_FORBIDDEN_NODES: frozenset[str] = frozenset({
    "printing.develop.print_curves",
    "printing.expose.enlarger_spectral",
    "printing.expose.print_exposure",
    "printing.negative_hue",
})
OPTICAL_REQUIRED_NODE = "printing.develop.print_curves"
OPTICAL_FORBIDDEN_NODES: frozenset[str] = frozenset({
    "printing.minilab",
    "printing.negative_hue",
})

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2
EXIT_TIMEOUT = 124


def render_params(condition_id: str, head: str) -> dict[str, Any]:
    """Return the exact engine parameter dictionary for one (condition, head)."""
    if condition_id not in CONDITION_BY_ID:
        raise ValueError(f"unknown condition: {condition_id!r}")
    if head not in HEADS:
        raise ValueError(f"unknown enlarger dichroic head: {head!r}")
    cond = CONDITION_BY_ID[condition_id]
    return {
        **BASE_COLOR,
        "enlarger_dichroics": head,
        "m_filter_shift": float(cond["m_filter_shift"]),
        "y_filter_shift": float(cond["y_filter_shift"]),
    }


def is_finite_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


_is_finite_number = is_finite_number


def _is_int_value(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_int_vec3(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(_is_int_value(x) for x in value)


def _is_num_vec3(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(_is_finite_number(x) for x in value)


def _is_bool_vec3(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(isinstance(x, bool) for x in value)


def _is_sha256_hex(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


class _StrictJsonError(ValueError):
    pass


MAX_JSON_DEPTH = 64


def parse_json_strict(text: str) -> tuple[Any | None, str | None]:
    """Parse JSON strictly, rejecting duplicate keys, NaN/Infinity, and excessive depth."""

    def _reject_constant(token: str) -> Any:
        raise _StrictJsonError(f"non-standard JSON constant {token!r} is not allowed")

    def _check_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for key, val in pairs:
            if key in obj:
                raise _StrictJsonError(f"duplicate JSON key {key!r}")
            obj[key] = val
        return obj

    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_check_pairs,
            parse_constant=_reject_constant,
        )
    except _StrictJsonError as exc:
        return None, str(exc)
    except RecursionError:
        return None, "JSON nesting exceeds recursion limit"
    except (ValueError, TypeError) as exc:
        return None, f"invalid JSON: {exc}"

    stack: list[tuple[Any, int]] = [(parsed, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            return None, f"JSON nesting exceeds maximum allowed depth ({MAX_JSON_DEPTH})"
        if isinstance(node, dict):
            for v in node.values():
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))
        elif isinstance(node, list):
            for v in node:
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))
    return parsed, None


def canonical_experiment_spec(expected_shape: tuple[int, int, int] = PATCH_SHAPE) -> dict[str, Any]:
    """Return the exact canonical experiment specification block for report validation."""
    return {
        "film_stock": FILM_STOCK,
        "print_stock": PRINT_STOCK,
        "base_params": dict(BASE_COLOR),
        "patch_shape": list(expected_shape),
        "patch_rgb_prophoto_linear": list(PATCH_RGB),
        "heads": list(HEADS),
        "head_pairs": [f"{a}|{b}" for a, b in HEAD_PAIRS],
        "conditions": [dict(c) for c in CONDITIONS],
        "paths": list(PATHS),
        "original_criterion_threshold_rgb16": ORIGINAL_DIFF_THRESHOLD_RGB16,
        "diagnostic_only_conditions": list(DIAGNOSTIC_CONDITIONS),
        "diagnostic_thresholds": None,
    }


def _exact_spec_equal(actual: Any, expected: Any) -> bool:
    """Type-strict equality check for JSON spec structures (rejects bool-as-int / float-as-int)."""
    if expected is None:
        return actual is None
    if isinstance(expected, bool):
        return isinstance(actual, bool) and actual is expected
    if isinstance(expected, int):
        return _is_int_value(actual) and actual == expected
    if isinstance(expected, float):
        return _is_finite_number(actual) and math.isclose(float(actual), expected, rel_tol=0.0, abs_tol=1e-12)
    if isinstance(expected, str):
        return isinstance(actual, str) and actual == expected
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(_exact_spec_equal(a, e) for a, e in zip(actual, expected))
        )
    if isinstance(expected, dict):
        return (
            isinstance(actual, Mapping)
            and set(actual.keys()) == set(expected.keys())
            and all(_exact_spec_equal(actual[k], expected[k]) for k in expected)
        )
    return actual == expected


def pack_uniform_rgb16(rgb: Sequence[int], shape: tuple[int, int, int] = PATCH_SHAPE) -> bytes:
    """Create canonical little-endian uint16 bytes for a spatially uniform RGB16 frame."""
    h, w, c = shape
    if c != 3 or len(rgb) != 3:
        raise ValueError("RGB16 uniform frame requires 3 channels")
    vals: list[int] = []
    for v in rgb:
        if not _is_int_value(v) or not (0 <= v <= 65535):
            raise ValueError(f"RGB16 value out of range 0..65535: {v!r}")
        vals.append(v)
    buf = array("H", vals * (h * w))
    if sys.byteorder != "little":
        buf.byteswap()
    return buf.tobytes()


def coerce_frame_rgb16(frame: Any, expected_shape: tuple[int, int, int] = PATCH_SHAPE) -> bytes:
    """Validate and convert a frame into canonical little-endian uint16 RGB bytes."""
    h, w, c = expected_shape
    expected_values = h * w * c
    expected_bytes = expected_values * 2

    if isinstance(frame, (bytes, bytearray, memoryview)):
        raw = bytes(frame)
        if len(raw) != expected_bytes:
            raise ValueError(f"expected {expected_bytes} RGB16 bytes, got {len(raw)}")
        return raw

    # Support NumPy ndarrays without importing numpy unconditionally.
    if hasattr(frame, "dtype") and hasattr(frame, "shape") and hasattr(frame, "tobytes"):
        shape_tuple = tuple(int(dim) for dim in frame.shape)
        if shape_tuple != expected_shape:
            raise ValueError(f"expected frame shape {expected_shape}, got {shape_tuple}")
        dtype_kind = getattr(frame.dtype, "kind", None)
        dtype_size = getattr(frame.dtype, "itemsize", None)
        if dtype_kind == "u" and dtype_size == 2:
            raw = frame.astype("<u2", copy=False).tobytes(order="C")
            if len(raw) != expected_bytes:
                raise ValueError(f"unexpected packed byte length {len(raw)}")
            return raw
        if dtype_kind in ("i", "u"):
            flat = frame.reshape(-1)
            if int(flat.min()) < 0 or int(flat.max()) > 65535:
                raise ValueError("integer frame values out of uint16 range 0..65535")
            return frame.astype("<u2").tobytes(order="C")
        raise ValueError(f"expected uint16/int RGB16 array, got dtype {frame.dtype}")

    if isinstance(frame, array) and frame.typecode == "H":
        if len(frame) != expected_values:
            raise ValueError(f"expected {expected_values} uint16 values, got {len(frame)}")
        copy_arr = array("H", frame)
        if sys.byteorder != "little":
            copy_arr.byteswap()
        return copy_arr.tobytes()

    # Nested Python sequences: H x W x 3 integers.
    if isinstance(frame, Sequence) and not isinstance(frame, (str, bytes, bytearray)):
        if len(frame) != h:
            raise ValueError(f"expected height {h}, got {len(frame)}")
        buf = array("H")
        for row in frame:
            if not isinstance(row, Sequence) or len(row) != w:
                raise ValueError(f"expected row width {w}")
            for px in row:
                if not isinstance(px, Sequence) or len(px) != c:
                    raise ValueError(f"expected {c} channels per pixel")
                for val in px:
                    if not _is_int_value(val) or not (0 <= val <= 65535):
                        raise ValueError(f"RGB16 value out of range 0..65535: {val!r}")
                    buf.append(val)
        if sys.byteorder != "little":
            buf.byteswap()
        return buf.tobytes()

    raise TypeError(f"unsupported frame representation: {type(frame).__name__}")


def _unpack_channels(raw: bytes, expected_shape: tuple[int, int, int] = PATCH_SHAPE) -> tuple[array, array, array]:
    h, w, c = expected_shape
    if c != 3 or len(raw) != h * w * 6:
        raise ValueError(f"invalid RGB16 byte buffer length {len(raw)} for shape {expected_shape}")
    arr = array("H")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr[0::3], arr[1::3], arr[2::3]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_path_nodes(path_id: str, node_times: Any) -> dict[str, Any]:
    """Validate observed pipeline node timings against the expected printing path."""
    if path_id not in PATHS:
        raise ValueError(f"unknown path_id: {path_id!r}")
    reasons: list[str] = []
    if not isinstance(node_times, Mapping) or not node_times:
        return {
            "ok": False,
            "printing_nodes": [],
            "invalid_timings": ["node_times missing or empty"],
            "reasons": ["node_times missing or empty"],
        }

    invalid_timings: list[str] = []
    for k, v in node_times.items():
        if not isinstance(k, str) or not _is_finite_number(v) or float(v) < 0.0:
            v_str = repr(v)
            if len(v_str) > 32:
                v_str = v_str[:29] + "..."
            invalid_timings.append(f"{k!r}={v_str}")

    printing_nodes = sorted(k for k in node_times if isinstance(k, str) and k.startswith("printing."))
    node_set = set(printing_nodes)

    if invalid_timings:
        reasons.append(f"invalid node_times entries: {', '.join(invalid_timings[:5])}")

    if path_id == PATH_DEFAULT:
        if DEFAULT_REQUIRED_NODE not in node_set:
            reasons.append(f"missing required node {DEFAULT_REQUIRED_NODE!r}")
        forbidden = sorted(node_set & DEFAULT_FORBIDDEN_NODES)
        if forbidden:
            reasons.append(f"unexpected non-minilab printing nodes: {forbidden}")
    else:
        if OPTICAL_REQUIRED_NODE not in node_set:
            reasons.append(f"missing required node {OPTICAL_REQUIRED_NODE!r}")
        forbidden = sorted(node_set & OPTICAL_FORBIDDEN_NODES)
        if forbidden:
            reasons.append(f"unexpected forbidden printing nodes: {forbidden}")

    return {
        "ok": not reasons,
        "printing_nodes": printing_nodes,
        "invalid_timings": invalid_timings,
        "reasons": reasons,
    }


def _frame_stats(raw: bytes, shape: tuple[int, int, int] = PATCH_SHAPE) -> dict[str, Any]:
    ch_r, ch_g, ch_b = _unpack_channels(raw, shape)
    n = len(ch_r)
    sums = [int(sum(ch_r)), int(sum(ch_g)), int(sum(ch_b))]
    mins = [int(min(ch_r)), int(min(ch_g)), int(min(ch_b))]
    maxs = [int(max(ch_r)), int(max(ch_g)), int(max(ch_b))]
    spans = [maxs[i] - mins[i] for i in range(3)]
    return {
        "shape": list(shape),
        "pixel_count": n,
        "rgb16_sum": sums,
        "rgb16_mean": [sums[i] / n for i in range(3)],
        "rgb16_min": mins,
        "rgb16_max": maxs,
        "spatial_uniform": all(s == 0 for s in spans),
        "max_spatial_span": max(spans),
        "frame_sha256": sha256_bytes(raw),
    }


def _signed_diff_stats(
    ch_a: tuple[array, array, array],
    ch_b: tuple[array, array, array],
) -> dict[str, Any]:
    """Compute exact pixel-wise signed (A - B) statistics across RGB16 channels."""
    n = len(ch_a[0])
    signed_sum: list[int] = []
    signed_mean: list[float] = []
    signed_min: list[int] = []
    signed_max: list[int] = []
    max_abs_ch: list[int] = []
    mean_abs_ch: list[float] = []

    for c in range(3):
        a_c = ch_a[c]
        b_c = ch_b[c]
        total = 0
        abs_total = 0
        lo = 65536
        hi = -65536
        for av, bv in zip(a_c, b_c):
            d = av - bv
            total += d
            abs_total += -d if d < 0 else d
            if d < lo:
                lo = d
            if d > hi:
                hi = d
        signed_sum.append(total)
        signed_mean.append(total / n)
        signed_min.append(lo)
        signed_max.append(hi)
        max_abs_ch.append(max(-lo if lo < 0 else lo, -hi if hi < 0 else hi))
        mean_abs_ch.append(abs_total / n)

    return {
        "signed_sum_rgb16": signed_sum,
        "signed_mean_rgb16": signed_mean,
        "signed_min_rgb16": signed_min,
        "signed_max_rgb16": signed_max,
        "max_abs_by_channel_rgb16": max_abs_ch,
        "mean_abs_by_channel_rgb16": mean_abs_ch,
        "max_abs_rgb16": max(max_abs_ch),
    }


def _response_diff_stats(
    ch_a: tuple[array, array, array],
    ch_a0: tuple[array, array, array],
    ch_b: tuple[array, array, array],
    ch_b0: tuple[array, array, array],
) -> dict[str, Any]:
    """Compute exact pixel-wise signed ((A - A0) - (B - B0)) statistics."""
    n = len(ch_a[0])
    signed_sum: list[int] = []
    signed_mean: list[float] = []
    signed_min: list[int] = []
    signed_max: list[int] = []
    max_abs_ch: list[int] = []
    mean_abs_ch: list[float] = []

    for c in range(3):
        total = 0
        abs_total = 0
        lo = 200000
        hi = -200000
        for av, a0v, bv, b0v in zip(ch_a[c], ch_a0[c], ch_b[c], ch_b0[c]):
            d = (av - a0v) - (bv - b0v)
            total += d
            abs_total += -d if d < 0 else d
            if d < lo:
                lo = d
            if d > hi:
                hi = d
        signed_sum.append(total)
        signed_mean.append(total / n)
        signed_min.append(lo)
        signed_max.append(hi)
        max_abs_ch.append(max(-lo if lo < 0 else lo, -hi if hi < 0 else hi))
        mean_abs_ch.append(abs_total / n)

    return {
        "signed_sum_rgb16": signed_sum,
        "signed_mean_rgb16": signed_mean,
        "signed_min_rgb16": signed_min,
        "signed_max_rgb16": signed_max,
        "max_abs_by_channel_rgb16": max_abs_ch,
        "mean_abs_by_channel_rgb16": mean_abs_ch,
        "max_abs_rgb16": max(max_abs_ch),
    }


def _pair_summary(pairs: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    ordered = [(pair_key, int(data["max_abs_rgb16"])) for pair_key, data in pairs.items()]
    min_pair, min_val = min(ordered, key=lambda item: (item[1], item[0]))
    max_pair, max_val = max(ordered, key=lambda item: (item[1], item[0]))
    return {
        "min_pair_max_abs_rgb16": min_val,
        "max_pair_max_abs_rgb16": max_val,
        "smallest_pair": min_pair,
        "largest_pair": max_pair,
    }


def _sign_nonzero(val: float) -> int:
    if val > 0.0:
        return 1
    if val < 0.0:
        return -1
    return 0


def analyze_path(
    path_id: str,
    frames: Mapping[tuple[str, str], Any],
    node_times_by_render: Mapping[tuple[str, str], Any],
    *,
    expected_shape: tuple[int, int, int] = PATCH_SHAPE,
) -> tuple[dict[str, Any], dict[tuple[str, str], tuple[array, array, array]]]:
    """Analyze all 24 renders for one path.

    Returns (analysis_dict, unpacked_channels) where unpacked_channels can be
    reused for cross-path comparisons without re-unpacking.
    """
    if path_id not in PATHS:
        raise ValueError(f"unknown path_id: {path_id!r}")

    missing_frames = [
        f"{cond_id}|{head}"
        for cond_id, head in CANONICAL_RENDER_ORDER
        if (cond_id, head) not in frames
    ]
    missing_nodes = [
        f"{cond_id}|{head}"
        for cond_id, head in CANONICAL_RENDER_ORDER
        if (cond_id, head) not in node_times_by_render
    ]
    if missing_frames or missing_nodes:
        errors: list[str] = []
        if missing_frames:
            errors.append(f"missing frames ({len(missing_frames)}): {missing_frames[:6]}")
        if missing_nodes:
            errors.append(f"missing node_times ({len(missing_nodes)}): {missing_nodes[:6]}")
        return {
            "path_id": path_id,
            "complete": False,
            "path_proof_ok": False,
            "integrity_errors": errors,
        }, {}

    raw_frames: dict[tuple[str, str], bytes] = {}
    channels: dict[tuple[str, str], tuple[array, array, array]] = {}
    renders: dict[str, dict[str, Any]] = {cond_id: {} for cond_id in CONDITION_IDS}
    integrity_errors: list[str] = []
    path_proof_failures: list[str] = []
    observed_printing_node_sets: set[tuple[str, ...]] = set()

    for cond_id, head in CANONICAL_RENDER_ORDER:
        key = (cond_id, head)
        try:
            raw = coerce_frame_rgb16(frames[key], expected_shape=expected_shape)
        except (TypeError, ValueError) as exc:
            integrity_errors.append(f"{cond_id}|{head}: {exc}")
            continue
        raw_frames[key] = raw
        channels[key] = _unpack_channels(raw, expected_shape)
        stats = _frame_stats(raw, expected_shape)
        node_check = validate_path_nodes(path_id, node_times_by_render[key])
        observed_printing_node_sets.add(tuple(node_check["printing_nodes"]))
        if not node_check["ok"]:
            path_proof_failures.append(f"{cond_id}|{head}: {'; '.join(node_check['reasons'])}")
        renders[cond_id][head] = {
            **stats,
            "printing_nodes": node_check["printing_nodes"],
            "path_node_ok": node_check["ok"],
        }

    if integrity_errors:
        return {
            "path_id": path_id,
            "complete": False,
            "path_proof_ok": False,
            "integrity_errors": integrity_errors,
            "renders": renders,
        }, {}

    # 1. Base tint differences at zero shift (m=0, y=0).
    zero_pairs: dict[str, dict[str, Any]] = {}
    for a, b in HEAD_PAIRS:
        zero_pairs[f"{a}|{b}"] = _signed_diff_stats(
            channels[(ZERO_CONDITION, a)],
            channels[(ZERO_CONDITION, b)],
        )
    zero_summary = _pair_summary(zero_pairs)
    base_tint_differences = {
        "condition": ZERO_CONDITION,
        "per_head_zero_rgb16": {
            head: {
                "rgb16_sum": renders[ZERO_CONDITION][head]["rgb16_sum"],
                "rgb16_mean": renders[ZERO_CONDITION][head]["rgb16_mean"],
                "rgb16_min": renders[ZERO_CONDITION][head]["rgb16_min"],
                "rgb16_max": renders[ZERO_CONDITION][head]["rgb16_max"],
                "spatial_uniform": renders[ZERO_CONDITION][head]["spatial_uniform"],
            }
            for head in HEADS
        },
        "pairs": zero_pairs,
        **zero_summary,
        "all_zero_identical": zero_summary["max_pair_max_abs_rgb16"] == 0,
    }

    # 2. Signed response relative to each head's own zero-shift baseline.
    signed_response_from_zero: dict[str, dict[str, Any]] = {}
    for cond_id in NONZERO_CONDITIONS:
        by_head: dict[str, Any] = {}
        for head in HEADS:
            by_head[head] = _signed_diff_stats(
                channels[(cond_id, head)],
                channels[(ZERO_CONDITION, head)],
            )
        signed_response_from_zero[cond_id] = by_head

    # Diagnostic symmetry summary for small single-axis ±0.05 shifts (no thresholds).
    small_shift_symmetry: dict[str, dict[str, Any]] = {}
    for label, pos_id, neg_id in SYMMETRY_PAIRS:
        per_head: dict[str, Any] = {}
        for head in HEADS:
            pos = signed_response_from_zero[pos_id][head]
            neg = signed_response_from_zero[neg_id][head]
            pos_mean = pos["signed_mean_rgb16"]
            neg_mean = neg["signed_mean_rgb16"]
            per_head[head] = {
                "plus_condition": pos_id,
                "minus_condition": neg_id,
                "plus_mean_delta_rgb16": list(pos_mean),
                "minus_mean_delta_rgb16": list(neg_mean),
                "sum_plus_minus_mean_rgb16": [pos_mean[c] + neg_mean[c] for c in range(3)],
                "span_plus_minus_mean_rgb16": [pos_mean[c] - neg_mean[c] for c in range(3)],
                "opposite_sign_by_channel": [
                    _sign_nonzero(pos_mean[c]) * _sign_nonzero(neg_mean[c]) == -1
                    for c in range(3)
                ],
            }
        small_shift_symmetry[label] = per_head

    # 3. Six-pair differences for every condition (raw + zero-subtracted response).
    pairwise_differences: dict[str, dict[str, Any]] = {}
    for cond_id in CONDITION_IDS:
        if cond_id == ZERO_CONDITION:
            raw_pairs = zero_pairs
            cond_entry: dict[str, Any] = {
                "diagnostic_only": CONDITION_BY_ID[cond_id]["diagnostic_only"],
                "raw_pairs": raw_pairs,
                "raw_summary": zero_summary,
                "response_pairs": None,
                "response_summary": None,
            }
        else:
            raw_pairs = {}
            resp_pairs = {}
            for a, b in HEAD_PAIRS:
                pk = f"{a}|{b}"
                raw_pairs[pk] = _signed_diff_stats(
                    channels[(cond_id, a)],
                    channels[(cond_id, b)],
                )
                resp_pairs[pk] = _response_diff_stats(
                    channels[(cond_id, a)],
                    channels[(ZERO_CONDITION, a)],
                    channels[(cond_id, b)],
                    channels[(ZERO_CONDITION, b)],
                )
            cond_entry = {
                "diagnostic_only": CONDITION_BY_ID[cond_id]["diagnostic_only"],
                "raw_pairs": raw_pairs,
                "raw_summary": _pair_summary(raw_pairs),
                "response_pairs": resp_pairs,
                "response_summary": _pair_summary(resp_pairs),
            }
        pairwise_differences[cond_id] = cond_entry

    analysis = {
        "path_id": path_id,
        "complete": True,
        "render_count": len(CANONICAL_RENDER_ORDER),
        "path_proof_ok": not path_proof_failures,
        "expected_required_node": DEFAULT_REQUIRED_NODE if path_id == PATH_DEFAULT else OPTICAL_REQUIRED_NODE,
        "observed_printing_node_sets": [list(s) for s in sorted(observed_printing_node_sets)],
        "path_proof_failures": path_proof_failures,
        "integrity_errors": [],
        "all_frames_spatially_uniform": all(
            renders[c][h]["spatial_uniform"] for c, h in CANONICAL_RENDER_ORDER
        ),
        "renders": renders,
        "base_tint_differences": base_tint_differences,
        "signed_response_from_zero": signed_response_from_zero,
        "small_shift_symmetry_diagnostic": small_shift_symmetry,
        "pairwise_differences": pairwise_differences,
    }
    return analysis, channels


def analyze_cross_path(
    default_channels: Mapping[tuple[str, str], tuple[array, array, array]],
    optical_channels: Mapping[tuple[str, str], tuple[array, array, array]],
) -> dict[str, Any]:
    """Compare default_minilab minus reference_optical on resting base and shift responses."""
    base_diff: dict[str, Any] = {}
    for head in HEADS:
        base_diff[head] = _signed_diff_stats(
            default_channels[(ZERO_CONDITION, head)],
            optical_channels[(ZERO_CONDITION, head)],
        )

    response_diff: dict[str, dict[str, Any]] = {}
    for cond_id in NONZERO_CONDITIONS:
        by_head: dict[str, Any] = {}
        for head in HEADS:
            by_head[head] = _response_diff_stats(
                default_channels[(cond_id, head)],
                default_channels[(ZERO_CONDITION, head)],
                optical_channels[(cond_id, head)],
                optical_channels[(ZERO_CONDITION, head)],
            )
        response_diff[cond_id] = by_head

    return {
        "convention": "default_minilab minus reference_optical (signed RGB16)",
        "base_diff_default_minus_optical": base_diff,
        "response_diff_default_minus_optical": response_diff,
    }


def _compute_criteria_and_verdict(
    execution: Mapping[str, Mapping[str, Any]],
    integrity: Mapping[str, bool],
    analyses: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Compute canonical gating criteria and non-cancellable verdict from path analyses."""
    exec_statuses = [execution[p]["status"] for p in PATHS]
    failed_integrity = [k for k, ok in integrity.items() if not ok]

    def _default_criteria_ready() -> bool:
        return integrity["default_minilab_complete"] and integrity["default_minilab_path_proof"]

    def _optical_criteria_ready() -> bool:
        return integrity["reference_optical_complete"] and integrity["reference_optical_path_proof"]

    criteria: dict[str, dict[str, Any]] = {}

    # 1. Preserved original criterion: default_minilab +0.4 every pair max_abs_diff_rgb16 > 5.
    if _default_criteria_ready():
        d_pairs = analyses[PATH_DEFAULT]["pairwise_differences"][ORIGINAL_CONDITION]["raw_pairs"]
        failing_pairs = {
            pk: int(data["max_abs_rgb16"])
            for pk, data in d_pairs.items()
            if int(data["max_abs_rgb16"]) <= ORIGINAL_DIFF_THRESHOLD_RGB16
        }
        min_diff = min(int(data["max_abs_rgb16"]) for data in d_pairs.values())
        orig_passed = min_diff > ORIGINAL_DIFF_THRESHOLD_RGB16
        criteria["original_default_my_plus_0p4_all_pairs_over_5"] = {
            "category": "original_criterion",
            "path": PATH_DEFAULT,
            "condition": ORIGINAL_CONDITION,
            "rule": f"min_pair_max_abs_rgb16 > {ORIGINAL_DIFF_THRESHOLD_RGB16}",
            "threshold_rgb16": ORIGINAL_DIFF_THRESHOLD_RGB16,
            "observed_min_pair_max_abs_rgb16": min_diff,
            "failing_pairs": failing_pairs,
            "status": "PASS" if orig_passed else "FAIL",
            "passed": orig_passed,
        }
    else:
        criteria["original_default_my_plus_0p4_all_pairs_over_5"] = {
            "category": "original_criterion",
            "path": PATH_DEFAULT,
            "condition": ORIGINAL_CONDITION,
            "rule": f"min_pair_max_abs_rgb16 > {ORIGINAL_DIFF_THRESHOLD_RGB16}",
            "threshold_rgb16": ORIGINAL_DIFF_THRESHOLD_RGB16,
            "observed_min_pair_max_abs_rgb16": None,
            "failing_pairs": None,
            "status": "NOT_RUN" if execution[PATH_DEFAULT]["status"] == "NOT_RUN" else "ERROR",
            "passed": None,
        }

    # 2. Control: default_minilab zero-shift identity across all 4 heads (max_abs_diff == 0).
    if _default_criteria_ready():
        d_zero_max = int(analyses[PATH_DEFAULT]["base_tint_differences"]["max_pair_max_abs_rgb16"])
        zero_ok = d_zero_max == 0
        criteria["control_default_zero_identity"] = {
            "category": "control",
            "path": PATH_DEFAULT,
            "condition": ZERO_CONDITION,
            "rule": "max_pair_max_abs_rgb16 == 0",
            "observed_max_pair_max_abs_rgb16": d_zero_max,
            "status": "PASS" if zero_ok else "FAIL",
            "passed": zero_ok,
        }
    else:
        criteria["control_default_zero_identity"] = {
            "category": "control",
            "path": PATH_DEFAULT,
            "condition": ZERO_CONDITION,
            "rule": "max_pair_max_abs_rgb16 == 0",
            "observed_max_pair_max_abs_rgb16": None,
            "status": "NOT_RUN" if execution[PATH_DEFAULT]["status"] == "NOT_RUN" else "ERROR",
            "passed": None,
        }

    # 3. Control: default_minilab +0.4 non-zero pairwise response (max_pair_max_abs_rgb16 > 0).
    if _default_criteria_ready():
        d_shift_max = int(
            analyses[PATH_DEFAULT]["pairwise_differences"][ORIGINAL_CONDITION]["raw_summary"]["max_pair_max_abs_rgb16"]
        )
        shift_ok = d_shift_max > 0
        criteria["control_default_my_plus_0p4_any_pair_nonzero"] = {
            "category": "control",
            "path": PATH_DEFAULT,
            "condition": ORIGINAL_CONDITION,
            "rule": "max_pair_max_abs_rgb16 > 0",
            "observed_max_pair_max_abs_rgb16": d_shift_max,
            "status": "PASS" if shift_ok else "FAIL",
            "passed": shift_ok,
        }
    else:
        criteria["control_default_my_plus_0p4_any_pair_nonzero"] = {
            "category": "control",
            "path": PATH_DEFAULT,
            "condition": ORIGINAL_CONDITION,
            "rule": "max_pair_max_abs_rgb16 > 0",
            "observed_max_pair_max_abs_rgb16": None,
            "status": "NOT_RUN" if execution[PATH_DEFAULT]["status"] == "NOT_RUN" else "ERROR",
            "passed": None,
        }

    # 4. Control: reference_optical +0.4 all 6 pairs raw max_abs_diff_rgb16 > 5.
    if _optical_criteria_ready():
        o_pairs = analyses[PATH_OPTICAL]["pairwise_differences"][ORIGINAL_CONDITION]["raw_pairs"]
        o_failing = {
            pk: int(data["max_abs_rgb16"])
            for pk, data in o_pairs.items()
            if int(data["max_abs_rgb16"]) <= ORIGINAL_DIFF_THRESHOLD_RGB16
        }
        o_min = min(int(data["max_abs_rgb16"]) for data in o_pairs.values())
        o_ok = o_min > ORIGINAL_DIFF_THRESHOLD_RGB16
        criteria["control_optical_my_plus_0p4_all_pairs_over_5"] = {
            "category": "control",
            "path": PATH_OPTICAL,
            "condition": ORIGINAL_CONDITION,
            "rule": f"min_pair_max_abs_rgb16 > {ORIGINAL_DIFF_THRESHOLD_RGB16}",
            "threshold_rgb16": ORIGINAL_DIFF_THRESHOLD_RGB16,
            "observed_min_pair_max_abs_rgb16": o_min,
            "failing_pairs": o_failing,
            "status": "PASS" if o_ok else "FAIL",
            "passed": o_ok,
        }
    else:
        criteria["control_optical_my_plus_0p4_all_pairs_over_5"] = {
            "category": "control",
            "path": PATH_OPTICAL,
            "condition": ORIGINAL_CONDITION,
            "rule": f"min_pair_max_abs_rgb16 > {ORIGINAL_DIFF_THRESHOLD_RGB16}",
            "threshold_rgb16": ORIGINAL_DIFF_THRESHOLD_RGB16,
            "observed_min_pair_max_abs_rgb16": None,
            "failing_pairs": None,
            "status": "NOT_RUN" if execution[PATH_OPTICAL]["status"] == "NOT_RUN" else "ERROR",
            "passed": None,
        }

    # Strict precedence & non-cancellation verdict aggregation.
    original_status = criteria["original_default_my_plus_0p4_all_pairs_over_5"]["status"]
    control_keys = [k for k, v in criteria.items() if v["category"] == "control"]
    control_statuses = [criteria[k]["status"] for k in control_keys]
    if all(s == "PASS" for s in control_statuses):
        controls_status = "PASS"
    elif any(s == "NOT_RUN" for s in control_statuses) and not any(s == "ERROR" for s in control_statuses):
        controls_status = "NOT_RUN"
    elif any(s == "ERROR" for s in control_statuses):
        controls_status = "ERROR"
    else:
        controls_status = "FAIL"

    if all(s == "NOT_RUN" for s in exec_statuses):
        path_proof_status = "NOT_RUN"
    elif integrity["default_minilab_path_proof"] and integrity["reference_optical_path_proof"]:
        path_proof_status = "PASS"
    else:
        path_proof_status = "ERROR"

    failed_criteria = [k for k, v in criteria.items() if v["passed"] is False]

    if "TIMEOUT" in exec_statuses:
        overall_status = "TIMEOUT"
        exit_code = EXIT_TIMEOUT
        note = "At least one isolated path worker timed out."
    elif all(s == "NOT_RUN" for s in exec_statuses):
        overall_status = "NOT_RUN"
        exit_code = EXIT_ERROR
        note = "Required inputs were missing; no path was executed."
    elif failed_integrity or any(s != "OK" for s in exec_statuses):
        overall_status = "ERROR"
        exit_code = EXIT_ERROR
        note = "Execution, data completeness, or printing-node path proof failed; experiment cannot pass."
    elif failed_criteria:
        overall_status = "FAIL"
        exit_code = EXIT_FAIL
        if original_status == "FAIL" and controls_status == "PASS":
            note = (
                "Preserved original default_minilab +0.4 (> 5 RGB16) criterion failed. "
                "Passing zero-shift or reference_optical controls do not offset or override this failure."
            )
        else:
            note = f"Gating criteria failed: {', '.join(failed_criteria)}."
    else:
        overall_status = "PASS"
        exit_code = EXIT_PASS
        note = "Both isolated paths passed node proof and all gating criteria (original + controls)."

    verdict = {
        "overall_status": overall_status,
        "exit_code": exit_code,
        "original_criterion_status": original_status,
        "controls_status": controls_status,
        "path_proof_status": path_proof_status,
        "failed_integrity": failed_integrity,
        "failed_criteria": failed_criteria,
        "non_cancellation_note": note,
    }
    return criteria, verdict


def evaluate_experiment(
    path_inputs: Mapping[str, Mapping[str, Any]],
    *,
    input_fingerprints: Mapping[str, Any] | None = None,
    expected_shape: tuple[int, int, int] = PATCH_SHAPE,
    timeout_seconds: int | None = None,
    python_version: str | None = None,
) -> dict[str, Any]:
    """Evaluate both paths, assemble the full machine-readable report, and assign verdict.

    Each entry in path_inputs[path_id] should be a dict with:
      - status: "OK" | "NOT_RUN" | "TIMEOUT" | "ERROR"
      - frames: dict[(cond_id, head), frame_data] (when status == "OK")
      - node_times: dict[(cond_id, head), dict[str, float]] (when status == "OK")
      - optional metadata: returncode, seconds, log, evidence_file, frames_file,
        frames_sha256, build_info, backend_capabilities, error, missing
    """
    analyses: dict[str, dict[str, Any]] = {}
    channels_by_path: dict[str, dict[tuple[str, str], tuple[array, array, array]]] = {}
    execution: dict[str, dict[str, Any]] = {}

    for path_id in PATHS:
        raw_entry = path_inputs.get(path_id)
        if not isinstance(raw_entry, Mapping):
            execution[path_id] = {"status": "NOT_RUN", "error": "path entry missing"}
            analyses[path_id] = {
                "path_id": path_id,
                "complete": False,
                "path_proof_ok": False,
                "integrity_errors": ["path entry missing"],
            }
            continue

        exec_status = str(raw_entry.get("status", "ERROR"))
        exec_meta = {
            k: raw_entry[k]
            for k in (
                "status",
                "returncode",
                "seconds",
                "log",
                "evidence_file",
                "frames_file",
                "frames_sha256",
                "build_info",
                "backend_capabilities",
                "env_audit",
                "missing",
                "error",
                "tail",
            )
            if k in raw_entry
        }
        execution[path_id] = exec_meta

        if exec_status != "OK":
            analyses[path_id] = {
                "path_id": path_id,
                "complete": False,
                "path_proof_ok": False,
                "integrity_errors": [raw_entry.get("error") or f"execution status is {exec_status}"],
            }
            continue

        analysis, unpacked = analyze_path(
            path_id,
            raw_entry.get("frames") or {},
            raw_entry.get("node_times") or {},
            expected_shape=expected_shape,
        )
        analyses[path_id] = analysis
        if analysis["complete"]:
            channels_by_path[path_id] = unpacked

    # Integrity checks (any failure prevents PASS and yields ERROR/NOT_RUN/TIMEOUT).
    integrity = {
        "default_minilab_complete": bool(analyses[PATH_DEFAULT].get("complete")),
        "reference_optical_complete": bool(analyses[PATH_OPTICAL].get("complete")),
        "default_minilab_path_proof": bool(analyses[PATH_DEFAULT].get("path_proof_ok")),
        "reference_optical_path_proof": bool(analyses[PATH_OPTICAL].get("path_proof_ok")),
    }

    cross_path = None
    if integrity["default_minilab_complete"] and integrity["reference_optical_complete"]:
        cross_path = analyze_cross_path(
            channels_by_path[PATH_DEFAULT],
            channels_by_path[PATH_OPTICAL],
        )

    criteria, verdict = _compute_criteria_and_verdict(execution, integrity, analyses)

    return {
        "schema": SCHEMA_VERSION,
        "experiment": canonical_experiment_spec(expected_shape),
        "runtime": {
            "python": python_version or sys.version.split()[0],
            "timeout_seconds": timeout_seconds,
        },
        "input_fingerprints": dict(input_fingerprints or {}),
        "execution": execution,
        "integrity": integrity,
        "paths": analyses,
        "cross_path": cross_path,
        "criteria": criteria,
        "verdict": verdict,
    }


def _close_vec(a: Sequence[float], b: Sequence[float], tol: float = 1e-9) -> bool:
    if len(a) != len(b):
        return False
    try:
        return all(math.isclose(float(x), float(y), rel_tol=0.0, abs_tol=tol) for x, y in zip(a, b))
    except OverflowError:
        return False


def _validate_diff_block(label: str, d: Any, n: int, errors: list[str]) -> bool:
    """Validate structure and internal bounds of one RGB16 difference stats block."""
    if not isinstance(d, Mapping):
        errors.append(f"{label}: expected object, got {type(d).__name__}")
        return False
    ok = True
    for key in ("signed_sum_rgb16", "signed_min_rgb16", "signed_max_rgb16", "max_abs_by_channel_rgb16"):
        if not _is_int_vec3(d.get(key)):
            errors.append(f"{label}.{key}: expected 3-int vector")
            ok = False
    for key in ("signed_mean_rgb16", "mean_abs_by_channel_rgb16"):
        if not _is_num_vec3(d.get(key)):
            errors.append(f"{label}.{key}: expected 3-number vector")
            ok = False
    if not _is_int_value(d.get("max_abs_rgb16")):
        errors.append(f"{label}.max_abs_rgb16: expected int")
        ok = False
    if not ok:
        return False

    sums = d["signed_sum_rgb16"]
    mins = d["signed_min_rgb16"]
    maxs = d["signed_max_rgb16"]
    max_pixel_diff = 131070
    if any(abs(s) > max_pixel_diff * n for s in sums) or any(
        abs(mins[c]) > max_pixel_diff or abs(maxs[c]) > max_pixel_diff for c in range(3)
    ):
        errors.append(f"{label}: signed RGB16 values out of valid range")
        return False
    if not _close_vec(d["signed_mean_rgb16"], [s / n for s in sums]):
        errors.append(f"{label}: signed_mean_rgb16 inconsistent with signed_sum_rgb16")
        ok = False
    if any(mins[c] > maxs[c] for c in range(3)):
        errors.append(f"{label}: signed_min_rgb16 exceeds signed_max_rgb16")
        ok = False
    expected_ch = [max(abs(mins[c]), abs(maxs[c])) for c in range(3)]
    if d["max_abs_by_channel_rgb16"] != expected_ch:
        errors.append(f"{label}: max_abs_by_channel_rgb16 inconsistent with signed min/max")
        ok = False
    if d["max_abs_rgb16"] != max(expected_ch):
        errors.append(f"{label}: max_abs_rgb16 inconsistent with channel maxima")
        ok = False
    return ok


def _validate_pair_summary(
    label: str,
    pairs_map: Mapping[str, Mapping[str, Any]],
    summary: Any,
    errors: list[str],
) -> None:
    if not isinstance(summary, Mapping):
        errors.append(f"{label}: expected summary object")
        return
    expected = _pair_summary(pairs_map)
    for k, v in expected.items():
        actual = summary.get(k)
        if not _exact_spec_equal(actual, v):
            errors.append(f"{label}: summary field {k!r} mismatch ({actual!r} != {v!r})")


def verify_report_recomputation(
    report: Any,
    frames_by_path: Mapping[str, Mapping[tuple[str, str], bytes]] | None = None,
    node_times_by_path: Mapping[str, Mapping[tuple[str, str], Any]] | None = None,
    *,
    require_complete: bool = False,
) -> list[str]:
    """Independently verify schema, fixed experiment spec, execution, algebra, and verdicts.

    Defensive against malformed structures (never raises tracebacks on bad data).
    When `require_complete=True` (used by `--verify-output`), both isolated paths
    must have complete real execution evidence (`status == 'OK'`, `returncode == 0`,
    and passing printing-node path proof); `NOT_RUN`, `ERROR`, or `TIMEOUT` reports
    are strictly rejected.
    """
    errors: list[str] = []
    if not isinstance(report, Mapping):
        return [f"report root must be an object, got {type(report).__name__}"]
    if report.get("schema") != SCHEMA_VERSION:
        return [f"unexpected schema: {report.get('schema')!r}"]

    required_sections = (
        "experiment",
        "runtime",
        "input_fingerprints",
        "execution",
        "integrity",
        "paths",
        "criteria",
        "verdict",
    )
    for sec in required_sections:
        if not isinstance(report.get(sec), Mapping):
            errors.append(f"missing or invalid top-level section {sec!r}")
    if errors:
        return errors

    # 1. Fixed experiment specification & thresholds.
    expected_exp = canonical_experiment_spec(PATCH_SHAPE)
    actual_exp = report["experiment"]
    if set(actual_exp.keys()) != set(expected_exp.keys()):
        errors.append(
            f"experiment keys mismatch: got {sorted(actual_exp.keys())}, expected {sorted(expected_exp.keys())}"
        )
    else:
        for key, exp_val in expected_exp.items():
            if not _exact_spec_equal(actual_exp[key], exp_val):
                errors.append(f"experiment.{key} mismatch: got {actual_exp[key]!r}, expected {exp_val!r}")

    # 2. Runtime metadata.
    runtime = report["runtime"]
    if not isinstance(runtime.get("python"), str) or not runtime["python"]:
        errors.append("runtime.python must be a non-empty string")
    t_sec = runtime.get("timeout_seconds")
    if t_sec is not None and (not _is_int_value(t_sec) or t_sec <= 0):
        errors.append(f"runtime.timeout_seconds must be null or positive int, got {t_sec!r}")

    # 3. Input fingerprints sanity.
    fps = report["input_fingerprints"]
    if require_complete:
        for role, info in fps.items():
            if not isinstance(info, Mapping):
                errors.append(f"input_fingerprints.{role} must be an object")
            elif info.get("present") is False:
                errors.append(f"input_fingerprints.{role} reports present=False")

    # 4. Execution section consistency.
    execution = report["execution"]
    valid_exec_statuses = {"OK", "NOT_RUN", "ERROR", "TIMEOUT"}
    if set(execution.keys()) != set(PATHS):
        errors.append(f"execution keys must be {list(PATHS)}, got {sorted(execution.keys())}")
    else:
        for path_id in PATHS:
            ex = execution[path_id]
            if not isinstance(ex, Mapping):
                errors.append(f"execution.{path_id} must be an object")
                continue
            status = ex.get("status")
            if status not in valid_exec_statuses:
                errors.append(f"execution.{path_id}.status invalid: {status!r}")
                continue
            rc = ex.get("returncode")
            if status == "OK":
                if not _is_int_value(rc) or rc != 0:
                    errors.append(f"execution.{path_id}.returncode must be 0 when status is OK, got {rc!r}")
                if ex.get("error") is not None:
                    errors.append(f"execution.{path_id}.error must be absent when status is OK")
                if ex.get("missing") is not None:
                    errors.append(f"execution.{path_id}.missing must be absent when status is OK")
                if "seconds" in ex and (not _is_finite_number(ex["seconds"]) or float(ex["seconds"]) < 0.0):
                    errors.append(f"execution.{path_id}.seconds must be a non-negative finite number")
            else:
                if rc is not None and not _is_int_value(rc):
                    errors.append(f"execution.{path_id}.returncode must be int or null, got {rc!r}")
                if require_complete:
                    errors.append(
                        f"execution.{path_id}.status is {status!r}; complete verification requires both paths 'OK'"
                    )

    # 5. Paths & per-render algebraic validation (strictly defensive, zero tracebacks).
    paths = report["paths"]
    integrity = report["integrity"]
    expected_integrity_keys = {
        "default_minilab_complete",
        "reference_optical_complete",
        "default_minilab_path_proof",
        "reference_optical_path_proof",
    }
    if set(integrity.keys()) != expected_integrity_keys:
        errors.append(f"integrity keys mismatch: got {sorted(integrity.keys())}")
    else:
        for ik, iv in integrity.items():
            if not isinstance(iv, bool):
                errors.append(f"integrity.{ik} must be bool, got {type(iv).__name__}")

    if set(paths.keys()) != set(PATHS):
        errors.append(f"paths keys must be {list(PATHS)}, got {sorted(paths.keys())}")
        return errors

    pair_keys_expected = {f"{a}|{b}" for a, b in HEAD_PAIRS}
    path_structural_ok: dict[str, bool] = {}

    for path_id in PATHS:
        p = paths[path_id]
        if not isinstance(p, Mapping):
            errors.append(f"paths.{path_id} must be an object")
            path_structural_ok[path_id] = False
            continue
        if p.get("path_id") != path_id:
            errors.append(f"paths.{path_id}.path_id mismatch: {p.get('path_id')!r}")
        comp = p.get("complete")
        proof = p.get("path_proof_ok")
        if not isinstance(comp, bool):
            errors.append(f"paths.{path_id}.complete must be bool")
            path_structural_ok[path_id] = False
            continue
        if not isinstance(proof, bool):
            errors.append(f"paths.{path_id}.path_proof_ok must be bool")
            path_structural_ok[path_id] = False
            continue

        if f"{path_id}_complete" in integrity and integrity[f"{path_id}_complete"] is not comp:
            errors.append(f"integrity.{path_id}_complete disagrees with paths.{path_id}.complete")
        if f"{path_id}_path_proof" in integrity and integrity[f"{path_id}_path_proof"] is not proof:
            errors.append(f"integrity.{path_id}_path_proof disagrees with paths.{path_id}.path_proof_ok")

        ex_status = execution.get(path_id, {}).get("status") if isinstance(execution.get(path_id), Mapping) else None
        if ex_status != "OK" and comp:
            errors.append(f"paths.{path_id}.complete cannot be True when execution status is {ex_status!r}")
        if not comp and proof:
            errors.append(f"paths.{path_id}.path_proof_ok cannot be True when complete is False")
        if require_complete and (not comp or not proof):
            errors.append(f"paths.{path_id} must have complete=True and path_proof_ok=True for complete verification")

        if not comp:
            path_structural_ok[path_id] = True
            continue

        renders = p.get("renders")
        base = p.get("base_tint_differences")
        resp = p.get("signed_response_from_zero")
        pw = p.get("pairwise_differences")
        sym = p.get("small_shift_symmetry_diagnostic")
        if not all(isinstance(x, Mapping) for x in (renders, base, resp, pw, sym)):
            errors.append(f"paths.{path_id}: renders/base/response/pairwise/symmetry must all be objects")
            path_structural_ok[path_id] = False
            continue

        renders_ok = True
        if set(renders.keys()) != set(CONDITION_IDS):
            errors.append(f"paths.{path_id}.renders: condition keys mismatch")
            renders_ok = False
        else:
            for cond_id in CONDITION_IDS:
                by_head = renders[cond_id]
                if not isinstance(by_head, Mapping) or set(by_head.keys()) != set(HEADS):
                    errors.append(f"paths.{path_id}.renders.{cond_id}: expected object with all 4 heads")
                    renders_ok = False
                    continue
                for head in HEADS:
                    r = by_head[head]
                    if not isinstance(r, Mapping):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}: expected object")
                        renders_ok = False
                        continue
                    n = r.get("pixel_count")
                    if not _is_int_value(n) or n != PATCH_PIXEL_COUNT:
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.pixel_count invalid: {n!r}")
                        renders_ok = False
                        continue
                    if not _exact_spec_equal(r.get("shape"), list(PATCH_SHAPE)):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.shape invalid: {r.get('shape')!r}")
                        renders_ok = False
                    r_sum = r.get("rgb16_sum")
                    r_mean = r.get("rgb16_mean")
                    r_min = r.get("rgb16_min")
                    r_max = r.get("rgb16_max")
                    if not _is_int_vec3(r_sum) or any(not (0 <= s <= 65535 * n) for s in r_sum):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.rgb16_sum invalid")
                        renders_ok = False
                        continue
                    if not _is_num_vec3(r_mean) or not _close_vec(r_mean, [s / n for s in r_sum]):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.rgb16_mean mismatch")
                        renders_ok = False
                    if (
                        not _is_int_vec3(r_min)
                        or not _is_int_vec3(r_max)
                        or any(not (0 <= r_min[c] <= r_max[c] <= 65535) for c in range(3))
                    ):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.rgb16_min/max invalid")
                        renders_ok = False
                    else:
                        spans = [r_max[c] - r_min[c] for c in range(3)]
                        if r.get("spatial_uniform") is not all(s == 0 for s in spans):
                            errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.spatial_uniform mismatch")
                            renders_ok = False
                        if not _is_int_value(r.get("max_spatial_span")) or r["max_spatial_span"] != max(spans):
                            errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.max_spatial_span mismatch")
                            renders_ok = False
                    if not _is_sha256_hex(r.get("frame_sha256")):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.frame_sha256 invalid")
                        renders_ok = False
                    pnodes = r.get("printing_nodes")
                    pn_ok = r.get("path_node_ok")
                    if not isinstance(pnodes, list) or not all(isinstance(k, str) for k in pnodes):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.printing_nodes invalid")
                        renders_ok = False
                    elif not isinstance(pn_ok, bool):
                        errors.append(f"paths.{path_id}.renders.{cond_id}.{head}.path_node_ok must be bool")
                        renders_ok = False
                    elif pn_ok and not validate_path_nodes(path_id, {k: 1.0 for k in pnodes})["ok"]:
                        errors.append(
                            f"paths.{path_id}.renders.{cond_id}.{head}: path_node_ok=True contradicts printing_nodes {pnodes!r}"
                        )
                        renders_ok = False

        if not renders_ok:
            path_structural_ok[path_id] = False
            continue

        expected_proof = all(renders[c][h]["path_node_ok"] for c, h in CANONICAL_RENDER_ORDER)
        if proof is not expected_proof:
            errors.append(f"paths.{path_id}.path_proof_ok contradicts per-render path_node_ok")

        # Validate signed_response_from_zero.
        resp_ok = True
        if set(resp.keys()) != set(NONZERO_CONDITIONS):
            errors.append(f"paths.{path_id}.signed_response_from_zero: condition keys mismatch")
            resp_ok = False
        else:
            for cond_id in NONZERO_CONDITIONS:
                by_head = resp[cond_id]
                if not isinstance(by_head, Mapping) or set(by_head.keys()) != set(HEADS):
                    errors.append(f"paths.{path_id}.signed_response_from_zero.{cond_id}: head keys mismatch")
                    resp_ok = False
                    continue
                for head in HEADS:
                    actual = by_head[head]
                    if not _validate_diff_block(f"{path_id}.response.{cond_id}.{head}", actual, PATCH_PIXEL_COUNT, errors):
                        resp_ok = False
                        continue
                    r_sum = renders[cond_id][head]["rgb16_sum"]
                    z_sum = renders[ZERO_CONDITION][head]["rgb16_sum"]
                    expected_sum = [r_sum[c] - z_sum[c] for c in range(3)]
                    if actual["signed_sum_rgb16"] != expected_sum:
                        errors.append(f"{path_id}.response.{cond_id}.{head}: signed_sum mismatch")

        # Validate base_tint_differences and pairwise_differences.
        base_pairs = base.get("pairs")
        base_ok = isinstance(base_pairs, Mapping) and set(base_pairs.keys()) == pair_keys_expected
        if not base_ok:
            errors.append(f"paths.{path_id}.base_tint_differences.pairs: expected 6 canonical pairs")
        else:
            all_bp_valid = True
            for a, b in HEAD_PAIRS:
                pk = f"{a}|{b}"
                if not _validate_diff_block(f"{path_id}.base.{pk}", base_pairs[pk], PATCH_PIXEL_COUNT, errors):
                    all_bp_valid = False
                    continue
                za_sum = renders[ZERO_CONDITION][a]["rgb16_sum"]
                zb_sum = renders[ZERO_CONDITION][b]["rgb16_sum"]
                base_expected = [za_sum[c] - zb_sum[c] for c in range(3)]
                if base_pairs[pk]["signed_sum_rgb16"] != base_expected:
                    errors.append(f"{path_id}.base.{pk}: signed_sum mismatch")
            if all_bp_valid:
                _validate_pair_summary(f"{path_id}.base", base_pairs, base, errors)
                expected_ident = base.get("max_pair_max_abs_rgb16") == 0
                if base.get("all_zero_identical") is not expected_ident:
                    errors.append(f"{path_id}.base.all_zero_identical mismatch")

        pw_ok = set(pw.keys()) == set(CONDITION_IDS)
        if not pw_ok:
            errors.append(f"paths.{path_id}.pairwise_differences: condition keys mismatch")
        else:
            for cond_id in CONDITION_IDS:
                c_entry = pw[cond_id]
                if not isinstance(c_entry, Mapping):
                    errors.append(f"{path_id}.pairwise_differences.{cond_id}: expected object")
                    pw_ok = False
                    continue
                raw_pairs = c_entry.get("raw_pairs")
                if not isinstance(raw_pairs, Mapping) or set(raw_pairs.keys()) != pair_keys_expected:
                    errors.append(f"{path_id}.pairwise_differences.{cond_id}.raw_pairs: expected 6 pairs")
                    pw_ok = False
                    continue
                raw_valid = True
                for a, b in HEAD_PAIRS:
                    pk = f"{a}|{b}"
                    if not _validate_diff_block(f"{path_id}.raw_pair.{cond_id}.{pk}", raw_pairs[pk], PATCH_PIXEL_COUNT, errors):
                        raw_valid = False
                        continue
                    ra_sum = renders[cond_id][a]["rgb16_sum"]
                    rb_sum = renders[cond_id][b]["rgb16_sum"]
                    if raw_pairs[pk]["signed_sum_rgb16"] != [ra_sum[c] - rb_sum[c] for c in range(3)]:
                        errors.append(f"{path_id}.raw_pair.{cond_id}.{pk}: signed_sum mismatch")
                if raw_valid:
                    _validate_pair_summary(f"{path_id}.raw_summary.{cond_id}", raw_pairs, c_entry.get("raw_summary"), errors)

                if cond_id == ZERO_CONDITION:
                    if c_entry.get("response_pairs") is not None or c_entry.get("response_summary") is not None:
                        errors.append(f"{path_id}.pairwise_differences.zero: response_pairs/summary must be null")
                else:
                    resp_pairs = c_entry.get("response_pairs")
                    if not isinstance(resp_pairs, Mapping) or set(resp_pairs.keys()) != pair_keys_expected:
                        errors.append(f"{path_id}.pairwise_differences.{cond_id}.response_pairs: expected 6 pairs")
                        pw_ok = False
                        continue
                    rp_valid = True
                    for a, b in HEAD_PAIRS:
                        pk = f"{a}|{b}"
                        if not _validate_diff_block(f"{path_id}.resp_pair.{cond_id}.{pk}", resp_pairs[pk], PATCH_PIXEL_COUNT, errors):
                            rp_valid = False
                            continue
                        if base_ok and raw_valid:
                            base_s = base_pairs[pk]["signed_sum_rgb16"]
                            raw_s = raw_pairs[pk]["signed_sum_rgb16"]
                            resp_s = resp_pairs[pk]["signed_sum_rgb16"]
                            if _is_int_vec3(base_s) and _is_int_vec3(raw_s) and _is_int_vec3(resp_s):
                                if [base_s[c] + resp_s[c] for c in range(3)] != raw_s:
                                    errors.append(f"{path_id}.decomposition.{cond_id}.{pk}: base + response != raw")
                    if rp_valid:
                        _validate_pair_summary(f"{path_id}.resp_summary.{cond_id}", resp_pairs, c_entry.get("response_summary"), errors)

        # Validate small_shift_symmetry_diagnostic.
        expected_sym_keys = {label for label, _, _ in SYMMETRY_PAIRS}
        if set(sym.keys()) != expected_sym_keys:
            errors.append(f"paths.{path_id}.small_shift_symmetry_diagnostic: keys mismatch")
        elif resp_ok:
            for label, pos_id, neg_id in SYMMETRY_PAIRS:
                s_heads = sym[label]
                if not isinstance(s_heads, Mapping) or set(s_heads.keys()) != set(HEADS):
                    errors.append(f"{path_id}.symmetry.{label}: head keys mismatch")
                    continue
                for head in HEADS:
                    s_entry = s_heads[head]
                    if not isinstance(s_entry, Mapping):
                        errors.append(f"{path_id}.symmetry.{label}.{head}: expected object")
                        continue
                    pm = resp[pos_id][head]["signed_mean_rgb16"]
                    nm = resp[neg_id][head]["signed_mean_rgb16"]
                    s_sum = s_entry.get("sum_plus_minus_mean_rgb16")
                    s_span = s_entry.get("span_plus_minus_mean_rgb16")
                    s_opp = s_entry.get("opposite_sign_by_channel")
                    if not _is_num_vec3(s_sum) or not _close_vec(s_sum, [pm[c] + nm[c] for c in range(3)]):
                        errors.append(f"{path_id}.symmetry.{label}.{head}: sum mismatch")
                    if not _is_num_vec3(s_span) or not _close_vec(s_span, [pm[c] - nm[c] for c in range(3)]):
                        errors.append(f"{path_id}.symmetry.{label}.{head}: span mismatch")
                    expected_opp = [_sign_nonzero(pm[c]) * _sign_nonzero(nm[c]) == -1 for c in range(3)]
                    if not _is_bool_vec3(s_opp) or s_opp != expected_opp:
                        errors.append(f"{path_id}.symmetry.{label}.{head}: opposite_sign_by_channel mismatch")

        path_structural_ok[path_id] = renders_ok and resp_ok and base_ok and pw_ok

    # 6. Cross-path verification.
    both_complete = (
        path_structural_ok.get(PATH_DEFAULT)
        and path_structural_ok.get(PATH_OPTICAL)
        and paths[PATH_DEFAULT].get("complete") is True
        and paths[PATH_OPTICAL].get("complete") is True
    )
    cp = report.get("cross_path")
    if both_complete:
        if not isinstance(cp, Mapping):
            errors.append("missing or invalid cross_path despite both paths complete")
        else:
            cp_base = cp.get("base_diff_default_minus_optical")
            cp_resp = cp.get("response_diff_default_minus_optical")
            if not isinstance(cp_base, Mapping) or set(cp_base.keys()) != set(HEADS):
                errors.append("cross_path.base_diff_default_minus_optical: head keys mismatch")
            else:
                for head in HEADS:
                    if _validate_diff_block(f"cross_path.base.{head}", cp_base[head], PATCH_PIXEL_COUNT, errors):
                        d0 = paths[PATH_DEFAULT]["renders"][ZERO_CONDITION][head]["rgb16_sum"]
                        o0 = paths[PATH_OPTICAL]["renders"][ZERO_CONDITION][head]["rgb16_sum"]
                        if cp_base[head]["signed_sum_rgb16"] != [d0[c] - o0[c] for c in range(3)]:
                            errors.append(f"cross_path.base.{head}: signed_sum mismatch")
            if not isinstance(cp_resp, Mapping) or set(cp_resp.keys()) != set(NONZERO_CONDITIONS):
                errors.append("cross_path.response_diff_default_minus_optical: condition keys mismatch")
            else:
                for cond_id in NONZERO_CONDITIONS:
                    by_head = cp_resp[cond_id]
                    if not isinstance(by_head, Mapping) or set(by_head.keys()) != set(HEADS):
                        errors.append(f"cross_path.response.{cond_id}: head keys mismatch")
                        continue
                    for head in HEADS:
                        if _validate_diff_block(f"cross_path.response.{cond_id}.{head}", by_head[head], PATCH_PIXEL_COUNT, errors):
                            dr = paths[PATH_DEFAULT]["signed_response_from_zero"][cond_id][head]["signed_sum_rgb16"]
                            orr = paths[PATH_OPTICAL]["signed_response_from_zero"][cond_id][head]["signed_sum_rgb16"]
                            if by_head[head]["signed_sum_rgb16"] != [dr[c] - orr[c] for c in range(3)]:
                                errors.append(f"cross_path.response.{cond_id}.{head}: signed_sum mismatch")
    elif not errors and cp is not None:
        errors.append("cross_path must be null unless both paths are complete")

    # 7. Criteria & verdict exact consistency check (even without raw frames).
    if not errors:
        expected_criteria, expected_verdict = _compute_criteria_and_verdict(execution, integrity, paths)
        if not _exact_spec_equal(report["criteria"], expected_criteria):
            errors.append("criteria section does not match recomputed gating criteria")
        if not _exact_spec_equal(report["verdict"], expected_verdict):
            errors.append("verdict section does not match recomputed verdict/exit_code/non-cancellation rules")

    # 8. Pixel-exact recomputation from raw frames + real node_times when supplied.
    if frames_by_path is not None and not errors:
        recomputed_inputs: dict[str, dict[str, Any]] = {}
        for path_id in PATHS:
            exec_info = dict(execution[path_id])
            if exec_info.get("status") == "OK":
                if path_id not in frames_by_path:
                    errors.append(f"missing raw frames for completed path {path_id}")
                    continue
                if node_times_by_path is not None and path_id in node_times_by_path:
                    node_times_map = dict(node_times_by_path[path_id])
                else:
                    node_times_map = {
                        (cond_id, head): {k: 1.0 for k in paths[path_id]["renders"][cond_id][head]["printing_nodes"]}
                        for cond_id, head in CANONICAL_RENDER_ORDER
                    }
                recomputed_inputs[path_id] = {
                    **exec_info,
                    "frames": frames_by_path[path_id],
                    "node_times": node_times_map,
                }
            else:
                recomputed_inputs[path_id] = exec_info

        if not errors:
            rebuilt = evaluate_experiment(
                recomputed_inputs,
                input_fingerprints=report["input_fingerprints"],
                expected_shape=PATCH_SHAPE,
                timeout_seconds=runtime.get("timeout_seconds"),
                python_version=runtime.get("python"),
            )
            for key in ("experiment", "integrity", "paths", "cross_path", "criteria", "verdict"):
                if not _exact_spec_equal(report[key], rebuilt[key]):
                    errors.append(f"pixel-exact recomputation mismatch in section {key!r}")

    # 9. Explicit non-cancellation and completeness guardrails on verdict.
    verdict = report["verdict"]
    criteria = report["criteria"]
    orig = criteria.get("original_default_my_plus_0p4_all_pairs_over_5")
    if isinstance(orig, Mapping):
        if orig.get("status") == "FAIL" and verdict.get("overall_status") == "PASS":
            errors.append("non-cancellation violated: original criterion FAILED but overall_status is PASS")
        if orig.get("status") == "FAIL" and verdict.get("exit_code") == EXIT_PASS:
            errors.append("non-cancellation violated: original criterion FAILED but exit_code is 0")
    if require_complete:
        if verdict.get("path_proof_status") != "PASS":
            errors.append(f"verdict.path_proof_status must be 'PASS', got {verdict.get('path_proof_status')!r}")
        if verdict.get("overall_status") not in ("PASS", "FAIL"):
            errors.append(
                f"verdict.overall_status is {verdict.get('overall_status')!r}; "
                "complete verification requires completed paths (PASS or FAIL)"
            )
        expected_code = EXIT_PASS if verdict.get("overall_status") == "PASS" else EXIT_FAIL
        if verdict.get("overall_status") in ("PASS", "FAIL") and (
            not _is_int_value(verdict.get("exit_code")) or verdict["exit_code"] != expected_code
        ):
            errors.append(f"verdict.exit_code mismatch for {verdict.get('overall_status')!r}")

    return errors


def format_summary(report: Mapping[str, Any]) -> str:
    """Format a compact, human-readable CLI summary of the experiment report."""
    verdict = report["verdict"]
    lines = [
        f"R4 Filter-Head Control Matrix ({report['schema']})",
        f"  overall={verdict['overall_status']}  exit_code={verdict['exit_code']}  "
        f"original={verdict['original_criterion_status']}  controls={verdict['controls_status']}  "
        f"path_proof={verdict['path_proof_status']}",
    ]
    for path_id in PATHS:
        p = report["paths"][path_id]
        ex = report["execution"][path_id]
        if not p.get("complete"):
            lines.append(
                f"  [{path_id}] status={ex.get('status')} complete=False "
                f"errors={p.get('integrity_errors')}"
            )
            continue
        base_max = p["base_tint_differences"]["max_pair_max_abs_rgb16"]
        pw_04 = p["pairwise_differences"][ORIGINAL_CONDITION]
        raw_min = pw_04["raw_summary"]["min_pair_max_abs_rgb16"]
        raw_max = pw_04["raw_summary"]["max_pair_max_abs_rgb16"]
        resp_min = pw_04["response_summary"]["min_pair_max_abs_rgb16"]
        resp_max = pw_04["response_summary"]["max_pair_max_abs_rgb16"]
        lines.append(
            f"  [{path_id}] path_proof={p['path_proof_ok']} nodes={p['observed_printing_node_sets']} "
            f"zero_base_max={base_max} +0.4_raw_pairs=[{raw_min}..{raw_max}] "
            f"+0.4_resp_pairs=[{resp_min}..{resp_max}]"
        )
    if verdict.get("failed_criteria"):
        lines.append(f"  failed_criteria={verdict['failed_criteria']}")
    if verdict.get("failed_integrity"):
        lines.append(f"  failed_integrity={verdict['failed_integrity']}")
    lines.append(f"  note: {verdict['non_cancellation_note']}")
    return "\n".join(lines)
