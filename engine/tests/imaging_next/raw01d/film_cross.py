"""Pure-memory RAW01D full-frame film cross verification and budget accounting."""

import math

import numpy as np

DECLARATION_FIELDS = (
    "variant",
    "cache_state",
    "repeat",
    "surface",
    "transform",
    "gamut_compress",
    "lightness_compression_active",
)
ALLOWED_DECL_FIELDS = DECLARATION_FIELDS + ("output",)
INSTRUMENTED_FIELDS = (
    "surface",
    "transform",
    "gamut_compress",
    "lightness_compression_active",
)
ORIGINAL_ARM_FIELDS = ("variant", "cache_state", "repeat")
BASE_RECORD_FIELDS = (
    "pixels",
    "native",
    "native_size",
    "input_id",
    "frame",
    "pv",
    "variant",
    "cache_state",
    "repeat",
    "full_frame",
    "stock",
    "paper",
    "seed",
    "auto_exposure",
    "grain",
    "glow",
    "haze",
    "upstream_id",
    "output",
)
ROLES = ("baseline", "cross", "reverse", "zero", "aa", "original", "restore")
RECIPE = {
    "stock": "50D",
    "paper": "2383",
    "seed": 211,
    "auto_exposure": False,
    "grain": False,
    "glow": False,
    "haze": False,
}
BUDGET_SPEC_FIELDS = ("mode", "total_mib", "idle_samples_mib", "stages")
BUDGET_STAGE_FIELDS = (
    "measured_increment_mib",
    "resident_mib",
    "overlap_mib",
    "temporary_mib",
    "driver_mib",
    "blind_mib",
)
DEFAULT_CHUNK_ROWS = 64
CHUNK_TARGET_BYTES = 8 * 1024 * 1024
_RESERVED_IDS = (
    "unknown",
    "unmeasured",
    "missing",
    "null",
    "none",
    "undefined",
    "n/a",
    "na",
)
_ID_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
)
_FAIL_REASONS = frozenset(
    (
        "spec_constraint",
        "zero_nonzero",
        "aa_nonzero",
        "original_mismatch",
        "restore_mismatch",
        "reverse_reference_mismatch",
        "not_full_frame",
        "budget_blind_insufficient",
        "budget_underreported",
        "budget_over",
        "budget_no_headroom",
    )
)
REASON_CODES = tuple(
    sorted(
        (
            "spec_invalid",
            "spec_constraint",
            "expected_unsupported_field",
            "expected_invalid",
            "observed_invalid",
            "invalid_records",
            "invalid_record",
            "arm_missing",
            "missing_measurement",
            "invalid_pixels",
            "invalid_dtype",
            "invalid_native_origin",
            "invalid_native_size",
            "native_out_of_frame",
            "native_mismatch",
            "invalid_roi",
            "roi_out_of_bounds",
            "invalid_chunk_rows",
            "not_full_frame",
            "full_frame_observed_unknown",
            "full_frame_mismatch",
            "native_size_observed_unknown",
            "native_size_mismatch",
            "input_id_observed_unknown",
            "input_id_mismatch",
            "frame_observed_unknown",
            "frame_mismatch",
            "upstream_id_observed_unknown",
            "upstream_id_mismatch",
            "pv_observed_unknown",
            "pv_mismatch",
            "stock_observed_unknown",
            "stock_mismatch",
            "paper_observed_unknown",
            "paper_mismatch",
            "seed_observed_unknown",
            "seed_mismatch",
            "auto_exposure_observed_unknown",
            "auto_exposure_mismatch",
            "grain_observed_unknown",
            "grain_mismatch",
            "glow_observed_unknown",
            "glow_mismatch",
            "haze_observed_unknown",
            "haze_mismatch",
            "output_observed_unknown",
            "output_expected_unknown",
            "output_mismatch",
            "zero_nonzero",
            "aa_nonzero",
            "original_mismatch",
            "restore_mismatch",
            "reverse_reference_mismatch",
            "budget_missing",
            "budget_invalid",
            "budget_blind_insufficient",
            "budget_underreported",
            "budget_over",
            "budget_no_headroom",
        )
        + tuple(
            f"{field}_{suffix}"
            for field in DECLARATION_FIELDS
            for suffix in ("expected_unknown", "observed_unknown", "mismatch")
        )
    )
)


def _status(reasons):
    if any(
        reason in _FAIL_REASONS or reason.endswith("_mismatch")
        for reason in reasons
    ):
        return "fail"
    if reasons:
        return "unknown"
    return "pass"


def _is_int(value):
    return type(value) is int


