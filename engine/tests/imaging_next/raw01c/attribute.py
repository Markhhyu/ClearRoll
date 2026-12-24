"""Pure-memory RGB16 same-input color-gamut transform attribution."""

import numpy as np

SCALAR_DECL_FIELDS = (
    "pv",
    "surface",
    "transform",
    "gamut_compress",
    "lightness_compression_active",
    "cache_state",
)
DECLARATION_FIELDS = SCALAR_DECL_FIELDS + ("output",)
REQUIRED_RECORD_FIELDS = (
    "pixels",
    "native",
    "native_size",
    "input_id",
    "frame",
) + DECLARATION_FIELDS
ROLES = ("baseline", "counterfactual", "aa", "reference")
PV_VALUES = (1, 2)
SURFACES = ("preview", "export")
TRANSFORMS = ("display", "output")
GAMUT_COMPRESSIONS = ("off", "on")
CACHE_STATES = ("cold", "warm")
DEFAULT_CHUNK_ROWS = 64
CHUNK_TARGET_BYTES = 8 * 1024 * 1024
_ID_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
)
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

REASON_CODES = tuple(
    sorted(
        (
            "plan_invalid",
            "plan_constraint",
            "arm_missing",
            "invalid_records",
            "invalid_record",
            "missing_measurement",
            "invalid_pixels",
            "invalid_dtype",
            "invalid_native_origin",
            "invalid_native_size",
            "native_out_of_frame",
            "invalid_roi",
            "roi_out_of_bounds",
            "invalid_chunk_rows",
            "input_id_observed_unknown",
            "frame_observed_unknown",
            "input_id_mismatch",
            "frame_mismatch",
            "native_size_mismatch",
            "baseline_zero",
            "aa_nonzero",
            "expected_invalid",
            "observed_invalid",
            "expected_unsupported_field",
            "output_expected_unknown",
            "output_observed_unknown",
            "output_mismatch",
            "native_size_observed_unknown",
        )
        + tuple(
            f"{field}_{suffix}"
            for field in SCALAR_DECL_FIELDS
            for suffix in ("expected_unknown", "observed_unknown", "mismatch")
        )
    )
)

_SCALAR_VALIDATORS = {
    "pv": lambda value: type(value) is int and value in PV_VALUES,
    "surface": lambda value: type(value) is str and value in SURFACES,
    "transform": lambda value: type(value) is str and value in TRANSFORMS,
    "gamut_compress": lambda value: type(value) is str and value in GAMUT_COMPRESSIONS,
    "lightness_compression_active": lambda value: type(value) is bool,
    "cache_state": lambda value: type(value) is str and value in CACHE_STATES,
}


def _blank_declaration(**overrides):
    value = {
        "pv": 1,
        "surface": "preview",
        "transform": "display",
        "gamut_compress": "off",
        "lightness_compression_active": False,
        "cache_state": "cold",
        "output": {"color": "sRGB", "bit_depth": 16},
    }
    value.update(overrides)
    return value


FROZEN_PLAN = {
    "arms": {
        "pv1_preview_off": _blank_declaration(),
        "pv1_export_on": _blank_declaration(
            surface="export", transform="output", gamut_compress="on"
        ),
        "pv1_export_off": _blank_declaration(
            surface="export", transform="display", gamut_compress="off"
        ),
        "pv1_preview_on": _blank_declaration(
            transform="output", gamut_compress="on"
        ),
        "aa_warm": _blank_declaration(cache_state="warm"),
        "aa_cold": _blank_declaration(cache_state="cold"),
        "pv2_preview": _blank_declaration(
            pv=2,
            transform="output",
            gamut_compress="on",
            lightness_compression_active=True,
        ),
        "pv2_export": _blank_declaration(
            pv=2,
            surface="export",
            transform="output",
            gamut_compress="on",
            lightness_compression_active=True,
        ),
    },
    "pairs": {
        "pv1_off_on": {
            "left": "pv1_preview_off",
            "right": "pv1_export_on",
            "role": "baseline",
        },
        "pv1_off_off": {
            "left": "pv1_preview_off",
            "right": "pv1_export_off",
            "role": "counterfactual",
        },
        "pv1_on_on": {
            "left": "pv1_preview_on",
            "right": "pv1_export_on",
            "role": "counterfactual",
        },
        "pv1_on_off": {
            "left": "pv1_preview_on",
            "right": "pv1_export_off",
            "role": "counterfactual",
        },
        "warm_cold_aa": {
            "left": "aa_warm",
            "right": "aa_cold",
            "role": "aa",
        },
        "pv2_reference": {
            "left": "pv2_preview",
            "right": "pv2_export",
            "role": "reference",
        },
    },
}


