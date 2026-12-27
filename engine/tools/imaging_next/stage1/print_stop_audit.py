"""CR396-STAGE1 R4: #395 limited P1 audit and original extended stop arithmetic.

The module checks the public #395 numbers and the PRINT-INPUTS stop arithmetic.
It never reopens the stopped batch, pieces partial grids, upgrades the limited
single-image record to full P1/P2/P3 or real preference, and never issues a
signoff from a synthetic fixture.
"""

import copy

FORMAT = "cr396-stage1-print-stop-audit-v1"

NARROW_EXPECTED = {
    "far_field_pixels": 20706,
    "far_field_components": 62118,
    "changed_components": 61689,
    "p95": 506,
    "peak": 519,
    "worst_position": [176, 0, "B"],
    "worst_signed_diff": -519,
    "c_minus_b_far_pixels": 0,
    "q_minus_b_far_pixels": 0,
    "c_minus_b_whole_pixels": 1017,
    "q_minus_b_whole_pixels": 1019,
    "c_center_green_mean": -31174,
    "q_center_green_mean": -30921.286,
    "b_minus_s": 0,
    "s_minus_f_pixels": 407,
    "s_minus_f_peak": 1,
    "s_minus_f_far_pixels": 337,
    "f_minus_a_far_p95": 506,
    "f_minus_a_far_peak": 519,
    "f_minus_a_far_changed_components": 61690,
    "c_minus_a_far_pixels": 20706,
    "q_minus_a_far_pixels": 20706,
}
NARROW_ARMS_EXPECTED = {
    "A": {
        "source": "lut_no_stroke",
        "stroke": False,
        "lut": True,
        "optical": False,
        "fusion": False,
        "sampling": False,
    },
    "B": {
        "source": "active_optical_zero",
        "stroke": False,
        "lut": False,
        "optical": True,
        "fusion": False,
        "sampling": True,
        "activation_request": "C",
        "clear_check_passed": True,
        "zero_map_verified": True,
        "upload_readback_values": 76800,
        "upload_readback_bytes": 307200,
        "all_positive_zero": True,
        "actual_sampling": True,
        "zero_ev_clear": False,
    },
    "C": {
        "source": "same_optical_stroke",
        "stroke": True,
        "lut": False,
        "optical": True,
        "fusion": False,
        "sampling": True,
    },
    "Q": {
        "source": "same_optical_mirror_stroke",
        "stroke": True,
        "lut": False,
        "optical": True,
        "fusion": False,
        "sampling": True,
    },
    "S": {
        "source": "skip_lut_and_fusion",
        "stroke": False,
        "lut": False,
        "optical": True,
        "fusion": False,
        "sampling": False,
    },
    "F": {
        "source": "skip_lut_only",
        "stroke": False,
        "lut": False,
        "optical": True,
        "fusion": True,
        "sampling": False,
    },
}
NARROW_CLAIMS = ("limited_single_image_p1_narrow",)
EXTENDED_EXPECTED = {
    "reference_mib": 2503,
    "first_window_max_mib": 2603,
    "margin_mib": 64,
    "recovery_min_mib": 2490,
    "recovery_max_mib": 2651,
    "recovery_peak_limit_mib": 2567,
    "range_limit_mib": 64,
    "drain_plus_mib": 94,
    "drain_limit_mib": 128,
    "completed_grids": 9,
    "planned_grids": 12,
    "failed_at_grid": 10,
}
EXTENDED_FLAGS = (
    "batch_invalid",
    "resume_allowed",
    "pass_by_drain_only",
    "pieced_batches",
    "filled_missing_grids",
    "resumed_old_batch",
    "same_unstable_condition_retry",
    "restart_requested",
    "new_independent_stable_environment",
    "new_method_distinguishing_cause",
    "budget_and_safety_reapproved",
)
EXTENDED_RECORD_FIELDS = tuple(EXTENDED_EXPECTED)
EXTENDED_TOP_FIELDS = ("claim", "evidence_kind", "record") + EXTENDED_FLAGS


