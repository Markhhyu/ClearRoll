"""Check necessary conditions separately from the observed edge failures."""
import unittest

import numpy as np

from base_bounds import feasibility, replay
from shadow import codes


class Bounds(unittest.TestCase):
    def test_primary_and_neutral(self):
        target = np.array([20000.]*4)
        for ray in ([1., 0., 0.], [0., 0., 0.], [1., .25, .1]):
            reason, proof = feasibility(ray, target-257, target+257)
            self.assertEqual(reason, "rgb")
            self.assertEqual(proof, [20000]*3)
        self.assertEqual(feasibility([1., 1., 1.], target, target)[0], "open")

    def test_y_and_empty_intersection(self):
        rgb = [1., 1., 1.]
        low, high = [0, 0, 0, 900], [100, 2000, 2000, 1100]
        why, other = feasibility(rgb, np.array(low), np.array(high))
        self.assertEqual(why, "y")
        self.assertIsNotNone(other)
        high[3] = 899
        self.assertEqual(feasibility(rgb, np.array(low), np.array(high)), ("y", None))

    def test_no_false_exclusion(self):
        for x in (0, .00001, .0031307999, .0031308, .0031308001, .25, .98, 1.):
            linear = np.array([x, .6*x, .08*x])
            q = codes(linear)
            expected = np.r_[q, q @ [.2126, .7152, .0722]]
            self.assertEqual(feasibility(linear, expected, expected)[0], "open")

    def test_missing_arm(self):
        with self.assertRaises(ValueError):
            replay({"Nbase": [], "Ndetail": []})


if __name__ == "__main__":
    unittest.main(verbosity=2)
