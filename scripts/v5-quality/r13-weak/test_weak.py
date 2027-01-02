"""Synthetic regression checks without retained Vulkan acquisitions."""
import unittest

import numpy as np

from extra_study import scenes, groups, evaluate
from side_controls import trials, restore, chart, prior, EPS
from weak_grade import diagonal


class WeakRegression(unittest.TestCase):
    def test_flat_and_clean_ramp(self):
        phase = (0, 1, 1, 2)
        for v in (np.full((36, 36), .3), np.broadcast_to(np.linspace(.15, .55, 36), (36, 36))):
            f = np.repeat(v[..., None], 3, axis=2).astype("<f4")
            codes = np.rint(65535*v).astype("<u2")
            frames, _ = restore(codes, phase, f)
            for image in frames:
                np.testing.assert_array_equal(image, f)

    def test_row_parity(self):
        g = [3, 0, 0, 0, 0, .04, 0, -3, 0]
        self.assertEqual(diagonal(g, (2, 1, 1, 0)), 1)
        self.assertEqual(diagonal(g, (1, 0, 2, 1)), -1)
        g[8] = 1
        self.assertEqual(diagonal(g, (1, 0, 2, 1)), 0)

    def test_one_sided_interference(self):
        changes = [0, 0]
        for i, (codes, phase, f, mask, _) in enumerate(trials()):
            if i//24 not in (4, 5):
                continue
            (m, w, r, t), info = restore(codes[2], phase, f)
            np.testing.assert_array_equal(m, r)
            colored = (f+.003*chart.PURPLE).astype("<f4")
            (m, w, r, t), info = restore(codes[2], phase, colored)
            self.assertEqual(info[2], 0)
            changes[0] += int(not np.array_equal(m, w))
            changes[1] += int(not np.array_equal(m, r))
            self.assertTrue(np.array_equal(t, w) or np.array_equal(t, r))
            for v in (w, r, t):
                diff = v.astype(float)-m
                self.assertLessEqual(abs(diff[..., 0]-diff[..., 2]).max(), EPS)
                self.assertLessEqual(abs(diff @ chart.LUMA).max(), 2e-6)
            self.assertTrue(np.all(prior.purple(w[mask]) <= prior.purple(m[mask])+EPS))
        self.assertTrue(all(changes), changes)

    def test_duplicate_and_complement(self):
        count = 0
        for case in scenes(groups("rv6x")):
            a, b = case[0]
            if not np.array_equal(a["codes"], b["codes"]):
                continue
            subset, row = evaluate(case)
            self.assertEqual(subset, "same")
            self.assertEqual(row["copy"]["joint"], 1)
            self.assertEqual(row["copy"]["added"], 1)
            self.assertEqual(row["adaptive"]["joint"], 0)
            self.assertEqual(row["adaptive"]["added"], 0)
            self.assertEqual(row["adaptive"]["missed"], 0)
            for mode in ("normal", "tangent"):
                self.assertEqual(row[mode]["acted"], 0)
            count += 1
        self.assertEqual(count, 7)


if __name__ == "__main__":
    unittest.main()
