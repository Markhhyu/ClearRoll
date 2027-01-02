import unittest

import numpy as np

import chart
from gap_color import separate, tangent_scores
from gap_scene import masks, scene
from gap_study import apply, enough, violations
from replay import old

FIXTURE = (0, .16, .58, -.17, 1.85, .060, .9, 4, 0, 19)


class GapTests(unittest.TestCase):
    def test_center_is_not_its_neighbors(self):
        # Unit template, a complete interruption and a partly retained line.
        row = np.arange(18)
        one = np.ones(18)
        obs = one.copy()
        obs[[0, 8, 11]] = [0., 0., .5]
        _, scale, weak, joint, _ = tangent_scores(obs, 0., one, row, one, .01)
        self.assertEqual(weak[0], 1.)
        self.assertEqual(joint[0], 0.)  # no left support
        np.testing.assert_array_equal(joint[[8, 11]], [1., 1.])
        np.testing.assert_array_equal(scale, obs)
        self.assertFalse(np.any(tangent_scores(obs, 0., one, row, 0.*one, .01)[3]))

    def test_line_and_two_flanks(self):
        gray = (.16+.42*np.clip(.5+(chart.X+.17)/1.85, 0., 1.))[chart.ROI]
        f = np.repeat(gray[..., None], 3, axis=-1).astype("<f4")
        for kind in ("gap", "half"):
            rgb, zones = scene(FIXTURE, kind)
            raw = old.sample_image("RGGB", rgb.astype("<f4"))[0][chart.ROI]
            predicted, base, weight = separate(raw, old.LAYOUTS["RGGB"], f)
            self.assertGreater(weight, .99)
            for name in ("D", "L", "R"):
                m = zones[name]
                self.assertLess(abs(predicted[m]-rgb[chart.ROI][m]).max(), .0001)
            far = abs(chart.Y[chart.ROI]-4) >= 5
            np.testing.assert_array_equal(predicted[far], base[far])
            wide, _, _ = separate(raw, old.LAYOUTS["RGGB"], f, wide=True)
            self.assertGreater(abs(wide[far]-base[far]).max(), .00001)
            self.assertLess(abs((predicted.astype(float)-f) @ chart.LUMA).max(), 2e-6)

    def test_sides_and_boundaries(self):
        zs = masks(np.array([2, 1.5, -.7, .2, -1.5, 3.5]), np.arange(-2, 4), 0)
        self.assertEqual([np.flatnonzero(zs[n]).tolist() for n in ("L", "D", "R")],
                         [[1], [2], [3]])
        self.assertEqual(zs["W"].sum(), 6)
        with self.assertRaises(ValueError):
            masks(np.zeros(3), np.arange(3), 0)

    def test_no_labels_or_context_outside_crop(self):
        image = np.full(chart.SHAPE, .3, dtype="<f4")
        rgb = scene(FIXTURE, "gap")[0]
        for idx in (3, 33):
            chart.tile(image, idx)[chart.ROI] = rgb[chart.ROI]
        chart.tile(image, 3)[:16] = .7
        codes, _ = old.sample_image("GRBG", image)
        (_, _, result), weights = apply(codes, old.LAYOUTS["GRBG"], image)
        self.assertGreater(weights[3], 0.)
        np.testing.assert_array_equal(chart.tile(result, 3)[chart.ROI], chart.tile(result, 33)[chart.ROI])
        with self.assertRaises(ValueError):
            separate(chart.tile(codes, 3), old.LAYOUTS["GRBG"], chart.tile(image, 3))

    def test_separate_denominators_and_single_failure(self):
        self.assertTrue(enough("gap", "D", [1., .2, .18]))
        self.assertFalse(enough("half", "D", [.1, 1., .095]))
        self.assertFalse(enough("curve", "R", [.1, 1., .095]))
        self.assertFalse(enough("gap", "A", [0., 1., 0.]))
        self.assertTrue(enough("tint", "D", [1., 0., .000002]))
        rows = [{"regions": {"L": {"F": {"bias": 0.}, "G4": {"bias": v}}}}
                for v in (3e-6, 3.1e-6)]
        self.assertEqual(violations(rows, "F"), [[1, "L", "bias"]])
