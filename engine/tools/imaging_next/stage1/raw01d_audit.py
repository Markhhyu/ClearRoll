"""CR396-STAGE1 R3: RAW01D budget, admission, threshold and path audit.

Only public numbers and synthetic receipts are evaluated here.  The verifier
keeps the original and R-HEAP full-frame evidence strictly separate, rejects
version/path/identity mismatches and never turns a historical arithmetic fit
into a current-batch permission.  All matching labels are paper checks, not
new real measurements.
"""

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

FORMAT = "cr396-stage1-raw01d-audit-v1"
CURRENT_BASELINE = "19467f20"
RAW01D_BASELINE = "2c060f2"
TOTAL_MIB = Decimal(8188)
IDLE_UPPER_MIB = Decimal(2500)
HOST_LIMIT_PCT = Decimal(78)
DESKTOP_LIMIT_PCT = Decimal(85)
RESERVE_POINTS = Decimal(5)
DRAIN_LIMIT_MIB = Decimal(128)
EXTRA_AGGREGATE_LIMIT_MIB = Decimal(256)
S01_PIXELS = 32947264
S01_NATIVE = (7028, 4688)
S01_PV1_OVER = 10101964
S01_PV2_OVER = 0
S01_PV1_L1 = 33426597952
HEX64 = set("0123456789abcdef")


def _is_num(value):
    return type(value) in (int, float) and math.isfinite(value)


def _decimal(value):
    if type(value) is bool:
        raise ValueError("boolean is not a number")
    if isinstance(value, Decimal):
        result = value
    elif type(value) in (int, float, str):
        try:
            result = Decimal(str(value))
        except Exception as exc:
            raise ValueError("invalid number") from exc
    else:
        raise ValueError("invalid number")
    if not result.is_finite():
        raise ValueError("non-finite number")
    return result


def _sha_ok(value):
    return type(value) is str and len(value) == 64 and set(value) <= HEX64


def _text_ok(value):
    return type(value) is str and 0 < len(value) <= 128 and value.strip() == value


def budget_caps(
    total=TOTAL_MIB,
    idle=IDLE_UPPER_MIB,
    host_pct=HOST_LIMIT_PCT,
    desktop_pct=DESKTOP_LIMIT_PCT,
    reserve_points=RESERVE_POINTS,
):
    """Zero-headroom continuous caps from RAW01D/freeze and conservative integers."""
    host_limit = total * host_pct / Decimal(100)
    desktop_limit = total * desktop_pct / Decimal(100)
    reserve = total * reserve_points / Decimal(100)
    host_cap = host_limit - idle - reserve
    desktop_cap = desktop_limit - idle - reserve
    host_limit_int = int(host_limit.to_integral_value(rounding=ROUND_FLOOR))
    desktop_limit_int = int(desktop_limit.to_integral_value(rounding=ROUND_FLOOR))
    reserve_int = int(reserve.to_integral_value(rounding=ROUND_CEILING))

    def fmt(value):
        return format(value, ".2f")

    return {
        "total_mib": str(total),
        "idle_upper_mib": str(idle),
        "host_limit_mib": fmt(host_limit),
        "desktop_limit_mib": fmt(desktop_limit),
        "reserve_mib": fmt(reserve),
        "host_cap_mib": fmt(host_cap),
        "desktop_cap_mib": fmt(desktop_cap),
        "host_cap_float": float(host_cap),
        "desktop_cap_float": float(desktop_cap),
        "conservative_integer": {
            "host_limit_mib": host_limit_int,
            "desktop_limit_mib": desktop_limit_int,
            "reserve_mib": reserve_int,
            "host_cap_mib": host_limit_int - int(idle) - reserve_int,
            "desktop_cap_mib": desktop_limit_int - int(idle) - reserve_int,
        },
        "headroom_rule": "strict admission requires remaining headroom > 0",
    }


