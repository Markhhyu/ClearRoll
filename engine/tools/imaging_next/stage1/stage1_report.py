"""CR396-STAGE1 synthetic evidence driver.

Runs only CPU synthetic controls and static source anchors.  Writes one new,
exclusive JSON receipt when --out is given; never overwrites an existing file.
It never opens real RAW files, camera directories, private paths, GPU or the
desktop application, and it never issues real signoff or nomination.
"""

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import cfa_probe
import highlight_qualify
import print_stop_audit
import raw01d_audit
import region_gate
import source_audit

FORMAT = "cr396-stage1-evidence-v1"
STATISTICAL_FAIL_CASES = {"zero_effect", "boundary_exact_minus_delta"}
SIGNED_FIELDS = (
    "nomination_allowed",
    "real_error_signed",
    "limited_p1_signed",
    "full_p1_signed",
    "p2_signed",
    "p3_signed",
    "real_preference_signed",
)


def _pair_direction_controls():
    tiff16 = raw01d_audit.base_record(
        export_kind="tiff16", bit_depth=16, tiff_compression="uncompressed"
    )
    proofing = raw01d_audit.base_record(export_kind="proofing8", bit_depth=8)
    p_proof_first = raw01d_audit.compare_pair(proofing, tiff16)
    p_tiff_first = raw01d_audit.compare_pair(tiff16, proofing)
    same = raw01d_audit.compare_pair(tiff16, tiff16)
    forward = raw01d_audit.compare_pixels([255], [65535], pair=p_proof_first)
    reverse = raw01d_audit.compare_pixels([65535], [255], pair=p_tiff_first)
    same_pixels = raw01d_audit.compare_pixels([514], [0], pair=same)
    rejects = {}
    for name, values in (
        ("negative", [-1]),
        ("over_8bit", [256]),
        ("float", [2.5]),
        ("nan", [float("nan")]),
        ("bool", [True]),
    ):
        try:
            raw01d_audit.compare_pixels(values, [0], pair=p_proof_first)
            rejects[name] = False
        except ValueError:
            rejects[name] = True
    return {
        "proofing_first": {
            "pair_valid": p_proof_first.get("valid"),
            "mode": p_proof_first.get("mode"),
            "u16_side": p_proof_first.get("u16_side"),
            "left_bit_depth": p_proof_first.get("left_bit_depth"),
            "right_bit_depth": p_proof_first.get("right_bit_depth"),
            "compare": forward,
        },
        "tiff_first": {
            "pair_valid": p_tiff_first.get("valid"),
            "mode": p_tiff_first.get("mode"),
            "u16_side": p_tiff_first.get("u16_side"),
            "left_bit_depth": p_tiff_first.get("left_bit_depth"),
            "right_bit_depth": p_tiff_first.get("right_bit_depth"),
            "compare": reverse,
        },
        "tiff16_same": {
            "pair_valid": same.get("valid"),
            "mode": same.get("mode"),
            "compare": same_pixels,
        },
        "invalid_sample_rejected": rejects,
    }


