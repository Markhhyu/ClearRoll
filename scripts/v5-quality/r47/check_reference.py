"""Synthetic-only regression cases for the local reference gate."""
import unittest

import numpy as np

from reference import PHASE, blur, geometry, match, screen, tile, warp


def pattern(h, w):
    rng = np.random.default_rng(4701)
    noise = blur(rng.normal(size=(h, w)).astype(np.float32))
    a = np.clip(.125+.095*noise, .07, .17)
    a[:, 10:32] += .18
    return a


def patch():
    a = np.repeat(pattern(96, 96)[:, :, None], 4, axis=2)
    a[42:58, 44:60] = [1., .45, .40, .36]
    b = a.copy()
    b[42:58, 44:60, 0] = 1.08
    return a, b/8, np.ones(a.shape, bool)


def run(a, b, valid):
    return tile(a, b, valid, 8, np.ones(4))


class ReferenceTests(unittest.TestCase):
    def test_translated_pair(self):
        base = pattern(1152, 1536)
        long = np.repeat(base[None], 4, axis=0)
        for y in range(96, 1152, 192):
            for x in range(96, 1536, 192):
                long[:, y-6:y+6, x-6:x+6] = np.array([1.08, .45, .40, .36])[:, None, None]
        short = np.roll(long/8, (-3, 4), axis=(1, 2))
        np.minimum(long, 1, out=long)
        args = (long, short, PHASE, 8, np.ones(4))
        pos = screen(*args)
        self.assertTrue(pos["bright"] and pos["shadow"], pos)
        self.assertEqual(screen(*args), pos)
        for ratio in (1, .5, np.nan):
            with self.assertRaises(ValueError):
                screen(long, short, PHASE, ratio, np.ones(4))
        with self.assertRaises(ValueError):
            screen(long, short, PHASE[[1, 0, 2, 3]], 8, np.ones(4))
        short[2] = np.roll(short[2], 3, axis=1)
        neg = screen(*args)
        self.assertEqual(neg["reason"], "holdout")
        self.assertIsNone(neg["local"])
        self.assertFalse(neg["bright"] or neg["shadow"])

    def test_flat_periodic_and_empty(self):
        base = np.ones((192, 192))*.2
        for pattern0 in (base, base+.05*(np.indices(base.shape)[0] % 8)/8):
            self.assertIsNone(match(pattern0[48:-48, 48:-48], pattern0/2, 2))
        a, b, valid = patch()
        for i in range(4):
            valid[i::4, :, i] = False
        self.assertFalse(any(run(a, b, valid).values()))

    def test_search_boundary_rejects_even_a_known_correspondence(self):
        # These two patches have the same source and exact, nonzero translation.
        large = pattern(192, 192)
        a = large[48:144, 48:144]
        self.assertIsNotNone(match(a, np.roll(large, 45, axis=1)/2, 2))
        self.assertIsNone(match(a, np.roll(large, 48, axis=1)/2, 2))

    def test_holdout_is_not_a_fit(self):
        rows = [(i % 4, complex(i*10, (i % 3)*30), 2-3j, None) for i in range(24)]
        self.assertEqual(geometry(rows[:12], rows[12:])[0], "pass")
        moved = [(q, p, d+.151, c) for q, p, d, c in rows[12:]]
        self.assertEqual(geometry(rows[:12], moved)[0], "holdout")
        self.assertEqual(geometry(rows[:12], rows[12:20]+[
            (q, p, d+1, c) for q, p, d, c in rows[20:]])[0], "holdout")
        with self.assertRaises(ValueError):
            geometry(rows[:12], rows[:12])

    def test_interpolation_footprint(self):
        p = np.full((3, 3), .2)
        p[1, 1] = .91
        v, valid = warp(p, np.array([[0j, .01+.01j, -.1j, 2+2j]]))
        self.assertLess(v[0, 1], .9)
        self.assertEqual(valid.tolist(), [[True, False, False, True]])

    def test_no_all_clipped_or_dark_hallucinations(self):
        a, b, valid = patch()
        self.assertTrue(all(run(a, b, valid).values()))
        b[42:58, 44:60, 0] = 1.01/8
        self.assertFalse(run(a, b, valid)["highlight"])
        a[42:58, 44:60] = 1.
        b[42:58, 44:60] = 1.08/8
        self.assertFalse(run(a, b, valid)["highlight"])
        a, b, valid = patch()
        b[:, :, 0] = (.25-a[:, :, 0])/8
        self.assertFalse(run(a, b, valid)["dark"])

    def test_movement_focus_light_and_colour(self):
        a, b, valid = patch()
        for corrupted in (np.roll(b, 7, axis=0), blur(blur(b)), b*1.2,
                          b*np.array([1.055, 1, 1, .95])):
            self.assertFalse(run(a, corrupted, valid)["stable"])


if __name__ == "__main__":
    unittest.main()