def admit_increment(mode, increment_mib, *, strict_conservative=False):
    """Strict budget check: equal-to-cap means zero headroom and is rejected."""
    if mode not in ("host", "desktop"):
        raise ValueError("mode must be host or desktop")
    caps = budget_caps()
    try:
        inc = _decimal(increment_mib)
    except ValueError:
        return {
            "mode": mode,
            "increment_mib": str(increment_mib),
            "admitted": False,
            "admitted_continuous": False,
            "admitted_conservative": False,
            "reason": "increment_invalid",
        }
    if inc <= 0:
        return {
            "mode": mode,
            "increment_mib": str(inc),
            "admitted": False,
            "admitted_continuous": False,
            "admitted_conservative": False,
            "reason": "increment_invalid",
        }
    continuous_cap = Decimal(
        caps["host_cap_mib"] if mode == "host" else caps["desktop_cap_mib"]
    )
    conservative_cap = Decimal(
        caps["conservative_integer"][
            "host_cap_mib" if mode == "host" else "desktop_cap_mib"
        ]
    )
    continuous = inc < continuous_cap
    conservative = inc < conservative_cap
    continuous_reason = (
        None
        if continuous
        else ("budget_no_headroom" if inc == continuous_cap else "increment_over_cap")
    )
    conservative_reason = (
        None
        if conservative
        else ("budget_no_headroom" if inc == conservative_cap else "increment_over_cap")
    )
    admitted = bool(conservative if strict_conservative else continuous)
    reason = conservative_reason if strict_conservative else continuous_reason
    return {
        "mode": mode,
        "increment_mib": str(inc),
        "continuous_cap_mib": str(continuous_cap),
        "conservative_cap_mib": str(conservative_cap),
        "admitted_continuous": bool(continuous),
        "admitted_conservative": bool(conservative),
        "admitted": admitted,
        "reason": reason,
    }


def drain_decision(increment_mib):
    try:
        inc = _decimal(increment_mib)
    except ValueError:
        return {
            "increment_mib": str(increment_mib),
            "accepted": False,
            "reason": "increment_invalid",
        }
    if inc < 0:
        return {
            "increment_mib": str(inc),
            "accepted": False,
            "reason": "increment_invalid",
        }
    ok = inc <= DRAIN_LIMIT_MIB
    return {
        "increment_mib": str(inc),
        "limit_mib": str(DRAIN_LIMIT_MIB),
        "accepted": bool(ok),
        "reason": None if ok else "drain_over_limit",
    }


def budget_claims():
    caps = budget_caps()
    original = {}
    for mode, pv, inc in (
        ("host", 1, 3900),
        ("host", 2, 4100),
        ("desktop", 1, 5000),
        ("desktop", 2, 5200),
    ):
        original[f"{mode}_pv{pv}"] = {
            "increment_mib": inc,
            "admission": admit_increment(mode, inc, strict_conservative=True),
        }
    r_heap = {}
    for mode, inc in (("host", 2560), ("desktop", 3520)):
        result = admit_increment(mode, inc, strict_conservative=True)
        r_heap[mode] = {
            "increment_mib": inc,
            "arithmetic_admitted": result["admitted"],
            "historical_arithmetic_only": True,
            "current_batch_permitted": False,
            "reason": "rheap_historical_arithmetic_only",
        }
    wrong_margin = (
        (TOTAL_MIB - IDLE_UPPER_MIB) * (Decimal(100) - RESERVE_POINTS) / Decimal(100)
    )
    return {
        "format": FORMAT,
        "caps": caps,
        "original_estimates": original,
        "r_heap_caps": r_heap,
        "wrong_margin_formula": {
            "value_mib": format(wrong_margin, ".2f"),
            "would_admit_desktop_pv1": Decimal(5000) <= wrong_margin,
            "reason": "margin_must_be_5_points_of_total_not_of_remaining",
        },
        "boundaries": {
            "continuous_host_3477_23": admit_increment("host", "3477.23")[
                "admitted_continuous"
            ],
            "continuous_host_3477_24": admit_increment("host", "3477.24")[
                "admitted_continuous"
            ],
            "continuous_host_3477_25": admit_increment("host", "3477.25")[
                "admitted_continuous"
            ],
            "continuous_desktop_4050_39": admit_increment("desktop", "4050.39")[
                "admitted_continuous"
            ],
            "continuous_desktop_4050_40": admit_increment("desktop", "4050.40")[
                "admitted_continuous"
            ],
            "continuous_desktop_4050_41": admit_increment("desktop", "4050.41")[
                "admitted_continuous"
            ],
            "strict_host_3475": admit_increment("host", 3475, strict_conservative=True)[
                "admitted"
            ],
            "strict_host_3476": admit_increment("host", 3476, strict_conservative=True)[
                "admitted"
            ],
            "strict_host_3476_01": admit_increment(
                "host", "3476.01", strict_conservative=True
            )["admitted"],
            "strict_desktop_4048": admit_increment(
                "desktop", 4048, strict_conservative=True
            )["admitted"],
            "strict_desktop_4049": admit_increment(
                "desktop", 4049, strict_conservative=True
            )["admitted"],
            "strict_desktop_4049_01": admit_increment(
                "desktop", "4049.01", strict_conservative=True
            )["admitted"],
        },
        "drain_boundaries": {
            "plus_128": drain_decision(128),
            "plus_129": drain_decision(129),
        },
    }