def narrow_fixture():
    return {
        "claim": "limited_single_image_p1_narrow",
        "evidence_kind": "synthetic_fixture",
        "arms": copy.deepcopy(NARROW_ARMS_EXPECTED),
        "metrics": copy.deepcopy(NARROW_EXPECTED),
        "fusion_max_diff": 1,
    }


def _is_int(value):
    return type(value) is int


def _is_num(value):
    return type(value) in (int, float)


def _check_arms(arms, reasons):
    if type(arms) is not dict:
        reasons.add("arms_missing")
        return
    for name, expected in NARROW_ARMS_EXPECTED.items():
        arm = arms.get(name)
        if type(arm) is not dict:
            reasons.add("missing_B_stops" if name == "B" else "missing_arm")
            continue
        if set(arm) != set(expected):
            reasons.add(f"arm_{name}_field_set_mismatch")
        for key, value in expected.items():
            actual = arm.get(key)
            if type(actual) is not type(value) or actual != value:
                reasons.add(f"arm_{name}_mismatch")
        if name == "B":
            if arm.get("zero_ev_clear") is True or arm.get("source") == "zero_ev_clear":
                reasons.add("zero_ev_clear_cannot_substitute_B")
            if (
                arm.get("activation_request") != "C"
                or arm.get("clear_check_passed") is not True
            ):
                reasons.add("B_activation_not_verified")
            if (
                arm.get("zero_map_verified") is not True
                or arm.get("upload_readback_values") != 76800
                or arm.get("upload_readback_bytes") != 307200
                or arm.get("all_positive_zero") is not True
                or arm.get("actual_sampling") is not True
            ):
                reasons.add("B_zero_map_not_verified")
    for name in arms:
        if name not in NARROW_ARMS_EXPECTED:
            reasons.add("unknown_arm")


def _check_metrics(metrics, fusion_max_diff, reasons):
    if type(metrics) is not dict:
        reasons.add("metrics_missing")
        return
    if set(metrics) != set(NARROW_EXPECTED):
        reasons.add("metric_field_set_mismatch")
    for key, expected in NARROW_EXPECTED.items():
        actual = metrics.get(key)
        if isinstance(expected, list):
            if type(actual) is not list or len(actual) != len(expected):
                reasons.add("narrow_metric_mismatch")
                continue
            for a, b in zip(actual, expected):
                if type(a) is not type(b) or a != b:
                    reasons.add("narrow_metric_mismatch")
                    break
        elif type(actual) is not type(expected) or actual != expected:
            reasons.add("narrow_metric_mismatch")
    position = metrics.get("worst_position")
    if (
        type(position) is not list
        or len(position) != 3
        or type(position[0]) is not int
        or type(position[1]) is not int
        or position[0] < 0
        or position[1] < 0
        or position[2] not in ("R", "G", "B")
    ):
        reasons.add("worst_position_invalid")
    if metrics.get("far_field_pixels", 0) * 3 != metrics.get("far_field_components"):
        reasons.add("far_field_component_mismatch")
    if metrics.get("changed_components", 0) > metrics.get("far_field_components", 0):
        reasons.add("changed_exceeds_components")
    if metrics.get("p95", 0) > metrics.get("peak", 0):
        reasons.add("p95_exceeds_peak")
    if metrics.get("worst_signed_diff", 0) != -metrics.get("peak", 0):
        reasons.add("worst_signed_diff_mismatch")
    if metrics.get("s_minus_f_far_pixels", 0) > metrics.get("s_minus_f_pixels", 0):
        reasons.add("far_field_exceeds_full")
    if (
        abs(
            metrics.get("f_minus_a_far_changed_components", 0)
            - metrics.get("changed_components", 0)
        )
        != 1
    ):
        reasons.add("decomposition_off_by_more_than_one")
    if (
        metrics.get("c_minus_b_far_pixels") != 0
        or metrics.get("q_minus_b_far_pixels") != 0
    ):
        reasons.add("stroke_changed_far_field")
    if (
        metrics.get("c_minus_a_far_pixels", 0) <= 0
        or metrics.get("q_minus_a_far_pixels", 0) <= 0
    ):
        reasons.add("missing_C_minus_A_far_field")
    if type(fusion_max_diff) is not int or fusion_max_diff != 1:
        reasons.add("fusion_vs_separate_exceeds_one_code")


