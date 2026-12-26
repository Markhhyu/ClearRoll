"""RAW02J-D scope prechecks and counterexamples (public/synthetic evidence only)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import raw02j_scope as scope  # noqa: E402


class ScopeChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = scope.load_evidence()
        cls.rep = scope.scope_report()

    def test_reconstruction_and_failure_counts(self):
        self.assertEqual(len(self.ev["changed"]), 34)
        self.assertEqual(len(self.ev["cells"]), 87)
        near = self.rep["near_neutral"]
        self.assertEqual(len(near["bases"]), 30)
        self.assertEqual(near["counts"],
                         {"introduced": 89, "persistent": 92,
                          "resolved": 321, "pass": 308})
        self.assertEqual(sum(near["counts"].values()), 810)
        s = self.rep["failure_summary"]
        self.assertEqual(s["count"], 349)
        self.assertEqual(s["index_failed_steps"], 36)
        self.assertEqual(s["index_failed_falls"], 4)
        self.assertEqual(s["offset_failed_lines"], 7)
        self.assertEqual(s["offset_failed_steps"], 101)
        self.assertEqual(s["offset_failed_falls"], 26)
        self.assertEqual(s["gray_failed_steps"], 1)
        self.assertTrue(s["equal_profile_passes"])
        self.assertEqual(s["active_cells_count"], 43)
        self.assertEqual(s["active_vertices_count"], 134)
        self.assertEqual(s["active_max_index"], 8)

    def test_index_4_5_and_5_6_and_full_4_8(self):
        falls = {round(f["peak_q"][0], 5): f for f in self.rep["index"]["failed_falls"]}
        self.assertEqual(set(falls), {4.59375, 5.6875, 6.75, 7.8125})
        f45 = falls[4.59375]
        self.assertAlmostEqual(f45["fall_new"], 2.090982161462307e-4, delta=1e-10)
        self.assertEqual(f45["cells"], [[4, 4, 4], [5, 5, 5]])
        self.assertEqual(f45["trough_q"], [5.0, 5.0, 5.0])
        self.assertEqual(f45["nonzero_end"], [[5, 5, 5]])
        self.assertEqual(len(f45["nonzero_start"]), 8)
        self.assertEqual(len(f45["active_in_I_frozen"]), 2)
        self.assertEqual(len(f45["active_changed_I"]), 1)
        f56 = falls[5.6875]
        self.assertAlmostEqual(f56["fall_new"], 1.2821657583117485e-4, delta=1e-10)
        self.assertEqual(f56["cells"], [[5, 5, 5], [6, 6, 6]])
        self.assertEqual(f56["active_in_I_frozen"], [])
        self.assertEqual(f56["active_changed_I"], [])
        self.assertEqual(f56["nonzero_end"], [[6, 6, 6]])
        for peak in (6.75, 7.8125):
            self.assertEqual(falls[peak]["active_in_I_frozen"], [])
            self.assertEqual(falls[peak]["active_changed_I"], [])
        steps = {round(s["q_start"][0], 5): s for s in self.rep["index"]["failed_steps"]}
        self.assertAlmostEqual(steps[4.96875]["delta_new"], -3.103911876678467e-5, delta=1e-10)
        self.assertAlmostEqual(steps[5.96875]["delta_new"], -2.54153273999691e-5, delta=1e-10)
        self.assertEqual(steps[4.96875]["direction"]["q_delta"], [1 / 32] * 3)
        # Endpoint nonzero active set is not the whole path cell union.
        self.assertEqual(len(steps[4.96875]["active_vertices"]), 8)
        self.assertEqual(len(steps[4.96875]["path_vertices"]), 15)

    def test_near_neutral_mapping_and_89_points(self):
        near = self.rep["near_neutral"]
        intro = [p for p in near["points"] if p["classification"] == "introduced"]
        self.assertEqual(len(intro), 89)
        by_cell = {}
        for p in intro:
            by_cell[tuple(p["cell"])] = by_cell.get(tuple(p["cell"]), 0) + 1
        self.assertEqual(by_cell, {(0, 1, 0): 7, (0, 1, 1): 16, (1, 1, 0): 18,
                                   (1, 2, 1): 6, (1, 2, 2): 22, (2, 2, 1): 1,
                                   (2, 3, 3): 19})
        nominated = {tuple(c) for c in scope.d.CELLS}
        self.assertFalse(any(cell in nominated for cell in by_cell))
        for p in intro:
            self.assertEqual(p["direction"]["log_positive_delta"], [0.005] * 3)
            self.assertEqual(len(p["weights_start"]), 8)
            self.assertEqual(len(p["weights_end"]), 8)
            self.assertAlmostEqual(sum(p["weights_start"]), 1.0, delta=1e-12)
            self.assertAlmostEqual(sum(p["weights_end"]), 1.0, delta=1e-12)
            self.assertEqual(len(p["nonzero_start"]), 8)
            self.assertEqual(len(p["nonzero_end"]), 8)
            self.assertEqual(len(p["active_vertices"]), 8)
            self.assertEqual(p["cell_start"], p["cell_end"])
            self.assertTrue(p["active_changed_I"])
        worst = [p for p in intro if p["cell"] == [0, 1, 0]
                 and p["offset"] == [0.75, 0.75, 0.75]][0]
        self.assertAlmostEqual(worst["delta_new"], -2.281e-4, delta=3e-7)
        self.assertLess(worst["delta_new"], -2.28e-4)
        persistent = [p for p in near["points"] if p["classification"] == "persistent"]
        resolved = [p for p in near["points"] if p["classification"] == "resolved"]
        self.assertEqual(len(persistent), 92)
        self.assertEqual(len(resolved), 321)

    def test_equal_gray_boundaries_and_optical_policy(self):
        self.assertTrue(self.rep["equal"]["passes"])
        self.assertGreaterEqual(self.rep["equal"]["new"]["min_step"], -1e-6)
        self.assertLessEqual(self.rep["equal"]["new"]["fall"], 2e-6)
        gray = self.rep["gray"]["gray/l/-8->-7"]
        self.assertLess(gray["delta_new"], 1e-6)
        self.assertEqual(gray["blocks"], ["gray_-8", "gray_-7"])
        self.assertEqual(len(gray["active_vertices"]), 8)
        self.assertTrue(gray["active_changed_I"])
        b0 = gray["boundary"]
        self.assertEqual(b0["exterior_faces"], 3)
        self.assertTrue(any(p["boundary"]["exterior_faces"] == 3
                            for p in self.rep["near_neutral"]["points"]
                            if p["cell"] == [0, 0, 0]))
        self.assertEqual(scope.weights_at([5.0, 5.0, 5.0])[2],
                         (1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
        self.assertEqual(scope.nonzero_vertices(
            *scope.weights_at([5.0, 5.0, 5.0])[1:]), [(5, 5, 5)])


if __name__ == "__main__":
    unittest.main()
