from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from zero_transitions import REASONS, transitions


class ZeroTransitions(unittest.TestCase):
    def setUp(self):
        def rgb(a):
            return np.repeat(np.array(a, dtype=np.float32).reshape(-1, 1, 1), 3, axis=2)
        self.stages = dict(linear_in=rgb([0, 1, 1, 1, 1]), grade=rgb([0, -1, 1, 1, -1]),
                           convert=rgb([0, -1, 0, 1e-8, 1]), out16=rgb([0, 0, 0, 0, 65535]).astype("u2"))

    def test_partition(self):
        a = transitions(self.stages, rows=2)
        self.assertEqual(a, transitions(self.stages, rows=1))
        self.assertEqual([a[k] for k in REASONS], [1, 1, 1, 1])
        self.assertEqual(a["channels"]["positive_lost"], [1, 1, 1])
        self.assertEqual(a["channels"]["negative_lost"], [1, 1, 1])
        self.assertEqual(a["recovered_after_grade"], 1)
        self.stages["out16"][-1, 0, 1] = 0
        self.assertEqual(transitions(self.stages)["channels"]["positive_lost"], [1, 2, 1])

    def test_rejections(self):
        with self.assertRaises(ValueError):
            transitions(self.stages, identity=True)
        for change in (dict(film_in=self.stages["grade"]), dict(convert=np.ones((5, 1, 3))),
                       dict(grade=self.stages["grade"][:1]), dict(convert=-self.stages["convert"]),
                       dict(convert=np.full((5, 1, 3), np.nan, dtype="f4"))):
            with self.assertRaises(ValueError):
                transitions(dict(self.stages, **change))