def verify_narrow(record):
    """Audit the limited single-image record; never issues real signoff."""
    reasons = set()
    if type(record) is not dict:
        raise ValueError("record must be a dict")
    for key in record:
        if key not in ("claim", "evidence_kind", "arms", "metrics", "fusion_max_diff"):
            reasons.add("unknown_record_field")
    if record.get("evidence_kind") not in ("synthetic_fixture", "public_report_audit"):
        reasons.add("evidence_kind_invalid")
    claim = record.get("claim")
    if claim not in NARROW_CLAIMS:
        reasons.add("claim_out_of_scope")
    _check_arms(record.get("arms"), reasons)
    _check_metrics(record.get("metrics"), record.get("fusion_max_diff"), reasons)
    valid = not reasons
    return {
        "format": FORMAT,
        "valid": valid,
        "reasons": tuple(sorted(reasons)),
        "claim": claim,
        "evidence_kind": record.get("evidence_kind"),
        "limited_p1_structure_valid": valid and claim in NARROW_CLAIMS,
        "limited_p1_signed": False,
        "full_p1_signed": False,
        "p2_signed": False,
        "p3_signed": False,
        "real_preference_signed": False,
        "product_default_changed": False,
        "signoff_reason": "stage1_audit_does_not_issue_signoff",
    }


def narrow_counterexamples():
    cases = {}

    def clone(**changes):
        record = narrow_fixture()
        for key, value in changes.items():
            if key.startswith("metric:"):
                record["metrics"][key.split(":", 1)[1]] = value
            elif key.startswith("arm:"):
                _, name, field = key.split(":")
                record["arms"][name][field] = value
            else:
                record[key] = value
        return record

    def drop_arm_field(name, field):
        record = narrow_fixture()
        del record["arms"][name][field]
        return record

    def drop_arm(name):
        record = narrow_fixture()
        del record["arms"][name]
        return record

    cases["missing_B"] = drop_arm("B")
    cases["B_zero_ev_clear"] = clone(
        **{"arm:B:source": "zero_ev_clear", "arm:B:zero_ev_clear": True}
    )
    cases["B_fusion_true"] = clone(**{"arm:B:fusion": True})
    cases["B_sampling_false"] = clone(**{"arm:B:sampling": False})
    cases["B_missing_fusion"] = drop_arm_field("B", "fusion")
    cases["B_missing_sampling"] = drop_arm_field("B", "sampling")
    cases["B_not_activated"] = clone(**{"arm:B:clear_check_passed": False})
    cases["B_wrong_activation_request"] = clone(
        **{"arm:B:activation_request": "zero_ev"}
    )
    cases["B_no_readback"] = clone(**{"arm:B:upload_readback_values": 0})
    cases["B_not_sampling"] = clone(**{"arm:B:actual_sampling": False})
    cases["B_not_all_zero"] = clone(**{"arm:B:all_positive_zero": False})
    cases["C_fusion_true"] = clone(**{"arm:C:fusion": True})
    cases["C_sampling_false"] = clone(**{"arm:C:sampling": False})
    cases["C_missing_fusion"] = drop_arm_field("C", "fusion")
    cases["C_missing_sampling"] = drop_arm_field("C", "sampling")
    cases["Q_fusion_true"] = clone(**{"arm:Q:fusion": True})
    cases["Q_sampling_false"] = clone(**{"arm:Q:sampling": False})
    cases["Q_missing_sampling"] = drop_arm_field("Q", "sampling")
    cases["A_sampling_true"] = clone(**{"arm:A:sampling": True})
    cases["worst_position_changed"] = clone(**{"metric:worst_position": [32, 0, "B"]})
    cases["worst_position_type"] = clone(**{"metric:worst_position": [176, 0, "G"]})
    cases["C_minus_B_far_nonzero"] = clone(**{"metric:c_minus_b_far_pixels": 5})
    cases["Q_minus_B_far_nonzero"] = clone(**{"metric:q_minus_b_far_pixels": 1})
    cases["C_minus_A_far_zero"] = clone(**{"metric:c_minus_a_far_pixels": 0})
    cases["fusion_diff_2"] = clone(fusion_max_diff=2)
    cases["far_field_component_mismatch"] = clone(
        **{"metric:far_field_components": 62117}
    )
    cases["p95_over_peak"] = clone(**{"metric:p95": 520})
    cases["B_minus_S_nonzero"] = clone(**{"metric:b_minus_s": 1})
    cases["S_minus_F_peak_2"] = clone(**{"metric:s_minus_f_peak": 2})
    cases["decomposition_mismatch"] = clone(
        **{"metric:f_minus_a_far_changed_components": 61689}
    )
    cases["unknown_metric_field"] = clone(**{"metric:extra": 1})
    cases["unknown_arm_field"] = clone(**{"arm:B:extra": 1})
    cases["claim_full_p1"] = clone(claim="full_p1")
    cases["claim_p2"] = clone(claim="p2")
    cases["claim_p3"] = clone(claim="p3")
    cases["claim_real_preference"] = clone(claim="real_preference")
    cases["claim_product_default"] = clone(claim="product_default")
    return cases


