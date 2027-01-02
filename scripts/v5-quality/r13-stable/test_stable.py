import unittest

import numpy as np

from stable import chart, X, Y, coordinate, correct, refine, variants
from joint_color import BLUE, K
from model import purple
from panels import old, wings, crossing_chart
from assessment import score


GROUP = (1, .1544, .6359, -.0834, 3.106, .06827, 1.227, -3, 0, 2893268674, .04691, .707, .546)


class StableTests(unittest.TestCase):
    def test_overshoot_is_not_accepted(self):
        x = np.array([.03, 0., .7])
        obs = np.full(16, .0301)

        def jacobian(z):
            # A nearly singular, badly scaled local linearization.
            return np.tile([1.+500.*(z[0]-.03), 0., 0.], (16, 1))

        for monotone in (False, True):
            trace = []
            out = refine(x, ([0., -11., .48], [.08, 11., 1.7]), obs, 8, jacobian,
                         monotone=monotone, log=trace)
            self.assertLessEqual(trace[-1][0], trace[0][0])
            self.assertLessEqual(abs(obs-out[0]*jacobian(out)[:, 0]).max(), .000101)
            if monotone:
                self.assertTrue(all(a[0] >= b[0] for a, b in zip(trace, trace[1:])))
                self.assertLess(trace[-1][0], trace[0][0])
            else:
                self.assertGreater(trace[1][0], trace[0][0])

    def test_cross_component_changes_sign_without_adding_purple(self):
        f = np.full((36, 36, 3), .33)
        src = (f+.015*chart.PURPLE+.006*BLUE).astype("<f4")
        line = .03*np.exp(-.5*(K/.65)**2)
        result = correct(src, f, X, Y+36, (line, chart.RED, np.zeros_like(line)))
        self.assertGreater(result[18, 18, 0]-result[18, 18, 2], .029)
        np.testing.assert_allclose(purple(result), purple(src), atol=1e-7)
        self.assertLess(abs((result-src) @ chart.LUMA).max(), 2e-6)
        np.testing.assert_array_equal(result[abs(X) >= 4], src[abs(X) >= 4])

    def test_no_color_synthesized_by_luminance_shift(self):
        f = np.full((36, 36, 3), .29, dtype="<f4")
        t, j = coordinate(f, f.astype(float), np.full(X.shape, .02), X)
        np.testing.assert_array_equal(t, f)
        self.assertAlmostEqual(float(j[18, 18, 0]-f[18, 18, 0]), .01, places=6)
        np.testing.assert_array_equal(j[..., 0], j[..., 2])
        np.testing.assert_array_equal(j[abs(X) >= 4], t[abs(X) >= 4])

    def test_flat_and_one_code(self):
        f = np.full((36, 36, 3), .3, dtype="<f4")
        raw = np.full(X.shape, 19000, dtype="<u2")
        for step in (-1, 0, 1):
            raw[18, 18] = 19000+step
            frames, tr = variants(raw, old.LAYOUTS["GBRG"], f)
            self.assertEqual(tr["c"], 0)
            for a in frames:
                np.testing.assert_array_equal(a, f)

    def test_noise_sign_does_not_change_known_blue_to_red(self):
        image, _ = wings.chart_data([GROUP]*8)
        for role, phase in old.LAYOUTS.items():
            codes = old.sample_image(role, image)[0]
            for i in (3, 4, 5):
                src = chart.tile(image, i)[chart.ROI]
                raw = chart.tile(codes, i)[chart.ROI]
                for delta in (-1, 0, 1):
                    inp = raw.copy()
                    inp[18, 18] = int(inp[18, 18])+delta
                    _, info = variants(inp, phase, src)
                    self.assertEqual(info["c"], -1)
                    self.assertLessEqual(info["S"][-1][0], info["S"][0][0]+1e-12)

    def test_uniform_grid_and_legacy_readout(self):
        params = [GROUP]*8
        image, entries = crossing_chart(params)
        phase = old.LAYOUTS["GBRG"]
        codes = old.sample_image("GBRG", image)[0]
        result = score(codes, phase, entries, [image]*3, params)
        self.assertEqual(len(result["traces"]), 72)
        for arm in result["arms"].values():
            self.assertEqual(len(arm["groups"]), 3)
            self.assertIn("pair_cross_mae", arm["groups"]["full"])
            # A perfectly clean reference has no margin for the required gains.
            self.assertFalse(arm["passed"])
