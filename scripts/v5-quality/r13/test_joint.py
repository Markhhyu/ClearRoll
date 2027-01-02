import unittest

import numpy as np

import chart
from joint_color import BLUE, K, X, Y, crossing, interval, render, variants
from joint_scene import pattern
from joint_study import signals, render as atlas
from replay import old

GROUP = (0, .16, .58, -.17, 1.85, .06, .9, 4, 1, 19, .038, .86, -.18)


class JointTests(unittest.TestCase):
    def test_uncertain_green_is_not_a_line(self):
        h = np.full(K.shape, .04)
        h[36] = .015
        observed = h.copy()
        observed[35:38] = [0., .0034, 0.]
        kept, confidence = interval(K+36, h, observed, .0015, 0., 0.)
        self.assertAlmostEqual(confidence, 1.)
        np.testing.assert_allclose(kept[34:39], [1, 0, 0, 0, 1], atol=1e-10)
        observed[35:38] = .5*h[35:38]
        np.testing.assert_allclose(interval(K+36, h, observed, .0015, 0., 0.)[0][35:38],
                                   [.5]*3, atol=1e-8)
        self.assertEqual(interval(K+36, h, observed, .0015, np.ones_like(K), .01)[1], 0.)

    def test_needs_flanks(self):
        h = np.ones_like(K, dtype=float)
        obs = h.copy()
        obs[K >= 0] = 0.
        self.assertEqual(interval(K+36, h, obs, .01, 0., 0.)[1], 0.)

    def test_crossing_needs_both_plateaus(self):
        color = np.array([0, 1, 1, 2])[2*(Y % 2)+X % 2]
        gray = np.where(X <= 0, .18, .5)
        for vector in (BLUE, chart.RED):
            stripe = .021*np.exp(-.5*((Y-2)/.9)**2)*vector[color]
            right = crossing(gray+stripe*(X > 0), color, X, Y+36, 1.)
            self.assertIsNone(right)
            bell, predicted, _ = crossing(gray+stripe, color, X, Y+36, 1.)
            np.testing.assert_allclose(predicted, vector)
            self.assertAlmostEqual(bell[38], .021, places=5)

    def test_fixed_and_joint_have_same_chroma(self):
        f = np.array([[[.16, .2, .27], [.08, .1, .12]]])
        with self.assertRaises(ValueError):
            render(f, np.array([.01, 0., .01]), f[..., 0], np.ones((1, 2)))
        a, b = render(f, np.array([[.01, 0.]])[..., None]*chart.PURPLE,
                      np.array([[.7, .115]]), np.ones((1, 2)))
        self.assertLess(abs((a-f) @ chart.LUMA).max(), 2e-6)
        self.assertGreater(abs((b-f) @ chart.LUMA).max(), .005)
        self.assertLessEqual(abs(b-f).max(), .060001)
        np.testing.assert_allclose(b[..., 1:]-b[..., :-1], a[..., 1:]-a[..., :-1], atol=1e-7)

    def test_signed_cross_and_true_color_are_different(self):
        clean = {}
        for kind in ("blue", "red", "full"):
            rgb, zones = pattern(GROUP, kind)
            clean[kind] = signals(rgb[chart.ROI][zones["D"]])
            phase = old.LAYOUTS["RGGB"]
            codes = old.sample_image("RGGB", rgb.astype("<f4"))[0][chart.ROI]
            f = np.full((36, 36, 3), .3, dtype="<f4")
            (a, _, _, _, x, j), (_, weight, direction) = variants(codes, phase, f)
            self.assertEqual(direction, 1 if kind == "red" else -1)
            self.assertGreater(weight, .99)
            self.assertGreater(abs(x-a).max(), .005)
            self.assertGreater(abs(x-j).max(), .005)
        self.assertLess(clean["blue"]["cross"].max(), 0)
        self.assertGreater(clean["red"]["cross"].min(), 0)
        self.assertGreater(clean["full"]["purple"].min(), .001)
        np.testing.assert_allclose(clean["blue"]["cross"], clean["full"]["cross"], atol=1e-12)

    def test_reordered_identical_codes_and_changed_unseen_channels(self):
        rgb, _ = pattern(GROUP, "blue")
        inp = np.full(chart.SHAPE, .3, dtype="<f4")
        for i in (1, 62):
            chart.tile(inp, i)[:] = rgb
        chart.tile(inp, 62)[:17] = .7
        chart.tile(inp, 62)[::2, ::2, 2] = .5  # RGGB red sites, unobserved blue.
        codes = old.sample_image("RGGB", inp)[0]
        out, log = atlas(codes, old.LAYOUTS["RGGB"], np.full_like(inp, .3))
        self.assertGreater(log[1][1], 0.)
        self.assertEqual(log[1], log[62])
        for frame in out:
            np.testing.assert_array_equal(chart.tile(frame, 1), chart.tile(frame, 62))