def extended_fixture():
    return {
        "claim": "limited_single_image_p1_narrow",
        "evidence_kind": "synthetic_fixture",
        "record": copy.deepcopy(EXTENDED_EXPECTED),
        "batch_invalid": True,
        "resume_allowed": False,
        "pass_by_drain_only": False,
        "pieced_batches": False,
        "filled_missing_grids": False,
        "resumed_old_batch": False,
        "same_unstable_condition_retry": False,
        "restart_requested": False,
        "new_independent_stable_environment": False,
        "new_method_distinguishing_cause": False,
        "budget_and_safety_reapproved": False,
    }


def _check_extended_flags(record, reasons):
    for key in EXTENDED_FLAGS:
        if key not in record:
            reasons.add("missing_stop_declaration")
        elif type(record[key]) is not bool:
            reasons.add("invalid_stop_declaration")
    if reasons:
        return
    if record["batch_invalid"] is not True:
        reasons.add("batch_must_remain_invalid")
    if record["resume_allowed"] is not False:
        reasons.add("resume_must_stay_false")
    if record["pass_by_drain_only"] is True:
        reasons.add("drain_pass_does_not_waive_admission")
    if record["pieced_batches"] is True:
        reasons.add("batch_piecing_forbidden")
    if record["filled_missing_grids"] is True:
        reasons.add("grid_filling_forbidden")
    if record["resumed_old_batch"] is True:
        reasons.add("old_batch_resume_forbidden")
    if record["same_unstable_condition_retry"] is True:
        reasons.add("retry_under_same_condition_forbidden")
    if record["restart_requested"] is True:
        new_env = record["new_independent_stable_environment"] is True
        new_method = record["new_method_distinguishing_cause"] is True
        reapproved = record["budget_and_safety_reapproved"] is True
        if not ((new_env or new_method) and reapproved):
            reasons.add("restart_conditions_not_met")


def _check_extended_record(values, reasons):
    if type(values) is not dict:
        reasons.add("stop_record_missing")
        return
    if set(values) != set(EXTENDED_RECORD_FIELDS):
        reasons.add("stop_record_field_set_mismatch")
    for key, expected in EXTENDED_EXPECTED.items():
        actual = values.get(key)
        if type(actual) is not int or actual != expected:
            reasons.add("stop_arithmetic_mismatch")
            break
    reference = values.get("reference_mib", 0)
    margin = values.get("margin_mib", 0)
    first_max = values.get("first_window_max_mib", 0)
    recovery_min = values.get("recovery_min_mib", 0)
    recovery_max = values.get("recovery_max_mib", 0)
    peak_limit = values.get("recovery_peak_limit_mib", 0)
    range_limit = values.get("range_limit_mib", 0)
    if (
        not all(
            type(v) is int
            for v in (
                reference,
                margin,
                first_max,
                recovery_min,
                recovery_max,
                peak_limit,
                range_limit,
            )
        )
        or first_max - (reference + margin) != 36
        or recovery_max - peak_limit != 84
        or recovery_max - recovery_min != 161
        or (recovery_max - recovery_min) - range_limit != 97
    ):
        reasons.add("stop_arithmetic_mismatch")
    drain_plus = values.get("drain_plus_mib")
    drain_limit = values.get("drain_limit_mib")
    if (
        type(drain_plus) is not int
        or type(drain_limit) is not int
        or drain_plus > drain_limit
    ):
        reasons.add("drain_arithmetic_mismatch")