def build_evidence():
    r1_study = highlight_qualify.screen([])
    r1_cases = {}
    r1_fixtures = highlight_qualify.counterexample_cases()
    for name, record in r1_fixtures.items():
        result = highlight_qualify.evaluate_pair(record)
        r1_cases[name] = {
            "eligible_for_qualification_review": result[
                "eligible_for_qualification_review"
            ],
            "reasons": list(result["reasons"]),
            "truth_status": result["truth_status"],
        }
    r1_screen_synthetic = highlight_qualify.screen(list(r1_fixtures.values()))
    r1_authorized = highlight_qualify.make_pair(
        origin="authorized_group", truth_source="authorized_independent_group"
    )
    r1_duplicate = highlight_qualify.screen([r1_authorized, dict(r1_authorized)])
    r1_same_group = highlight_qualify.screen(
        [r1_authorized, {**r1_authorized, "pair_id": "SYN-R1-02"}]
    )

    r2_probe = cfa_probe.probe_results()
    r2_secondary = cfa_probe.secondary_drift_probe()
    r2_gate = {}
    for name, spec in region_gate.gate_fixtures().items():
        result = region_gate.nomination_gate(spec)
        r2_gate[name] = {
            "statistical_pass": result["statistical_pass"],
            "arithmetic_pass": result["arithmetic_pass"],
            "nomination_allowed": result["nomination_allowed"],
            "real_error_signed": result["real_error_signed"],
            "reasons": list(result["reasons"]),
            "arithmetic_reasons": list(result["arithmetic_reasons"]),
            "real_signoff_reasons": list(result["real_signoff_reasons"]),
            "ci_upper": None if result["ci"] is None else result["ci"]["upper"],
        }
    r2_group_demo = region_gate.group_vs_pixel_demo()

    r3_budget = raw01d_audit.budget_claims()
    r3_thresholds = raw01d_audit.threshold_controls()
    r3_s01 = raw01d_audit.s01_public_summary()
    r3_paths = {}
    for name, record in raw01d_audit.path_counterexamples().items():
        result = raw01d_audit.validate_path(record)
        r3_paths[name] = {"valid": result["valid"], "reasons": list(result["reasons"])}
    r3_pairs = {}
    for name, (left, right) in raw01d_audit.pair_counterexamples().items():
        result = raw01d_audit.compare_pair(left, right)
        r3_pairs[name] = {"valid": result["valid"], "reasons": list(result["reasons"])}
    r3_admissions = {}
    for name, heap, mode, inc, baseline, historical in (
        (
            "original_host_pv1",
            "original",
            "host",
            3900,
            raw01d_audit.CURRENT_BASELINE,
            False,
        ),
        (
            "original_host_pv2",
            "original",
            "host",
            4100,
            raw01d_audit.CURRENT_BASELINE,
            False,
        ),
        (
            "original_desktop_pv1",
            "original",
            "desktop",
            5000,
            raw01d_audit.CURRENT_BASELINE,
            False,
        ),
        (
            "original_desktop_pv2",
            "original",
            "desktop",
            5200,
            raw01d_audit.CURRENT_BASELINE,
            False,
        ),
        ("rheap_host_2560", "r_heap", "host", 2560, raw01d_audit.RAW01D_BASELINE, True),
        (
            "rheap_desktop_3520",
            "r_heap",
            "desktop",
            3520,
            raw01d_audit.RAW01D_BASELINE,
            True,
        ),
        (
            "original_claims_rheap_2560",
            "original",
            "host",
            2560,
            raw01d_audit.CURRENT_BASELINE,
            False,
        ),
        (
            "missing_increment",
            "original",
            "host",
            None,
            raw01d_audit.CURRENT_BASELINE,
            False,
        ),
    ):
        record = raw01d_audit.base_record(
            heap=heap,
            baseline_commit=baseline,
            historical_only=historical,
        )
        if inc is not None:
            record["increment_mib"] = inc
        result = raw01d_audit.admit_record(record, mode)
        r3_admissions[name] = {
            "valid": result["valid"],
            "reasons": list(result["reasons"]),
            "admitted": None
            if result["decision"] is None
            else result["decision"]["admitted"],
            "current_batch_permitted": result["current_batch_permitted"],
        }
    r3_direction = _pair_direction_controls()

    r4_narrow = print_stop_audit.verify_narrow(print_stop_audit.narrow_fixture())
    r4_narrow_cases = {}
    for name, record in print_stop_audit.narrow_counterexamples().items():
        result = print_stop_audit.verify_narrow(record)
        r4_narrow_cases[name] = {
            "valid": result["valid"],
            "reasons": list(result["reasons"]),
        }
    r4_extended = print_stop_audit.verify_extended(print_stop_audit.extended_fixture())
    r4_extended_cases = {}
    for name, record in print_stop_audit.extended_counterexamples().items():
        result = print_stop_audit.verify_extended(record)
        r4_extended_cases[name] = {
            "valid": result["valid"],
            "reasons": list(result["reasons"]),
        }
    restart_valid = []
    for changes in (
        {"new_independent_stable_environment": True},
        {"new_method_distinguishing_cause": True},
    ):
        record = print_stop_audit.extended_fixture()
        record["restart_requested"] = True
        record["budget_and_safety_reapproved"] = True
        record.update(changes)
        restart_valid.append(print_stop_audit.verify_extended(record)["valid"])

    r5_source = source_audit.audit()

    return {
        "format": FORMAT,
        "r1_highlight_qualification": {
            "study_empty_screen": {
                "decision": r1_study["decision"],
                "external_wait": r1_study["external_wait"],
                "qualified_count": r1_study["qualified_count"],
                "qualification_unknown": r1_study["qualification_unknown"],
            },
            "synthetic_screen": {
                "decision": r1_screen_synthetic["decision"],
                "external_wait": r1_screen_synthetic["external_wait"],
                "qualified_count": r1_screen_synthetic["qualified_count"],
                "synthetic_checked": r1_screen_synthetic["synthetic_checked"],
            },
            "authorized_duplicate_pair": {
                "qualified_count": r1_duplicate["qualified_count"],
                "qualified_pairs": r1_duplicate["qualified_pairs"],
                "duplicate_pair_ids": r1_duplicate["duplicate_pair_ids"],
            },
            "authorized_same_group_two_pairs": {
                "qualified_count": r1_same_group["qualified_count"],
                "qualified_pairs": r1_same_group["qualified_pairs"],
                "same_group_additional_pairs": r1_same_group[
                    "same_group_additional_pairs"
                ],
            },
            "cases": r1_cases,
        },
        "r2_cfa_common_grid": {
            "probe": r2_probe,
            "secondary_drift": r2_secondary,
            "gate": r2_gate,
            "group_vs_pixel": r2_group_demo,
        },
        "r3_raw01d": {
            "budget": r3_budget,
            "thresholds": r3_thresholds,
            "s01_public_summary": r3_s01,
            "path_counterexamples": r3_paths,
            "pair_counterexamples": r3_pairs,
            "admissions": r3_admissions,
            "pair_direction_controls": r3_direction,
        },
        "r4_print_stop": {
            "narrow": r4_narrow,
            "narrow_counterexamples": r4_narrow_cases,
            "extended": r4_extended,
            "extended_counterexamples": r4_extended_cases,
            "restart_valid_controls": restart_valid,
        },
        "source_audit": r5_source,
    }


def _all_invalid(cases, expected_names):
    if set(cases) != set(expected_names):
        return False
    return all(not item["valid"] for item in cases.values())


def _scan_signed_true(value, path=""):
    problems = []
    if isinstance(value, dict):
        for key, item in value.items():
            current = f"{path}.{key}" if path else key
            if key in SIGNED_FIELDS and item is True:
                problems.append(f"signed field true: {current}")
            problems.extend(_scan_signed_true(item, current))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            problems.extend(_scan_signed_true(item, f"{path}[{index}]"))
    return problems


def _keys_ok(mapping, expected, label, problems):
    if type(mapping) is not dict:
        problems.append(f"{label} missing")
        return False
    if set(mapping) != set(expected):
        problems.append(f"{label} key set mismatch")
        return False
    return True


def _scan_nonfinite(value, path=""):
    problems = []
    if type(value) is float:
        if not math.isfinite(value):
            problems.append(f"nonfinite evidence: {path}")
    elif isinstance(value, dict):
        for key, item in value.items():
            problems.extend(
                _scan_nonfinite(item, f"{path}.{key}" if path else str(key))
            )
    elif isinstance(value, list):
        for index, item in enumerate(value):
            problems.extend(_scan_nonfinite(item, f"{path}[{index}]"))
    return problems


def _invalid_cases_ok(cases, expected_names, label, problems):
    if type(cases) is not dict or set(cases) != set(expected_names):
        problems.append(f"{label} case set mismatch")
        return False
    ok = True
    for name, item in cases.items():
        if type(item) is not dict or item.get("valid") is not False:
            problems.append(f"{label} case not rejected: {name}")
            ok = False
        elif not item.get("reasons"):
            problems.append(f"{label} missing reason: {name}")
            ok = False
    return ok


