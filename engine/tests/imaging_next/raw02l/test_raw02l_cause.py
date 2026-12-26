"""Test the supplemental restart analysis without using any photo or GPU."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02l_cause as c
from test_raw02l_replay import frozen, simulated


class Attribution(unittest.TestCase):
    def test_axis_permutation_mean_with_coupled_term(self):
        # One bilinear term plus one independent component, including q=64.
        t = np.arange(65, dtype="<f4")
        x, y, z = np.meshgrid(t, t, t, indexing="ij")
        lut = np.stack((x*y, z, x-y), axis=3)
        a = np.array([[64, 2, 3]], "<f4")
        b = np.array([[62, 1, 0]], "<f4")
        terms, total = c.axis_effect(a, b, lut)
        np.testing.assert_allclose(total, [[66, 3, 1]])
        np.testing.assert_allclose(terms[0], [[3, 0, 2], [63, 0, -1], [0, 3, 0]])

    def test_report_keeps_old_H_when_H_also_worsens(self):
        old, new, reference = np.zeros((3, 2, 3), dtype=float)
        old[1, 0] = new[1, 1] = c.r.STRICT+1e-12
        new[0, 0] = c.r.STRICT
        report = c.transition(old, new, reference, np.array([False, True]))
        self.assertEqual(report["points"]["introduced"], 0)
        self.assertEqual(report["channels"]["introduced"], 1)
        self.assertEqual(report["new_vs_original_H"], 1)
        self.assertEqual(report["K_still_over_at_original_new"], 1)

    def test_no_effect_and_noninterference(self):
        h, k, constants = frozen()
        negative = c.r.d.read()["r", "gray_-8"]["negative"]
        a, b = simulated(h, k, constants, negative)
        x = c.r.decompose(a, b, h, k, constants)
        def analyze():
            return c.audit(x, dict(H=a, K=b), dict(H=h, K=k), constants)
        report = analyze()
        self.assertEqual(report["introduced"], [])
        self.assertEqual(report["max_pair_closure_error"], 0)
        for v in report["interventions"].values():
            self.assertEqual(v["max_K"], 0)
        b["trace_paper"][0, 0] += np.float32(.125)
        with self.assertRaisesRegex(ValueError, "observer output"):
            analyze()
