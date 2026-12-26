"""Closed-form highlight reference controls. No candidate model or real image."""
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from raw03e_reference import Grid, Reading, prepare


class Control(unittest.TestCase):
    def setUp(self):
        grid = Grid(((0, 0), (1, 0), (2, 0), (3, 0)), "synthetic", 1, "D50")
        self.s = Reading(grid, np.array([[192]*3, [832, 704, 448], [1088, 700, 700], [900]*3]))
        self.t = Reading(grid, np.array([[320]*3, [1088, 1088, 832], [1088, 900, 900], [1088]*3]))
        self.target = Reading(grid, np.array([[.25]*3, [1.5, 1.25, .75], [1.]*3, [1.]*3]))
        self.clip = Reading(grid, np.minimum(self.target.values, 1.))
        self.params = dict(black=64, white=1088, ratio=Fraction(2), gray_indices=(0,), region=(1, 2, 3))

    def ref(self, **changes):
        return prepare(self.s, self.t, **(self.params | changes))

    def test_relative_linear_error(self):
        r = self.ref()
        self.assertEqual(r.values, ((1.5, 1.25, .75),))
        self.assertEqual(r.indices, (1,))
        x = r.compare(self.clip, self.target)
        self.assertEqual(x, dict(valid_pixels=1, excluded_short=1, artifact_only=1,
                                 control=3/14, trial=0))
        self.assertEqual(r.compare(self.target, self.target)["trial"], 0)
        self.s.values[:] = 0
        self.assertEqual(r.compare(self.clip, self.target), x)

    def test_exposure_roi_and_gray_cannot_be_refit(self):
        for params in (dict(black=0), dict(black=False), dict(white=64), dict(ratio=Fraction(4)),
                       dict(ratio=Fraction(1, 2)), dict(ratio=2.), dict(gray_indices=()),
                       dict(gray_indices=(1,)), dict(region=(0,)), dict(region=()),
                       dict(region=(1, 1)), dict(region=(-1,)), dict(region=(True,))):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.ref(**params)
        self.assertGreater(self.ref(white=1200).compare(self.clip, self.target)["trial"], 0)
        for invalid in (64, 0, 1088, 1090, 193):
            self.s.values[0, 1] = invalid
            with self.assertRaises(ValueError):
                self.ref()

    def test_missing_signal_has_no_score(self):
        for region in ((2,), (3,), (2, 3)):
            with self.assertRaisesRegex(ValueError, "no reference"):
                self.ref(region=region).compare(self.target, self.clip)
        self.t.values[1, :] = 1088
        self.assertEqual(self.ref().artifact_only, 2)
        self.s.values[1, 0] = 1088
        self.assertEqual(self.ref().rejected_short, 2)

    def test_paired_full_grid_required(self):
        grid = self.s.grid
        for wrong in (dict(camera="other"), dict(orientation=3), dict(space="encoded"),
                      dict(white_point="other"), dict(points=((0, 0), (2, 0), (1, 0), (3, 0)))):
            bad = replace(grid, **wrong)
            with self.assertRaises(ValueError):
                prepare(self.s, replace(self.t, grid=bad), **self.params)
            with self.assertRaises(ValueError):
                self.ref().compare(replace(self.target, grid=bad), self.clip)
        for obs in (None, np.ones((1, 3)), np.ones((4, 2)), np.full((4, 3), np.nan),
                    np.full((4, 3), np.inf), np.ma.masked_all((4, 3)), self.s.values):
            with self.assertRaises(ValueError):
                self.ref().compare(self.clip, replace(self.target, values=obs))
        for x in (self.target.values[:, ::-1], self.target.values[::-1],
                  self.target.values*2, self.target.values*.5):
            self.assertGreater(self.ref().compare(self.clip, replace(self.target, values=x))["trial"], 0)


if __name__ == "__main__":
    unittest.main()
