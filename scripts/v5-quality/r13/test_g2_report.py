"""Coverage and numerical guards for the separate, post hoc controls."""
import unittest
import numpy as np

from g2_report import difference, support
from edge_scene import panel
from replay import chart, old
from rival import inspect, residual


class Diagnostics(unittest.TestCase):
    def test_registered_roi(self):
        mask = support()
        self.assertEqual(int(mask.sum()), 18*36*7 + 45*36**2 + 3*11*40 + 6*40**2)
        x = np.zeros(chart.SHAPE, dtype="<f4")
        y = x.copy()
        y[0, 0] = 1.e-4
        chart.tile(y, 65)[26, 16, 0] = 1.e-5
        chart.tile(y, 71)[16, 16, 0] = 1.e-6
        info = difference(x, y, mask)
        self.assertEqual((info["pixels"], info["roi_pixels"]), (2, 1))

    def test_extension_is_nested(self):
        for kind in ("C", "unequal"):
            rgb, _, _ = panel(2, (.16, .58, 0., 2., .05, 1.), kind)
            codes, _ = old.sample_image("RGGB", rgb.astype("<f4"))
            crop = codes[chart.ROI]
            phase = old.LAYOUTS["RGGB"]
            tied = residual(crop, phase, 2, tied=True)
            separate = residual(crop, phase, 2, tied=False)
            self.assertLessEqual(separate, tied+1e-12)
            self.assertLess(separate, 1e-5)
            if kind == "unequal":
                self.assertGreater(tied, .001)

    def test_refuse_holdout(self):
        with self.assertRaisesRegex(ValueError, "exclude holdout"):
            inspect([None]*72, old.LAYOUTS["GRBG"], [None]*72)