def _status(reasons):
    if any(
        reason.endswith("_mismatch")
        or reason in ("plan_constraint", "aa_nonzero")
        for reason in reasons
    ):
        return "fail"
    if reasons:
        return "unknown"
    return "pass"


def _empty_summary():
    return {
        "baseline_pair": None,
        "baseline_diff_sum": None,
        "aa_diff_sum": None,
        "aa_zero": None,
        "pv2_reference_diff_sum": None,
    }


def _result(reasons, declarations, comparisons, summary):
    return {
        "status": _status(reasons),
        "reasons": tuple(sorted(reasons)),
        "declarations": declarations,
        "comparisons": comparisons,
        "summary": summary,
    }


def _is_int(value):
    return type(value) is int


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
    bit_depth = output["bit_depth"]
    return type(bit_depth) is int and bit_depth in (8, 16)


def _valid_output_strict(output):
    return (
        _valid_output_shape(output)
        and output["color"] == "sRGB"
        and output["bit_depth"] == 16
    )


def _compare_declaration(expected, observed):
    reasons = set()
    if set(expected) - set(DECLARATION_FIELDS):
        reasons.add("expected_unsupported_field")
    for field in SCALAR_DECL_FIELDS:
        expected_value = expected.get(field)
        observed_value = observed.get(field)
        expected_ok = _SCALAR_VALIDATORS[field](expected_value)
        observed_ok = _SCALAR_VALIDATORS[field](observed_value)
        if not expected_ok:
            reasons.add(f"{field}_expected_unknown")
        if not observed_ok:
            reasons.add(f"{field}_observed_unknown")
        if expected_ok and observed_ok and expected_value != observed_value:
            reasons.add(f"{field}_mismatch")
    expected_output = expected.get("output")
    observed_output = observed.get("output")
    expected_ok = _valid_output_shape(expected_output)
    observed_ok = _valid_output_shape(observed_output)
    if not expected_ok:
        reasons.add("output_expected_unknown")
    if not observed_ok:
        reasons.add("output_observed_unknown")
    if expected_ok and observed_ok and expected_output != observed_output:
        reasons.add("output_mismatch")
    return {"status": _status(reasons), "reasons": tuple(sorted(reasons))}


def classify_declaration(expected, observed):
    """Compare independent expected and observed dispatch declarations."""
    if type(expected) is not dict or type(observed) is not dict:
        reasons = []
        if type(expected) is not dict:
            reasons.append("expected_invalid")
        if type(observed) is not dict:
            reasons.append("observed_invalid")
        return {"status": "unknown", "reasons": tuple(sorted(reasons))}
    return _compare_declaration(expected, observed)