def over_line(bit_depth, diff):
    if type(bit_depth) is not int or bit_depth not in (16, 8):
        raise ValueError("bit_depth must be 16 or 8")
    if type(diff) is bool or not _is_num(diff) or diff < 0:
        raise ValueError("diff must be a non-negative finite number")
    threshold = 514 if bit_depth == 16 else 2
    return bool(diff >= threshold)


def _over(value, limit):
    return _decimal(value) > _decimal(limit)


def proofing_quantize(u16):
    if type(u16) is not int or u16 < 0 or u16 > 65535:
        raise ValueError("u16 must be an integer in 0..65535")
    return (u16 + 128) // 257


def threshold_controls():
    return {
        "format": FORMAT,
        "threshold_16": {"513": over_line(16, 513), "514": over_line(16, 514)},
        "threshold_8": {"1": over_line(8, 1), "2": over_line(8, 2)},
        "proofing_quantize": {
            str(value): proofing_quantize(value)
            for value in (0, 128, 129, 385, 386, 65535)
        },
        "over_line_rule": "sample-level; an image pixel is over line if any channel sample is over line",
    }


def validate_path(record, *, current_baseline=CURRENT_BASELINE, historical_only=False):
    """Validate one receipt's path/version/identity fields; return explicit reasons."""
    reasons = []
    if type(record) is not dict:
        raise ValueError("record must be a dict")
    baseline = record.get("baseline_commit")
    if baseline not in (CURRENT_BASELINE, RAW01D_BASELINE):
        reasons.append("version_path_mismatch")
    if baseline == RAW01D_BASELINE and not historical_only:
        reasons.append("historical_receipt_not_current_permission")
    if baseline != current_baseline and not historical_only:
        reasons.append("version_path_mismatch")
    pv = record.get("pv")
    demosaic = record.get("demosaic")
    if type(pv) is not int or pv not in (1, 2):
        reasons.append("pv_invalid")
    elif (pv == 1 and demosaic != "Malvar") or (pv == 2 and demosaic != "RCD"):
        reasons.append("pv_demosaic_mismatch")
    if record.get("half_size") is not False:
        reasons.append("not_full_frame")
    if record.get("frame_kind") != "full":
        reasons.append("not_full_frame")
    if record.get("raw_mode") != "compatible16":
        reasons.append("raw_mode_path_mismatch")
    if record.get("lens_correction") is not False:
        reasons.append("lens_path_mismatch")
    if record.get("camera_profile_requested") is not False:
        reasons.append("profile_path_mismatch")
    if record.get("camera_ssf_profile") != "off":
        reasons.append("camera_ssf_path_mismatch")
    if record.get("heap") == "original" and record.get("increment_mib") in (2560, 3520):
        reasons.append("rheap_numbers_for_original")
    if record.get("heap") == "r_heap" and record.get("increment_mib") in (
        3900,
        4100,
        5000,
        5200,
    ):
        reasons.append("original_numbers_for_rheap")
    fixed = {
        "stock": "50D",
        "paper": "2383",
        "seed": 211,
        "auto_exposure": False,
        "grain": False,
        "glow": False,
        "haze": False,
    }
    for key, expected in fixed.items():
        value = record.get(key)
        if expected is False:
            ok = value is False
        elif key == "seed":
            ok = type(value) is int and value == expected
        else:
            ok = value == expected
        if not ok:
            reasons.append("recipe_mismatch")
            break
    output = record.get("output")
    if (
        type(output) is not dict
        or set(output) != {"color", "bit_depth"}
        or output.get("color") != "sRGB"
        or type(output.get("bit_depth")) is not int
        or output.get("bit_depth") != 16
    ):
        reasons.append("output_mismatch")
    heap = record.get("heap")
    if heap not in ("original", "r_heap"):
        reasons.append("heap_invalid")
    native = record.get("native_size")
    if (
        type(native) not in (list, tuple)
        or len(native) != 2
        or any(type(v) is not int for v in native)
        or tuple(native) != S01_NATIVE
    ):
        reasons.append("native_size_mismatch")
    pixels = record.get("pixels")
    if type(pixels) is not int or pixels != S01_PIXELS:
        reasons.append("native_size_mismatch")
    if not _text_ok(record.get("session_id")) or not _text_ok(record.get("frame_id")):
        reasons.append("session_frame_missing")
    if not _text_ok(record.get("source_id")):
        reasons.append("source_identity_mismatch")
    if not _sha_ok(record.get("source_sha256")):
        reasons.append("source_identity_mismatch")
    generation = record.get("generation")
    if type(generation) is not int or generation < 1:
        reasons.append("generation_mismatch")
    orientation = record.get("orientation")
    if type(orientation) is not int or orientation not in (1, 3, 6, 8):
        reasons.append("orientation_mismatch")
    if not _sha_ok(record.get("icc_sha256")):
        reasons.append("icc_mismatch")
    if not _sha_ok(record.get("recipe_sha256")):
        reasons.append("recipe_mismatch")
    if record.get("partial_file") is not False:
        reasons.append("partial_file_not_allowed")
    export_kind = record.get("export_kind")
    bit_depth = record.get("bit_depth")
    expected_depth = {"preview16": 16, "proofing8": 8, "tiff16": 16, "tiff8": 8}
    if export_kind not in expected_depth:
        reasons.append("export_path_mismatch")
    elif type(bit_depth) is not int or bit_depth != expected_depth[export_kind]:
        reasons.append("bit_depth_path_mismatch")
    compression = record.get("tiff_compression")
    if export_kind == "tiff16":
        if compression != "uncompressed":
            reasons.append("tiff_compression_mismatch")
    elif compression is not None:
        reasons.append("tiff_compression_mismatch")
    return {
        "valid": not reasons,
        "reasons": tuple(sorted(set(reasons))),
        "baseline_commit": baseline,
        "heap": heap,
        "pv": pv,
        "demosaic": demosaic,
    }


