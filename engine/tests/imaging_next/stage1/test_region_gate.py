"""R2 region/weight/denominator/delta gate arithmetic tests."""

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
        self.assertAlmostEqual(rg.student_t_critical(10), 2.2281389, places=4)
        self.assertAlmostEqual(rg.student_t_critical(5), 2.5705818, places=4)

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

    def test_gate_positive_and_synthetic_rule(self):
        cases = rg.gate_fixtures()
        positive = rg.nomination_gate(cases["positive"])
        self.assertTrue(positive["statistical_pass"])
        self.assertTrue(positive["nomination_allowed"])
        self.assertEqual(positive["reasons"], ())
        synthetic = rg.nomination_gate(cases["synthetic_cfa"])
        self.assertTrue(synthetic["statistical_pass"])
        self.assertFalse(synthetic["nomination_allowed"])
        self.assertIn("synthetic_not_real_truth", synthetic["reasons"])
        for name in ("synthetic_coincident_rgb", "synthetic_subpixel_1_16"):
            result = rg.nomination_gate(cases[name])
            self.assertTrue(result["statistical_pass"])
            self.assertFalse(result["nomination_allowed"])
            self.assertIn("synthetic_not_real_truth", result["reasons"])

    def test_gate_rejections_and_reasons(self):
        cases = rg.gate_fixtures()
        expected = {
            "zero_effect": "ci_upper_not_below_minus_delta",
            "boundary_exact_minus_delta": "ci_upper_not_below_minus_delta",
            "missing_aa": "aa_missing",
            "zero_denominator": "zero_denominator",
            "nonfinite": "nonfinite",
            "missing_protection_key": "protection_missing",
            "protection_failed": "protection_failed",
            "missing_delta": "delta_missing",
            "synthetic_delta_for_real": "synthetic_threshold_not_real",
            "arm_reselected_mask": "arm_reselected_mask",
            "reselect_from_output": "reselect_from_output",
            "weights_missing": "weights_missing",
            "weights_zero": "weights_invalid",
            "below_min_denominator": "denominator_below_threshold",
            "one_group": "insufficient_groups",
            "unexplained_zero_aa": "aa_zero_unexplained",
        }
        for name, reason in expected.items():
            with self.subTest(case=name):
                result = rg.nomination_gate(cases[name])
                self.assertFalse(result["nomination_allowed"])
                self.assertIn(reason, result["reasons"])
        self.assertFalse(rg.nomination_gate(cases["zero_effect"])["statistical_pass"])
        self.assertFalse(
            rg.nomination_gate(cases["boundary_exact_minus_delta"])["statistical_pass"]
        )

    def test_group_vs_pixel_contrast(self):
        demo = rg.group_vs_pixel_demo()
        self.assertFalse(demo["group_rule_pass"])
        self.assertTrue(demo["pixel_rule_pass"])
        self.assertGreater(demo["group_ci"]["upper"], -demo["delta"])
        self.assertLess(demo["pixel_ci"]["upper"], -demo["delta"])
        self.assertEqual(demo["group_ci"]["n"], 4)
        self.assertEqual(demo["pixel_ci"]["n"], 400)

    def test_invalid_specs(self):
        with self.assertRaises(ValueError):
            rg.nomination_gate([])
        with self.assertRaises(ValueError):
            rg.student_t_critical(0)


if __name__ == "__main__":
    unittest.main()