def _effective_chunk_rows(height, width, chunk_rows):
    if chunk_rows is not None:
        if not _is_int(chunk_rows) or chunk_rows < 1:
            raise ValueError("invalid_chunk_rows")
        return min(height, chunk_rows)
    rows = max(
        1, min(DEFAULT_CHUNK_ROWS, CHUNK_TARGET_BYTES // max(1, width * 12))
    )
    return min(height, rows)


def _chunk_rows_error(chunk_rows):
    if chunk_rows is None:
        return False
    return not _is_int(chunk_rows) or chunk_rows < 1


def _extract_image(record):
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


def _crop_bounds(image_data, roi):
    x, y, w, h = roi
    ox, oy = image_data["origin"]
    c0 = x - ox
    r0 = y - oy
    height, width = image_data["pixels"].shape[:2]
    if c0 < 0 or r0 < 0 or c0 + w > width or r0 + h > height:
        return None
    return (r0, c0, w, h)


def _roi_stats(left_data, right_data, roi, *, chunk_rows=None, need_diff=False):
    left_bounds = _crop_bounds(left_data, roi)
    right_bounds = _crop_bounds(right_data, roi)
    if left_bounds is None or right_bounds is None:
        raise ValueError("roi_out_of_bounds")
    lr0, lc0, width, height = left_bounds
    rr0, rc0, _, _ = right_bounds
    rows = _effective_chunk_rows(height, width, chunk_rows)
    left_pixels = left_data["pixels"]
    right_pixels = right_data["pixels"]
    diff_out = np.empty((height, width, 3), dtype=np.uint16) if need_diff else None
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
        chunk_max = int(delta.max())
        max_abs = max(max_abs, chunk_max)
        changed += int(np.count_nonzero(np.any(delta, axis=2)))
        if diff_out is not None:
            diff_out[start:stop, :, :] = delta.astype(np.uint16)
    total_pixels = width * height
    stats = {
        "diff_sum": total,
        "changed_pixels": changed,
        "total_pixels": total_pixels,
        "max_abs": max_abs,
        "mean_abs": total / (total_pixels * 3),
    }
    if diff_out is not None:
        stats["diff"] = diff_out
    return stats, (lr0, lc0, rr0, rc0)


def roi_abs_diff(left, right, roi, *, chunk_rows=None):
    """Return exact RGB16 absolute differences for one shared native ROI."""
    left_data, left_error = _extract_image(left)
    if left_error:
        raise ValueError(left_error)
    right_data, right_error = _extract_image(right)
    if right_error:
        raise ValueError(right_error)
    if left_data["native_size"] != right_data["native_size"]:
        raise ValueError("native_size_mismatch")
    rect = _parse_roi(roi)
    if rect is None:
        raise ValueError("invalid_roi")
    stats, (lr0, lc0, rr0, rc0) = _roi_stats(
        left_data, right_data, rect, chunk_rows=chunk_rows, need_diff=True
    )
    w, h = rect[2], rect[3]
    return {
        "crops": {
            "left": {
                "native": rect,
                "rows": (lr0, lr0 + h),
                "cols": (lc0, lc0 + w),
            },
            "right": {
                "native": rect,
                "rows": (rr0, rr0 + h),
                "cols": (rc0, rc0 + w),
            },
        },
        "diff": stats["diff"],
        "diff_sum": stats["diff_sum"],
        "changed_pixels": stats["changed_pixels"],
        "total_pixels": stats["total_pixels"],
        "max_abs": stats["max_abs"],
        "mean_abs": stats["mean_abs"],
    }


def _arm_constraint_ok(declaration):
    if not _valid_output_strict(declaration["output"]):
        return False
    if declaration["pv"] == 1:
        if declaration["lightness_compression_active"] is not False:
            return False
        return declaration["transform"] != "display" or declaration["gamut_compress"] == "off"
    return (
        declaration["transform"] == "output"
        and declaration["gamut_compress"] == "on"
        and declaration["lightness_compression_active"] is True
    )


def _pair_constraint_ok(left, right, role):
    if role == "baseline":
        return (
            left["pv"] == 1
            and right["pv"] == 1
            and left["surface"] == "preview"
            and right["surface"] == "export"
            and left["transform"] == "display"
            and right["transform"] == "output"
            and left["gamut_compress"] == "off"
            and right["gamut_compress"] == "on"
            and left["lightness_compression_active"] is False
            and right["lightness_compression_active"] is False
            and left["cache_state"] == right["cache_state"]
        )
    if role == "counterfactual":
        if not (
            left["pv"] == 1
            and right["pv"] == 1
            and left["surface"] == "preview"
            and right["surface"] == "export"
            and left["lightness_compression_active"] is False
            and right["lightness_compression_active"] is False
            and left["cache_state"] == right["cache_state"]
        ):
            return False
        combination = (
            left["transform"],
            left["gamut_compress"],
            right["transform"],
            right["gamut_compress"],
        )
        return combination in (
            ("display", "off", "display", "off"),
            ("output", "on", "output", "on"),
            ("output", "on", "display", "off"),
        )
    if role == "aa":
        if (
            left["pv"] != 1
            or right["pv"] != 1
            or left["lightness_compression_active"] is not False
            or right["lightness_compression_active"] is not False
        ):
            return False
        if {left["cache_state"], right["cache_state"]} != {"warm", "cold"}:
            return False
        for field in DECLARATION_FIELDS:
            if field == "cache_state":
                continue
            if left[field] != right[field]:
                return False
        return True
    if role == "reference":
        return (
            left["pv"] == 2
            and right["pv"] == 2
            and left["surface"] == "preview"
            and right["surface"] == "export"
            and left["transform"] == "output"
            and right["transform"] == "output"
            and left["gamut_compress"] == "on"
            and right["gamut_compress"] == "on"
            and left["lightness_compression_active"] is True
            and right["lightness_compression_active"] is True
            and left["cache_state"] == right["cache_state"]
        )
    return False


def _validate_plan(plan):
    if type(plan) is not dict or set(plan) != {"arms", "pairs"}:
        return None, {"plan_invalid"}
    arms = plan["arms"]
    pairs = plan["pairs"]
    if type(arms) is not dict or not arms or type(pairs) is not dict or not pairs:
        return None, {"plan_invalid"}
    reasons = set()
    for arm_id, expected in arms.items():
        if type(arm_id) is not str or not arm_id:
            reasons.add("plan_invalid")
            continue
        if type(expected) is not dict:
            reasons.add("plan_invalid")
            continue
        if set(expected) - set(DECLARATION_FIELDS):
            reasons.add("expected_unsupported_field")
        for field in SCALAR_DECL_FIELDS:
            if not _SCALAR_VALIDATORS[field](expected.get(field)):
                reasons.add(f"{field}_expected_unknown")
        if not _valid_output_shape(expected.get("output")):
            reasons.add("output_expected_unknown")
    if any(reason != "expected_unsupported_field" for reason in reasons):
        return None, reasons
    for pair_id, pair in pairs.items():
        if type(pair_id) is not str or not pair_id:
            reasons.add("plan_invalid")
            continue
        if type(pair) is not dict or set(pair) != {"left", "right", "role"}:
            reasons.add("plan_invalid")
            continue
        left_id = pair.get("left")
        right_id = pair.get("right")
        role = pair.get("role")
        if (
            type(left_id) is not str
            or type(right_id) is not str
            or left_id not in arms
            or right_id not in arms
            or role not in ROLES
        ):
            reasons.add("plan_invalid")
    if any(reason != "expected_unsupported_field" for reason in reasons):
        return None, reasons
    baseline_pairs = [
        pair_id for pair_id, pair in pairs.items() if pair["role"] == "baseline"
    ]
    if len(baseline_pairs) != 1:
        reasons.add("plan_invalid")
    referenced_by_reference = set()
    for pair in pairs.values():
        if pair["role"] == "reference":
            referenced_by_reference.add(pair["left"])
            referenced_by_reference.add(pair["right"])
    for arm_id, expected in arms.items():
        if not _arm_constraint_ok(expected):
            reasons.add("plan_constraint")
        if expected["pv"] == 2 and arm_id not in referenced_by_reference:
            reasons.add("plan_constraint")
    for pair in pairs.values():
        left = arms[pair["left"]]
        right = arms[pair["right"]]
        if not _pair_constraint_ok(left, right, pair["role"]):
            reasons.add("plan_constraint")
    if any(reason != "expected_unsupported_field" for reason in reasons):
        return None, reasons
    return {"arms": arms, "pairs": pairs}, reasons


def attribute(records, plan, roi, *, chunk_rows=None):
    """Validate declarations/identity and attribute RGB16 ROI differences."""
    reasons = set()
    if _chunk_rows_error(chunk_rows):
        reasons.add("invalid_chunk_rows")
    plan_data, plan_reasons = _validate_plan(plan)
    reasons.update(plan_reasons)
    if type(records) is not dict:
        reasons.add("invalid_records")
        return _result(reasons, {}, {}, _empty_summary())
    if plan_data is None:
        return _result(reasons, {}, {}, _empty_summary())
    rect = _parse_roi(roi)
    if rect is None:
        reasons.add("invalid_roi")
        return _result(reasons, {}, {}, _empty_summary())

    declarations = {}
    arm_data = {}
    input_ids = set()
    frames = set()
    native_sizes = set()
    complete = not _chunk_rows_error(chunk_rows)
    for arm_id in sorted(plan_data["arms"]):
        expected = plan_data["arms"][arm_id]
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
        observed_declaration = {
            field: record.get(field) for field in SCALAR_DECL_FIELDS
        }
        observed_declaration["output"] = record.get("output")
        declaration = _compare_declaration(expected, observed_declaration)
        declarations[arm_id] = declaration
        reasons.update(declaration["reasons"])
        missing_fields = [
            field for field in REQUIRED_RECORD_FIELDS if field not in record
        ]
        if missing_fields:
            reasons.add("missing_measurement")
            complete = False

        image_data = None
        pixels = record.get("pixels")
        pixels_error = _pixels_error(pixels) if "pixels" in record else None
        if "pixels" in record and pixels_error:
            reasons.add(pixels_error)
            complete = False
        origin = (
            _parse_pair(record.get("native"), 0)
            if "native" in record
            else None
        )
        if "native" in record and origin is None:
            reasons.add("invalid_native_origin")
            complete = False
        native_size = None
        if "native_size" in record:
            native_size = _parse_pair(record.get("native_size"), 1)
            if native_size is None:
                reasons.add("invalid_native_size")
                complete = False
            else:
                native_sizes.add(native_size)
        else:
            reasons.add("native_size_observed_unknown")
            complete = False
        if (
            "pixels" in record
            and pixels_error is None
            and origin is not None
            and native_size is not None
        ):
            height, width = int(pixels.shape[0]), int(pixels.shape[1])
            if (
                origin[0] + width > native_size[0]
                or origin[1] + height > native_size[1]
            ):
                reasons.add("native_out_of_frame")
                complete = False
            else:
                image_data = {
                    "pixels": pixels,
                    "origin": origin,
                    "native_size": native_size,
                }
        input_id = record.get("input_id")
        frame = record.get("frame")
        if "input_id" not in record or not _valid_id(input_id):
            reasons.add("input_id_observed_unknown")
            complete = False
        else:
            input_ids.add(input_id)
        if "frame" not in record or not _valid_id(frame):
            reasons.add("frame_observed_unknown")
            complete = False
        else:
            frames.add(frame)
        if image_data is not None:
            arm_data[arm_id] = image_data

    if len(input_ids) > 1:
        reasons.add("input_id_mismatch")
    if len(frames) > 1:
        reasons.add("frame_mismatch")
    if len(native_sizes) > 1:
        reasons.add("native_size_mismatch")

    for data in arm_data.values():
        if _crop_bounds(data, rect) is None:
            reasons.add("roi_out_of_bounds")
            complete = False

    comparisons = {}
    summary = _empty_summary()
    if complete and all(arm_id in arm_data for arm_id in plan_data["arms"]):
        baseline_ids = [
            pair_id
            for pair_id, pair in plan_data["pairs"].items()
            if pair["role"] == "baseline"
        ]
        baseline_id = baseline_ids[0]
        raw = {}
        for pair_id in sorted(plan_data["pairs"]):
            pair = plan_data["pairs"][pair_id]
            stats = _roi_stats(
                arm_data[pair["left"]],
                arm_data[pair["right"]],
                rect,
                chunk_rows=chunk_rows,
                need_diff=False,
            )[0]
            raw[pair_id] = {
                "left": pair["left"],
                "right": pair["right"],
                "role": pair["role"],
                "diff_sum": stats["diff_sum"],
                "changed_pixels": stats["changed_pixels"],
                "total_pixels": stats["total_pixels"],
                "max_abs": stats["max_abs"],
                "mean_abs": stats["mean_abs"],
                "dtype": "uint16",
            }
        baseline_sum = raw[baseline_id]["diff_sum"]
        summary["baseline_pair"] = baseline_id
        summary["baseline_diff_sum"] = baseline_sum
        if baseline_sum == 0:
            reasons.add("baseline_zero")
        aa_sums = []
        reference_sums = []
        for entry in raw.values():
            role = entry["role"]
            if role == "counterfactual":
                if baseline_sum == 0:
                    entry["eliminated_ratio"] = None
                    entry["residual_ratio"] = None
                else:
                    entry["eliminated_ratio"] = (
                        baseline_sum - entry["diff_sum"]
                    ) / baseline_sum
                    entry["residual_ratio"] = entry["diff_sum"] / baseline_sum
                entry["residual_sum"] = entry["diff_sum"]
                entry["residual_changed_pixels"] = entry["changed_pixels"]
                entry["residual_max_abs"] = entry["max_abs"]
            elif role == "aa":
                aa_sums.append(entry["diff_sum"])
                if entry["diff_sum"] != 0:
                    reasons.add("aa_nonzero")
            elif role == "reference":
                reference_sums.append(entry["diff_sum"])
        if aa_sums:
            summary["aa_diff_sum"] = max(aa_sums)
            summary["aa_zero"] = all(total == 0 for total in aa_sums)
        if reference_sums:
            summary["pv2_reference_diff_sum"] = max(reference_sums)
        comparisons = raw

    return _result(reasons, declarations, comparisons, summary)