def _contract_checks(evidence):
    """Strict schema, expected sets, reasons and cross-field invariants."""
    if type(evidence) is not dict:
        return ["evidence not dict"]
    problems = _scan_nonfinite(evidence) + _scan_signed_true(evidence)
    top = {
        "format",
        "r1_highlight_qualification",
        "r2_cfa_common_grid",
        "r3_raw01d",
        "r4_print_stop",
        "source_audit",
    }
    if not _keys_ok(evidence, top, "evidence", problems):
        return problems
    if evidence["format"] != FORMAT:
        problems.append("format mismatch")

    r1 = evidence["r1_highlight_qualification"]
    if _keys_ok(
        r1,
        {
            "study_empty_screen",
            "synthetic_screen",
            "authorized_duplicate_pair",
            "authorized_same_group_two_pairs",
            "cases",
        },
        "r1",
        problems,
    ):
        if r1["study_empty_screen"] != {
            "decision": "external_wait",
            "external_wait": True,
            "qualified_count": 0,
            "qualification_unknown": True,
        }:
            problems.append("r1 study state mismatch")
        if _keys_ok(
            r1["synthetic_screen"],
            {"decision", "external_wait", "qualified_count", "synthetic_checked"},
            "r1.synthetic_screen",
            problems,
        ) and (
            r1["synthetic_screen"]["decision"] != "external_wait"
            or r1["synthetic_screen"]["external_wait"] is not True
            or r1["synthetic_screen"]["qualified_count"] != 0
        ):
            problems.append("r1 synthetic screen must not count truth")
        if _keys_ok(
            r1["authorized_duplicate_pair"],
            {"qualified_count", "qualified_pairs", "duplicate_pair_ids"},
            "r1.authorized_duplicate_pair",
            problems,
        ) and (
            r1["authorized_duplicate_pair"]["qualified_count"] != 1
            or r1["authorized_duplicate_pair"]["qualified_pairs"] != 1
            or r1["authorized_duplicate_pair"]["duplicate_pair_ids"] != ["SYN-R1-01"]
        ):
            problems.append("r1 duplicate pair counted twice")
        if _keys_ok(
            r1["authorized_same_group_two_pairs"],
            {"qualified_count", "qualified_pairs", "same_group_additional_pairs"},
            "r1.authorized_same_group_two_pairs",
            problems,
        ) and (
            r1["authorized_same_group_two_pairs"]["qualified_count"] != 1
            or r1["authorized_same_group_two_pairs"]["qualified_pairs"] != 2
            or r1["authorized_same_group_two_pairs"]["same_group_additional_pairs"] != 1
        ):
            problems.append("r1 same group expanded independent count")
        cases = r1["cases"]
        expected_cases = set(highlight_qualify.counterexample_cases())
        if type(cases) is not dict or set(cases) != expected_cases:
            problems.append("r1 case set mismatch")
        else:
            for name, case in cases.items():
                if type(case) is not dict:
                    problems.append(f"r1 case invalid: {name}")
                    continue
                if name == "positive_one_stop":
                    if case.get("eligible_for_qualification_review") is not True:
                        problems.append("r1 positive control must pass logic")
                else:
                    if case.get("eligible_for_qualification_review") is not False:
                        problems.append(f"r1 counterexample accepted: {name}")
                    if not case.get("reasons"):
                        problems.append(f"r1 counterexample missing reason: {name}")
                if case.get("truth_status") != "synthetic_fixture_not_truth":
                    problems.append(f"r1 truth status mismatch: {name}")

    r2 = evidence["r2_cfa_common_grid"]
    if _keys_ok(
        r2, {"probe", "secondary_drift", "gate", "group_vs_pixel"}, "r2", problems
    ):
        probe = r2["probe"]
        if _keys_ok(
            probe,
            {
                "format",
                "scene_shape",
                "baseline",
                "origin_shift_one_pixel",
                "green_black_level_changed",
                "short_single_channel_clip",
                "occlusion_support",
                "long_no_signal",
                "mask_counts",
                "normalization_note",
            },
            "r2.probe",
            problems,
        ):
            baseline = probe["baseline"]
            if _keys_ok(
                baseline,
                {
                    "short_rmse_vs_synthetic_scene",
                    "long_rmse_vs_synthetic_scene",
                    "weighted_common_error",
                    "valid_pixels",
                    "denominator",
                    "green_imbalance",
                    "midgray_rmse",
                    "aa_same_seed_max_abs_code_diff",
                    "aa_other_seed_mean_abs_code_diff",
                },
                "r2.probe.baseline",
                problems,
            ):
                if (
                    type(baseline["denominator"]) not in (int, float)
                    or not math.isfinite(baseline["denominator"])
                    or baseline["denominator"] <= 0
                ):
                    problems.append("r2 baseline denominator invalid")
                if (
                    type(baseline["valid_pixels"]) is not int
                    or baseline["valid_pixels"] <= 0
                ):
                    problems.append("r2 baseline valid pixels invalid")
                if baseline["aa_same_seed_max_abs_code_diff"] != 0.0:
                    problems.append("r2 A/A same seed not identical")
                if not baseline["aa_other_seed_mean_abs_code_diff"] > 0:
                    problems.append("r2 A/A other seed not nonzero")
            mask = probe["mask_counts"]
            if _keys_ok(
                mask,
                {
                    "border_valid",
                    "geometric_valid",
                    "positive_weight_valid",
                    "zero_weight_geometric",
                    "score_valid",
                    "artifact_only",
                    "naive_valid",
                },
                "r2.probe.mask_counts",
                problems,
            ):
                if not (
                    mask["geometric_valid"] > 0
                    and mask["positive_weight_valid"] > 0
                    and mask["positive_weight_valid"] <= mask["geometric_valid"]
                ):
                    problems.append("r2 mask count ordering invalid")
                if mask["zero_weight_geometric"] != (
                    mask["geometric_valid"] - mask["positive_weight_valid"]
                ):
                    problems.append("r2 mask count split invalid")
                if mask["score_valid"] != mask["positive_weight_valid"]:
                    problems.append("r2 score valid pixels mismatch")
                if baseline.get("valid_pixels") != mask["positive_weight_valid"]:
                    problems.append(
                        "r2 baseline valid_pixels must be positive-weight count"
                    )
            origin = probe["origin_shift_one_pixel"]
            if _keys_ok(
                origin,
                {"parity", "wrong_declared_rmse", "correct_effective_rmse", "detected"},
                "r2.probe.origin",
                problems,
            ) and (
                origin["detected"] is not True
                or not (
                    origin["wrong_declared_rmse"] > origin["correct_effective_rmse"]
                )
            ):
                problems.append("r2 origin shift not detected")
            green = probe["green_black_level_changed"]
            if green.get("detected") is not True:
                problems.append("r2 green black bias not detected")
            clip = probe["short_single_channel_clip"]
            if _keys_ok(
                clip,
                {
                    "clipped_site_pixels",
                    "support_excluded_pixels",
                    "naive_mask_contaminated_pixels",
                    "score_mask_contaminated_pixels",
                    "red_highlight_mean_abs_error",
                    "clean_mean_abs_error",
                },
                "r2.probe.clip",
                problems,
            ) and not (
                clip["clipped_site_pixels"] > 0
                and clip["support_excluded_pixels"] > clip["clipped_site_pixels"]
                and clip["naive_mask_contaminated_pixels"] > 0
                and clip["score_mask_contaminated_pixels"] == 0
            ):
                problems.append("r2 clip mask wrong")
            occlusion = probe["occlusion_support"]
            if not (
                occlusion.get("occlusion_pixels", 0) > 0
                and occlusion.get("naive_mask_ring_pixels", 0) > 0
                and occlusion.get("score_mask_ring_pixels") == 0
            ):
                problems.append("r2 occlusion mask wrong")
            long_signal = probe["long_no_signal"]
            if not (
                long_signal.get("no_signal_pixels", 0) > 0
                and long_signal.get("artifact_only_pixels", 0) > 0
                and long_signal.get("artifact_check", {}).get("finite") is True
                and long_signal.get("injected_nonfinite_check", {}).get("finite")
                is False
                and long_signal.get("zero_denominator_rejected") is True
            ):
                problems.append("r2 long no-signal checks wrong")
        secondary = r2["secondary_drift"]
        if _keys_ok(
            secondary,
            {"format", "motion_occlusion", "illumination_drift", "geometric_error"},
            "r2.secondary_drift",
            problems,
        ):
            for key in ("motion_occlusion", "illumination_drift", "geometric_error"):
                if secondary[key].get("detected") is not True:
                    problems.append(f"r2 secondary drift not detected: {key}")
        gate = r2["gate"]
        expected_gate = set(region_gate.gate_fixtures())
        expected_reasons = region_gate.gate_expected_reasons()
        if type(gate) is not dict or set(gate) != expected_gate:
            problems.append("r2 gate case set mismatch")
        else:
            for name, case in gate.items():
                if not _keys_ok(
                    case,
                    {
                        "statistical_pass",
                        "arithmetic_pass",
                        "nomination_allowed",
                        "real_error_signed",
                        "reasons",
                        "arithmetic_reasons",
                        "real_signoff_reasons",
                        "ci_upper",
                    },
                    f"r2.gate.{name}",
                    problems,
                ):
                    continue
                if (
                    case["nomination_allowed"] is not False
                    or case["real_error_signed"] is not False
                ):
                    problems.append(f"r2 gate real signoff true: {name}")
                if not case["real_signoff_reasons"]:
                    problems.append(f"r2 gate missing real signoff reason: {name}")
                if name in expected_reasons:
                    reasons = case["reasons"]
                    if (
                        type(reasons) is not list
                        or not reasons
                        or not set(expected_reasons[name]) <= set(reasons)
                    ):
                        problems.append(f"r2 gate missing rejection reason: {name}")
                    if case["statistical_pass"] or case["arithmetic_pass"]:
                        problems.append(f"r2 gate counterexample passed: {name}")
                    if name in STATISTICAL_FAIL_CASES:
                        if type(case["ci_upper"]) not in (
                            int,
                            float,
                        ) or not math.isfinite(case["ci_upper"]):
                            problems.append(
                                f"r2 complete statistical fail missing CI: {name}"
                            )
                    elif case["ci_upper"] is not None:
                        problems.append(f"r2 invalid input computed CI: {name}")
                else:
                    if not (
                        case["statistical_pass"] is True
                        and case["arithmetic_pass"] is True
                        and case["reasons"] == []
                        and type(case["ci_upper"]) in (int, float)
                        and case["ci_upper"] < -0.05
                    ):
                        problems.append(f"r2 gate paper positive failed: {name}")
                    if (
                        name == "legal_below_boundary"
                        and abs(case["ci_upper"] + 0.06) > 1e-9
                    ):
                        problems.append("r2 legal boundary CI mismatch")
                    if (
                        name in ("positive", "denominator_equal_min")
                        and abs(case["ci_upper"] + 0.0953668569) > 1e-8
                    ):
                        problems.append(f"r2 paper positive CI mismatch: {name}")
            if (
                set(expected_reasons)
                | {
                    "positive",
                    "legal_below_boundary",
                    "denominator_equal_min",
                }
                != expected_gate
            ):
                problems.append("r2 gate expected reason table mismatch")
        demo = r2["group_vs_pixel"]
        if not (
            demo.get("group_rule_pass") is False
            and demo.get("pixel_rule_pass") is True
            and demo.get("nomination_allowed") is False
            and demo.get("real_error_signed") is False
        ):
            problems.append("r2 group vs pixel demo wrong")

    r3 = evidence["r3_raw01d"]
    if _keys_ok(
        r3,
        {
            "budget",
            "thresholds",
            "s01_public_summary",
            "path_counterexamples",
            "pair_counterexamples",
            "admissions",
            "pair_direction_controls",
        },
        "r3",
        problems,
    ):
        budget = r3["budget"]
        if _keys_ok(
            budget,
            {
                "format",
                "caps",
                "original_estimates",
                "r_heap_caps",
                "wrong_margin_formula",
                "boundaries",
                "drain_boundaries",
            },
            "r3.budget",
            problems,
        ):
            caps = budget["caps"]
            if _keys_ok(
                caps,
                {
                    "total_mib",
                    "idle_upper_mib",
                    "host_limit_mib",
                    "desktop_limit_mib",
                    "reserve_mib",
                    "host_cap_mib",
                    "desktop_cap_mib",
                    "host_cap_float",
                    "desktop_cap_float",
                    "conservative_integer",
                    "headroom_rule",
                },
                "r3.budget.caps",
                problems,
            ) and (
                caps["host_cap_mib"] != "3477.24"
                or caps["desktop_cap_mib"] != "4050.40"
                or caps["conservative_integer"].get("host_cap_mib") != 3476
                or caps["conservative_integer"].get("desktop_cap_mib") != 4049
            ):
                problems.append("r3 caps mismatch")
            original = budget["original_estimates"]
            if _keys_ok(
                original,
                {"host_pv1", "host_pv2", "desktop_pv1", "desktop_pv2"},
                "r3.budget.original_estimates",
                problems,
            ):
                for name, item in original.items():
                    admission = item.get("admission") if type(item) is dict else None
                    if (
                        type(admission) is not dict
                        or admission.get("admitted") is not False
                    ):
                        problems.append(f"r3 original admitted: {name}")
            rheap = budget["r_heap_caps"]
            if _keys_ok(rheap, {"host", "desktop"}, "r3.budget.r_heap_caps", problems):
                for mode, item in rheap.items():
                    if not (
                        type(item) is dict
                        and item.get("arithmetic_admitted") is True
                        and item.get("current_batch_permitted") is False
                        and item.get("historical_arithmetic_only") is True
                    ):
                        problems.append(f"r3 rheap permission wrong: {mode}")
            if (
                budget.get("wrong_margin_formula", {}).get("would_admit_desktop_pv1")
                is not True
            ):
                problems.append("r3 wrong margin formula control wrong")
            bounds = budget["boundaries"]
            expected_bounds = {
                "continuous_host_3477_23": True,
                "continuous_host_3477_24": False,
                "continuous_host_3477_25": False,
                "continuous_desktop_4050_39": True,
                "continuous_desktop_4050_40": False,
                "continuous_desktop_4050_41": False,
                "strict_host_3475": True,
                "strict_host_3476": False,
                "strict_host_3476_01": False,
                "strict_desktop_4048": True,
                "strict_desktop_4049": False,
                "strict_desktop_4049_01": False,
            }
            if bounds != expected_bounds:
                problems.append("r3 budget boundaries mismatch")
            drain = budget["drain_boundaries"]
            if not (
                drain.get("plus_128", {}).get("accepted") is True
                and drain.get("plus_129", {}).get("accepted") is False
            ):
                problems.append("r3 drain boundaries wrong")
        thresholds = r3["thresholds"]
        if not (
            thresholds.get("threshold_16") == {"513": False, "514": True}
            and thresholds.get("threshold_8") == {"1": False, "2": True}
            and thresholds.get("proofing_quantize")
            == {"0": 0, "128": 0, "129": 1, "385": 1, "386": 2, "65535": 255}
        ):
            problems.append("r3 threshold controls wrong")
        if not _invalid_cases_ok(
            r3["path_counterexamples"],
            raw01d_audit.path_counterexamples(),
            "r3.path",
            problems,
        ):
            pass
        if not _invalid_cases_ok(
            r3["pair_counterexamples"],
            raw01d_audit.pair_counterexamples(),
            "r3.pair",
            problems,
        ):
            pass
        s01 = r3["s01_public_summary"]
        if _keys_ok(
            s01,
            {
                "format",
                "native_size",
                "pixel_product",
                "pixel_count_matches",
                "pv1_over_pixels",
                "pv1_over_fraction",
                "pv1_over_line",
                "pv2_over_pixels",
                "pv2_zero_diff",
                "host_pv1_original",
                "host_pv2_original",
                "desktop_preview_tiff16",
                "threshold_controls",
                "heap_separation",
                "stop_s02",
                "stop_s01_pv2_extra",
                "version_gap",
            },
            "r3.s01",
            problems,
        ):
            if not (
                s01["pixel_count_matches"] is True
                and s01["pv1_over_line"] is True
                and s01["pv2_zero_diff"] is True
            ):
                problems.append("r3 S01 summary wrong")
            pv1 = s01["host_pv1_original"]
            if not (
                pv1.get("recovery_preview_vs_tiff16_l1") == 33426597952
                and pv1.get("recovery_preview_vs_tiff16_over_line_pixels") == 10101964
                and pv1.get("mae_recomputed_matches_reported") is True
            ):
                problems.append("r3 PV1 recovery reference wrong")
            heap = s01["heap_separation"]
            if _keys_ok(
                heap,
                {
                    "historical_full_frame_heap",
                    "original_admitted",
                    "r_heap_current_batch_permitted",
                    "reason",
                },
                "r3.s01.heap_separation",
                problems,
            ) and (
                heap["original_admitted"] is not False
                or heap["r_heap_current_batch_permitted"] is not False
                or heap["historical_full_frame_heap"] != "r_heap"
                or not heap["reason"]
            ):
                problems.append("r3 heap separation flipped")
            stop_s02 = s01["stop_s02"]
            if _keys_ok(
                stop_s02,
                {
                    "pv1_drain_increment_mib",
                    "drain_limit_mib",
                    "drain_over",
                    "batch_sealed",
                    "resume_allowed",
                },
                "r3.s01.stop_s02",
                problems,
            ) and not (
                stop_s02["pv1_drain_increment_mib"] == 1064
                and stop_s02["drain_limit_mib"] == 128
                and stop_s02["drain_over"] is True
                and stop_s02["batch_sealed"] is True
                and stop_s02["resume_allowed"] is False
            ):
                problems.append("r3 S02 stop state wrong")
            extra = s01["stop_s01_pv2_extra"]
            if _keys_ok(
                extra,
                {
                    "extra_aggregate_mib",
                    "extra_aggregate_limit_mib",
                    "extra_over",
                    "batch_sealed",
                    "resume_allowed",
                    "note",
                },
                "r3.s01.stop_s01_pv2_extra",
                problems,
            ) and not (
                extra["extra_aggregate_mib"] == 349
                and extra["extra_aggregate_limit_mib"] == 256
                and extra["extra_over"] is True
                and extra["batch_sealed"] is True
                and extra["resume_allowed"] is False
            ):
                problems.append("r3 S01 PV2 extra stop state wrong")
        admissions = r3["admissions"]
        expected_admissions = {
            "original_host_pv1",
            "original_host_pv2",
            "original_desktop_pv1",
            "original_desktop_pv2",
            "rheap_host_2560",
            "rheap_desktop_3520",
            "original_claims_rheap_2560",
            "missing_increment",
        }
        if _keys_ok(admissions, expected_admissions, "r3.admissions", problems):
            for name, item in admissions.items():
                if not (
                    type(item) is dict
                    and item.get("valid") is False
                    and item.get("current_batch_permitted") is False
                    and item.get("reasons")
                ):
                    problems.append(f"r3 admission accepted: {name}")
            if admissions["missing_increment"].get("reasons") != ["increment_missing"]:
                problems.append("r3 missing increment reason wrong")
            if admissions["missing_increment"].get("admitted") is not None:
                problems.append("r3 missing increment must not decide")
            for name in (
                "original_host_pv1",
                "original_host_pv2",
                "original_desktop_pv1",
                "original_desktop_pv2",
            ):
                if admissions[name].get("admitted") is not False:
                    problems.append(f"r3 original admitted: {name}")
            for name in ("rheap_host_2560", "rheap_desktop_3520"):
                if admissions[name].get("admitted") is not True:
                    problems.append(f"r3 rheap arithmetic not admitted: {name}")
                if "rheap_historical_arithmetic_only" not in admissions[name].get(
                    "reasons", []
                ):
                    problems.append(f"r3 rheap history reason missing: {name}")
        direction = r3["pair_direction_controls"]
        if _keys_ok(
            direction,
            {"proofing_first", "tiff_first", "tiff16_same", "invalid_sample_rejected"},
            "r3.pair_direction_controls",
            problems,
        ):
            invalid = direction["invalid_sample_rejected"]
            if not (
                type(invalid) is dict
                and set(invalid) == {"negative", "over_8bit", "float", "nan", "bool"}
                and all(value is True for value in invalid.values())
            ):
                problems.append("r3 invalid sample rejection wrong")
            pf = direction["proofing_first"]
            tf = direction["tiff_first"]
            same = direction["tiff16_same"]
            if not (
                pf.get("pair_valid") is True
                and pf.get("mode") == "proofing8_quantized"
                and pf.get("u16_side") == "right"
                and (pf.get("left_bit_depth"), pf.get("right_bit_depth")) == (8, 16)
                and pf.get("compare", {}).get("max_abs") == 0
                and pf.get("compare", {}).get("over_line_samples") == 0
            ):
                problems.append("r3 proofing-first direction wrong")
            if not (
                tf.get("pair_valid") is True
                and tf.get("mode") == "proofing8_quantized"
                and tf.get("u16_side") == "left"
                and (tf.get("left_bit_depth"), tf.get("right_bit_depth")) == (16, 8)
                and tf.get("compare", {}).get("max_abs") == 0
                and tf.get("compare", {}).get("over_line_samples") == 0
            ):
                problems.append("r3 tiff-first direction wrong")
            if not (
                same.get("pair_valid") is True
                and same.get("mode") == "16bit_same"
                and same.get("compare", {}).get("over_line_samples") == 1
                and same.get("compare", {}).get("max_abs") == 514
            ):
                problems.append("r3 16bit_same control wrong")

    r4 = evidence["r4_print_stop"]
    if _keys_ok(
        r4,
        {
            "narrow",
            "narrow_counterexamples",
            "extended",
            "extended_counterexamples",
            "restart_valid_controls",
        },
        "r4",
        problems,
    ):
        narrow = r4["narrow"]
        if _keys_ok(
            narrow,
            {
                "format",
                "valid",
                "reasons",
                "claim",
                "evidence_kind",
                "limited_p1_structure_valid",
                "limited_p1_signed",
                "full_p1_signed",
                "p2_signed",
                "p3_signed",
                "real_preference_signed",
                "product_default_changed",
                "signoff_reason",
            },
            "r4.narrow",
            problems,
        ) and not (
            narrow["valid"] is True
            and not narrow["reasons"]
            and narrow["limited_p1_structure_valid"] is True
            and narrow["limited_p1_signed"] is False
            and narrow["full_p1_signed"] is False
            and narrow["p2_signed"] is False
            and narrow["p3_signed"] is False
            and narrow["real_preference_signed"] is False
            and narrow["product_default_changed"] is False
            and narrow["signoff_reason"] == "stage1_audit_does_not_issue_signoff"
        ):
            problems.append("r4 narrow contract wrong")
        _invalid_cases_ok(
            r4["narrow_counterexamples"],
            print_stop_audit.narrow_counterexamples(),
            "r4.narrow",
            problems,
        )
        ext = r4["extended"]
        if _keys_ok(
            ext,
            {
                "format",
                "valid",
                "reasons",
                "stop_maintained",
                "resume_allowed",
                "first_failure_excess_mib",
                "recovery_excess_mib",
                "recovery_range_mib",
                "recovery_range_excess_mib",
                "drain_plus_94_ok",
                "drain_does_not_waive_admission",
                "limited_signoff_only",
                "limited_p1_signed",
                "signoff_reason",
            },
            "r4.extended",
            problems,
        ) and not (
            ext["valid"] is True
            and not ext["reasons"]
            and ext["stop_maintained"] is True
            and ext["resume_allowed"] is False
            and ext["first_failure_excess_mib"] == 36
            and ext["recovery_excess_mib"] == 84
            and ext["recovery_range_mib"] == 161
            and ext["recovery_range_excess_mib"] == 97
            and ext["drain_plus_94_ok"] is True
            and ext["drain_does_not_waive_admission"] is True
            and ext["limited_signoff_only"] is True
            and ext["limited_p1_signed"] is False
            and ext["signoff_reason"] == "stage1_audit_does_not_issue_signoff"
        ):
            problems.append("r4 extended contract wrong")
        _invalid_cases_ok(
            r4["extended_counterexamples"],
            print_stop_audit.extended_counterexamples(),
            "r4.extended",
            problems,
        )
        if r4["restart_valid_controls"] != [True, True]:
            problems.append("r4 restart valid controls failed")

    source = evidence["source_audit"]
    if _keys_ok(
        source,
        {"format", "anchors", "all_found", "missing", "note"},
        "source",
        problems,
    ):
        if (
            source["all_found"] is not True
            or source["missing"] != []
            or type(source["anchors"]) is not list
            or len(source["anchors"]) != len(source_audit.ANCHORS)
        ):
            problems.append("source anchors incomplete")
        else:
            for anchor in source["anchors"]:
                if (
                    type(anchor) is not dict
                    or anchor.get("found") is not True
                    or not anchor.get("key")
                    or not anchor.get("path")
                ):
                    problems.append("source anchor entry invalid")
                    break
                if anchor.get("absent") is True:
                    if anchor.get("lines") != []:
                        problems.append("source absent anchor has lines")
                        break
                elif not anchor.get("lines"):
                    problems.append("source anchor missing line")
                    break
    return problems


