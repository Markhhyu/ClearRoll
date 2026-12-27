"""CR396-STAGE1 R3: RAW01D budget, admission, threshold and path audit.

Only public numbers and synthetic receipts are evaluated here.  The verifier
keeps the original and R-HEAP full-frame evidence strictly separate, rejects
version/path mismatches and never turns a historical arithmetic fit into a
current-batch permission.
"""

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


def budget_caps(
    total=TOTAL_MIB,
    idle=IDLE_UPPER_MIB,
    host_pct=HOST_LIMIT_PCT,
    desktop_pct=DESKTOP_LIMIT_PCT,
    reserve_points=RESERVE_POINTS,
):
    """Exact continuous caps from RAW01D/freeze plus conservative integer accounting."""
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
    }


def admit_increment(mode, increment_mib, *, strict_conservative=False):
    if mode not in ("host", "desktop"):
        raise ValueError("mode must be host or desktop")
    caps = budget_caps()
    inc = Decimal(str(increment_mib))
    continuous_cap = Decimal(
        caps["host_cap_mib"] if mode == "host" else caps["desktop_cap_mib"]
    )
    conservative_cap = Decimal(
        caps["conservative_integer"][
            "host_cap_mib" if mode == "host" else "desktop_cap_mib"
        ]
    )
    continuous = inc <= continuous_cap
    conservative = inc <= conservative_cap
    admitted = bool(conservative if strict_conservative else continuous)
    return {
        "mode": mode,
        "increment_mib": str(inc),
        "continuous_cap_mib": str(continuous_cap),
        "conservative_cap_mib": str(conservative_cap),
        "admitted_continuous": bool(continuous),
        "admitted_conservative": bool(conservative),
        "admitted": admitted,
        "reason": None if admitted else "increment_over_cap",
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
            "host_3477_24": admit_increment("host", "3477.24")["admitted_continuous"],
            "host_3477_25": admit_increment("host", "3477.25")["admitted_continuous"],
            "desktop_4050_40": admit_increment("desktop", "4050.40")[
                "admitted_continuous"
            ],
            "desktop_4050_41": admit_increment("desktop", "4050.41")[
                "admitted_continuous"
            ],
            "conservative_host_3476": admit_increment(
                "host", 3476, strict_conservative=True
            )["admitted"],
            "conservative_host_3476_01": admit_increment(
                "host", "3476.01", strict_conservative=True
            )["admitted"],
        },
        "drain_boundaries": {
            "plus_128": drain_decision(128),
            "plus_129": drain_decision(129),
        },
    }


def drain_decision(increment_mib):
    inc = Decimal(str(increment_mib))
    ok = inc <= DRAIN_LIMIT_MIB
    return {
        "increment_mib": str(inc),
        "limit_mib": str(DRAIN_LIMIT_MIB),
        "accepted": bool(ok),
        "reason": None if ok else "drain_over_limit",
    }


def over_line(bit_depth, diff):
    if type(bit_depth) is not int or bit_depth not in (16, 8):
        raise ValueError("bit_depth must be 16 or 8")
    if type(diff) is bool or not isinstance(diff, (int, float)) or diff < 0:
        raise ValueError("diff must be a non-negative number")
    threshold = 514 if bit_depth == 16 else 2
    return bool(diff >= threshold)


def proofing_quantize(u16):
    if type(u16) is not int or u16 < 0 or u16 > 65535:
        raise ValueError("u16 must be an integer in 0..65535")
    return (u16 + 128) // 257


def _over(value, limit):
    return Decimal(str(value)) > Decimal(str(limit))


def threshold_controls():
    return {
        "format": FORMAT,
        "threshold_16": {
            "513": over_line(16, 513),
            "514": over_line(16, 514),
        },
        "threshold_8": {
            "1": over_line(8, 1),
            "2": over_line(8, 2),
        },
        "proofing_quantize": {
            str(value): proofing_quantize(value)
            for value in (0, 128, 129, 385, 386, 65535)
        },
        "bit_depth_mismatch_rejected": True,
    }


def validate_path(record, *, current_baseline=CURRENT_BASELINE, historical_only=False):
    """Validate one receipt's path/version identity; return explicit reasons."""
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
    if pv not in (1, 2):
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
        if record.get(key) != expected:
            reasons.append("recipe_mismatch")
            break
    output = record.get("output")
    if output != {"color": "sRGB", "bit_depth": 16}:
        reasons.append("output_mismatch")
    heap = record.get("heap")
    if heap not in ("original", "r_heap"):
        reasons.append("heap_invalid")
    native = record.get("native_size")
    if native != S01_NATIVE and native != [S01_NATIVE[0], S01_NATIVE[1]]:
        reasons.append("native_size_mismatch")
    if record.get("pixels") != S01_PIXELS:
        reasons.append("native_size_mismatch")
    if not record.get("session_id") or not record.get("frame_id"):
        reasons.append("session_frame_missing")
    if not record.get("icc_sha256"):
        reasons.append("icc_mismatch")
    if not record.get("recipe_sha256"):
        reasons.append("recipe_mismatch")
    export_kind = record.get("export_kind")
    bit_depth = record.get("bit_depth")
    if export_kind == "tiff16" and bit_depth != 16:
        reasons.append("bit_depth_path_mismatch")
    elif export_kind in ("preview16", "proofing8", "tiff8"):
        expected_depth = 16 if export_kind == "preview16" else 8
        if bit_depth != expected_depth:
            reasons.append("bit_depth_path_mismatch")
    elif export_kind not in ("preview16", "proofing8", "tiff16", "tiff8"):
        reasons.append("export_path_mismatch")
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
        "icc_sha256": "i" * 64,
        "recipe_sha256": "r" * 64,
        "export_kind": "preview16",
        "bit_depth": 16,
    }
    record.update(overrides)
    return record