def base_record(**overrides):
    record = {
        "baseline_commit": CURRENT_BASELINE,
        "pv": 2,
        "demosaic": "RCD",
        "half_size": False,
        "frame_kind": "full",
        "raw_mode": "compatible16",
        "lens_correction": False,
        "camera_profile_requested": False,
        "camera_ssf_profile": "off",
        "stock": "50D",
        "paper": "2383",
        "seed": 211,
        "auto_exposure": False,
        "grain": False,
        "glow": False,
        "haze": False,
        "output": {"color": "sRGB", "bit_depth": 16},
        "heap": "original",
        "native_size": list(S01_NATIVE),
        "pixels": S01_PIXELS,
        "session_id": "SES-01",
        "frame_id": "F01",
        "source_id": "SRC-01",
        "source_sha256": "1" * 64,
        "generation": 1,
        "orientation": 1,
        "icc_sha256": "2" * 64,
        "recipe_sha256": "3" * 64,
        "partial_file": False,
        "export_kind": "preview16",
        "bit_depth": 16,
        "tiff_compression": None,
    }
    record.update(overrides)
    return record


def admit_record(record, mode):
    """Audit one admission record: identity, strict headroom and heap separation."""
    reasons = set()
    historical_only = record.get("historical_only") is True
    path = validate_path(record, historical_only=historical_only)
    reasons.update(path["reasons"])
    heap = record.get("heap")
    increment = record.get("increment_mib")
    decision = None
    if increment is None:
        reasons.add("increment_missing")
    else:
        try:
            parsed = _decimal(increment)
            if parsed <= 0:
                reasons.add("increment_invalid")
            else:
                decision = admit_increment(mode, increment, strict_conservative=True)
                if heap == "original" and decision["admitted"]:
                    reasons.add("original_estimate_must_not_admit")
                if heap == "original" and not decision["admitted"]:
                    reasons.add("original_increment_over_cap")
        except ValueError:
            reasons.add("increment_invalid")
    if heap == "original" and increment in (2560, 3520):
        reasons.add("rheap_numbers_for_original")
    if heap == "r_heap" and increment in (3900, 4100, 5000, 5200):
        reasons.add("original_numbers_for_rheap")
    if heap == "r_heap":
        reasons.add("rheap_historical_arithmetic_only")
    if historical_only or record.get("baseline_commit") != CURRENT_BASELINE:
        reasons.add("historical_receipt_not_current_permission")
    return {
        "valid": not reasons,
        "reasons": tuple(sorted(reasons)),
        "heap": heap,
        "increment_mib": increment,
        "decision": decision,
        "current_batch_permitted": False,
    }


