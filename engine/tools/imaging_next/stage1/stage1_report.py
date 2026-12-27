"""CR396-STAGE1 synthetic evidence driver.

Runs only CPU synthetic controls and static source anchors.  Writes a
deterministic JSON receipt when --out is given; never opens real RAW files,
camera directories, private paths, GPU or the desktop application.
"""

import argparse
import hashlib
import json
from pathlib import Path

import cfa_probe
import highlight_qualify
import print_stop_audit
import raw01d_audit
import region_gate
import source_audit

FORMAT = "cr396-stage1-evidence-v1"


def build_evidence():
    # R1: study state has no authorized real group; synthetic cases test logic.
    r1_study = highlight_qualify.screen([])
    r1_cases = {}
    for name, record in highlight_qualify.counterexample_cases().items():
        result = highlight_qualify.evaluate_pair(record)
        r1_cases[name] = {
            "eligible_for_qualification_review": result[
                "eligible_for_qualification_review"
            ],
            "reasons": list(result["reasons"]),
            "truth_status": result["truth_status"],
        }
    r1_screen_synthetic = highlight_qualify.screen(
        list(highlight_qualify.counterexample_cases().values())
    )

    # R2: CFA probe and region/denominator/delta gate.
    r2_probe = cfa_probe.probe_results()
    r2_gate = {}
    for name, spec in region_gate.gate_fixtures().items():
        result = region_gate.nomination_gate(spec)
        r2_gate[name] = {
            "statistical_pass": result["statistical_pass"],
            "nomination_allowed": result["nomination_allowed"],
            "real_error_signed": result["real_error_signed"],
            "reasons": list(result["reasons"]),
            "ci_upper": None if result["ci"] is None else result["ci"]["upper"],
        }
    r2_group_demo = region_gate.group_vs_pixel_demo()

    # R3: RAW01D budget, thresholds, S01/S02 and path controls.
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
    ):
        record = raw01d_audit.base_record(
            heap=heap,
            increment_mib=inc,
            baseline_commit=baseline,
            historical_only=historical,
        )
        result = raw01d_audit.admit_record(record, mode)
        r3_admissions[name] = {
            "valid": result["valid"],
            "reasons": list(result["reasons"]),
            "admitted": None
            if result["decision"] is None
            else result["decision"]["admitted"],
            "current_batch_permitted": result["current_batch_permitted"],
        }

    # R4: #395 limited narrow signoff and PRINT-INPUTS extended stop.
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
            "cases": r1_cases,
        },
        "r2_cfa_common_grid": {
            "probe": r2_probe,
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
        },
        "r4_print_stop": {
            "narrow": r4_narrow,
            "narrow_counterexamples": r4_narrow_cases,
            "extended": r4_extended,
            "extended_counterexamples": r4_extended_cases,
        },
        "source_audit": r5_source,
    }


def _all_invalid(cases):
    return all(not item["valid"] for item in cases.values())


