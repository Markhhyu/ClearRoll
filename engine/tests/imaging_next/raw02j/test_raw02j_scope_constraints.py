"""RAW02J-D support/constraint prechecks and counterexamples."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import raw02j_constraints as cons  # noqa: E402
import raw02j_scope as scope  # noqa: E402
import raw02j_tables as tables  # noqa: E402


class ConstraintChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = scope.load_evidence()
        cls.rep = scope.scope_report()
        cls.structural = cons.structural_support(cls.rep)
        cls.capacity = cons.capacity_support(cls.rep, cls.ev, cls.structural)
        cls.mapping = cons.map_against_support(
            cls.rep, cls.capacity["support"], cls.rep["changed_vertices"],
            sorted(scope.d.REGION))
        cls.catalog = cons.constraint_catalog()
        cls.budget = cons.solve_budget(cls.rep, cls.capacity["support"], 1917)
        cls.color = cons.color_region_evidence(
            cls.ev, cls.capacity["support"], sample_step=2)
        cls.classification = cons.classification_summary(
            cls.rep, cls.structural, cls.capacity, cls.mapping,
            cls.color, cls.budget)

    def test_structural_support_lower_bound_and_deletion(self):
        s = self.structural
        self.assertEqual(s["size"], 11)
        self.assertEqual(s["packing_lower_bound"], 8)
        self.assertLessEqual(s["packing_lower_bound"], s["size"])
        self.assertEqual(s["unique_active_sets"], 59)
        self.assertEqual(s["set_sizes"], [8, 12, 14])
        self.assertTrue(s["inclusion_minimal_structural"])
        for v in s["support"]:
            self.assertTrue(s["witnesses"][str(v)])
        self.assertTrue(cons.validate_support(s["support"]))
        # Counterexample: dropping any kept vertex loses a private failed check.
        for v in s["support"]:
            trial = [x for x in s["support"] if x != v]
            mapped = cons.map_against_support(
                self.rep, trial, self.rep["changed_vertices"], sorted(scope.d.REGION))
            self.assertLess(mapped["counts"]["under_proposed_reachable"], 349)

    def test_capacity_support_closure_outer_limit_and_deletion(self):
        c = self.capacity
        self.assertEqual(c["size"], 12)
        self.assertEqual(c["capacity_ok"], 349)
        self.assertEqual(c["capacity_fail"], 0)
        self.assertTrue(c["inclusion_minimal_capacity"])
        self.assertTrue(all(w is not None for w in c["capacity_witnesses"].values()))
        self.assertTrue(c["deleted_from_expansion"])
        self.assertTrue(c["affected_cells_closed"])
        self.assertEqual(c["affected_cells_count"], 71)
        self.assertTrue(c["outer_limit_ok"])
        self.assertEqual(c["support_max_vertex_index"], 8)
        self.assertEqual(c["affected_max_vertex_index"], 9)
        self.assertGreater(c["boundary"]["shared_pair_count"], 0)
        self.assertGreaterEqual(c["boundary"]["exterior_faces"], 0)
        self.assertTrue(c["full_column_rank"])
        self.assertEqual(c["rank"], 36)
        self.assertTrue(cons.validate_support(c["support"]))
        # Counterexamples: outer limit, duplicate, empty, non-integer vertices.
        for bad in ([(13, 0, 0)], [(0, 0, -1)], [(1, 1, 1), (1, 1, 1)], []):
            with self.assertRaises(ValueError):
                cons.validate_support(bad)

    def test_mapping_unreachability_dof_and_endpoint_mapping(self):
        m = self.mapping
        self.assertEqual(m["counts"], {
            "total": 349, "under_proposed_reachable": 349,
            "under_I_changed_reachable": 304, "under_I_frozen_reachable": 304})
        self.assertEqual(len(m["unreachable_under_I_changed"]), 45)
        self.assertEqual(len(m["unreachable_under_I_frozen"]), 45)
        self.assertIn("index/fall/5.6875->6.0", m["unreachable_under_I_changed"])
        self.assertIn("index/fall/6.75->7.0", m["unreachable_under_I_frozen"])
        self.assertIn("index/fall/7.8125->8.0", m["unreachable_under_I_frozen"])
        self.assertNotIn("index/fall/4.59375->5.0", m["unreachable_under_I_frozen"])
        rows = {r["id"]: r for r in m["rows"]}
        f56 = rows["index/fall/5.6875->6.0"]
        self.assertEqual(f56["active_I_frozen"], [])
        self.assertIn("unreachable_evidence_I_frozen", f56)
        self.assertTrue(f56["structural_reachable_proposed"])
        self.assertEqual(f56["support_dof_cm3"], 3 * f56["support_dof_vertices"])
        for key in ("vertices_start", "weights_start", "vertices_end",
                    "weights_end", "nonzero_start", "nonzero_end", "boundary"):
            self.assertIn(key, f56)
        self.assertEqual(len(f56["weights_start"]), 8)
        self.assertEqual(len(f56["weights_end"]), 8)
        for row in m["rows"]:
            self.assertTrue(row["structural_reachable_proposed"])
            self.assertGreater(row["support_dof_vertices"], 0)
            self.assertEqual(row["support_dof_cm3"], 3 * row["support_dof_vertices"])
        # Counterexample: adding a support vertex from the cell makes 5.6875->6 reachable.
        one = cons.map_against_support(
            self.rep, [(5, 5, 5)], self.rep["changed_vertices"], sorted(scope.d.REGION))
        self.assertTrue({r["id"]: r for r in one["rows"]}["index/fall/5.6875->6.0"]
                        ["structural_reachable_proposed"])

    def test_constraint_catalog_budget_and_classification(self):
        c = self.catalog
        for key in ("g1", "g2", "g3", "g4", "g5", "optical_reference_policy"):
            self.assertIn(key, c)
        g3 = c["g3"]
        self.assertEqual(g3["full_domain_total"], 33041)
        self.assertEqual(g3["full_domain_counts"]["gray_steps"], 12)
        self.assertEqual(g3["full_domain_counts"]["equal_profile_steps"], 448)
        self.assertEqual(g3["full_domain_counts"]["equal_profile_prefix_fall_checks"], 448)
        self.assertEqual(g3["full_domain_counts"]["index_profile_steps"], 448)
        self.assertEqual(g3["full_domain_counts"]["index_profile_prefix_fall_checks"], 448)
        self.assertEqual(g3["full_domain_counts"]["offset_profile_steps"], 2183)
        self.assertEqual(g3["full_domain_counts"]["offset_profile_prefix_fall_checks"], 2183)
        self.assertEqual(g3["full_domain_counts"]["near_neutral_interiors"], 2295)
        self.assertEqual(g3["full_domain_counts"]["trajectory_steps"], 12288)
        self.assertEqual(g3["full_domain_counts"]["trajectory_prefix_fall_checks"], 12288)
        g4 = c["g4"]
        self.assertEqual(g4["black_anchor_abs"], 1.5e-4)
        self.assertEqual(g4["toe_shift_abs"], 4e-4)
        self.assertEqual(g4["optical_rmse_increase_max"], 5e-5)
        col = g4["color_affected_region"]
        self.assertEqual(col["density_change_max"], 0.45)
        self.assertEqual(col["near_neutral_old_c_lt_1_5"],
                         {"new_c_max": 2.2, "delta_e76_max": 2.5})
        self.assertEqual(col["colored_old_c_ge_1_5"],
                         {"mean_chroma_retention_min": 0.80,
                          "point_chroma_retention_min": 0.60,
                          "hue_shift_deg_max": 20.0})
        g5 = c["g5"]
        self.assertEqual(g5["h_exceptions"]["q_fail"], {"l/gray_-8": 7})
        self.assertEqual(g5["h_exceptions"]["paper_strict_exceptions"],
                         ["k/gray_-8", "l/gray_-8", "l/gray_-7", "l/gray_-5"])
        self.assertEqual(g5["i_exceptions"]["prior_extra_q_fail"], 65)
        self.assertFalse(g5["i_exceptions"]["candidate_gpu_measured"])
        b = self.budget
        self.assertEqual(b["variables_cm3"], 36)
        self.assertEqual(b["variables_common"], 12)
        self.assertEqual(b["bounds_abs_density"], 0.45)
        self.assertEqual(b["constraints_g3_full_domain"], 33041)
        self.assertFalse(b["budget"]["gpu"])
        self.assertEqual(b["budget"]["outer_iterations_max"], 40)
        cl = self.classification
        self.assertEqual(cl["structural_reachable_proposed"], 349)
        self.assertEqual(cl["structural_unreachable_proposed"], 0)
        self.assertEqual(cl["structural_unreachable_I_changed"], 45)
        self.assertEqual(cl["structural_unreachable_I_frozen"], 45)
        self.assertEqual(cl["numerical_evidence"]["support_capacity_ok"], 349)
        self.assertEqual(cl["numerical_evidence"]["support_capacity_fail"], 0)
        self.assertTrue(cl["numerical_evidence"]["full_column_rank"])
        self.assertIsNone(cl["provably_infeasible_global"])
        self.assertIn("not solved", cl["solving_unknown"])
        self.assertEqual(cl["support_lower_bound_structural"], 8)
        self.assertEqual(cl["support_proposed_size"], 12)
        self.assertTrue(cl["not_claimed_global_optimum"])

    def test_optical_reference_no_fabrication_and_color_evidence(self):
        self.assertIsInstance(cons.optical_reference(self.ev, "l", "gray_-8"), float)
        no_optical = [key for key, grid in self.ev["grids"].items()
                      if "optical" not in grid]
        self.assertTrue(no_optical)
        for key in no_optical[:3]:
            self.assertIsNone(cons.optical_reference(self.ev, *key))
        self.assertIsNone(cons.optical_reference(self.ev, "unknown", "patch"))
        ev = self.color
        self.assertEqual(ev["affected_cells"], 71)
        self.assertEqual(ev["samples_per_cell"], 27)
        self.assertEqual(ev["samples"], 71 * 27)
        self.assertEqual(ev["optical_reference_used"], False)
        self.assertEqual(ev["density_fail_count"], 0)
        self.assertGreater(ev["c15_count"], 0)
        self.assertEqual(ev["c3_count"], 0)
        self.assertTrue(ev["high_chroma_status"].startswith("N/A"))
        self.assertTrue(ev["high_chroma_protection_missing"])
        self.assertTrue(ev["candidate_blocked_by_color"])
        self.assertIn("blocked", ev["color_gate_status"])
        self.assertIsNone(ev["min_chroma_retention_c3"])
        self.assertLess(ev["max_old_c"], 3.0)
        self.assertIn("near_neutral_delta_e_max", ev)
        self.assertIn("c15_point_retention_fail", ev)
        self.assertIn("c15_hue_fail", ev)
        self.assertIn("near_delta_e_fail", ev)

    def test_analyze_integration_serializable(self):
        result = cons.analyze(sample_step=1)
        self.assertEqual(result["schema"], "raw02j-constraints-v1")
        self.assertNotIn("_G", result["capacity_support"])
        json.dumps(result)
        self.assertEqual(result["capacity_support"]["size"], 12)
        self.assertEqual(result["capacity_support"]["capacity_ok"], 349)
        self.assertEqual(result["classification"]["structural_reachable_proposed"], 349)

    def test_entry_identity_audit_and_no_overwrite_negative(self):
        ev = scope.load_evidence()
        self.assertTrue(ev["identity_audit"]["all_ok"])
        bad = dict(ev)
        bad["source"] = ev["source"][:-1] + bytes([ev["source"][-1] ^ 1])
        with self.assertRaises(ValueError):
            scope.identity_audit(bad)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "out.json"
            scope.write_json_new(path, {"ok": True})
            self.assertTrue(path.exists())
            with self.assertRaises(FileExistsError):
                scope.write_json_new(path, {"ok": False})
            with self.assertRaises(FileExistsError):
                tables.write_csvs(td)


if __name__ == "__main__":
    unittest.main()