def compare_pair(left, right):
    """Validate a same-session pair; bind direction, bit depths and identity."""
    reasons = []
    lv = validate_path(left)
    rv = validate_path(right)
    if not lv["valid"]:
        reasons.extend(lv["reasons"])
    if not rv["valid"]:
        reasons.extend(rv["reasons"])
    for field, code in (
        ("baseline_commit", "version_path_mismatch"),
        ("heap", "heap_mismatch"),
        ("pv", "pv_mismatch"),
        ("demosaic", "pv_mismatch"),
        ("session_id", "different_session_frame"),
        ("frame_id", "different_session_frame"),
        ("source_id", "source_identity_mismatch"),
        ("source_sha256", "source_identity_mismatch"),
        ("generation", "generation_mismatch"),
        ("orientation", "orientation_mismatch"),
        ("icc_sha256", "icc_mismatch"),
        ("recipe_sha256", "recipe_mismatch"),
        ("native_size", "native_size_mismatch"),
    ):
        if left.get(field) != right.get(field):
            reasons.append(code)
    if reasons:
        return {"valid": False, "reasons": tuple(sorted(set(reasons)))}
    kinds = {left.get("export_kind"), right.get("export_kind")}
    left_depth = left.get("bit_depth")
    right_depth = right.get("bit_depth")
    if kinds == {"tiff16"}:
        return {
            "valid": True,
            "reasons": (),
            "mode": "16bit_same",
            "left_bit_depth": 16,
            "right_bit_depth": 16,
            "u16_side": None,
        }
    if kinds == {"preview16", "tiff16"}:
        return {
            "valid": True,
            "reasons": (),
            "mode": "16bit",
            "left_bit_depth": left_depth,
            "right_bit_depth": right_depth,
            "u16_side": None,
        }
    if kinds == {"proofing8", "tiff16"}:
        u16_side = "left" if left.get("export_kind") == "tiff16" else "right"
        return {
            "valid": True,
            "reasons": (),
            "mode": "proofing8_quantized",
            "left_bit_depth": left_depth,
            "right_bit_depth": right_depth,
            "u16_side": u16_side,
            "quantization": "(u16 + 128) // 257",
        }
    return {"valid": False, "reasons": ("export_path_mismatch",)}


def _validate_samples(values, bit_depth):
    if type(values) not in (list, tuple) or not values:
        raise ValueError("empty_samples")
    high = 65535 if bit_depth == 16 else 255
    for value in values:
        if type(value) is not int or value < 0 or value > high:
            raise ValueError("invalid_sample_value")
    return values


