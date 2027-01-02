"""Synthetic fixtures and fail-closed controls. No tuning on held-out decisions."""
import unittest

import numpy as np

from discriminator import estimate
from edge_scene import generate, panel
from replay import chart, old
from sealed import HELD


class RawEdges(unittest.TestCase):
    def test_holdout_assignment(self):
        self.assertEqual(len(HELD), 8)
        self.assertEqual(sorted((i, k) for i, _, k in HELD),
                         [(i, k) for i in range(4) for k in ("C", "V")])

    def test_truth_and_mosaic(self):
        a, entries = generate(HELD)
        self.assertEqual(len(entries), 72)
        for i in range(0, 48, 6):
            v, c = entries[i][3], entries[i+3][3]
            np.testing.assert_allclose(v @ chart.LUMA, entries[i+3][4][..., 1], atol=1e-14, rtol=0)
            self.assertGreater(float(abs(c-v).max()), .005)
            for j in (i, i+3):
                clean, plus, minus = (chart.tile(a, j+n).astype(float) for n in range(3))
                np.testing.assert_allclose(clean, (plus+minus)/2, atol=6e-8, rtol=0)
        for role in old.LAYOUTS:
            mosaic, _ = old.sample_image(role, a)
            for axis in range(4):
                np.testing.assert_array_equal(chart.tile(mosaic, axis*12+3), chart.tile(mosaic, 51+axis*4))

    def test_blind_controls(self):
        params = (.15, .55, 0., 2., .05, 1.)
        for kind, expected in (("V", "V"), ("C", "C"), ("gray", "?")):
            rgb, _, _ = panel(0, params, kind)
            for role in old.LAYOUTS:
                mosaic, _ = old.sample_image(role, rgb.astype("<f4"))
                self.assertEqual(estimate(mosaic[chart.ROI], old.LAYOUTS[role])["label"], expected)

    def test_no_coverage(self):
        code = np.full((36, 36), 12345, dtype="<u2")
        phase = old.LAYOUTS["RGGB"]
        self.assertEqual(estimate(code, phase)["label"], "?")
        for args in ((code[:-1], phase), (code.astype(float), phase), (code, (0, 1, 1, 1))):
            with self.assertRaises(ValueError):
                estimate(*args)
