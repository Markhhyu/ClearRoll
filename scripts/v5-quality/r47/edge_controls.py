"""Controls independent of the old screen and of any new image."""
import unittest

import numpy as np

from base_controls import fixture
from edge_color import (BORDER, JUMP, SEARCH, SMOOTH, apply, crossings, prepare,
                        references, transport, triangular)
from edge_trial import assess, delta_y, tiled
from shadow import Y, codes


def mapping(q, plus=None, mask=None):
    lifted = q if plus is None else plus
    m = np.ones(q.shape[:2]) if mask is None else mask
    i, j, _ = references(q, lifted, m)
    return dict(zip(i, j))


class Checks(unittest.TestCase):
    def test_direction(self):
        q = np.zeros((51, 57, 3))
        q[26:, :, 1] = JUMP + 1
        dest = mapping(q)
        # 14 samples inward from the last same-side row next to the jump.
        for y in range(51):
            pos = y*57+28
            if 12 <= y < 40:
                self.assertEqual(dest[pos], (11 if y < 26 else 40)*57+28)
            else:
                self.assertNotIn(pos, dest)
        self.assertEqual(mapping(q.transpose(1, 0, 2))[28*51+25], 28*51+11)
        q[26:, :, 1] = JUMP
        self.assertFalse(mapping(q))

    def test_ties_and_rejection(self):
        q = np.zeros((51, 51, 3))
        q[26:, :, 1] = q[:, 26:, 0] = 7800
        i, j = 25*51+25, 11*51+25
        self.assertEqual(mapping(q)[i], j)
        m = np.ones(q.shape[:2])
        m[11, 25] = .9
        self.assertNotIn(i, mapping(q, mask=m))
        t = q.copy()
        t[11, 25, 2] = JUMP*2+1
        self.assertNotIn(i, mapping(q, t))
        t[11, 25, 2] -= 1
        self.assertIn(i, mapping(q, t))
        q[:23, :, 0] = 8500
        dest = mapping(q, np.zeros_like(q))
        self.assertEqual(dest[i], 37*51+25)
        self.assertTrue(crossings(q, np.array([i]), np.array([dest[i]]))[0])

    def test_truncated(self):
        q = np.zeros((4, 4, 3))
        q[1:] += 7000
        self.assertFalse(mapping(q))

    def test_triangular_weights(self):
        raw = np.full((1, 21, 3), .02)
        raw[0, 0, 0] = .04
        mask = np.ones((1, 21))
        color = triangular(raw, codes(raw), mask)
        self.assertAlmostEqual(color[0, 10, 1], 121/122, places=10)
        np.testing.assert_allclose(color[0, 11], 1.)
        raw[0, 0, 0] = .9
        np.testing.assert_allclose(triangular(raw, codes(raw), mask)[0, 10], 1.)

    def test_native_difference_projection(self):
        ref = np.full((3, 3), 12000.)
        left = np.array([[-2100., 1800, 500]]*3)
        right = np.array([[3000., -900, 500]]*3)
        lo, hi = np.minimum(left, right), np.maximum(left, right)
        p = ref + np.array([lo[0], hi[1], .6*lo[2]+.4*hi[2]])
        projected = transport(p, ref, left, right)
        np.testing.assert_allclose(projected, p)
        p[0] += 14000
        p[1] -= 4000
        np.testing.assert_allclose(transport(p, ref, left, right) @ Y, p @ Y)
        np.testing.assert_allclose(transport(p, ref, left, left) @ Y, p @ Y)

    def test_support_and_bypass(self):
        self.assertEqual(BORDER, SMOOTH+SEARCH)
        s = np.random.default_rng(178).uniform(.01, .014, (43, 105, 3))
        s[:, 85:, 0] += .067
        s[:2] = .7
        lift = np.full_like(s, .075)
        prep = prepare(s, lift)
        smooth, out, t = apply(s, prep, "detail")
        self.assertGreater(t["used"], 0)
        self.assertGreater(np.count_nonzero(codes(smooth)-codes(out)), 0)
        self.assertLessEqual(delta_y(codes(smooth), codes(out)), 1.01)
        self.assertEqual(s[:2].tobytes(), out[:2].tobytes())
        self.assertEqual(s.tobytes(), apply(s, prep, "off")[1].tobytes())
        self.assertEqual(tiled(s, lift, codes(out), BORDER)["changed"], 0)
        self.assertGreater(tiled(s, lift, codes(out), 0)["changed"], 0)

    def test_color_guards(self):
        rows, prev = fixture(), fixture()
        self.assertFalse(assess(rows, prev, "detail")["reasons"])
        rows["detail"]["phase"]["6"][0] = 0
        rows["detail"]["edge"][0]["far"][1][0] += 257
        self.assertEqual(assess(rows, prev, "detail")["reasons"], ["line-sign"])
        rows["detail"]["edge"][0]["far"][1][0] += 1
        self.assertIn("far-shift", assess(rows, prev, "detail")["reasons"])

    def test_invalid(self):
        s = np.full((2, 2, 3), .02)
        for img in (s*np.nan, s*np.inf, s[:, 1:], s.astype("f")):
            with self.assertRaises(ValueError):
                prepare(s, img)


if __name__ == "__main__":
    unittest.main(verbosity=2)
