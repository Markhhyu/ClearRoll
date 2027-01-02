"""Controls for the R-47G analytic screen."""
import unittest

import numpy as np

import edge_color as edge
from guard_color import BORDER, RADIUS, TOP, chroma, correct, missing
from guard_trial import inputs, pattern, reasons
from shadow import Y


class Guards(unittest.TestCase):
    def test_gate_and_missing_support(self):
        q = np.full((51, 1, 3), 2200.)
        q[26:] += 8000
        v = np.full_like(q, 18000.)
        m = np.ones(q.shape[:2])

        def lost():
            return missing(q, m, *edge.references(q, v, m)[:2])

        v[11, 0, 0] += 12288
        self.assertFalse(lost()[25, 0])
        v[11, 0, 0] += 1
        self.assertTrue(lost()[25, 0])
        v[11] = 18000
        m[11] = .9
        self.assertTrue(lost()[25, 0])
        m[11] = 1
        self.assertFalse(lost()[25, 0])
        # A transfer rejected at the gamut check has no used index.
        self.assertTrue(missing(q, m, np.array([], int), np.array([], int))[25, 0])
        cut = q[22:31]
        self.assertTrue(missing(cut, m[22:31], *edge.references(
            cut, v[22:31], m[22:31])[:2])[3, 0])
        q[16:26] += 6800
        q[26:] += 6800
        self.assertIn(25, edge.references(q, v, m)[0])
        self.assertTrue(lost()[25, 0])

    def test_reference_substitution(self):
        q = np.full((51, 1, 3), 2200.)
        q[26:] += 8000
        v = np.full_like(q, 19000.)
        m = np.ones(q.shape[:2])
        p = v + [500., -400., 0]
        v[11, 0, 0] += 12289
        outputs = []
        for change in (np.zeros(3), np.array([17, -10, 49])):
            other = v.copy()
            other[11] += change
            self.assertAlmostEqual(float(change @ Y), 0)
            lost = missing(q, m, *edge.references(q, other, m)[:2])
            self.assertTrue(lost[25, 0])
            outputs.append(correct(p, q, other, m, lost)[0][25])
        np.testing.assert_array_equal(*outputs)
        np.testing.assert_allclose(chroma(outputs[0]), chroma(v[25]), atol=1e-8)

    def test_switches(self):
        rows = pattern("combo")
        self.assertGreater(rows["E"]["stats"]["anchor_error"], RADIUS)
        self.assertGreater(rows["B"]["stats"]["anchor_error"], RADIUS)
        self.assertEqual(rows["A"]["stats"]["reversed_or_zero"], 1)
        both = rows["AB"]["stats"]
        self.assertLessEqual(both["anchor_error"], RADIUS)
        self.assertAlmostEqual(both["minimum"], 2)
        self.assertGreater(both["packed_min"], 0)
        self.assertLess(both["dy"], 1e-7)

    def test_axes_and_reversal(self):
        p, q, v, m, mask = inputs("combo")
        for order in ([0, 1, 2], [2, 1, 0]):
            args = [z[..., order] for z in (p, q, v)]+[m, mask]
            out, info = correct(*args)
            self.assertGreater(info["packed_min"], 0)
            for transform in (lambda z: z[:, ::-1], lambda z: z.swapaxes(0, 1)):
                rev = correct(*(transform(z) for z in args))[0]
                np.testing.assert_allclose(rev, transform(out), atol=1e-8)

    def test_exclusions(self):
        _, q, v, m, mask = inputs("combo")
        for delta in ([17, -10, 49], [100, 50, -8], [0, 0, 0], [258, 10, 10]):
            src = q.copy()
            src[0, 1] = src[0, 0]+delta
            p = v.copy()
            if delta[0] != 258:
                p[0, 1] = p[0, 0]+delta
            out, info = correct(p, src, p, m, mask)
            self.assertEqual(info["weak"], 0)
            np.testing.assert_array_equal(out, p)
        p = v.copy()
        p[0, 1] = p[0, 0]+[1, 1, -1]
        out, info = correct(p, q, p, m, mask)
        self.assertEqual(info["skipped"], 1)
        np.testing.assert_array_equal(out, p)

    def test_anchor_outside(self):
        _, q, v, m, mask = inputs("combo")
        for level in (100., TOP-100.):
            p = np.full_like(q, level)
            v[:] = [10, 60000, 10]
            out, info = correct(p, q, v, m, mask)
            np.testing.assert_array_equal(out, p)
            self.assertEqual(info["unavailable"], 2)

    def test_bounded_change(self):
        _, q, v, m, mask = inputs("combo")
        v[0, 1] = v[0, 0]+[100, 50, -600]
        out, info = correct(v, q, v, m, mask)
        self.assertAlmostEqual(abs(out-v).max(), RADIUS)
        self.assertEqual(info["failed"], 1)
        self.assertLess(info["dy"], 1e-7)

    def test_decision_and_support(self):
        self.assertEqual(BORDER, edge.SEARCH+edge.SMOOTH+4)
        data = dict(patterns={"combo": pattern("combo")}, frames={})
        self.assertEqual(reasons(data), [])
        r = data["patterns"]["combo"]["AB"]["stats"]
        for key, value in [("failed", 1), ("reversed_or_zero", 1), ("dy", .02),
                           ("anchor_error", 129.), ("unavailable", 1)]:
            prev, r[key] = r[key], value
            self.assertTrue(reasons(data))
            r[key] = prev

    def test_bad_inputs(self):
        p, q, v, m, mask = inputs("combo")
        for z in (p[:, :1], p*np.nan, p*np.inf):
            with self.assertRaises(ValueError):
                correct(z, q, v, m, mask)
        with self.assertRaises(ValueError):
            correct(p, q, v, m*.5, mask)


if __name__ == "__main__":
    unittest.main(verbosity=2)