def compare_pixels(left_values, right_values, *, pair):
    """Compare samples following the pair's left/right direction and bit depths."""
    if type(pair) is not dict or pair.get("valid") is not True:
        raise ValueError("invalid_pair")
    mode = pair.get("mode")
    left_depth = pair.get("left_bit_depth")
    right_depth = pair.get("right_bit_depth")
    side = pair.get("u16_side")
    if mode in ("16bit", "16bit_same"):
        if left_depth != 16 or right_depth != 16 or side is not None:
            raise ValueError("invalid_pair")
    elif mode == "proofing8_quantized":
        if not (
            (left_depth == 8 and right_depth == 16 and side == "right")
            or (left_depth == 16 and right_depth == 8 and side == "left")
        ):
            raise ValueError("invalid_pair")
    else:
        raise ValueError("invalid_mode")
    if type(left_values) not in (list, tuple) or type(right_values) not in (
        list,
        tuple,
    ):
        raise ValueError("invalid_samples")
    if len(left_values) != len(right_values):
        raise ValueError("length_mismatch")
    _validate_samples(left_values, left_depth)
    _validate_samples(right_values, right_depth)
    if mode in ("16bit", "16bit_same"):
        diffs = [abs(a - b) for a, b in zip(left_values, right_values)]
        bit_depth = 16
    else:
        if side == "left":
            diffs = [
                abs(proofing_quantize(a) - b) for a, b in zip(left_values, right_values)
            ]
        else:
            diffs = [
                abs(a - proofing_quantize(b)) for a, b in zip(left_values, right_values)
            ]
        bit_depth = 8
    return {
        "mode": mode,
        "u16_side": pair.get("u16_side"),
        "total_samples": len(diffs),
        "over_line_samples": sum(1 for d in diffs if over_line(bit_depth, d)),
        "max_abs": max(diffs) if diffs else 0,
        "over_line_rule": "sample-level; image pixel is over line if any channel sample is over line",
    }


def s01_public_summary():
    """Recompute the public S01 summary and its version/heap controls."""
    total = S01_PIXELS
    native_w, native_h = S01_NATIVE
    pv1_mae_reported = 1.315887
    pv1_mae_recomputed = S01_PV1_L1 / (3 * total * 257)
    return {
        "format": FORMAT,
        "native_size": [native_w, native_h],
        "pixel_product": native_w * native_h,
        "pixel_count_matches": native_w * native_h == total,
        "pv1_over_pixels": S01_PV1_OVER,
        "pv1_over_fraction": S01_PV1_OVER / total,
        "pv1_over_line": S01_PV1_OVER > 0,
        "pv2_over_pixels": S01_PV2_OVER,
        "pv2_zero_diff": S01_PV2_OVER == 0,
        "host_pv1_original": {
            "l1": S01_PV1_L1,
            "mae_reported_8bit": pv1_mae_reported,
            "mae_recomputed_8bit": pv1_mae_recomputed,
            "mae_recomputed_matches_reported": abs(
                pv1_mae_recomputed - pv1_mae_reported
            )
            < 1e-6,
            "over_line_pixels": S01_PV1_OVER,
            "over_line_fraction": S01_PV1_OVER / total,
            "max_abs_16bit": 16597,
            "same_off_on_zero": True,
            "recovery_same_side_zero": True,
            "recovery_preview_vs_tiff16_l1": S01_PV1_L1,
            "recovery_preview_vs_tiff16_over_line_pixels": S01_PV1_OVER,
            "note": "recovery returns to the original same-side state; preview vs TIFF16 still differs",
        },
        "host_pv2_original": {
            "l1": 0,
            "over_line_pixels": S01_PV2_OVER,
            "zero_diff": True,
            "recovery_same_side_zero": True,
            "recovery_preview_vs_tiff16_l1": 0,
        },
        "desktop_preview_tiff16": {
            "pv1_normal_mae_8bit": 1.312663,
            "pv1_normal_over_fraction": 0.323190,
            "pv1_proofing_mae_8bit": 0.0,
            "pv2_normal_mae_8bit": 0.0,
            "pv2_proofing_mae_8bit": 0.0,
            "proofing_quantization": "(u16 + 128) // 257",
            "same_version_required": True,
            "recovery_required": True,
        },
        "threshold_controls": threshold_controls(),
        "heap_separation": {
            "historical_full_frame_heap": "r_heap",
            "original_admitted": False,
            "r_heap_current_batch_permitted": False,
            "reason": "original_has_no_full_frame_admission_and_rheap_is_not_current_permission",
        },
        "stop_s02": {
            "pv1_drain_increment_mib": 1064,
            "drain_limit_mib": 128,
            "drain_over": _over(1064, 128),
            "batch_sealed": True,
            "resume_allowed": False,
        },
        "stop_s01_pv2_extra": {
            "extra_aggregate_mib": 349,
            "extra_aggregate_limit_mib": 256,
            "extra_over": _over(349, 256),
            "batch_sealed": True,
            "resume_allowed": False,
            "note": "separate S01 PV2 extra aggregate, not S02 drain",
        },
        "version_gap": {
            "raw01d_baseline": RAW01D_BASELINE,
            "current_baseline": CURRENT_BASELINE,
            "historical_receipts_are_not_current_permission": True,
        },
    }