def admit_record(record, mode):
    """Audit one admission record: heap identity, cap and current permission."""
    reasons = set()
    historical_only = record.get("historical_only") is True
    path = validate_path(record, historical_only=historical_only)
    reasons.update(path["reasons"])
    heap = record.get("heap")
    increment = record.get("increment_mib")
    if heap == "original" and increment in (2560, 3520):
        reasons.add("rheap_numbers_for_original")
    if heap == "r_heap" and increment in (3900, 4100, 5000, 5200):
        reasons.add("original_numbers_for_rheap")
    decision = None
    if increment is not None:
        decision = admit_increment(mode, increment, strict_conservative=True)
        if heap == "original" and not decision["admitted"]:
            reasons.add("original_increment_over_cap")
        if heap == "original" and decision["admitted"]:
            # The frozen estimates all exceed the cap; any admitted original
            # number must have been produced by a wrong formula or heap swap.
            reasons.add("original_estimate_must_not_admit")
    current_permitted = False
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
        "current_batch_permitted": current_permitted,
    }


def compare_pair(left, right):
    """Validate a same-session comparison pair and its threshold path."""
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
        ("icc_sha256", "icc_mismatch"),
        ("recipe_sha256", "recipe_mismatch"),
        ("native_size", "native_size_mismatch"),
    ):
        if left.get(field) != right.get(field):
            reasons.append(code)
    if reasons:
        return {"valid": False, "reasons": tuple(sorted(set(reasons)))}
    kinds = {left.get("export_kind"), right.get("export_kind")}
    if kinds == {"preview16", "tiff16"}:
        mode = "16bit"
        left_depth, right_depth = 16, 16
    elif kinds == {"proofing8", "tiff16"}:
        mode = "proofing8_quantized"
        left_depth, right_depth = 8, 16
    elif kinds == {"tiff16"}:
        mode = "16bit_same"
        left_depth, right_depth = 16, 16
    else:
        return {"valid": False, "reasons": ("export_path_mismatch",)}
    return {
        "valid": True,
        "reasons": (),
        "mode": mode,
        "left_bit_depth": left_depth,
        "right_bit_depth": right_depth,
        "u16_side": ("left" if left.get("export_kind") == "tiff16" else "right")
        if mode == "proofing8_quantized"
        else None,
    }


def compare_pixels(left_values, right_values, *, mode):
    """Compare synthetic pixel lists under the frozen path's threshold rules."""
    if len(left_values) != len(right_values):
        raise ValueError("length mismatch")
    if mode == "16bit":
        diffs = [abs(int(a) - int(b)) for a, b in zip(left_values, right_values)]
        return {
            "mode": mode,
            "over_line": sum(1 for d in diffs if over_line(16, d)),
            "max_abs": max(diffs) if diffs else 0,
            "total": len(diffs),
        }
    if mode == "proofing8_quantized":
        diffs = [
            abs(proofing_quantize(int(a)) - int(b))
            for a, b in zip(left_values, right_values)
        ]
        return {
            "mode": mode,
            "over_line": sum(1 for d in diffs if over_line(8, d)),
            "max_abs": max(diffs) if diffs else 0,
            "total": len(diffs),
        }
    raise ValueError("unknown comparison mode")


def s01_public_summary():
    """Recompute the public S01 summary and its version/heap controls."""
    total = S01_PIXELS
    native_w, native_h = S01_NATIVE
    pv1_l1 = 33426597952
    pv1_mae_reported = 1.315887
    pv1_mae_recomputed = pv1_l1 / (3 * total * 257)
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
            "l1": pv1_l1,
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
            "recovery_zero": True,
        },
        "host_pv2_original": {
            "l1": 0,
            "over_line_pixels": S01_PV2_OVER,
            "zero_diff": True,
            "recovery_zero": True,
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
            "extra_aggregate_mib": 349,
            "extra_aggregate_limit_mib": 256,
            "extra_over": _over(349, 256),
            "batch_sealed": True,
            "resume_allowed": False,
        },
        "version_gap": {
            "raw01d_baseline": RAW01D_BASELINE,
            "current_baseline": CURRENT_BASELINE,
            "historical_receipts_are_not_current_permission": True,
        },
    }


def path_counterexamples():
    """Named synthetic R3 path/version negative controls, each expected to reject."""
    cases = {}
    cases["pv1_declared_rcd"] = base_record(pv=1, demosaic="RCD")
    cases["pv2_declared_malvar"] = base_record(pv=2, demosaic="Malvar")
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
    return cases


def pair_counterexamples():
    """Named synthetic R3 comparison negative controls."""
    base = base_record()
    tiff16 = base_record(export_kind="tiff16", bit_depth=16)
    proofing = base_record(export_kind="proofing8", bit_depth=8)
    cases = {
        "pv_mismatch": (base, base_record(pv=1, demosaic="Malvar")),
        "heap_mismatch": (base, base_record(heap="r_heap")),
        "different_session": (base, base_record(session_id="SES-02")),
        "different_frame": (base, base_record(frame_id="F02")),
        "icc_mismatch": (base, base_record(icc_sha256="j" * 64)),
        "recipe_mismatch": (base, base_record(recipe_sha256="s" * 64)),
        "preview_vs_proofing": (base, proofing),
        "tiff16_vs_tiff8": (tiff16, base_record(export_kind="tiff8", bit_depth=8)),
        "proofing_vs_tiff8": (proofing, base_record(export_kind="tiff8", bit_depth=8)),
        "half_vs_full": (base, base_record(half_size=True, frame_kind="half")),
    }
    return cases