def self_check(evidence):
    problems = []
    r1 = evidence["r1_highlight_qualification"]
    if not r1["study_empty_screen"]["external_wait"]:
        problems.append("r1 study must be external_wait")
    if r1["study_empty_screen"]["qualified_count"] != 0:
        problems.append("r1 qualified count must be 0")
    if not r1["cases"]["positive_one_stop"]["eligible_for_qualification_review"]:
        problems.append("r1 positive control must pass logic")
    for name, case in r1["cases"].items():
        if name == "positive_one_stop":
            continue
        if case["eligible_for_qualification_review"]:
            problems.append(f"r1 counterexample accepted: {name}")
    if r1["synthetic_screen"]["qualified_count"] != 0:
        problems.append("r1 synthetic screen must not count truth")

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
    if probe["baseline"]["aa_same_seed_max_abs_code_diff"] != 0.0:
        problems.append("r2 A/A same seed not identical")
    if not probe["baseline"]["aa_other_seed_mean_abs_code_diff"] > 0:
        problems.append("r2 A/A other seed not nonzero")
    gate = r2["gate"]
    if not gate["positive"]["nomination_allowed"]:
        problems.append("r2 gate positive failed")
    if gate["zero_effect"]["statistical_pass"]:
        problems.append("r2 zero effect passed")
    if gate["boundary_exact_minus_delta"]["statistical_pass"]:
        problems.append("r2 exact boundary passed")
    for name, case in gate.items():
        if name == "positive":
            continue
        if case["nomination_allowed"]:
            problems.append(f"r2 gate counterexample nominated: {name}")
    if (
        gate["synthetic_cfa"]["statistical_pass"] is not True
        or gate["synthetic_cfa"]["nomination_allowed"]
    ):
        problems.append("r2 synthetic cfa must pass stats rule but never nominate")
    demo = r2["group_vs_pixel"]
    if demo["group_rule_pass"] or not demo["pixel_rule_pass"]:
        problems.append("r2 group vs pixel demo wrong")

    r3 = evidence["r3_raw01d"]
    caps = r3["budget"]["caps"]
    if caps["host_cap_mib"] != "3477.24" or caps["desktop_cap_mib"] != "4050.40":
        problems.append("r3 caps mismatch")
    if (
        caps["conservative_integer"]["host_cap_mib"] != 3476
        or caps["conservative_integer"]["desktop_cap_mib"] != 4049
    ):
        problems.append("r3 conservative caps mismatch")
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
    if not _all_invalid(r3["path_counterexamples"]):
        problems.append("r3 path counterexample accepted")
    if not _all_invalid(r3["pair_counterexamples"]):
        problems.append("r3 pair counterexample accepted")
    if not r3["s01_public_summary"]["pixel_count_matches"]:
        problems.append("r3 S01 pixel product mismatch")
    if (
        not r3["s01_public_summary"]["pv1_over_line"]
        or not r3["s01_public_summary"]["pv2_zero_diff"]
    ):
        problems.append("r3 S01 PV summary wrong")
    if r3["s01_public_summary"]["stop_s02"]["resume_allowed"]:
        problems.append("r3 S02 resume allowed")
    for name in (
        "original_host_pv1",
        "original_host_pv2",
        "original_desktop_pv1",
        "original_desktop_pv2",
        "original_claims_rheap_2560",
    ):
        if (
            r3["admissions"][name]["valid"]
            or r3["admissions"][name]["current_batch_permitted"]
        ):
            problems.append(f"r3 admission accepted: {name}")
    for name in ("rheap_host_2560", "rheap_desktop_3520"):
        if r3["admissions"][name]["current_batch_permitted"]:
            problems.append(f"r3 rheap became current permission: {name}")

    r4 = evidence["r4_print_stop"]
    if not r4["narrow"]["valid"] or not r4["narrow"]["limited_p1_signed"]:
        problems.append("r4 narrow fixture failed")
    if (
        r4["narrow"]["full_p1_signed"]
        or r4["narrow"]["p2_signed"]
        or r4["narrow"]["p3_signed"]
        or r4["narrow"]["real_preference_signed"]
    ):
        problems.append("r4 narrow overclaimed")
    if not _all_invalid(r4["narrow_counterexamples"]):
        problems.append("r4 narrow counterexample accepted")
    if not r4["extended"]["valid"]:
        problems.append("r4 extended fixture failed")
    if not _all_invalid(r4["extended_counterexamples"]):
        problems.append("r4 extended counterexample accepted")
    ext = r4["extended"]
    if (
        ext["first_failure_excess_mib"],
        ext["recovery_excess_mib"],
        ext["recovery_range_mib"],
        ext["recovery_range_excess_mib"],
    ) != (36, 84, 161, 97):
        problems.append("r4 stop arithmetic mismatch")
    if ext["resume_allowed"] or not ext["drain_plus_94_ok"]:
        problems.append("r4 stop state wrong")

    if not evidence["source_audit"]["all_found"]:
        problems.append(
            "source anchors missing: " + ",".join(evidence["source_audit"]["missing"])
        )
    return problems


def canonical_sha256(evidence):
    payload = json.dumps(
        evidence, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf8")).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="directory for stage1-receipt.json")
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
        args.out.mkdir(parents=True, exist_ok=True)
        target = args.out / "stage1-receipt.json"
        target.write_text(
            json.dumps(evidence, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
            encoding="utf8",
        )
        summary["receipt"] = str(target)
    print(json.dumps(summary, sort_keys=True, ensure_ascii=False))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
