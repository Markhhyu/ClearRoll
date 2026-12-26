"""RAW02J-D original-table vs I-incremental support and joint precheck tests."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import raw02j_constraints as cons  # noqa: E402
import raw02j_joint as joint  # noqa: E402
import raw02j_scope as scope  # noqa: E402
import raw02j_tables as tables  # noqa: E402


class JointChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = joint.joint_analysis(sample_step=1)
        cls.orig = cls.result["original_support"]
        cls.iinc = cls.result["I_incremental"]

    def test_identity_audit_and_inheritance(self):
        audit = self.result["identity_audit"]
        self.assertTrue(audit["all_ok"])
        for name, ok in audit["checks"].items():
            self.assertTrue(ok, name)
        self.assertEqual(audit["I_changed_count"], 34)
        self.assertEqual(audit["I_changed_non_diagonal_count"], 34)
        self.assertEqual(audit["I_changed_diagonal_count"], 0)
        self.assertEqual(audit["I_frozen_count"], 48)
        self.assertEqual(audit["I_frozen_diagonal_count"], 5)
        self.assertEqual(audit["I_frozen_non_diagonal_count"], 43)
        self.assertEqual(audit["H_coordinate_exceptions"], {"l/gray_-8": 7})
        self.assertEqual(audit["H_strict_paper_exceptions"],
                         ["k/gray_-8", "l/gray_-8", "l/gray_-7", "l/gray_-5"])
        self.assertEqual(audit["I_prior_extra_q_fail"], 65)
        self.assertFalse(audit["I_candidate_gpu_measured"])
        inh = self.result["I_inheritance"]
        self.assertEqual(inh["I_changed_count"], 34)
        self.assertEqual(inh["I_frozen_diagonal_count"], 5)
        self.assertTrue(inh["inheriting_I_must_merge_34_changed"])
        self.assertEqual(inh["union_count"], 39)
        self.assertEqual(self.result["support_diagonal_vertices"],
                         [[1, 1, 1], [2, 2, 2], [3, 3, 3], [4, 4, 4],
                          [5, 5, 5], [6, 6, 6], [7, 7, 7], [8, 8, 8]])
        self.assertEqual(self.result["support_non_diagonal_count"], 18)

    def test_actual_original_support_and_i_incremental_distinction(self):
        o = self.orig
        self.assertEqual(o["structural_size"], 11)
        self.assertEqual(o["capacity_size"], 26)
        self.assertEqual(o["packing_lower_bound"], 10)
        self.assertLessEqual(o["packing_lower_bound"], o["capacity_size"])
        self.assertEqual(o["capacity_ok"], 10955)
        self.assertEqual(o["capacity_fail"], 0)
        self.assertTrue(o["structural_inclusion_minimal"])
        self.assertTrue(o["capacity_inclusion_minimal"])
        self.assertTrue(all(bool(w) for w in o["structural_witnesses"].values()))
        self.assertTrue(all(w is not None for w in o["capacity_witnesses"].values()))
        self.assertEqual(o["affected_cells_count"], 101)
        self.assertTrue(o["affected_cells_closed"])
        self.assertEqual(o["support_max_vertex_index"], 8)
        self.assertEqual(o["affected_max_vertex_index"], 9)
        self.assertTrue(o["outer_limit_ok"])
        self.assertTrue(o["full_column_rank"])
        self.assertEqual(o["rank"], 78)
        self.assertTrue(cons.validate_support(o["capacity_support"]))
        self.assertEqual(self.iinc["capacity_size"], 12)
        self.assertEqual(self.iinc["structural_size"], 11)
        self.assertTrue(self.iinc["legacy_fixed_peak_pairs"])
        self.assertNotEqual(o["capacity_support"], self.iinc["capacity_support"])
        self.assertIn((1, 0, 0), [tuple(v) for v in o["capacity_support"]])
        self.assertIn((2, 1, 0), [tuple(v) for v in self.iinc["capacity_support"]])
        self.assertNotIn((2, 1, 0), [tuple(v) for v in o["capacity_support"]])
        self.assertTrue(self.result["not_claimed_global_optimum"])
        self.assertEqual(self.result["support_lower_bound_original"], 10)
        self.assertTrue(self.result["no_candidate_generated"])

    def test_original_covers_i_residual_and_full_prefix_classification(self):
        cov = self.result["original_support_covers_I_residual"]
        self.assertEqual(cov["structural_reachable"], 347)
        self.assertEqual(cov["structural_total"], 349)
        self.assertEqual(cov["capacity_ok"], 342)
        self.assertEqual(cov["capacity_total"], 349)
        self.assertEqual(len(cov["capacity_fail_ids"]), 7)
        self.assertEqual(cov["I_residual_unreachable_by_original"],
                         ["offset/1(0.025, -0.01, -0.015)/step/35",
                          "offset/1(0.01, 0.02, -0.02)/step/35"])
        full = self.result["linear_relaxation_vs_actual"][
            "original_support_covers_I_full_prefix"]
        self.assertEqual(full["structural_reachable"], 726)
        self.assertEqual(full["structural_total"], 728)
        self.assertEqual(full["capacity_ok"], 720)
        self.assertEqual(full["capacity_total"], 728)
        cls = full["classification"]
        self.assertEqual(cls["total"], 728)
        self.assertEqual(cls["old_fail_persistent"], 601)
        self.assertEqual(cls["I_new_only_regression"], 127)
        self.assertEqual(cls["old_fail_persistent_structural"], 601)
        self.assertEqual(cls["old_fail_persistent_capacity"], 597)
        self.assertEqual(cls["I_new_only_regression_structural"], 125)
        self.assertEqual(cls["I_new_only_regression_capacity"], 123)
        self.assertEqual(len(cls["I_new_only_regression_cells"]), 7)
        rec = self.result["actual_feasibility"]["recovery"]
        self.assertEqual(rec["old_failing_curves_total"], 15)
        self.assertEqual(rec["old_failing_curves_recovered_by_I"], 7)
        self.assertEqual(rec["near_old_only_in_g2"], 321)
        self.assertEqual(rec["near_new_only_in_g2"], 89)
        self.assertEqual(rec["near_persistent_in_g2"], 247)
        self.assertEqual(rec["near_old_fail_outside_I30_in_g2"], 155)
        self.assertEqual(rec["I_scope_residual_rows"], 349)
        self.assertTrue(rec["I_scope_residual_is_legacy_fixed_peak_pairs"])
        self.assertEqual(rec["I_full_prefix_failure_rows"], 728)
        self.assertEqual(rec["old_prefix_violating_samples"], 7551)
        self.assertEqual(rec["I_new_prefix_violating_samples"], 254)

    def test_actual_feasibility_separate_from_linear_relaxation(self):
        act = self.result["actual_feasibility"]
        self.assertFalse(act["old_H"]["actual_feasible"])
        self.assertFalse(act["new_I"]["actual_feasible"])
        self.assertEqual(act["old_H"]["gray_failed_steps"], 3)
        self.assertTrue(act["old_H"]["dark_contrast_fail"])
        self.assertEqual(act["old_H"]["joint_failure_rows"], 10955)
        self.assertEqual(act["old_H"]["curve_failure_rows"], 10383)
        self.assertEqual(act["old_H"]["near_neutral_old_fail_in_g2"], 568)
        self.assertEqual(act["old_H"]["near_neutral_old_fail_out_g2"], 35)
        self.assertEqual(act["old_H"]["trajectory_old_failing_curves"], 3)
        self.assertEqual(act["new_I"]["gray_failed_steps"], 1)
        self.assertFalse(act["new_I"]["dark_contrast_fail"])
        self.assertEqual(act["new_I"]["joint_failure_rows"], 728)
        self.assertEqual(act["new_I"]["curve_failure_rows"], 391)
        self.assertEqual(act["new_I"]["near_neutral_new_fail_in_g2"], 336)
        self.assertEqual(act["new_I"]["trajectory_new_failing_curves"], 0)
        lin = self.result["linear_relaxation_vs_actual"]
        self.assertFalse(lin["original_support_linear"]["projection_feasible"])
        self.assertEqual(lin["original_support_linear"]["capacity_ok"], 10955)
        self.assertEqual(lin["original_support_linear"]["failed_rows"], 10955)
        self.assertEqual(lin["original_support_linear"]["variables_cm3"], 78)
        self.assertTrue(lin["original_support_linear"]["full_column_rank"])
        self.assertFalse(lin["I_incremental_linear"]["projection_feasible"])
        self.assertFalse(lin["I_incremental_linear"]["hildreth_feasible"])
        self.assertTrue(lin["I_incremental_linear"]["legacy_fixed_peak_pairs"])
        self.assertEqual(lin["I_incremental_linear"]["variables_cm3"], 36)
        full = lin["full_joint_linear"]
        self.assertEqual(full["rows_total"], 33042)
        self.assertEqual(full["old_failing_rows"], 10955)
        self.assertEqual(full["old_passing_rows"], 22087)
        self.assertEqual(full["prefix_fall_rows"], 15367)
        self.assertEqual(full["rows_zero_gradient_need_positive"], 0)
        self.assertEqual(full["variables_cm3"], 78)
        self.assertFalse(full["projection_feasible"])
        self.assertIn("refresh peaks", full["note"])
        self.assertIn("unknown/not tested", lin["new_candidate_actual_feasibility"])
        self.assertIn("neither necessary nor sufficient", lin["note"])

    def test_curves_offsets_trajectories_and_prefix_falls(self):
        curves = self.result["curves"]
        self.assertEqual(len(curves), 15)
        self.assertEqual(len([n for n in curves if n.startswith("offset/")]), 10)
        self.assertEqual(len([n for n in curves if n.startswith("traj/")]), 3)
        for name in ("equal", "index", "traj/r", "traj/k", "traj/l"):
            self.assertEqual(curves[name]["old"]["n"], 449 if name in ("equal", "index") else 4097)
        self.assertEqual(curves["equal"]["old"]["failed_steps"], 71)
        self.assertEqual(curves["equal"]["old"]["prefix_violating_samples"], 223)
        self.assertAlmostEqual(curves["equal"]["old"]["fall"], 1.003e-3, delta=2e-6)
        self.assertFalse(curves["equal"]["new"]["step_fail"])
        self.assertFalse(curves["equal"]["new"]["prefix_fall_fail"])
        self.assertEqual(curves["index"]["old"]["failed_steps"], 90)
        self.assertEqual(curves["index"]["old"]["prefix_violating_samples"], 207)
        self.assertAlmostEqual(curves["index"]["old"]["fall"], 1.120e-3, delta=2e-6)
        self.assertEqual(curves["index"]["new"]["failed_steps"], 36)
        self.assertEqual(curves["index"]["new"]["prefix_violating_samples"], 55)
        self.assertAlmostEqual(curves["index"]["new"]["fall"], 2.091e-4, delta=2e-7)
        self.assertTrue(curves["index"]["new"]["step_fail"])
        self.assertTrue(curves["index"]["new"]["prefix_fall_fail"])
        for name in curves:
            if name.startswith("offset/"):
                self.assertTrue(curves[name]["old"]["step_fail"])
                self.assertTrue(curves[name]["old"]["prefix_fall_fail"])
        self.assertEqual(sum(1 for n in curves if n.startswith("offset/")
                             and (curves[n]["new"]["step_fail"]
                                  or curves[n]["new"]["prefix_fall_fail"])), 7)
        for mode in ("r", "k", "l"):
            c = curves[f"traj/{mode}"]
            self.assertGreater(c["old"]["failed_steps"], 600)
            self.assertGreater(c["old"]["prefix_violating_samples"], 1000)
            self.assertGreater(c["old"]["fall"], 1e-3)
            self.assertFalse(c["new"]["step_fail"])
            self.assertFalse(c["new"]["prefix_fall_fail"])
            self.assertLessEqual(c["new"]["fall"], 4.2e-9 + 1e-12)
        # J-D10/J-D11: independent local-platform count directly from d.paths +
        # scan + np.diff.  Same-platform report must match exactly.  There is no
        # conservation law across the three critical samples; exclude the three
        # pre-specified critical indices for stable counts and measure them with
        # the original threshold locally.
        ev = scope.load_evidence()
        k = ev["constants"]
        grids = ev["grids"]
        old, new = ev["old"], ev["new"]
        _, trajectory = scope.d.patch_report(grids, k, old, old)
        traj_paths = {name: q for name, q in scope.d.paths(trajectory, k, 4, 1024)}
        specs, _, _ = joint.curve_specs(ev)
        direct = {}
        traj_diff = {}
        for spec in specs:
            name = spec["name"]
            q = (traj_paths[name.split("/")[1]]
                 if name.startswith("traj/") else spec["q"])
            for tag, vol in (("old", old), ("new", new)):
                y = scope.scan(
                    scope.sample(q, scope.d.UNITS, vol)["paper"], k)[:, 1].astype(float)
                diff = np.diff(y)
                pref = np.maximum.accumulate(y)
                direct[name, tag] = (
                    int(np.count_nonzero(diff < spec["step_threshold"])),
                    int(np.count_nonzero(pref - y > spec["fall_threshold"])))
                if name.startswith("traj/") and tag == "old":
                    traj_diff[name] = diff
        for name in curves:
            for tag in ("old", "new"):
                self.assertEqual(curves[name][tag]["failed_steps"],
                                 direct[name, tag][0])
                self.assertEqual(curves[name][tag]["prefix_violating_samples"],
                                 direct[name, tag][1])
        nominal_prefix = {"r": 2009, "k": 2269, "l": 1619}
        critical_index = {"r": 2883, "k": 2857, "l": 3881}
        stable_expected = {"r": 680, "k": 814, "l": 815}
        critical_fail = {}
        for mode in ("r", "k", "l"):
            lf, lp = direct[f"traj/{mode}", "old"]
            self.assertEqual(lp, nominal_prefix[mode])
            diff = traj_diff[f"traj/{mode}"]
            idx = critical_index[mode]
            self.assertLess(idx, len(diff))
            step = float(diff[idx])
            # Critical sample must stay in the numerical critical neighbourhood
            # of the original -1e-6 threshold (4e-9 allowed cross-platform).
            self.assertLessEqual(abs(step + 1e-6), 4e-9)
            is_fail = int(step < -1e-6)
            critical_fail[mode] = is_fail
            stable = lf - is_fail
            self.assertEqual(stable, stable_expected[mode])
            self.assertEqual(lf, stable + is_fail)
            self.assertEqual(direct[f"traj/{mode}", "new"], (0, 0))
        traj_failed_total = sum(direct[f"traj/{m}", "old"][0]
                                for m in ("r", "k", "l"))
        traj_prefix_total = sum(direct[f"traj/{m}", "old"][1]
                                for m in ("r", "k", "l"))
        stable_total = sum(stable_expected.values())
        self.assertEqual(stable_total, 2309)
        self.assertEqual(traj_failed_total, 2309 + sum(critical_fail.values()))
        self.assertGreaterEqual(traj_failed_total, 2309)
        self.assertLessEqual(traj_failed_total, 2312)
        self.assertEqual(traj_prefix_total, 5897)
        total_old_prefix = sum(direct[name, "old"][1] for name in curves)
        total_new_prefix = sum(direct[name, "new"][1] for name in curves)
        self.assertEqual(sum(c["old"]["prefix_violating_samples"] for c in curves.values()),
                         total_old_prefix)
        self.assertEqual(sum(c["new"]["prefix_violating_samples"] for c in curves.values()),
                         total_new_prefix)
        self.assertEqual(total_old_prefix, 7551)
        self.assertEqual(total_new_prefix, 254)

    def test_near_neutral_full_and_expanded_cells(self):
        near = self.result["near_neutral_all"]
        self.assertEqual(near["total_cells"], 442)
        self.assertEqual(near["g2_scope_cells"], 85)
        self.assertEqual(len(near["g2_near_cells"]), 85)
        self.assertEqual(near["g2_near_points"], 2295)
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
        self.assertEqual(len(exp["I30_near_cells"]), 30)
        self.assertEqual(len(exp["newly_affected_near_cells_vs_I30"]), 27)
        self.assertIn([4, 4, 5], exp["newly_affected_near_cells_vs_I30"])
        self.assertEqual(exp["old_fail_points_in_affected_near_cells"], 568)
        self.assertEqual(exp["I_new_fail_points_in_affected_near_cells"], 336)
        self.assertEqual(exp["old_fail_points_in_newly_affected"], 155)
        self.assertEqual(exp["I_new_fail_points_in_newly_affected"], 155)
        self.assertEqual(exp["full_points_in_affected_near_cells"], 1539)
        self.assertEqual(exp["conservative_g2_near_cells"], 85)
        self.assertEqual(exp["conservative_g2_near_points"], 2295)
        self.assertEqual(exp["conservative_g2_old_fail_points"], 568)
        self.assertEqual(exp["conservative_g2_I_new_fail_points"], 336)

    def test_interfaces_gray_color_gate_and_budget(self):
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
        self.assertEqual(orig_if["seams_old_baseline"]["shared"], 201)
        self.assertEqual(orig_if["seams_old_baseline"]["exterior"], 175)
        self.assertEqual(orig_if["seams_old_baseline"]["max_density_gap"], 0.0)
        self.assertGreater(orig_if["seams_I_counterexample"]["max_density_gap"], 0.2)
        color = self.result["color_evidence_original_support_region"]
        self.assertEqual(color["affected_cells"], 101)
        self.assertEqual(color["samples"], 808)
        self.assertEqual(color["optical_reference_used"], False)
        self.assertEqual(color["c3_count"], 0)
        self.assertTrue(color["high_chroma_protection_missing"])
        self.assertTrue(color["candidate_blocked_by_color"])
        self.assertIn("blocked", color["color_gate_status"])
        self.assertTrue(color["high_chroma_status"].startswith("N/A"))
        self.assertLess(color["max_old_c"], 3.0)
        gate = self.result["color_gate"]
        self.assertTrue(gate["high_chroma_protection_missing"])
        self.assertTrue(gate["blocks_candidate_release"])
        self.assertFalse(gate["support_expanded_for_color"])
        self.assertEqual(gate["rules_preserved"]["c3_point_retention_min"], 0.60)
        self.assertEqual(gate["rules_preserved"]["c3_hue_deg_max"], 20.0)
        conflicts = {c["id"]: c for c in self.result["hard_conflicts"]}
        self.assertEqual(len(conflicts), 4)
        self.assertTrue(conflicts["R2_C_26point_set_falsified"]["blocks_candidate"])
        self.assertIn("(8,8,7)", conflicts["R2_C_26point_set_falsified"]["detail"])
        self.assertIn("888", conflicts["R2_C_26point_set_falsified"]["detail"])
        self.assertIn("9:1", conflicts["R2_C_26point_set_falsified"]["detail"])
        self.assertIn("-5e-6", conflicts["R2_C_26point_set_falsified"]["detail"])
        self.assertIn("generation, tuning and set replacement are forbidden",
                      conflicts["R2_C_26point_set_falsified"]["detail"])
        self.assertTrue(conflicts["G4-high-chroma-gap-N/A"]["blocks_candidate"])
        self.assertIn("N/A", conflicts["G4-high-chroma-gap-N/A"]["detail"])
        self.assertIn("no user authorization is requested",
                      conflicts["G4-high-chroma-gap-N/A"]["detail"])
        self.assertNotIn("G2-diagonal-freeze-must-relax-for-support", conflicts)
        self.assertIsNone(conflicts["precheck-alone-cannot-infer-nonlinearity"]["blocks_candidate"])
        self.assertIn("RAW02J.md", conflicts["precheck-alone-cannot-infer-nonlinearity"]["detail"])
        old_cmp = self.result["old_constraint_comparison"]
        self.assertIn("I-specific", old_cmp["I_diagonal_freeze"])
        self.assertIn("main coordinator allows", old_cmp["J_precheck_allows_diagonal"])
        self.assertIn("not a user authorization hard gate",
                      old_cmp["J_precheck_allows_diagonal"])
        self.assertIn([4, 4, 4], old_cmp["support_diagonal_vertices"])
        self.assertEqual(old_cmp["support_non_diagonal_count"], 18)
        self.assertIn("old I constraint retained", old_cmp["note"])
        self.assertIn("(8,8,7)", self.result["falsification_note"])
        self.assertIn("9:1", self.result["falsification_note"])
        self.assertIn("RAW02J.md", self.result["nonlinear_inference_limit"])
        self.assertEqual(self.result["high_chroma_gap"], "N/A")
        self.assertIn("old I", self.result["grid_color_data_role"])
        self.assertIn("not a new candidate result", self.result["grid_color_data_role"])
        budget = self.result["solver_budget"]
        self.assertEqual(budget["variables_cm3"], 78)
        self.assertEqual(budget["variables_common"], 26)
        self.assertEqual(budget["full_g3_rows"], 33041)
        self.assertEqual(budget["failed_rows_old"], 10955)
        self.assertEqual(budget["failed_rows_I_full_prefix"], 728)
        self.assertEqual(budget["prefix_fall_checks"], 15367)
        self.assertEqual(budget["old_prefix_violating_samples"], 7551)
        self.assertEqual(budget["I_new_prefix_violating_samples"], 254)
        self.assertEqual(budget["conservative_g2_near_cells"], 85)
        self.assertEqual(budget["conservative_g2_near_points"], 2295)
        self.assertEqual(budget["near_cells_affected"], 57)
        self.assertEqual(budget["interface_cells"], 101)
        self.assertEqual(budget["color_samples"], 808)
        self.assertFalse(budget["budget"]["gpu"])
        json.dumps(self.result)

    def test_classification_by_family_and_actual_sample(self):
        cls = self.result["linear_relaxation_vs_actual"][
            "original_support_covers_I_full_prefix"]["classification"]
        fam = cls["classification_by_family"]
        self.assertEqual(sum(v["old_fail_persistent"] for v in fam.values()), 601)
        self.assertEqual(sum(v["I_new_only_regression"] for v in fam.values()), 127)
        self.assertEqual(fam["gray_step"]["total"], 1)
        self.assertEqual(fam["gray_step"]["I_new_only_regression"], 1)
        self.assertEqual(fam["profile_step"]["old_fail_persistent"], 36)
        self.assertEqual(fam["profile_fall"]["old_fail_persistent"], 55)
        self.assertEqual(fam["offset_step"]["old_fail_persistent"], 64)
        self.assertEqual(fam["offset_step"]["I_new_only_regression"], 37)
        self.assertEqual(fam["offset_fall"]["old_fail_persistent"], 199)
        self.assertEqual(fam["near_neutral"]["total"], 336)
        self.assertEqual(fam["near_neutral"]["old_fail_persistent"], 247)
        self.assertEqual(fam["near_neutral"]["I_new_only_regression"], 89)

    def test_active_for_interval_exact_and_boundary_semantics_and_csv(self):
        cells, verts = scope.active_for_interval(
            np.array([0.0, 0.0, 0.0]), np.array([64.0, 0.0, 0.0]))
        self.assertEqual(len(cells), 64)
        self.assertIn((0, 0, 0), cells)
        self.assertIn((31, 0, 0), cells)
        self.assertIn((63, 0, 0), cells)
        diag, _ = scope.active_for_interval([0.9, 0.9, 0.9], [1.1, 1.1, 1.1])
        self.assertEqual(set(diag), {(0, 0, 0), (1, 1, 1)})
        rev, _ = scope.active_for_interval([1.1, 1.1, 1.1], [0.9, 0.9, 0.9])
        self.assertEqual(set(rev), {(0, 0, 0), (1, 1, 1)})
        one, _ = scope.active_for_interval([1.0, 2.0, 3.0], [1.0, 2.0, 3.0])
        self.assertEqual(set(one), {(1, 2, 3)})
        narrow, _ = scope.active_for_interval([0.9999, 0.5, 0.5], [1.0001, 0.5, 0.5])
        self.assertEqual(set(narrow), {(0, 0, 0), (1, 0, 0)})
        qa = np.array([[0.0, 0.0, 0.0], [10.0, 0.0, 0.0]])
        qb = np.array([[2.0, 0.0, 0.0], [12.0, 0.0, 0.0]])
        nx3, _ = scope.active_for_interval(qa, qb)
        for cell in ((0, 0, 0), (2, 0, 0), (10, 0, 0), (12, 0, 0)):
            self.assertIn(cell, nx3)
        with self.assertRaises(ValueError):
            scope.active_for_interval(qa, qb[:1])
        b = scope.boundary_info([(0, 0, 0)])
        self.assertEqual(b["outer_wall_faces"], 3)
        self.assertEqual(b["outside_region_adjacent_faces"], 3)
        self.assertEqual(b["total_boundary_faces"], 6)
        self.assertEqual(b["exterior_faces"], 3)
        self.assertIn("outer-wall", b["exterior_faces_semantics"])
        b2 = scope.boundary_info([(0, 0, 0), (1, 0, 0)])
        self.assertEqual(b2["shared_pair_count"], 1)
        self.assertEqual(b2["outer_wall_faces"], 5)
        self.assertEqual(b2["outside_region_adjacent_faces"], 5)
        self.assertEqual(b2["total_boundary_faces"], 10)
        ev = scope.load_evidence()
        report = self.result
        support = report["original_support"]["capacity_support"]
        ac = tables._support_affected_cells(report, support)
        self.assertEqual(len(ac), 101)
        for key in ("outer_wall_faces", "outside_region_adjacent_faces",
                    "total_boundary_faces", "legacy_exterior_faces",
                    "legacy_exterior_faces_semantics"):
            self.assertIn(key, ac[0])
        q0 = np.array([0.25, 0.25, 0.25], np.float32)
        q1 = q0 + np.float32(0.005) * 64 * ev["constants"]["inv_span"]
        item = joint._make_item(
            "test", "near_neutral", "near", q0, q1, -1e-5, -5e-6,
            {"cell": [0, 0, 0], "offset": [0.25, 0.25, 0.25],
             "sample_key": ("near", (0, 0, 0), (0.25, 0.25, 0.25))})
        rows = tables._item_rows(
            [item], ev, "old", support, "H_old",
            {tuple(v) for v in ev["changed"]}, set(scope.d.REGION))
        for key in ("boundary_outer_wall_faces",
                    "boundary_outside_region_adjacent_faces",
                    "boundary_total_boundary_faces",
                    "boundary_exterior_faces_semantics", "sample_key"):
            self.assertIn(key, rows[0])
        self.assertEqual(int(rows[0]["boundary_outer_wall_faces"]), 3)
        self.assertEqual(int(rows[0]["boundary_outside_region_adjacent_faces"]), 3)
        self.assertEqual(int(rows[0]["boundary_total_boundary_faces"]), 6)
        self.assertEqual(int(rows[0]["boundary_exterior_faces"]), 3)

    def test_signed_margins_zero_gradient_gray_snapshot_and_boundaries(self):
        # Zero-gradient positive demand must never return feasible.
        G0 = np.array([[0.0, 0.0]])
        b0 = np.array([1.0])
        feasible, viol, it, zp, nz = joint._bounded_projection(G0, b0, iters=10)
        self.assertFalse(feasible)
        self.assertEqual(zp, 1)
        self.assertAlmostEqual(viol, 1.0)
        # Negative margin is slack and must not be clipped to zero.
        G1 = np.array([[1.0, 0.0]])
        b1 = np.array([-0.5])
        feasible1, _, _, zp1, _ = joint._bounded_projection(G1, b1, iters=10)
        self.assertTrue(feasible1)
        self.assertEqual(zp1, 0)
        # Positive demand beyond the bound is infeasible.
        G2 = np.array([[1.0, 0.0]])
        b2 = np.array([1.0])
        feasible2, _, _, _, _ = joint._bounded_projection(G2, b2, iters=10)
        self.assertFalse(feasible2)
        full = self.result["linear_relaxation_vs_actual"]["full_joint_linear"]
        self.assertTrue(full["signed_margin_preserved"])
        self.assertLess(full["min_need"], 0.0)
        self.assertGreater(full["max_need"], 0.0)
        self.assertFalse(full["zero_gradient_positive_blocks_feasible"])
        self.assertEqual(full["rows_zero_gradient_need_positive"], 0)
        self.assertFalse(full["includes_all_G4_G5"])
        self.assertIn("neither necessary nor sufficient", full["feasibility_interpretation"])
        self.assertIn("patch_report", full["gray_value_source"])
        self.assertTrue(full["gray_gradient_approx"])
        self.assertIn("self-check", full["trajectory_role"])
        self.assertIn("raw02j_review", full["C_review_note"])
        self.assertIn("fixed-original-peak", full["max_fall_snapshot"])
        self.assertEqual(full["formal_g3_rows_excluding_trajectory_self_check"], 8465)
        self.assertEqual(full["trajectory_self_check_rows"], 24576)
        gray = self.result["gray"]
        # J-D10: align gray step to same-machine prior.patch_report 36-point replay
        # dY; it must remain a strict FAIL (< 1e-6) and vary only by a finite FP32
        # ULP bound across platforms (Ubuntu observed ~3 ULP from Windows nominal).
        ev = scope.load_evidence()
        k, grids = ev["constants"], ev["grids"]
        rows, _ = scope.d.patch_report(grids, k, ev["old"], ev["new"])
        patch_map = {(r["mode"], r["patch"]): r for r in rows}
        y8 = float(patch_map[("l", "gray_-8")]["new_y"])
        y7 = float(patch_map[("l", "gray_-7")]["new_y"])
        local_step = y7 - y8
        report_step = gray["steps"]["l"]["new"]["steps"][0]
        self.assertEqual(report_step, local_step)
        self.assertTrue(np.isfinite(local_step))
        self.assertGreater(local_step, 0.0)
        self.assertLess(local_step, 1e-6)
        self.assertIn(0, gray["steps"]["l"]["new"]["failed"])
        ulp = float(np.spacing(np.float32(0.005)))
        self.assertGreater(ulp, 0.0)
        self.assertLessEqual(abs(local_step - 4.572793841362e-7), 4.0 * ulp)
        self.assertIn("patch_report", gray["value_source"])
        self.assertTrue(gray["gradient_approx"])
        self.assertIn("splice", self.result["interfaces"]["original_support_cells"]["note"])
        self.assertIn("splice", self.result["interfaces"]["I_cells"]["note"])
        self.assertIn("24-point", self.result["support_revision_note"])
        self.assertIn("26-point", self.result["support_revision_note"])
        self.assertIn("nonlinear capacity insufficient", self.result["support_revision_note"])
        self.assertIn("2240", self.result["historical_nominal_note"])
        self.assertIn("3970", self.result["historical_nominal_note"])
        self.assertIn("fabricated", self.result["optical_reference_boundary"])
        self.assertIn("not expanded", self.result["color_sampling_boundary"])


if __name__ == "__main__":
    unittest.main()
