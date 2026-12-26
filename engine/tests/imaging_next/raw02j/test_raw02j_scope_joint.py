"""RAW02J-D original-table vs I-incremental support and joint precheck tests."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import raw02j_constraints as cons  # noqa: E402
import raw02j_joint as joint  # noqa: E402


class JointChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = joint.joint_analysis(sample_step=1)
        cls.orig = cls.result["original_support"]
        cls.iinc = cls.result["I_incremental"]

    def test_actual_original_support_and_i_incremental_distinction(self):
        o = self.orig
        self.assertEqual(o["structural_size"], 11)
        self.assertEqual(o["capacity_size"], 24)
        self.assertEqual(o["packing_lower_bound"], 10)
        self.assertLessEqual(o["packing_lower_bound"], o["capacity_size"])
        self.assertEqual(o["capacity_ok"], 3419)
        self.assertEqual(o["capacity_fail"], 0)
        self.assertTrue(o["structural_inclusion_minimal"])
        self.assertTrue(o["capacity_inclusion_minimal"])
        self.assertTrue(all(bool(w) for w in o["structural_witnesses"].values()))
        self.assertTrue(all(w is not None for w in o["capacity_witnesses"].values()))
        self.assertTrue(o["deleted_from_capacity"])
        self.assertEqual(o["affected_cells_count"], 100)
        self.assertTrue(o["affected_cells_closed"])
        self.assertEqual(o["support_max_vertex_index"], 8)
        self.assertEqual(o["affected_max_vertex_index"], 9)
        self.assertTrue(o["outer_limit_ok"])
        self.assertTrue(o["full_column_rank"])
        self.assertEqual(o["rank"], 72)
        self.assertTrue(cons.validate_support(o["capacity_support"]))
        # Distinct from the hypothetical I-incremental hitting set.
        self.assertEqual(self.iinc["capacity_size"], 12)
        self.assertEqual(self.iinc["structural_size"], 11)
        self.assertNotEqual(o["capacity_support"], self.iinc["capacity_support"])
        self.assertIn((1, 0, 0), [tuple(v) for v in o["capacity_support"]])
        self.assertIn((2, 1, 0), [tuple(v) for v in self.iinc["capacity_support"]])
        self.assertNotIn((2, 1, 0), [tuple(v) for v in o["capacity_support"]])
        self.assertTrue(self.result["not_claimed_global_optimum"])
        self.assertEqual(self.result["support_lower_bound_original"], 10)
        self.assertTrue(self.result["no_candidate_generated"])

    def test_original_covers_i_residual_and_recovery_accounting(self):
        cov = self.result["original_support_covers_I_residual"]
        self.assertEqual(cov["structural_reachable"], 349)
        self.assertEqual(cov["structural_total"], 349)
        self.assertEqual(cov["capacity_ok"], 348)
        self.assertEqual(cov["capacity_total"], 349)
        self.assertEqual(cov["capacity_fail_ids"], ["near/(1, 2, 2)/(0.75, 0.75, 0.75)"])
        self.assertEqual(cov["I_residual_unreachable_by_original"], [])
        rec = self.result["actual_feasibility"]["recovery"]
        self.assertEqual(rec["old_failing_curves_total"], 15)
        self.assertEqual(rec["old_failing_curves_recovered_by_I"], 7)
        self.assertEqual(rec["near_old_only_in_g2"], 321)
        self.assertEqual(rec["near_new_only_in_g2"], 89)
        self.assertEqual(rec["near_persistent_in_g2"], 247)
        self.assertEqual(rec["near_old_fail_outside_I30_in_g2"], 155)
        self.assertEqual(rec["I_scope_residual_rows"], 349)

    def test_actual_feasibility_separate_from_linear_relaxation(self):
        act = self.result["actual_feasibility"]
        self.assertFalse(act["old_H"]["actual_feasible"])
        self.assertFalse(act["new_I"]["actual_feasible"])
        self.assertEqual(act["old_H"]["gray_failed_steps"], 3)
        self.assertTrue(act["old_H"]["dark_contrast_fail"])
        self.assertEqual(act["old_H"]["joint_failure_rows"], 3419)
        self.assertEqual(act["old_H"]["near_neutral_old_fail_in_g2"], 568)
        self.assertEqual(act["old_H"]["near_neutral_old_fail_out_g2"], 35)
        self.assertEqual(act["old_H"]["trajectory_old_failing_curves"], 3)
        self.assertEqual(act["new_I"]["gray_failed_steps"], 1)
        self.assertFalse(act["new_I"]["dark_contrast_fail"])
        self.assertEqual(act["new_I"]["joint_failure_rows"], 482)
        self.assertEqual(act["new_I"]["near_neutral_new_fail_in_g2"], 336)
        self.assertEqual(act["new_I"]["trajectory_new_failing_curves"], 0)
        lin = self.result["linear_relaxation_vs_actual"]
        self.assertFalse(lin["original_support_linear"]["projection_feasible"])
        self.assertEqual(lin["original_support_linear"]["capacity_ok"], 3419)
        self.assertEqual(lin["original_support_linear"]["variables_cm3"], 72)
        self.assertTrue(lin["original_support_linear"]["full_column_rank"])
        self.assertFalse(lin["I_incremental_linear"]["projection_feasible"])
        self.assertFalse(lin["I_incremental_linear"]["hildreth_feasible"])
        self.assertEqual(lin["I_incremental_linear"]["variables_cm3"], 36)
        full = lin["full_joint_linear"]
        self.assertEqual(full["rows_total"], 16934)
        self.assertEqual(full["old_failing_rows"], 3419)
        self.assertEqual(full["old_passing_rows"], 13515)
        self.assertEqual(full["rows_zero_gradient_need_positive"], 0)
        self.assertEqual(full["variables_cm3"], 72)
        self.assertFalse(full["projection_feasible"])
        self.assertIn("unknown/not tested", lin["new_candidate_actual_feasibility"])
        self.assertIn("necessary first-order", lin["note"])

    def test_curves_offsets_trajectories_and_peak_falls(self):
        curves = self.result["curves"]
        self.assertEqual(len(curves), 15)
        self.assertEqual(len([n for n in curves if n.startswith("offset/")]), 10)
        self.assertEqual(len([n for n in curves if n.startswith("traj/")]), 3)
        for name in ("equal", "index", "traj/r", "traj/k", "traj/l"):
            self.assertEqual(curves[name]["old"]["n"], 449 if name in ("equal", "index") else 4097)
        self.assertEqual(curves["equal"]["old"]["failed_steps"], 71)
        self.assertAlmostEqual(curves["equal"]["old"]["fall"], 1.003e-3, delta=2e-6)
        self.assertFalse(curves["equal"]["new"]["step_fail"])
        self.assertFalse(curves["equal"]["new"]["fall_fail"])
        self.assertEqual(curves["index"]["old"]["failed_steps"], 90)
        self.assertAlmostEqual(curves["index"]["old"]["fall"], 1.120e-3, delta=2e-6)
        self.assertEqual(curves["index"]["new"]["failed_steps"], 36)
        self.assertAlmostEqual(curves["index"]["new"]["fall"], 2.091e-4, delta=2e-7)
        self.assertTrue(curves["index"]["new"]["step_fail"])
        self.assertTrue(curves["index"]["new"]["fall_fail"])
        for name in curves:
            if name.startswith("offset/"):
                self.assertTrue(curves[name]["old"]["step_fail"])
                self.assertTrue(curves[name]["old"]["fall_fail"])
        self.assertEqual(sum(1 for n in curves if n.startswith("offset/")
                             and (curves[n]["new"]["step_fail"] or curves[n]["new"]["fall_fail"])), 7)
        for mode in ("r", "k", "l"):
            c = curves[f"traj/{mode}"]
            self.assertGreater(c["old"]["failed_steps"], 600)
            self.assertGreater(c["old"]["fall"], 1e-3)
            self.assertFalse(c["new"]["step_fail"])
            self.assertFalse(c["new"]["fall_fail"])
            self.assertLessEqual(c["new"]["fall"], 4.2e-9 + 1e-12)
        self.assertEqual(curves["traj/r"]["old"]["failed_steps"], 680)
        self.assertEqual(curves["traj/k"]["old"]["failed_steps"], 815)
        self.assertEqual(curves["traj/l"]["old"]["failed_steps"], 815)

    def test_near_neutral_full_and_expanded_cells(self):
        near = self.result["near_neutral_all"]
        self.assertEqual(near["total_cells"], 442)
        self.assertEqual(near["g2_scope_cells"], 85)
        self.assertEqual(near["old_fail_points_all"], 603)
        self.assertEqual(near["new_fail_points_all"], 371)
        self.assertEqual(near["old_fail_points_in_g2"], 568)
        self.assertEqual(near["new_fail_points_in_g2"], 336)
        self.assertEqual(near["old_fail_points_out_g2"], 35)
        self.assertEqual(near["old_fail_outside_I30_in_g2"], 155)
        self.assertEqual(len(near["cells_with_old_fail_outside_I30_in_g2"]), 17)
        self.assertEqual(len(near["cells_with_old_fail_outside_g2"]), 13)
        self.assertIn([4, 4, 5], near["cells_with_old_fail_outside_I30_in_g2"])
        self.assertTrue(all(max(c) > 12 for c in near["cells_with_old_fail_outside_g2"]))
        exp = self.result["near_cells_of_original_support"]
        self.assertEqual(exp["affected_near_cells"], 57)
        self.assertEqual(len(exp["newly_affected_near_cells_vs_I30"]), 27)
        self.assertIn([4, 4, 5], exp["newly_affected_near_cells_vs_I30"])
        self.assertEqual(exp["old_fail_points_in_affected_near_cells"], 568)
        self.assertEqual(exp["I_new_fail_points_in_affected_near_cells"], 336)
        self.assertEqual(exp["old_fail_points_in_newly_affected"], 155)
        self.assertEqual(exp["I_new_fail_points_in_newly_affected"], 155)
        self.assertEqual(exp["full_points_in_affected_near_cells"], 1539)

    def test_interfaces_gray_color_and_budget(self):
        gray = self.result["gray"]
        self.assertEqual(gray["steps"]["r"]["old"]["failed"], [2])
        self.assertEqual(gray["steps"]["k"]["old"]["failed"], [1])
        self.assertEqual(gray["steps"]["l"]["old"]["failed"], [2])
        self.assertEqual(gray["steps"]["l"]["new"]["failed"], [0])
        self.assertLess(gray["middle"]["k"]["old"], 1e-4)
        self.assertGreater(gray["middle"]["k"]["new"], 1e-4)
        iface = self.result["interfaces"]
        self.assertEqual(iface["I_cells"]["seams_I_counterexample"]["shared"], 192)
        self.assertEqual(iface["I_cells"]["seams_I_counterexample"]["exterior"], 102)
        self.assertEqual(iface["I_cells"]["seams_I_counterexample"]["points_per_face"], 81)
        self.assertEqual(iface["I_cells"]["seams_I_counterexample"]["max_density_gap"], 0.0)
        orig_if = iface["original_support_cells"]
        self.assertEqual(orig_if["seams_old_baseline"]["shared"], 200)
        self.assertEqual(orig_if["seams_old_baseline"]["exterior"], 177)
        self.assertEqual(orig_if["seams_old_baseline"]["max_density_gap"], 0.0)
        self.assertGreater(orig_if["seams_I_counterexample"]["max_density_gap"], 0.2)
        color = self.result["color_evidence_original_support_region"]
        self.assertEqual(color["affected_cells"], 100)
        self.assertEqual(color["samples"], 800)
        self.assertEqual(color["optical_reference_used"], False)
        self.assertEqual(color["c3_count"], 0)
        self.assertTrue(color["high_chroma_status"].startswith("N/A"))
        self.assertLess(color["max_old_c"], 3.0)
        budget = self.result["solver_budget"]
        self.assertEqual(budget["variables_cm3"], 72)
        self.assertEqual(budget["variables_common"], 24)
        self.assertEqual(budget["full_g3_rows"], 16933)
        self.assertEqual(budget["failed_rows_old"], 3419)
        self.assertEqual(budget["near_cells_affected"], 57)
        self.assertEqual(budget["interface_cells"], 100)
        self.assertEqual(budget["color_samples"], 800)
        self.assertFalse(budget["budget"]["gpu"])
        json.dumps(self.result)


if __name__ == "__main__":
    unittest.main()