def self_check(evidence):
    problems = []
    problems.extend(_contract_checks(evidence))
    r1 = evidence["r1_highlight_qualification"]
    if r1["study_empty_screen"] != {
        "decision": "external_wait",
        "external_wait": True,
        "qualified_count": 0,
        "qualification_unknown": True,
    }:
        problems.append("r1 study state mismatch")
    if (
        r1["synthetic_screen"]["qualified_count"] != 0
        or not r1["synthetic_screen"]["external_wait"]
    ):
        problems.append("r1 synthetic screen must not count truth")
    if (
        r1["authorized_duplicate_pair"]["qualified_count"] != 1
        or r1["authorized_duplicate_pair"]["qualified_pairs"] != 1
        or r1["authorized_duplicate_pair"]["duplicate_pair_ids"] != ["SYN-R1-01"]
    ):
        problems.append("r1 duplicate pair counted twice")
    if r1["authorized_same_group_two_pairs"]["qualified_count"] != 1:
        problems.append("r1 same group expanded independent count")
    r1_expected = set(highlight_qualify.counterexample_cases())
    if set(r1["cases"]) != r1_expected:
        problems.append("r1 case set mismatch")
    elif not r1["cases"]["positive_one_stop"]["eligible_for_qualification_review"]:
        problems.append("r1 positive control must pass logic")
    for name, case in r1["cases"].items():
        if name == "positive_one_stop":
            continue
        if case["eligible_for_qualification_review"]:
            problems.append(f"r1 counterexample accepted: {name}")

    r2 = evidence["r2_cfa_common_grid"]
    probe = r2["probe"]
    if not probe["origin_shift_one_pixel"]["detected"]:
        problems.append("r2 origin shift not detected")
    if (
        not probe["origin_shift_one_pixel"]["wrong_declared_rmse"]
        > probe["origin_shift_one_pixel"]["correct_effective_rmse"]
    ):
        problems.append("r2 origin shift rmse not worse")
    if not probe["green_black_level_changed"]["detected"]:
        problems.append("r2 green black bias not detected")
    if probe["short_single_channel_clip"]["naive_mask_contaminated_pixels"] <= 0:
        problems.append("r2 naive clip mask not contaminated")
    if probe["short_single_channel_clip"]["score_mask_contaminated_pixels"] != 0:
        problems.append("r2 score mask still has clipped points")
    if probe["occlusion_support"]["naive_mask_ring_pixels"] <= 0:
        problems.append("r2 naive occlusion mask not contaminated")
    if probe["occlusion_support"]["score_mask_ring_pixels"] != 0:
        problems.append("r2 score mask still has occlusion ring")
    if not probe["long_no_signal"]["zero_denominator_rejected"]:
        problems.append("r2 zero denominator not rejected")
    if probe["long_no_signal"]["injected_nonfinite_check"]["finite"]:
        problems.append("r2 nonfinite artifact not detected")
    if probe["baseline"]["denominator"] <= 0 or not isinstance(
        probe["baseline"]["denominator"], float
    ):
        problems.append("r2 baseline denominator invalid")
    if probe["baseline"]["valid_pixels"] <= 0:
        problems.append("r2 baseline valid pixels invalid")
    if (
        probe["mask_counts"]["geometric_valid"]
        < probe["mask_counts"]["positive_weight_valid"]
    ):
        problems.append("r2 mask count ordering invalid")
    if probe["mask_counts"]["zero_weight_geometric"] != (
        probe["mask_counts"]["geometric_valid"]
        - probe["mask_counts"]["positive_weight_valid"]
    ):
        problems.append("r2 mask count split invalid")
    if probe["baseline"]["aa_same_seed_max_abs_code_diff"] != 0.0:
        problems.append("r2 A/A same seed not identical")
    if not probe["baseline"]["aa_other_seed_mean_abs_code_diff"] > 0:
        problems.append("r2 A/A other seed not nonzero")
    secondary = r2["secondary_drift"]
    for key in ("motion_occlusion", "illumination_drift", "geometric_error"):
        if not secondary[key]["detected"]:
            problems.append(f"r2 secondary drift not detected: {key}")
    gate = r2["gate"]
    gate_expected = set(region_gate.gate_fixtures())
    if set(gate) != gate_expected:
        problems.append("r2 gate case set mismatch")
    for name, case in gate.items():
        if case["nomination_allowed"] or case["real_error_signed"]:
            problems.append(f"r2 gate real signoff true: {name}")
    if set(gate) == gate_expected:
        positive = gate["positive"]
        if not (
            positive["statistical_pass"]
            and positive["arithmetic_pass"]
            and positive["reasons"] == []
            and positive["ci_upper"] is not None
        ):
            problems.append("r2 gate paper positive failed")
        for name in ("legal_below_boundary", "denominator_equal_min"):
            if not gate[name]["arithmetic_pass"] or gate[name]["ci_upper"] is None:
                problems.append(f"r2 legal boundary failed: {name}")
    for name, case in gate.items():
        if name in ("positive", "legal_below_boundary", "denominator_equal_min"):
            continue
        if case["statistical_pass"] or case["arithmetic_pass"]:
            problems.append(f"r2 gate counterexample passed: {name}")
        if name in STATISTICAL_FAIL_CASES:
            if case["ci_upper"] is None:
                problems.append(f"r2 complete statistical fail missing CI: {name}")
        elif case["ci_upper"] is not None:
            problems.append(f"r2 invalid input computed CI: {name}")
    if not gate.get("caller_real_cfa", {}).get("real_signoff_reasons"):
        problems.append("r2 caller real missing signoff reason")
    demo = r2["group_vs_pixel"]
    if demo["group_rule_pass"] or not demo["pixel_rule_pass"]:
        problems.append("r2 group vs pixel demo wrong")
    if demo["nomination_allowed"] or demo["real_error_signed"]:
        problems.append("r2 group vs pixel signed")

    r3 = evidence["r3_raw01d"]
    caps = r3["budget"]["caps"]
    if caps["host_cap_mib"] != "3477.24" or caps["desktop_cap_mib"] != "4050.40":
        problems.append("r3 caps mismatch")
    if (
        caps["conservative_integer"]["host_cap_mib"] != 3476
        or caps["conservative_integer"]["desktop_cap_mib"] != 4049
    ):
        problems.append("r3 conservative caps mismatch")
    bounds = r3["budget"]["boundaries"]
    expected_bounds = {
        "continuous_host_3477_23": True,
        "continuous_host_3477_24": False,
        "continuous_host_3477_25": False,
        "continuous_desktop_4050_39": True,
        "continuous_desktop_4050_40": False,
        "continuous_desktop_4050_41": False,
        "strict_host_3475": True,
        "strict_host_3476": False,
        "strict_host_3476_01": False,
        "strict_desktop_4048": True,
        "strict_desktop_4049": False,
        "strict_desktop_4049_01": False,
    }
    if bounds != expected_bounds:
        problems.append("r3 budget boundaries mismatch")
    for name, item in r3["budget"]["original_estimates"].items():
        if item["admission"]["admitted"]:
            problems.append(f"r3 original admitted: {name}")
    for mode, item in r3["budget"]["r_heap_caps"].items():
        if not item["arithmetic_admitted"] or item["current_batch_permitted"]:
            problems.append(f"r3 rheap permission wrong: {mode}")
    if (
        r3["thresholds"]["threshold_16"]["513"]
        or not r3["thresholds"]["threshold_16"]["514"]
    ):
        problems.append("r3 16-bit threshold boundary wrong")
    if r3["thresholds"]["threshold_8"]["1"] or not r3["thresholds"]["threshold_8"]["2"]:
        problems.append("r3 8-bit threshold boundary wrong")
    if not _all_invalid(
        r3["path_counterexamples"], raw01d_audit.path_counterexamples()
    ):
        problems.append("r3 path counterexample set or result wrong")
    if not _all_invalid(
        r3["pair_counterexamples"], raw01d_audit.pair_counterexamples()
    ):
        problems.append("r3 pair counterexample set or result wrong")
    s01 = r3["s01_public_summary"]
    if (
        not s01["pixel_count_matches"]
        or not s01["pv1_over_line"]
        or not s01["pv2_zero_diff"]
    ):
        problems.append("r3 S01 summary wrong")
    if s01["host_pv1_original"]["recovery_preview_vs_tiff16_l1"] != 33426597952:
        problems.append("r3 PV1 recovery reference not distinguished")
    if (
        s01["host_pv1_original"]["recovery_preview_vs_tiff16_over_line_pixels"]
        != 10101964
    ):
        problems.append("r3 PV1 recovery over-line reference wrong")
    if not s01["stop_s02"]["drain_over"] or s01["stop_s02"]["resume_allowed"]:
        problems.append("r3 S02 stop state wrong")
    if (
        not s01["stop_s01_pv2_extra"]["extra_over"]
        or s01["stop_s01_pv2_extra"]["resume_allowed"]
    ):
        problems.append("r3 S01 PV2 extra stop state wrong")
    expected_admissions = {
        "original_host_pv1",
        "original_host_pv2",
        "original_desktop_pv1",
        "original_desktop_pv2",
        "rheap_host_2560",
        "rheap_desktop_3520",
        "original_claims_rheap_2560",
        "missing_increment",
    }
    if set(r3["admissions"]) != expected_admissions:
        problems.append("r3 admissions set mismatch")
    for name, item in r3["admissions"].items():
        if item["valid"] or item["current_batch_permitted"]:
            problems.append(f"r3 admission accepted: {name}")
    if r3["admissions"].get("missing_increment", {}).get("reasons") != [
        "increment_missing"
    ]:
        problems.append("r3 missing increment reason wrong")
    direction = r3["pair_direction_controls"]
    if not (
        direction["proofing_first"]["pair_valid"]
        and direction["tiff_first"]["pair_valid"]
        and direction["proofing_first"]["compare"]["max_abs"] == 0
        and direction["tiff_first"]["compare"]["max_abs"] == 0
        and direction["tiff16_same"]["pair_valid"]
        and direction["tiff16_same"]["mode"] == "16bit_same"
        and direction["tiff16_same"]["compare"]["over_line_samples"] == 1
        and all(direction["invalid_sample_rejected"].values())
    ):
        problems.append("r3 pair direction or sample validation wrong")

    r4 = evidence["r4_print_stop"]
    narrow = r4["narrow"]
    if not narrow["valid"] or not narrow["limited_p1_structure_valid"]:
        problems.append("r4 narrow fixture failed")
    if narrow["limited_p1_signed"]:
        problems.append("r4 synthetic narrow must not sign")
    if (
        narrow["full_p1_signed"]
        or narrow["p2_signed"]
        or narrow["p3_signed"]
        or narrow["real_preference_signed"]
        or narrow["product_default_changed"]
    ):
        problems.append("r4 narrow overclaimed")
    if not _all_invalid(
        r4["narrow_counterexamples"], print_stop_audit.narrow_counterexamples()
    ):
        problems.append("r4 narrow counterexample set or result wrong")
    ext = r4["extended"]
    if not ext["valid"] or not ext["stop_maintained"]:
        problems.append("r4 extended fixture failed")
    if not _all_invalid(
        r4["extended_counterexamples"], print_stop_audit.extended_counterexamples()
    ):
        problems.append("r4 extended counterexample set or result wrong")
    if (
        ext["first_failure_excess_mib"],
        ext["recovery_excess_mib"],
        ext["recovery_range_mib"],
        ext["recovery_range_excess_mib"],
    ) != (36, 84, 161, 97):
        problems.append("r4 stop arithmetic mismatch")
    if ext["resume_allowed"] or not ext["drain_plus_94_ok"]:
        problems.append("r4 stop state wrong")
    if r4["restart_valid_controls"] != [True, True]:
        problems.append("r4 restart valid controls failed")

    if not evidence["source_audit"]["all_found"]:
        problems.append(
            "source anchors missing: " + ",".join(evidence["source_audit"]["missing"])
        )
    if len(evidence["source_audit"]["anchors"]) != len(source_audit.ANCHORS):
        problems.append("source anchor count mismatch")
    problems.extend(_scan_signed_true(evidence))
    return problems


