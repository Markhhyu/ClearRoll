"""CR396-STAGE1 synthetic evidence driver.

Runs only CPU synthetic controls and static source anchors.  Writes one new,
exclusive JSON receipt when --out is given; never overwrites an existing file.
It never opens real RAW files, camera directories, private paths, GPU or the
desktop application, and it never issues real signoff or nomination.
"""

import argparse
import hashlib
import json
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


def self_check(evidence):
    problems = []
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