def verify_extended(record):
    """Audit the PRINT-INPUTS stop arithmetic and restart conditions."""
    reasons = set()
    if type(record) is not dict:
        raise ValueError("record must be a dict")
    for key in record:
        if key not in EXTENDED_TOP_FIELDS:
            reasons.add("unknown_record_field")
    if record.get("evidence_kind") not in ("synthetic_fixture", "public_report_audit"):
        reasons.add("evidence_kind_invalid")
    if record.get("claim") not in NARROW_CLAIMS:
        reasons.add("claim_out_of_scope")
    _check_extended_flags(record, reasons)
    _check_extended_record(record.get("record"), reasons)
    valid = not reasons
    values = record.get("record") if type(record.get("record")) is dict else {}
    reference = values.get("reference_mib", 0)
    margin = values.get("margin_mib", 0)
    first_max = values.get("first_window_max_mib", 0)
    recovery_min = values.get("recovery_min_mib", 0)
    recovery_max = values.get("recovery_max_mib", 0)
    peak_limit = values.get("recovery_peak_limit_mib", 0)
    range_limit = values.get("range_limit_mib", 0)
    drain_plus = values.get("drain_plus_mib", 0)
    drain_limit = values.get("drain_limit_mib", 0)
    return {
        "format": FORMAT,
        "valid": valid,
        "reasons": tuple(sorted(reasons)),
        "stop_maintained": valid,
        "resume_allowed": False,
        "first_failure_excess_mib": first_max - (reference + margin),
        "recovery_excess_mib": recovery_max - peak_limit,
        "recovery_range_mib": recovery_max - recovery_min,
        "recovery_range_excess_mib": (recovery_max - recovery_min) - range_limit,
        "drain_plus_94_ok": type(drain_plus) is int
        and type(drain_limit) is int
        and drain_plus <= drain_limit,
        "drain_does_not_waive_admission": True,
        "limited_signoff_only": True,
        "limited_p1_signed": False,
        "signoff_reason": "stage1_audit_does_not_issue_signoff",
    }


def extended_counterexamples():
    cases = {}

    def clone(**changes):
        record = extended_fixture()
        for key, value in changes.items():
            if key.startswith("record:"):
                record["record"][key.split(":", 1)[1]] = value
            else:
                record[key] = value
        return record

    cases["pass_by_drain_only"] = clone(pass_by_drain_only=True)
    cases["pieced_batches"] = clone(pieced_batches=True)
    cases["filled_missing_grids"] = clone(filled_missing_grids=True)
    cases["resumed_old_batch"] = clone(resumed_old_batch=True)
    cases["same_condition_retry"] = clone(same_unstable_condition_retry=True)
    cases["batch_marked_valid"] = clone(batch_invalid=False)
    cases["resume_marked_allowed"] = clone(resume_allowed=True)
    cases["claim_full_p1"] = clone(claim="full_p1")
    cases["claim_p2"] = clone(claim="p2")
    cases["claim_p3"] = clone(claim="p3")
    cases["claim_real_preference"] = clone(claim="real_preference")
    cases["restart_without_conditions"] = clone(restart_requested=True)
    cases["restart_without_reapproval"] = clone(
        restart_requested=True,
        new_independent_stable_environment=True,
        budget_and_safety_reapproved=False,
    )
    cases["first_window_arithmetic"] = clone(**{"record:first_window_max_mib": 2567})
    cases["recovery_arithmetic"] = clone(**{"record:recovery_max_mib": 2567})
    cases["range_arithmetic"] = clone(**{"record:recovery_min_mib": 2587})
    cases["wrong_reference"] = clone(**{"record:reference_mib": 2500})
    for flag in EXTENDED_FLAGS:
        record = extended_fixture()
        del record[flag]
        cases[f"missing_{flag}"] = record
    cases["unknown_top_field"] = clone(extra=True)
    cases["unknown_record_field"] = clone(**{"record:extra": 1})
    return cases