def canonical_sha256(evidence):
    payload = json.dumps(
        evidence, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf8")).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, help="new directory for stage1-receipt.json"
    )
    args = parser.parse_args()
    evidence = build_evidence()
    problems = self_check(evidence)
    summary = {
        "format": FORMAT,
        "self_check": "pass" if not problems else "fail",
        "problems": problems,
        "evidence_sha256": canonical_sha256(evidence),
        "r1_study_external_wait": evidence["r1_highlight_qualification"][
            "study_empty_screen"
        ]["external_wait"],
        "r1_positive_eligible": evidence["r1_highlight_qualification"]["cases"][
            "positive_one_stop"
        ]["eligible_for_qualification_review"],
        "r2_origin_detected": evidence["r2_cfa_common_grid"]["probe"][
            "origin_shift_one_pixel"
        ]["detected"],
        "r2_green_detected": evidence["r2_cfa_common_grid"]["probe"][
            "green_black_level_changed"
        ]["detected"],
        "r3_caps": [
            evidence["r3_raw01d"]["budget"]["caps"]["host_cap_mib"],
            evidence["r3_raw01d"]["budget"]["caps"]["desktop_cap_mib"],
        ],
        "r4_stop_excess": [
            evidence["r4_print_stop"]["extended"]["first_failure_excess_mib"],
            evidence["r4_print_stop"]["extended"]["recovery_excess_mib"],
            evidence["r4_print_stop"]["extended"]["recovery_range_excess_mib"],
        ],
        "source_anchors_found": evidence["source_audit"]["all_found"],
        "source_anchor_count": len(evidence["source_audit"]["anchors"]),
    }
    if args.out is not None:
        target = args.out / "stage1-receipt.json"
        try:
            args.out.mkdir(parents=True, exist_ok=True)
            with open(target, "x", encoding="utf8") as handle:
                handle.write(
                    json.dumps(evidence, sort_keys=True, ensure_ascii=False, indent=2)
                    + "\n"
                )
        except FileExistsError:
            print(
                json.dumps(
                    {"error": "receipt_exists", "target": str(target)},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 3
        except OSError as exc:
            print(
                json.dumps(
                    {"error": "output_error", "detail": str(exc)}, ensure_ascii=False
                ),
                file=sys.stderr,
            )
            return 2
        summary["receipt"] = str(target)
    print(json.dumps(summary, sort_keys=True, ensure_ascii=False))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
