"""R4 #395 limited signoff and PRINT-INPUTS stop arithmetic tests."""

import sys
import unittest
from pathlib import Path

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import print_stop_audit as ps


class PrintStopAudit(unittest.TestCase):
    def test_narrow_fixture_and_scope(self):
        result = ps.verify_narrow(ps.narrow_fixture())
        self.assertTrue(result["valid"])
        self.assertEqual(result["reasons"], ())
        self.assertTrue(result["limited_p1_signed"])
        self.assertFalse(result["full_p1_signed"])
        self.assertFalse(result["p2_signed"])
        self.assertFalse(result["p3_signed"])
        self.assertFalse(result["real_preference_signed"])
        self.assertFalse(result["product_default_changed"])

    def test_narrow_counterexamples(self):
        expected = {
            "missing_B": "missing_B_stops",
            "B_zero_ev_clear": "zero_ev_clear_cannot_substitute_B",
            "B_not_activated": "B_activation_not_verified",
            "B_wrong_activation_request": "B_activation_not_verified",
            "B_no_readback": "B_zero_map_not_verified",
            "B_not_sampling": "B_zero_map_not_verified",
            "B_not_all_zero": "B_zero_map_not_verified",
            "C_minus_B_far_nonzero": "stroke_changed_far_field",
            "Q_minus_B_far_nonzero": "stroke_changed_far_field",
            "C_minus_A_far_zero": "missing_C_minus_A_far_field",
            "fusion_diff_2": "fusion_vs_separate_exceeds_one_code",
            "far_field_component_mismatch": "far_field_component_mismatch",
            "p95_over_peak": "p95_exceeds_peak",
            "B_minus_S_nonzero": "narrow_metric_mismatch",
            "S_minus_F_peak_2": "narrow_metric_mismatch",
            "decomposition_mismatch": "decomposition_off_by_more_than_one",
            "claim_full_p1": "claim_out_of_scope",
            "claim_p2": "claim_out_of_scope",
            "claim_p3": "claim_out_of_scope",
            "claim_real_preference": "claim_out_of_scope",
            "claim_product_default": "claim_out_of_scope",
        }
        cases = ps.narrow_counterexamples()
        for name, reason in expected.items():
            with self.subTest(case=name):
                result = ps.verify_narrow(cases[name])
                self.assertFalse(result["valid"])
                self.assertIn(reason, result["reasons"])
                self.assertFalse(result["full_p1_signed"])

    def test_extended_stop_arithmetic(self):
        result = ps.verify_extended(ps.extended_fixture())
        self.assertTrue(result["valid"])
        self.assertEqual(result["reasons"], ())
        self.assertEqual(result["first_failure_excess_mib"], 36)
        self.assertEqual(result["recovery_excess_mib"], 84)
        self.assertEqual(result["recovery_range_mib"], 161)
        self.assertEqual(result["recovery_range_excess_mib"], 97)
        self.assertTrue(result["drain_plus_94_ok"])
        self.assertTrue(result["drain_does_not_waive_admission"])
        self.assertTrue(result["stop_maintained"])
        self.assertFalse(result["resume_allowed"])
        self.assertTrue(result["limited_signoff_only"])

    def test_extended_counterexamples(self):
        expected = {
            "pass_by_drain_only": "drain_pass_does_not_waive_admission",
            "pieced_batches": "batch_piecing_forbidden",
            "filled_missing_grids": "grid_filling_forbidden",
            "resumed_old_batch": "old_batch_resume_forbidden",
            "same_condition_retry": "retry_under_same_condition_forbidden",
            "batch_marked_valid": "batch_must_remain_invalid",
            "resume_marked_allowed": "resume_must_stay_false",
            "claim_full_p1": "claim_out_of_scope",
            "claim_p2": "claim_out_of_scope",
            "claim_p3": "claim_out_of_scope",
            "claim_real_preference": "claim_out_of_scope",
            "restart_without_conditions": "restart_conditions_not_met",
            "restart_without_reapproval": "restart_conditions_not_met",
            "first_window_arithmetic": "stop_arithmetic_mismatch",
            "recovery_arithmetic": "stop_arithmetic_mismatch",
            "range_arithmetic": "stop_arithmetic_mismatch",
            "wrong_reference": "stop_arithmetic_mismatch",
        }
        cases = ps.extended_counterexamples()
        for name, reason in expected.items():
            with self.subTest(case=name):
                result = ps.verify_extended(cases[name])
                self.assertFalse(result["valid"])
                self.assertIn(reason, result["reasons"])
        self.assertFalse(result["resume_allowed"])

    def test_restart_requires_new_condition_and_reapproval(self):
        for changes in (
            {"new_independent_stable_environment": True},
            {"new_method_distinguishing_cause": True},
        ):
            record = ps.extended_fixture()
            record["restart_requested"] = True
            record["budget_and_safety_reapproved"] = True
            record.update(changes)
            self.assertTrue(ps.verify_extended(record)["valid"])
        record = ps.extended_fixture()
        record["restart_requested"] = True
        record["new_method_distinguishing_cause"] = True
        record["budget_and_safety_reapproved"] = False
        self.assertIn(
            "restart_conditions_not_met", ps.verify_extended(record)["reasons"]
        )


if __name__ == "__main__":
    unittest.main()
