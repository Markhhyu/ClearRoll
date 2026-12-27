"""CR396-STAGE1 R4: #395 limited P1 signoff and original extended stop audit.

The module checks the public #395 numbers and the PRINT-INPUTS stop arithmetic.
It never reopens the stopped batch, pieces partial grids, or upgrades the
limited single-image signoff to full P1/P2/P3 or real preference.
"""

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


def narrow_fixture():
    arms = {
        "A": {
            "source": "lut_no_stroke",
            "stroke": False,
            "lut": True,
            "optical": False,
            "fusion": False,
            "sampling": True,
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
    return {
        "claim": "limited_single_image_p1_narrow",
        "arms": arms,
        "metrics": dict(NARROW_EXPECTED),
        "fusion_max_diff": 1,
    }


def _check_arms(arms, reasons):
    if type(arms) is not dict:
        reasons.add("arms_missing")
        return
    required = {
        "A": {
            "source": "lut_no_stroke",
            "stroke": False,
            "lut": True,
            "optical": False,
        },
        "B": {
            "source": "active_optical_zero",
            "stroke": False,
            "lut": False,
            "optical": True,
        },
        "C": {
            "source": "same_optical_stroke",
            "stroke": True,
            "lut": False,
            "optical": True,
        },
        "Q": {
            "source": "same_optical_mirror_stroke",
            "stroke": True,
            "lut": False,
            "optical": True,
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
    for name, expected in required.items():
        arm = arms.get(name)
        if type(arm) is not dict:
            reasons.add("missing_B_stops" if name == "B" else "missing_arm")
            continue
        for key, value in expected.items():
            if arm.get(key) != value:
                reasons.add(f"arm_{name}_mismatch")
    b = arms.get("B")
    if type(b) is not dict:
        return
    if b.get("zero_ev_clear") is True or b.get("source") == "zero_ev_clear":
        reasons.add("zero_ev_clear_cannot_substitute_B")
    if b.get("activation_request") != "C" or b.get("clear_check_passed") is not True:
        reasons.add("B_activation_not_verified")
    if (
        b.get("zero_map_verified") is not True
        or b.get("upload_readback_values") != 76800
        or b.get("upload_readback_bytes") != 307200
        or b.get("all_positive_zero") is not True
        or b.get("actual_sampling") is not True
    ):
        reasons.add("B_zero_map_not_verified")


def _check_metrics(metrics, fusion_max_diff, reasons):
    if type(metrics) is not dict:
        reasons.add("metrics_missing")
        return
    for key, expected in NARROW_EXPECTED.items():
        if metrics.get(key) != expected:
            reasons.add("narrow_metric_mismatch")
            break
    if metrics.get("far_field_pixels", 0) * 3 != metrics.get("far_field_components"):
        reasons.add("far_field_component_mismatch")
    if metrics.get("changed_components", 0) > metrics.get("far_field_components", 0):
        reasons.add("changed_exceeds_components")
    if metrics.get("p95", 0) > metrics.get("peak", 0):
        reasons.add("p95_exceeds_peak")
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
    if fusion_max_diff != 1:
        reasons.add("fusion_vs_separate_exceeds_one_code")


def verify_narrow(record):
    """Audit a limited single-image P1 narrow record; never sign full P1."""
    reasons = set()
    if type(record) is not dict:
        raise ValueError("record must be a dict")
    claim = record.get("claim")
    if claim not in NARROW_CLAIMS:
        reasons.add("claim_out_of_scope")
    _check_arms(record.get("arms"), reasons)
    _check_metrics(record.get("metrics"), record.get("fusion_max_diff"), reasons)
    return {
        "format": FORMAT,
        "valid": not reasons,
        "reasons": tuple(sorted(reasons)),
        "claim": claim,
        "limited_p1_signed": not reasons and claim in NARROW_CLAIMS,
        "full_p1_signed": False,
        "p2_signed": False,
        "p3_signed": False,
        "real_preference_signed": False,
        "product_default_changed": False,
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

    def drop_arm(name):
        record = narrow_fixture()
        del record["arms"][name]
        return record

    cases["missing_B"] = drop_arm("B")
    cases["B_zero_ev_clear"] = clone(
        **{"arm:B:source": "zero_ev_clear", "arm:B:zero_ev_clear": True}
    )
    cases["B_not_activated"] = clone(**{"arm:B:clear_check_passed": False})
    cases["B_wrong_activation_request"] = clone(
        **{"arm:B:activation_request": "zero_ev"}
    )
    cases["B_no_readback"] = clone(**{"arm:B:upload_readback_values": 0})
    cases["B_not_sampling"] = clone(**{"arm:B:actual_sampling": False})
    cases["B_not_all_zero"] = clone(**{"arm:B:all_positive_zero": False})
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
    cases["claim_full_p1"] = clone(claim="full_p1")
    cases["claim_p2"] = clone(claim="p2")
    cases["claim_p3"] = clone(claim="p3")
    cases["claim_real_preference"] = clone(claim="real_preference")
    cases["claim_product_default"] = clone(claim="product_default")
    return cases


def extended_fixture():
    return {
        "claim": "limited_single_image_p1_narrow",
        "record": dict(EXTENDED_EXPECTED),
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


def verify_extended(record):
    """Audit the PRINT-INPUTS stop arithmetic and restart conditions."""
    reasons = set()
    if type(record) is not dict:
        raise ValueError("record must be a dict")
    values = record.get("record")
    if type(values) is not dict:
        reasons.add("stop_record_missing")
        values = {}
    for key, expected in EXTENDED_EXPECTED.items():
        if values.get(key) != expected:
            reasons.add("stop_arithmetic_mismatch")
            break
    reference = values.get("reference_mib", 0)
    margin = values.get("margin_mib", 0)
    first_max = values.get("first_window_max_mib", 0)
    recovery_min = values.get("recovery_min_mib", 0)
    recovery_max = values.get("recovery_max_mib", 0)
    peak_limit = values.get("recovery_peak_limit_mib", 0)
    range_limit = values.get("range_limit_mib", 0)
    first_excess = first_max - (reference + margin)
    recovery_excess = recovery_max - peak_limit
    recovery_range = recovery_max - recovery_min
    range_excess = recovery_range - range_limit
    if first_excess <= 0:
        reasons.add("first_window_not_over")
    if recovery_excess <= 0:
        reasons.add("recovery_peak_not_over")
    if range_excess <= 0:
        reasons.add("recovery_range_not_over")
    drain_ok = values.get("drain_plus_mib", 0) <= values.get("drain_limit_mib", 0)
    if not drain_ok:
        reasons.add("drain_arithmetic_mismatch")
    if record.get("pass_by_drain_only") is True:
        reasons.add("drain_pass_does_not_waive_admission")
    if record.get("pieced_batches") is True:
        reasons.add("batch_piecing_forbidden")
    if record.get("filled_missing_grids") is True:
        reasons.add("grid_filling_forbidden")
    if record.get("resumed_old_batch") is True:
        reasons.add("old_batch_resume_forbidden")
    if record.get("same_unstable_condition_retry") is True:
        reasons.add("retry_under_same_condition_forbidden")
    if record.get("batch_invalid") is not True:
        reasons.add("batch_must_remain_invalid")
    if record.get("resume_allowed") is not False:
        reasons.add("resume_must_stay_false")
    if record.get("claim") not in NARROW_CLAIMS:
        reasons.add("claim_out_of_scope")
    if record.get("restart_requested") is True:
        new_env = record.get("new_independent_stable_environment") is True
        new_method = record.get("new_method_distinguishing_cause") is True
        reapproved = record.get("budget_and_safety_reapproved") is True
        if not ((new_env or new_method) and reapproved):
            reasons.add("restart_conditions_not_met")
    return {
        "format": FORMAT,
        "valid": not reasons,
        "reasons": tuple(sorted(reasons)),
        "stop_maintained": True,
        "resume_allowed": False,
        "first_failure_excess_mib": first_excess,
        "recovery_excess_mib": recovery_excess,
        "recovery_range_mib": recovery_range,
        "recovery_range_excess_mib": range_excess,
        "drain_plus_94_ok": drain_ok,
        "drain_does_not_waive_admission": True,
        "limited_signoff_only": True,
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
    return cases
