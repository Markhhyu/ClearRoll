"""No holdout pixels or answers used in these decision tests."""
import unittest

from confirm import decide, verdict
from edge_scene import panel
from replay import chart, old


class Confirmation(unittest.TestCase):
    def test_thresholds(self):
        perfect = list("VVVCCC???"*8)
        self.assertTrue(verdict(perfect)["passed"])
        for k, replacement in ((0, "C"), (4, "V"), (8, "V")):
            trial = perfect.copy()
            trial[k] = replacement
            self.assertFalse(verdict(trial)["passed"])
        for k in (0, 3):
            trial = perfect.copy()
            for i in (0, 9, 18):
                trial[k+i] = "?"
                self.assertEqual(verdict(trial)["passed"], i < 18)
        for k in (1, 4):
            trial = perfect.copy()
            for i in range(5):
                trial[k+i*9] = "?"
                self.assertEqual(verdict(trial)["passed"], i < 4)

    def test_known_unequal_shift(self):
        # Development cell #50. Competing explanations reject V but do not certify C.
        rgb, _, _ = panel(0, (.16, .58, -.17, 1.85, .060, .90), "unequal")
        mosaic, _ = old.sample_image("RGGB", rgb.astype("<f4"))
        row = decide(mosaic[chart.ROI], old.LAYOUTS["RGGB"])
        self.assertEqual(row["label"], "?")
        self.assertLess(row["independent_shift"], row["v"][0])