def _is_num(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _valid_id(value):
    return (
        type(value) is str
        and 1 <= len(value) <= 32
        and value.lower() not in _RESERVED_IDS
        and all(ch in _ID_CHARS for ch in value)
    )


def _parse_pair(value, minimum):
    if type(value) not in (tuple, list) or len(value) != 2:
        return None
    for item in value:
        if not _is_int(item) or item < minimum:
            return None
    return (value[0], value[1])


def _parse_roi(roi):
    if type(roi) not in (tuple, list) or len(roi) != 4:
        return None
    for item in roi:
        if not _is_int(item):
            return None
    x, y, w, h = roi
    if x < 0 or y < 0 or w < 1 or h < 1:
        return None
    return (x, y, w, h)


def _pixels_error(pixels):
    if type(pixels) is not np.ndarray:
        return "invalid_pixels"
    if pixels.dtype != np.dtype(np.uint16):
        return "invalid_dtype"
    if (
        pixels.ndim != 3
        or pixels.shape[2] != 3
        or pixels.shape[0] < 1
        or pixels.shape[1] < 1
    ):
        return "invalid_pixels"
    return None


def _valid_output_shape(output):
    if type(output) is not dict or set(output) != {"color", "bit_depth"}:
        return False
    color = output["color"]
    if (
        type(color) is not str
        or not 1 <= len(color) <= 64
        or any(ord(ch) < 32 or ord(ch) > 126 for ch in color)
    ):
        return False
    return _is_int(output["bit_depth"]) and output["bit_depth"] in (8, 16)


def _valid_output_strict(output):
    return (
        _valid_output_shape(output)
        and output["color"] == "sRGB"
        and output["bit_depth"] == 16
    )


_DECL_VALIDATORS = {
    "variant": lambda value: type(value) is str
    and value in ("instrumented", "original"),
    "cache_state": lambda value: type(value) is str
    and value in ("cold", "warm"),
    "repeat": _valid_id,
    "surface": lambda value: type(value) is str
    and value in ("preview", "export"),
    "transform": lambda value: type(value) is str
    and value in ("display", "output"),
    "gamut_compress": lambda value: type(value) is str
    and value in ("off", "on"),
    "lightness_compression_active": lambda value: type(value) is bool,
}


def classify_declaration(expected, observed):
    """Compare expected declaration keys with observed declaration values."""
    if type(expected) is not dict or type(observed) is not dict:
        reasons = []
        if type(expected) is not dict:
            reasons.append("expected_invalid")
        if type(observed) is not dict:
            reasons.append("observed_invalid")
        return {"status": "unknown", "reasons": tuple(sorted(reasons))}
    reasons = set()
    if set(expected) - set(ALLOWED_DECL_FIELDS):
        reasons.add("expected_unsupported_field")
    for field in DECLARATION_FIELDS:
        if field not in expected:
            continue
        expected_value = expected.get(field)
        observed_value = observed.get(field)
        expected_ok = _DECL_VALIDATORS[field](expected_value)
        observed_ok = _DECL_VALIDATORS[field](observed_value)
        if not expected_ok:
            reasons.add(f"{field}_expected_unknown")
        if not observed_ok:
            reasons.add(f"{field}_observed_unknown")
        if expected_ok and observed_ok and expected_value != observed_value:
            reasons.add(f"{field}_mismatch")
    if "output" in expected:
        expected_output = expected.get("output")
        observed_output = observed.get("output")
        if not _valid_output_strict(expected_output):
            reasons.add("output_expected_unknown")
        elif not _valid_output_shape(observed_output):
            reasons.add("output_observed_unknown")
        elif observed_output != expected_output:
            reasons.add("output_mismatch")
    return {"status": _status(reasons), "reasons": tuple(sorted(reasons))}


def _arm(variant, cache_state="cold", repeat="A", surface=None, transform=None,
         gamut=None, lightness=None):
    value = {"variant": variant, "cache_state": cache_state, "repeat": repeat}
    if variant == "instrumented":
        value.update(
            surface=surface,
            transform=transform,
            gamut_compress=gamut,
            lightness_compression_active=lightness,
        )
    return value


def _frozen_spec_body(pv):
    if pv == 1:
        arms = {
            "pv1_preview_off": _arm(
                "instrumented", "cold", "A", "preview", "display", "off", False
            ),
            "pv1_export_off": _arm(
                "instrumented", "cold", "A", "export", "display", "off", False
            ),
            "pv1_preview_on": _arm(
                "instrumented", "cold", "A", "preview", "output", "on", False
            ),
            "pv1_export_on": _arm(
                "instrumented", "cold", "A", "export", "output", "on", False
            ),
            "pv1_original_preview": _arm("original", "cold", "A"),
            "pv1_original_export": _arm("original", "cold", "A"),
            "pv1_warm_preview_a": _arm(
                "instrumented", "warm", "A", "preview", "display", "off", False
            ),
            "pv1_warm_preview_b": _arm(
                "instrumented", "warm", "B", "preview", "display", "off", False
            ),
            "pv1_warm_export_a": _arm(
                "instrumented", "warm", "A", "export", "output", "on", False
            ),
            "pv1_warm_export_b": _arm(
                "instrumented", "warm", "B", "export", "output", "on", False
            ),
            "pv1_restore_preview": _arm(
                "instrumented", "cold", "R", "preview", "display", "off", False
            ),
            "pv1_restore_export": _arm(
                "instrumented", "cold", "R", "export", "output", "on", False
            ),
        }
        pairs = {
            "pv1_same_off": {
                "left": "pv1_preview_off",
                "right": "pv1_export_off",
                "role": "zero",
            },
            "pv1_same_on": {
                "left": "pv1_preview_on",
                "right": "pv1_export_on",
                "role": "zero",
            },
            "pv1_off_on": {
                "left": "pv1_preview_off",
                "right": "pv1_export_on",
                "role": "baseline",
            },
            "pv1_on_off": {
                "left": "pv1_preview_on",
                "right": "pv1_export_off",
                "role": "reverse",
                "left_ref": "pv1_export_on",
                "right_ref": "pv1_preview_off",
            },
            "pv1_original_preview": {
                "left": "pv1_preview_off",
                "right": "pv1_original_preview",
                "role": "original",
            },
            "pv1_original_export": {
                "left": "pv1_export_on",
                "right": "pv1_original_export",
                "role": "original",
            },
            "pv1_warm_preview": {
                "left": "pv1_warm_preview_a",
                "right": "pv1_warm_preview_b",
                "role": "aa",
            },
            "pv1_warm_export": {
                "left": "pv1_warm_export_a",
                "right": "pv1_warm_export_b",
                "role": "aa",
            },
            "pv1_restore_preview": {
                "left": "pv1_preview_off",
                "right": "pv1_restore_preview",
                "role": "restore",
            },
            "pv1_restore_export": {
                "left": "pv1_export_on",
                "right": "pv1_restore_export",
                "role": "restore",
            },
        }
        return arms, pairs
    arms = {
        "pv2_preview_off": _arm(
            "instrumented", "cold", "A", "preview", "output", "off", True
        ),
        "pv2_export_off": _arm(
            "instrumented", "cold", "A", "export", "output", "off", True
        ),
        "pv2_preview_on": _arm(
            "instrumented", "cold", "A", "preview", "output", "on", True
        ),
        "pv2_export_on": _arm(
            "instrumented", "cold", "A", "export", "output", "on", True
        ),
        "pv2_original_preview": _arm("original", "cold", "A"),
        "pv2_original_export": _arm("original", "cold", "A"),
        "pv2_warm_preview_a": _arm(
            "instrumented", "warm", "A", "preview", "output", "on", True
        ),
        "pv2_warm_preview_b": _arm(
            "instrumented", "warm", "B", "preview", "output", "on", True
        ),
        "pv2_warm_export_a": _arm(
            "instrumented", "warm", "A", "export", "output", "on", True
        ),
        "pv2_warm_export_b": _arm(
            "instrumented", "warm", "B", "export", "output", "on", True
        ),
        "pv2_restore_preview": _arm(
            "instrumented", "cold", "R", "preview", "output", "on", True
        ),
        "pv2_restore_export": _arm(
            "instrumented", "cold", "R", "export", "output", "on", True
        ),
    }
    pairs = {
        "pv2_same_off": {
            "left": "pv2_preview_off",
            "right": "pv2_export_off",
            "role": "zero",
        },
        "pv2_same_on": {
            "left": "pv2_preview_on",
            "right": "pv2_export_on",
            "role": "baseline",
        },
        "pv2_off_on": {
            "left": "pv2_preview_off",
            "right": "pv2_export_on",
            "role": "cross",
        },
        "pv2_on_off": {
            "left": "pv2_preview_on",
            "right": "pv2_export_off",
            "role": "reverse",
            "left_ref": "pv2_export_on",
            "right_ref": "pv2_preview_off",
        },
        "pv2_original_preview": {
            "left": "pv2_preview_on",
            "right": "pv2_original_preview",
            "role": "original",
        },
        "pv2_original_export": {
            "left": "pv2_export_on",
            "right": "pv2_original_export",
            "role": "original",
        },
        "pv2_warm_preview": {
            "left": "pv2_warm_preview_a",
            "right": "pv2_warm_preview_b",
            "role": "aa",
        },
        "pv2_warm_export": {
            "left": "pv2_warm_export_a",
            "right": "pv2_warm_export_b",
            "role": "aa",
        },
        "pv2_restore_preview": {
            "left": "pv2_preview_on",
            "right": "pv2_restore_preview",
            "role": "restore",
        },
        "pv2_restore_export": {
            "left": "pv2_export_on",
            "right": "pv2_restore_export",
            "role": "restore",
        },
    }
    return arms, pairs


def frozen_spec(pv, *, input_id="SYN-01", frame="F01", native_size=(8, 6),
                upstream_id="UP01"):
    """Build the frozen PV1/PV2 arm and pair spec for synthetic handoff."""
    if not _is_int(pv) or pv not in (1, 2):
        raise ValueError("invalid_pv")
    if not all(_valid_id(value) for value in (input_id, frame, upstream_id)):
        raise ValueError("invalid_identity")
    size = _parse_pair(native_size, 1)
    if size is None:
        raise ValueError("invalid_native_size")
    arms, pairs = _frozen_spec_body(pv)
    return {
        "pv": pv,
        "identity": {
            "input_id": input_id,
            "frame": frame,
            "native_size": size,
            "upstream_id": upstream_id,
        },
        "arms": arms,
        "pairs": pairs,
    }


def _arm_config_ok(pv, declaration):
    if declaration["surface"] not in ("preview", "export"):
        return False
    if pv == 1:
        if declaration["lightness_compression_active"] is not False:
            return False
        if declaration["transform"] == "display":
            return declaration["gamut_compress"] == "off"
        if declaration["transform"] == "output":
            return declaration["gamut_compress"] == "on"
        return False
    if declaration["transform"] != "output":
        return False
    if declaration["lightness_compression_active"] is not True:
        return False
    return declaration["gamut_compress"] in ("off", "on")


def _validate_spec(spec):
    if type(spec) is not dict or set(spec) != {
        "pv", "identity", "arms", "pairs"
    }:
        return None, {"spec_invalid"}
    pv = spec["pv"]
    if not _is_int(pv) or pv not in (1, 2):
        return None, {"spec_invalid"}
    identity = spec["identity"]
    if type(identity) is not dict or set(identity) != {
        "input_id", "frame", "native_size", "upstream_id"
    }:
        return None, {"spec_invalid"}
    if not all(
        _valid_id(identity[key])
        for key in ("input_id", "frame", "upstream_id")
    ):
        return None, {"spec_invalid"}
    native_size = _parse_pair(identity.get("native_size"), 1)
    if native_size is None:
        return None, {"spec_invalid"}
    arms = spec["arms"]
    pairs = spec["pairs"]
    if type(arms) is not dict or not arms:
        return None, {"spec_invalid"}
    if type(pairs) is not dict or not pairs:
        return None, {"spec_invalid"}
    reasons = set()
    fatal = False
    for arm_id, expected in arms.items():
        if not _valid_id(arm_id):
            reasons.add("spec_invalid")
            fatal = True
            continue
        if type(expected) is not dict:
            reasons.add("spec_invalid")
            fatal = True
            continue
        variant = expected.get("variant")
        if not _DECL_VALIDATORS["variant"](variant):
            reasons.add("variant_expected_unknown")
            fatal = True
            continue
        allowed = (
            set(INSTRUMENTED_FIELDS) | {"variant", "cache_state", "repeat"}
            if variant == "instrumented"
            else set(ORIGINAL_ARM_FIELDS)
        )
        if set(expected) - allowed:
            reasons.add("expected_unsupported_field")
            fatal = True
        for field in allowed:
            if not _DECL_VALIDATORS[field](expected.get(field)):
                reasons.add(f"{field}_expected_unknown")
                fatal = True
        if (
            variant == "instrumented"
            and all(_DECL_VALIDATORS[field](expected.get(field)) for field in allowed)
            and not _arm_config_ok(pv, expected)
        ):
            reasons.add("spec_constraint")
            fatal = True
    for pair_id, pair in pairs.items():
        if not _valid_id(pair_id):
            reasons.add("spec_invalid")
            fatal = True
            continue
        if type(pair) is not dict:
            reasons.add("spec_invalid")
            fatal = True
            continue
        role = pair.get("role")
        if role not in ROLES:
            reasons.add("spec_invalid")
            fatal = True
            continue
        required = (
            {"left", "right", "role", "left_ref", "right_ref"}
            if role == "reverse"
            else {"left", "right", "role"}
        )
        if set(pair) != required:
            reasons.add("spec_invalid")
            fatal = True
            continue
        refs = [pair["left"], pair["right"]]
        if role == "reverse":
            refs.extend((pair["left_ref"], pair["right_ref"]))
        for name in refs:
            if type(name) is not str or name not in arms:
                reasons.add("spec_invalid")
                fatal = True
    if fatal:
        return None, reasons
    canonical_arms, canonical_pairs = _frozen_spec_body(pv)
    if set(arms) != set(canonical_arms):
        reasons.add("spec_constraint")
        fatal = True
    else:
        for arm_id, canonical in canonical_arms.items():
            if arms[arm_id] != canonical:
                reasons.add("spec_constraint")
                fatal = True
    if set(pairs) != set(canonical_pairs):
        reasons.add("spec_constraint")
        fatal = True
    else:
        for pair_id, canonical in canonical_pairs.items():
            if pairs[pair_id] != canonical:
                reasons.add("spec_constraint")
                fatal = True
    if fatal:
        return None, reasons
    return {
        "pv": pv,
        "identity": {
            "input_id": identity["input_id"],
            "frame": identity["frame"],
            "native_size": native_size,
            "upstream_id": identity["upstream_id"],
        },
        "arms": arms,
        "pairs": pairs,
    }, reasons


def _effective_chunk_rows(height, width, chunk_rows):
    if chunk_rows is not None and (
        not _is_int(chunk_rows) or chunk_rows < 1
    ):
        raise ValueError("invalid_chunk_rows")
    if chunk_rows is not None:
        return min(height, chunk_rows)
    rows = max(
        1, min(DEFAULT_CHUNK_ROWS, CHUNK_TARGET_BYTES // max(1, width * 12))
    )
    return min(height, rows)


def _chunk_rows_error(chunk_rows):
    if chunk_rows is None:
        return False
    return not _is_int(chunk_rows) or chunk_rows < 1


def _stats_from_boxes(left_pixels, right_pixels, left_box, right_box,
                      chunk_rows=None):
    lr0, lc0, width, height = left_box
    rr0, rc0, _, _ = right_box
    rows = _effective_chunk_rows(height, width, chunk_rows)
    total = 0
    changed = 0
    max_abs = 0
    for start in range(0, height, rows):
        stop = min(height, start + rows)
        left_chunk = left_pixels[
            lr0 + start:lr0 + stop, lc0:lc0 + width, :
        ].astype(np.int32)
        right_chunk = right_pixels[
            rr0 + start:rr0 + stop, rc0:rc0 + width, :
        ].astype(np.int32)
        delta = np.abs(left_chunk - right_chunk)
        total += int(delta.sum(dtype=np.int64))
        max_abs = max(max_abs, int(delta.max()))
        changed += int(np.count_nonzero(np.any(delta, axis=2)))
    total_pixels = width * height
    return {
        "diff_sum": total,
        "changed_pixels": changed,
        "total_pixels": total_pixels,
        "max_abs": max_abs,
        "mean_abs": total / (total_pixels * 3),
    }


def _extract_image_data(record):
    if type(record) is not dict:
        return None, "invalid_record"
    if any(key not in record for key in ("pixels", "native", "native_size")):
        return None, "invalid_record"
    pixels = record.get("pixels")
    error = _pixels_error(pixels)
    if error:
        return None, error
    origin = _parse_pair(record.get("native"), 0)
    if origin is None:
        return None, "invalid_native_origin"
    native_size = _parse_pair(record.get("native_size"), 1)
    if native_size is None:
        return None, "invalid_native_size"
    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    if origin[0] + width > native_size[0] or origin[1] + height > native_size[1]:
        return None, "native_out_of_frame"
    return {
        "pixels": pixels,
        "origin": origin,
        "native_size": native_size,
    }, None


def _crop_box(data, rect):
    x, y, w, h = rect
    ox, oy = data["origin"]
    c0 = x - ox
    r0 = y - oy
    height, width = data["pixels"].shape[:2]
    if c0 < 0 or r0 < 0 or c0 + w > width or r0 + h > height:
        return None
    return (r0, c0, w, h)


def roi_stats(left, right, roi, *, chunk_rows=None):
    """Return exact RGB16 ROI chunked statistics without retaining diff buffer."""
    if _chunk_rows_error(chunk_rows):
        raise ValueError("invalid_chunk_rows")
    left_data, left_error = _extract_image_data(left)
    if left_error:
        raise ValueError(left_error)
    right_data, right_error = _extract_image_data(right)
    if right_error:
        raise ValueError(right_error)
    if left_data["native_size"] != right_data["native_size"]:
        raise ValueError("native_size_mismatch")
    rect = _parse_roi(roi)
    if rect is None:
        raise ValueError("invalid_roi")
    left_box = _crop_box(left_data, rect)
    right_box = _crop_box(right_data, rect)
    if left_box is None or right_box is None:
        raise ValueError("roi_out_of_bounds")
    stats = _stats_from_boxes(
        left_data["pixels"], right_data["pixels"], left_box, right_box,
        chunk_rows,
    )
    w, h = rect[2], rect[3]
    return {
        "crops": {
            "left": {
                "native": rect,
                "rows": (left_box[0], left_box[0] + h),
                "cols": (left_box[1], left_box[1] + w),
            },
            "right": {
                "native": rect,
                "rows": (right_box[0], right_box[0] + h),
                "cols": (right_box[1], right_box[1] + w),
            },
        },
        **stats,
        "dtype": "uint16",
    }


def _empty_summary():
    return {
        "baseline_pair": None,
        "baseline_diff_sum": None,
        "ratio_defined": None,
        "ratio_undefined_reason": None,
        "zero_ok": None,
        "original_ok": None,
        "aa_ok": None,
        "restore_ok": None,
        "reverse_reference_ok": None,
    }


def _result(reasons, declarations, comparisons, summary):
    return {
        "status": _status(reasons),
        "reasons": tuple(sorted(reasons)),
        "declarations": declarations,
        "comparisons": comparisons,
        "summary": summary,
    }


def _check_base_fields(record, spec_data, reasons):
    ok = True
    identity = spec_data["identity"]
    validators = (
        ("input_id", _valid_id),
        ("frame", _valid_id),
        ("upstream_id", _valid_id),
        ("stock", lambda v: type(v) is str),
        ("paper", lambda v: type(v) is str),
        ("seed", _is_int),
        ("auto_exposure", lambda v: type(v) is bool),
        ("grain", lambda v: type(v) is bool),
        ("glow", lambda v: type(v) is bool),
        ("haze", lambda v: type(v) is bool),
    )
    for field, validator in validators:
        if field not in record or not validator(record[field]):
            reasons.add(f"{field}_observed_unknown")
            ok = False
        elif field in ("input_id", "frame", "upstream_id"):
            if record[field] != identity[field]:
                reasons.add(f"{field}_mismatch")
        elif record[field] != RECIPE[field]:
            reasons.add(f"{field}_mismatch")

    pv = record.get("pv")
    if not _is_int(pv) or pv not in (1, 2):
        reasons.add("pv_observed_unknown")
        ok = False
    elif pv != spec_data["pv"]:
        reasons.add("pv_mismatch")

    native_size = None
    if "native_size" not in record:
        reasons.add("native_size_observed_unknown")
        ok = False
    else:
        native_size = _parse_pair(record.get("native_size"), 1)
        if native_size is None:
            reasons.add("native_size_observed_unknown")
            ok = False
        elif native_size != identity["native_size"]:
            reasons.add("native_size_mismatch")

    full_frame = record.get("full_frame")
    if type(full_frame) is not bool:
        reasons.add("full_frame_observed_unknown")
        ok = False
    elif full_frame is not True:
        reasons.add("full_frame_mismatch")
        ok = False

    origin = None
    if "native" not in record:
        reasons.add("invalid_native_origin")
        ok = False
    else:
        origin = _parse_pair(record.get("native"), 0)
        if origin is None:
            reasons.add("invalid_native_origin")
            ok = False
        elif origin != (0, 0):
            reasons.add("native_mismatch")
            ok = False

    output = record.get("output")
    if not _valid_output_shape(output):
        reasons.add("output_observed_unknown")
        ok = False
    elif not _valid_output_strict(output):
        reasons.add("output_mismatch")

    pixels = record.get("pixels")
    if "pixels" not in record:
        reasons.add("missing_measurement")
        ok = False
        return ok, None
    pixels_error = _pixels_error(pixels)
    if pixels_error:
        reasons.add(pixels_error)
        return False, None
    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    if native_size is None or (width, height) != native_size:
        if native_size is not None:
            reasons.add("not_full_frame")
        return False, None
    if origin != (0, 0) or full_frame is not True:
        return False, None
    return ok, {
        "pixels": pixels,
        "origin": (0, 0),
        "native_size": native_size,
    }


def _same_dispatch_config(left, right):
    if left.get("variant") != "instrumented":
        return False
    if right.get("variant") != "instrumented":
        return False
    for field in (
        "cache_state",
        "repeat",
        "transform",
        "gamut_compress",
        "lightness_compression_active",
    ):
        if left.get(field) != right.get(field):
            return False
    return True


def verify_cross(records, spec, roi, *, chunk_rows=None):
    """Verify one PV's full-frame 50D+2383 cross, controls and ROI stats."""
    reasons = set()
    if _chunk_rows_error(chunk_rows):
        reasons.add("invalid_chunk_rows")
    spec_data, spec_reasons = _validate_spec(spec)
    reasons.update(spec_reasons)
    if type(records) is not dict:
        reasons.add("invalid_records")
        return _result(reasons, {}, {}, _empty_summary())
    if spec_data is None:
        return _result(reasons, {}, {}, _empty_summary())
    rect = _parse_roi(roi)
    if rect is None:
        reasons.add("invalid_roi")
    complete = not _chunk_rows_error(chunk_rows) and rect is not None
    declarations = {}
    arm_data = {}
    for arm_id in sorted(spec_data["arms"]):
        expected = spec_data["arms"][arm_id]
        if arm_id not in records:
            reasons.add("arm_missing")
            declarations[arm_id] = {
                "status": "unknown",
                "reasons": ("arm_missing",),
            }
            complete = False
            continue
        record = records[arm_id]
        if type(record) is not dict:
            reasons.add("missing_measurement")
            declarations[arm_id] = {
                "status": "unknown",
                "reasons": ("missing_measurement",),
            }
            complete = False
            continue
        declaration = classify_declaration(expected, record)
        declarations[arm_id] = declaration
        reasons.update(declaration["reasons"])
        if declaration["status"] == "unknown":
            complete = False
        required = BASE_RECORD_FIELDS
        if expected["variant"] == "instrumented":
            required = BASE_RECORD_FIELDS + INSTRUMENTED_FIELDS
        if any(field not in record for field in required):
            reasons.add("missing_measurement")
            complete = False
        ok, image_data = _check_base_fields(record, spec_data, reasons)
        if not ok or image_data is None:
            complete = False
        if image_data is not None:
            arm_data[arm_id] = image_data
    if rect is not None:
        for data in arm_data.values():
            if _crop_box(data, rect) is None:
                reasons.add("roi_out_of_bounds")
                complete = False
    comparisons = {}
    summary = _empty_summary()
    if complete and all(arm_id in arm_data for arm_id in spec_data["arms"]):
        x, y, w, h = rect
        box = (y, x, w, h)
        raw = {}
        for pair_id in sorted(spec_data["pairs"]):
            pair = spec_data["pairs"][pair_id]
            left_id = pair["left"]
            right_id = pair["right"]
            role = pair["role"]
            stats = _stats_from_boxes(
                arm_data[left_id]["pixels"], arm_data[right_id]["pixels"],
                box, box, chunk_rows,
            )
            entry = {
                "left": left_id,
                "right": right_id,
                "role": role,
                **stats,
                "dtype": "uint16",
            }
            if role == "reverse":
                left_ref = pair["left_ref"]
                right_ref = pair["right_ref"]
                left_ref_stats = _stats_from_boxes(
                    arm_data[left_id]["pixels"],
                    arm_data[left_ref]["pixels"], box, box, chunk_rows,
                )
                right_ref_stats = _stats_from_boxes(
                    arm_data[right_id]["pixels"],
                    arm_data[right_ref]["pixels"], box, box, chunk_rows,
                )
                reverse_ok = (
                    left_ref_stats["diff_sum"] == 0
                    and right_ref_stats["diff_sum"] == 0
                )
                entry.update(
                    left_ref=left_ref,
                    left_ref_diff_sum=left_ref_stats["diff_sum"],
                    right_ref=right_ref,
                    right_ref_diff_sum=right_ref_stats["diff_sum"],
                    reverse_reference_ok=reverse_ok,
                )
                if not reverse_ok:
                    reasons.add("reverse_reference_mismatch")
            raw[pair_id] = entry
        baseline_ids = [
            pair_id
            for pair_id, pair in spec_data["pairs"].items()
            if pair["role"] == "baseline"
        ]
        baseline_id = baseline_ids[0]
        baseline_sum = raw[baseline_id]["diff_sum"]
        ratio_defined = baseline_sum != 0
        summary["baseline_pair"] = baseline_id
        summary["baseline_diff_sum"] = baseline_sum
        summary["ratio_defined"] = ratio_defined
        summary["ratio_undefined_reason"] = (
            None if ratio_defined else "baseline_zero"
        )
        baseline_pair = spec_data["pairs"][baseline_id]
        baseline_zero_required = _same_dispatch_config(
            spec_data["arms"][baseline_pair["left"]],
            spec_data["arms"][baseline_pair["right"]],
        )
        if baseline_zero_required and baseline_sum != 0:
            reasons.add("zero_nonzero")
        flags = {
            "zero": None,
            "original": None,
            "aa": None,
            "restore": None,
            "reverse": None,
        }
        if baseline_zero_required:
            flags["zero"] = baseline_sum == 0
        for entry in raw.values():
            role = entry["role"]
            if role in ("baseline", "cross", "reverse"):
                if ratio_defined:
                    entry["eliminated_ratio"] = (
                        baseline_sum - entry["diff_sum"]
                    ) / baseline_sum
                    entry["residual_ratio"] = entry["diff_sum"] / baseline_sum
                    entry["ratio_status"] = "defined"
                else:
                    entry["eliminated_ratio"] = None
                    entry["residual_ratio"] = None
                    entry["ratio_status"] = "undefined_baseline_zero"
                entry["ratio_defined"] = ratio_defined
                entry["residual_sum"] = entry["diff_sum"]
                entry["residual_changed_pixels"] = entry["changed_pixels"]
                entry["residual_max_abs"] = entry["max_abs"]
            elif role == "zero":
                ok = entry["diff_sum"] == 0
                flags["zero"] = ok if flags["zero"] is None else flags["zero"] and ok
                if not ok:
                    reasons.add("zero_nonzero")
            elif role == "aa":
                ok = entry["diff_sum"] == 0
                flags["aa"] = ok if flags["aa"] is None else flags["aa"] and ok
                if not ok:
                    reasons.add("aa_nonzero")
            elif role == "original":
                ok = entry["diff_sum"] == 0
                flags["original"] = (
                    ok if flags["original"] is None else flags["original"] and ok
                )
                if not ok:
                    reasons.add("original_mismatch")
            elif role == "restore":
                ok = entry["diff_sum"] == 0
                flags["restore"] = (
                    ok if flags["restore"] is None else flags["restore"] and ok
                )
                if not ok:
                    reasons.add("restore_mismatch")
            if role == "reverse":
                ok = entry["reverse_reference_ok"]
                flags["reverse"] = (
                    ok if flags["reverse"] is None else flags["reverse"] and ok
                )
        summary["zero_ok"] = flags["zero"]
        summary["original_ok"] = flags["original"]
        summary["aa_ok"] = flags["aa"]
        summary["restore_ok"] = flags["restore"]
        summary["reverse_reference_ok"] = flags["reverse"]
        comparisons = raw
    return _result(reasons, declarations, comparisons, summary)


def _budget_result(status, reasons, limit_mib=None, reserve_mib=None,
                   conservative_mib=None, headroom_mib=None, stages=None):
    return {
        "status": status,
        "reasons": tuple(sorted(set(reasons))),
        "limit_mib": limit_mib,
        "reserve_mib": reserve_mib,
        "conservative_mib": conservative_mib,
        "headroom_mib": headroom_mib,
        "stages": {} if stages is None else stages,
    }


def budget_account(spec):
    """Conservative staged memory budget accounting for host/desktop limits."""
    reasons = set()
    if type(spec) is not dict:
        return _budget_result("unknown", ("budget_invalid",))
    missing_keys = set(BUDGET_SPEC_FIELDS) - set(spec)
    extra_keys = set(spec) - set(BUDGET_SPEC_FIELDS)
    if missing_keys or extra_keys:
        if missing_keys:
            reasons.add("budget_missing")
        if extra_keys:
            reasons.add("budget_invalid")
        return _budget_result("unknown", reasons)
    mode = spec["mode"]
    if type(mode) is not str or mode not in ("host", "desktop"):
        reasons.add("budget_invalid")
    total_mib = spec["total_mib"]
    if not _is_num(total_mib) or total_mib <= 0:
        reasons.add("budget_invalid")
    idle_samples = spec["idle_samples_mib"]
    if type(idle_samples) not in (list, tuple) or len(idle_samples) != 5:
        reasons.add("budget_missing")
    else:
        for sample in idle_samples:
            if not _is_num(sample) or sample < 0:
                reasons.add("budget_invalid")
    stages = spec["stages"]
    if type(stages) is not dict or not stages:
        reasons.add("budget_missing")
    if reasons:
        return _budget_result("unknown", reasons)
    normalized_stages = {}
    for name, stage in stages.items():
        if type(name) is not str or not name:
            reasons.add("budget_invalid")
            continue
        if type(stage) is not dict:
            reasons.add("budget_invalid")
            continue
        if set(stage) != set(BUDGET_STAGE_FIELDS):
            missing = set(BUDGET_STAGE_FIELDS) - set(stage)
            if missing:
                reasons.add("budget_missing")
            if set(stage) - set(BUDGET_STAGE_FIELDS):
                reasons.add("budget_invalid")
            continue
        values = {}
        for field in BUDGET_STAGE_FIELDS:
            value = stage[field]
            if not _is_num(value) or value < 0:
                reasons.add("budget_invalid")
            values[field] = value
        normalized_stages[name] = values
    if reasons:
        return _budget_result("unknown", reasons)
    base_pct = 78 if mode == "host" else 85
    limit_mib = math.floor(total_mib * base_pct / 100)
    reserve_mib = math.ceil(total_mib * 5 / 100)
    idle_mib = max(idle_samples)
    fail_reasons = set()
    stage_results = {}
    max_stage = 0
    for name in sorted(normalized_stages):
        stage = normalized_stages[name]
        measured = stage["measured_increment_mib"]
        components = (
            stage["resident_mib"],
            stage["overlap_mib"],
            stage["temporary_mib"],
            stage["driver_mib"],
            stage["blind_mib"],
        )
        rounded = [math.ceil(value) for value in components]
        conservative_increment = sum(rounded)
        measured_rounded = math.ceil(measured)
        blind_min = math.ceil(measured / 10)
        if stage["blind_mib"] < blind_min:
            fail_reasons.add("budget_blind_insufficient")
        if conservative_increment < measured_rounded:
            fail_reasons.add("budget_underreported")
        max_stage = max(max_stage, conservative_increment)
        stage_results[name] = {
            "measured_increment_mib": measured_rounded,
            "conservative_increment_mib": conservative_increment,
        }
    conservative_mib = idle_mib + max_stage + reserve_mib
    headroom_mib = limit_mib - conservative_mib
    if headroom_mib < 0:
        fail_reasons.add("budget_over")
    elif headroom_mib == 0:
        fail_reasons.add("budget_no_headroom")
    return _budget_result(
        _status(fail_reasons),
        fail_reasons,
        limit_mib=limit_mib,
        reserve_mib=reserve_mib,
        conservative_mib=conservative_mib,
        headroom_mib=headroom_mib,
        stages=stage_results,
    )