def path_counterexamples():
    """Named synthetic R3 path/version/identity negative controls."""
    cases = {}
    cases["pv1_declared_rcd"] = base_record(pv=1, demosaic="RCD")
    cases["pv2_declared_malvar"] = base_record(pv=2, demosaic="Malvar")
    cases["pv_bool_true"] = base_record(pv=True, demosaic="Malvar")
    cases["original_claims_rheap_numbers"] = base_record(
        heap="original", increment_mib=2560
    )
    cases["rheap_claims_original"] = base_record(heap="r_heap", increment_mib=3900)
    cases["half_frame"] = base_record(half_size=True, frame_kind="half")
    cases["fit_frame"] = base_record(frame_kind="fit")
    cases["raw_mode_headroom"] = base_record(raw_mode="headroom")
    cases["lens_on"] = base_record(lens_correction=True)
    cases["profile_on"] = base_record(camera_profile_requested=True)
    cases["camera_ssf_auto"] = base_record(camera_ssf_profile="auto")
    cases["wrong_stock"] = base_record(stock="Portra 400")
    cases["wrong_seed"] = base_record(seed=212)
    cases["seed_bool"] = base_record(seed=True)
    cases["grain_on"] = base_record(grain=True)
    cases["output_p3"] = base_record(output={"color": "Display P3", "bit_depth": 16})
    cases["native_wrong"] = base_record(native_size=[7008, 4672], pixels=32741376)
    cases["baseline_main_claimed_current"] = base_record(baseline_commit="824f5f5e")
    cases["historical_receipt_claimed_current"] = base_record(
        baseline_commit=RAW01D_BASELINE, historical_only=False
    )
    cases["tiff16_claims_8bit"] = base_record(export_kind="tiff16", bit_depth=8)
    cases["preview16_claims_8bit"] = base_record(export_kind="preview16", bit_depth=8)
    cases["tiff8_claims_16bit"] = base_record(export_kind="tiff8", bit_depth=16)
    cases["missing_session"] = base_record(session_id="")
    cases["missing_icc"] = base_record(icc_sha256="")
    cases["missing_recipe"] = base_record(recipe_sha256="")
    cases["missing_source"] = base_record(source_id="")
    cases["missing_source_sha"] = base_record(source_sha256="")
    cases["generation_zero"] = base_record(generation=0)
    cases["orientation_invalid"] = base_record(orientation=2)
    cases["tiff_compressed"] = base_record(
        export_kind="tiff16", bit_depth=16, tiff_compression="deflate"
    )
    cases["tiff_compression_missing"] = base_record(
        export_kind="tiff16", bit_depth=16, tiff_compression=None
    )
    cases["partial_file"] = base_record(partial_file=True)
    return cases


def pair_counterexamples():
    """Named synthetic R3 comparison negative controls."""
    base = base_record()
    tiff16 = base_record(
        export_kind="tiff16", bit_depth=16, tiff_compression="uncompressed"
    )
    proofing = base_record(export_kind="proofing8", bit_depth=8)
    cases = {
        "pv_mismatch": (base, base_record(pv=1, demosaic="Malvar")),
        "heap_mismatch": (base, base_record(heap="r_heap")),
        "different_session": (base, base_record(session_id="SES-02")),
        "different_frame": (base, base_record(frame_id="F02")),
        "different_source": (base, base_record(source_id="SRC-02")),
        "different_source_sha": (base, base_record(source_sha256="4" * 64)),
        "different_generation": (base, base_record(generation=2)),
        "different_orientation": (base, base_record(orientation=6)),
        "icc_mismatch": (base, base_record(icc_sha256="5" * 64)),
        "recipe_mismatch": (base, base_record(recipe_sha256="6" * 64)),
        "preview_vs_proofing": (base, proofing),
        "tiff16_vs_tiff8": (tiff16, base_record(export_kind="tiff8", bit_depth=8)),
        "proofing_vs_tiff8": (proofing, base_record(export_kind="tiff8", bit_depth=8)),
        "half_vs_full": (base, base_record(half_size=True, frame_kind="half")),
    }
    return cases
