"""Synthetic checks for a rejection-only bound. Never access photographs."""
import unittest

import numpy as np

import long_limit as limit
import reference as ref
from check_reference import pattern


class Bound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frame = np.repeat(pattern(1152, 1536)[None], 4, axis=0)

    def test_full_support_is_not_a_pass(self):
        a = self.frame
        upper = limit.ceiling(a)
        self.assertTrue(upper["possible"])
        for name in ("fit", "check"):
            self.assertEqual(upper[name], dict(joint=24, area=24, detail=24, quadrants=4))
        for gain in (4, 8/3):
            good = ref.screen(a, a/gain, ref.PHASE, gain, np.ones(4))
            self.assertEqual(good["geometry"]["fit"], 24)
        blind = ref.screen(a, np.zeros_like(a), ref.PHASE, 4, np.ones(4))
        self.assertEqual(blind["geometry"]["fit"], 0)

    def test_marginals_not_joint(self):
        rows = [(q % 4, True, True) for q in range(7)]
        rows += [(2, False, True), (3, True, False)]
        self.assertEqual(limit._summarize(rows), dict(area=8, detail=8, joint=7, quadrants=4))

    def test_distribution_and_green_phase(self):
        a = self.frame.copy()
        # There are six upper-left fit centres and six upper-right.
        for g, key in enumerate(("fit", "check")):
            other = "fit" if g else "check"
            a[:] = self.frame
            a[1+g] = 0
            centres = [(i, j) for i in range(6) for j in range(8) if (i+j)%2 == g]
            for indices, count, quads, possible in (
                (range(9), 9, 2, False),
                ([0, 1, 2, 3, 4, 5, 12], 7, 3, False),
                ([0, 1, 2, 3, 4, 5, 6, 12], 8, 3, True),
            ):
                a[1+g] = 0
                for n in indices:
                    i, j = centres[n]
                    idx = np.s_[1+g, 192*i:192*(i+1), 192*j:192*(j+1)]
                    a[idx] = self.frame[idx]
                upper = limit.ceiling(a)
                self.assertEqual(upper[key]["joint"], count)
                self.assertEqual(upper[key]["quadrants"], quads)
                self.assertEqual(upper[other]["joint"], 24)
                self.assertEqual(upper["possible"], possible)

    def test_area_cutoff_with_matching_short(self):
        a = np.zeros_like(self.frame)
        a[1, 60:132, 76:116] = self.frame[1, 60:132, 76:116]
        # 72 by 40, eroded by four on each side. A single corner costs one.
        for n in (2048, 2047):
            patch = a[1, 48:144, 48:144]
            self.assertEqual(ref.interior(ref.inside(patch, .02, .90), 4).sum(), n)
            self.assertEqual(limit.ceiling(a)["fit"]["joint"], int(n == 2048))
            errors = []
            pos = ref.match(patch, a[1, :192, :192]/4, 4, rejected=errors)
            self.assertEqual(pos is None, n < 2048)
            self.assertEqual(errors, ["overlap"] if n == 2047 else [])
            a[1, 60, 76] = 0

    def test_flat_white_and_low_signal(self):
        for a, count in ((np.full_like(self.frame, .4), 24),
                         (np.ones_like(self.frame), 0), (self.frame*.04, 0)):
            r = limit.ceiling(a)
            self.assertFalse(r["possible"])
            self.assertEqual(r["fit"]["area"], count)
            self.assertEqual(r["check"]["detail"], 0)

    def test_grid_truncates_fractional_centres(self):
        # (1, 1) lies at (288.8, 288 + 6/7) before integer conversion.
        a = np.zeros((4, 1156, 1542), dtype=np.float32)
        a[1, 240:312, 240:280] = self.frame[1, 240:312, 240:280]
        self.assertEqual(limit.ceiling(a)["fit"]["joint"], 1)
        for axis in (1, 2):
            self.assertEqual(limit.ceiling(np.roll(a, -1, axis))["fit"]["joint"], 0)

    def test_near_energy_cutoff_agrees_with_match(self):
        # Log-domain contrast changes linearly while the entire patch is valid.
        a = np.zeros_like(self.frame, dtype=np.float64)
        scene = pattern(192, 192).astype(np.float64)
        d = ref.detail(scene[48:144, 48:144], 1)
        scale = .005/np.sqrt(np.mean(d*d))
        for side in (-1, 1):
            b = .125*(scene/.125)**(scale*(1+side*1e-8))
            a[1, :192, :192] = b
            errors = []
            ref.match(b[48:144, 48:144], b/4, 4, rejected=errors)
            self.assertEqual(errors == ["detail"], side < 0)
            self.assertEqual(limit.ceiling(a)["fit"]["detail"], int(side > 0))

    def test_malformed(self):
        bad = self.frame.copy()
        bad[2, 1, 1] = np.nan
        for a in (bad, self.frame[0], self.frame[:3], self.frame[:, :1151],
                  self.frame[:, :, :1535], self.frame.astype(np.uint8)):
            with self.assertRaises(ValueError):
                limit.ceiling(a)


if __name__ == "__main__":
    unittest.main()
