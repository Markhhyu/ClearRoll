import unittest
import numpy as np

from signal_color import chart, X, Y, main_loss, central_weight, restore
from panels import old, wings, crossing_chart
from grading import score

GROUP = (1, .1544, .6359, -.0834, 3.106, .06827, 1.227, -3, 0, 2893268674, .04691, .707, .546)


class SignalTests(unittest.TestCase):
    def test_equal_endpoint_and_observable_limits(self):
        stripe = np.zeros_like(X, dtype=float)
        stripe[X != 0] = 1.
        self.assertEqual(central_weight(stripe, X, .001), .5)
        stripe[18, 18] = .004
        self.assertAlmostEqual(central_weight(stripe, X, .001), .75)
        stripe[18, 18] = .01
        self.assertEqual(central_weight(stripe, X, .001), 1.)

    def test_known_fraction_with_silent_flank(self):
        h = np.full(X.shape, .01)
        h[Y == 1] = 0.
        for fraction in (0., .25, .5, .75, 1.):
            loss = main_loss(Y+36, h, h*(Y == 0)*(1.-fraction), .001, 0.*h, np.zeros(73))
            expected = np.zeros(73)
            expected[36] = 1.-fraction
            np.testing.assert_allclose(loss, expected, atol=1.e-9)

    def test_missing_color_information_is_not_a_deficit(self):
        loss = main_loss(X+36, 0.*X, X*.1, .0002, 0.*X, np.zeros(73))
        np.testing.assert_array_equal(loss, np.zeros(73))

    def test_neutral_and_one_code(self):
        f = np.full((*X.shape, 3), .2, dtype="<f4")
        for phase in old.LAYOUTS.values():
            for k in (-1, 0, 1):
                raw = np.full(X.shape, 13107, dtype="<u2")
                raw[18, 18] += np.int32(k)
                images, _ = restore(raw, phase, f)
                for image in images:
                    np.testing.assert_array_equal(image, f)

    def test_one_sided_and_through(self):
        image, _ = wings.chart_data([GROUP]*8)
        phase = old.LAYOUTS["GBRG"]
        codes = old.sample_image("GBRG", image)[0]
        for i in (0, 3, 6):
            raw = chart.tile(codes, i)[chart.ROI]
            f = chart.tile(image, i)[chart.ROI]
            images, (_, _, label, _, _) = restore(raw, phase, f)
            self.assertEqual(label, -1 if i == 3 else 0)
            if i != 3:
                np.testing.assert_array_equal(images, restore(raw, phase, f, disable_crossing=True)[0])
            for v in images:
                self.assertLess(abs((v.astype(float)-f) @ chart.LUMA).max(), 2.e-6)
                self.assertLessEqual(abs(v-f).max(), .060003)
            for a, b in ((0, 1), (2, 3)):
                delta = images[b].astype(float)-images[a]
                self.assertLess(abs(delta[..., 0]-delta[..., 2]).max(), 3.e-6)

    def test_perfect_baseline_cannot_pass(self):
        groups = [GROUP]*8
        image, entries = crossing_chart(groups)
        phase = old.LAYOUTS["GBRG"]
        raw = old.sample_image("GBRG", image)[0]
        result = score(raw, phase, entries, [image]*3, groups)
        for arm in result["arms"].values():
            self.assertFalse(arm["passed"])
            self.assertEqual(arm["strata"]["all"]["n"], 72)
            self.assertIn("pair_cross_mae", arm["groups"]["full"])
