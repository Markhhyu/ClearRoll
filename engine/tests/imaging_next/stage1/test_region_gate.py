"""R2 region/weight/denominator/delta paper-gate tests."""

import math
import sys
import unittest
from pathlib import Path

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import region_gate as rg


class RegionGate(unittest.TestCase):
    def test_student_t_critical_known_values(self):
        self.assertAlmostEqual(rg.student_t_critical(1), 12.7062047, places=4)
        self.assertAlmostEqual(rg.student_t_critical(3), 3.1824463, places=4)
        self.assertAlmostEqual(rg.student_t_critical(5), 2.5705818, places=4)
        self.assertAlmostEqual(rg.student_t_critical(10), 2.2281389, places=4)

    def test_paired_ci(self):
        ci = rg.paired_ci([-0.4, -0.4, 0.2, 0.2])
        self.assertEqual(ci["n"], 4)
        self.assertAlmostEqual(ci["mean"], -0.1)
        self.assertGreater(ci["upper"], 0.0)
        degenerate = rg.paired_ci([-0.05] * 6)
        self.assertAlmostEqual(degenerate["sd"], 0.0, places=15)
        self.assertAlmostEqual(degenerate["upper"], -0.05, places=12)
        with self.assertRaises(ValueError):
            rg.paired_ci([-0.1])
        with self.assertRaises(ValueError):
            rg.paired_ci([-0.1, float("nan")])

    def test_paper_positive_never_signs_real(self):
        cases = rg.gate_fixtures()
        positive = rg.nomination_gate(cases["positive"])
        self.assertTrue(positive["statistical_pass"])
        self.assertTrue(positive["arithmetic_pass"])
        self.assertEqual(positive["reasons"], ())
        self.assertEqual(positive["arithmetic_reasons"], ())
        self.assertIsNotNone(positive["ci"])
        self.assertFalse(positive["nomination_allowed"])
        self.assertFalse(positive["real_error_signed"])
        self.assertTrue(positive["real_signoff_reasons"])
        for name in ("legal_below_boundary", "denominator_equal_min"):
            result = rg.nomination_gate(cases[name])
            self.assertTrue(result["arithmetic_pass"], name)
            self.assertIsNotNone(result["ci"], name)
            self.assertFalse(result["nomination_allowed"], name)
            self.assertFalse(result["real_error_signed"], name)
        for name, case in cases.items():
            with self.subTest(case=name):
                result = rg.nomination_gate(case)
                self.assertFalse(result["nomination_allowed"])
                self.assertFalse(result["real_error_signed"])

    def test_invalid_inputs_withhold_ci_and_reject(self):
        cases = rg.gate_fixtures()
        expected = {
            "zero_effect": "ci_upper_not_below_minus_delta",
            "boundary_exact_minus_delta": "ci_upper_not_below_minus_delta",
            "missing_aa": "aa_missing",
            "aa_zero_unexplained": "aa_zero_unexplained",
            "aa_repeats_one": "aa_invalid",
            "zero_denominator": "zero_denominator",
            "negative_denominator": "zero_denominator",
            "below_min_denominator": "denominator_below_threshold",
            "denominator_threshold_negative": "denominator_threshold_invalid",
            "denominator_threshold_nan": "denominator_threshold_invalid",
            "nonfinite": "nonfinite",
            "infinite_group": "nonfinite",
            "negative_error": "negative_error",
            "negative_control_error": "negative_error",
            "missing_protection_key": "protection_missing",
            "protection_failed": "protection_failed",
            "protection_hair_failed": "protection_failed",
            "protection_white_texture_failed": "protection_failed",
            "protection_old_work_failed": "protection_failed",
            "missing_delta": "delta_missing",
            "delta_zero": "delta_invalid",
            "delta_negative": "delta_invalid",
            "synthetic_delta_for_real": "synthetic_threshold_not_real",
            "real_delta_not_available": "real_delta_not_available_in_stage1",
            "caller_real_cfa": "caller_real_not_accepted_in_stage1",
            "synthetic_cfa": "synthetic_not_real_truth",
            "synthetic_coincident_rgb": "synthetic_not_real_truth",
            "synthetic_subpixel_1_16": "synthetic_not_real_truth",
            "arm_reselected_mask": "arm_reselected_mask",
            "mask_missing": "mask_missing",
            "mask_invalid": "mask_invalid",
            "mask_question": "mask_invalid",
            "mask_spaces": "mask_invalid",
            "mask_nonhex": "mask_invalid",
            "mask_short": "mask_invalid",
            "reselect_from_output": "reselect_from_output",
            "weights_missing": "weights_missing",
            "weights_zero": "weights_invalid",
            "weights_negative": "weights_invalid",
            "weights_nan": "weights_invalid",
            "one_group": "insufficient_groups",
            "group_none": "group_invalid",
            "groups_none": "groups_missing",
            "group_missing_field": "group_invalid",
            "duplicate_group_id": "group_invalid",
        }
        self.assertEqual(
            set(cases),
            set(expected)
            | {
                "positive",
                "legal_below_boundary",
                "denominator_equal_min",
            },
        )
        self.assertEqual(set(rg.gate_expected_reasons()), set(expected))
        statistical_fail = {"zero_effect", "boundary_exact_minus_delta"}
        for name, reason in expected.items():
            with self.subTest(case=name):
                result = rg.nomination_gate(cases[name])
                self.assertFalse(result["arithmetic_pass"])
                self.assertFalse(result["statistical_pass"])
                self.assertFalse(result["nomination_allowed"])
                self.assertIn(reason, result["reasons"])
                if name in statistical_fail:
                    self.assertIsNotNone(result["ci"])
                else:
                    self.assertIsNone(result["ci"])

    def test_none_and_non_dict_do_not_crash(self):
        for spec in (None, [], "x", 3):
            result = rg.nomination_gate(spec)
            self.assertFalse(result["statistical_pass"])
            self.assertFalse(result["nomination_allowed"])
            self.assertIn("spec_invalid", result["reasons"])
            self.assertIsNone(result["ci"])
        result = rg.nomination_gate(
            {"groups": [None], "evidence_kind": "paper_positive_control"}
        )
        self.assertFalse(result["statistical_pass"])
        self.assertIsNone(result["ci"])

    def test_group_vs_pixel_contrast(self):
        demo = rg.group_vs_pixel_demo()
        self.assertFalse(demo["group_rule_pass"])
        self.assertTrue(demo["pixel_rule_pass"])
        self.assertGreater(demo["group_ci"]["upper"], -demo["delta"])
        self.assertLess(demo["pixel_ci"]["upper"], -demo["delta"])
        self.assertEqual(demo["group_ci"]["n"], 4)
        self.assertEqual(demo["pixel_ci"]["n"], 400)
        self.assertFalse(demo["nomination_allowed"])
        self.assertFalse(demo["real_error_signed"])

    def test_invalid_arguments(self):
        with self.assertRaises(ValueError):
            rg.student_t_critical(0)
        self.assertTrue(math.isfinite(rg.student_t_critical(30)))


if __name__ == "__main__":
    unittest.main()
