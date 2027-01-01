"""Synthetic tests for four-fold brackets. No RAW or archive access."""
import unittest

import numpy as np

import bracket
import reference as ref
from check_reference import pattern


class BracketTests(unittest.TestCase):
    def test_round_trip_and_wrong_exposure(self):
        long = np.repeat(pattern(1152, 1536)[None], 4, axis=0)
        for y in range(96, 1152, 192):
            for x in range(96, 1536, 192):
                long[:, y-6:y+6, x-6:x+6] = np.array([1.08, .45, .40, .36])[:, None, None]
        short = np.roll(long/4, (-3, 4), axis=(1, 2))
        np.minimum(long, 1, out=long)
        report = bracket.audit(long, short, ref.PHASE, np.ones(4))
        self.assertTrue(report["verdict"]["bright"] and report["verdict"]["shadow"])
        self.assertGreaterEqual(report["reverse"]["matches"], 8)
        self.assertLess(report["reverse"]["maximum"], .15)
        self.assertEqual(report["wrong_gain_stable"], [0, 0])
        self.assertEqual(len(report["stable_sites"]), report["verdict"]["local"]["stable"])
        self.assertTrue(all(s["consistent"] == 144 for s in report["stable_sites"]))
        short[2] = np.roll(short[2], 3, axis=1)
        bad = bracket.audit(long, short, ref.PHASE, np.ones(4))
        self.assertEqual(bad["verdict"]["reason"], "holdout")
        self.assertIsNone(bad["wrong_gain_stable"])
        self.assertIsNone(bad["reverse"])

    def test_no_peaks_or_photometry_in_flat_signal(self):
        flat = np.full((4, 1152, 1536), .4, np.float32)
        report = bracket.audit(flat, flat/4, ref.PHASE, np.ones(4))
        self.assertEqual(report["available"], [dict(long=24, short=24, detail=0)]*2)
        self.assertEqual(report["verdict"]["reason"], "fit")
        self.assertIsNone(report["wrong_gain_stable"])

    def test_counts_never_substitute_channels_for_sites(self):
        a = np.full((96, 96, 4), .2)
        b, ok = a/4, np.ones_like(a, dtype=bool)
        a[30, 20:26, :2] = 1
        b[30, 20:26, :2] = .255
        ok[30, 20, 2] = False
        a[30, 21] = 1
        b[30, 22, 0] = .254
        b[30, 23, 3] *= 2
        r = bracket.site_counts(a, b, ok, np.ones(4))
        self.assertEqual([r[k] for k in ("safe", "all_clipped", "partial",
                                         "supported", "consistent")], [9215, 1, 4, 3, 2])
        self.assertEqual(r["planes"], [2, 2, 0, 0])

    def test_consensus_alone_cannot_sign_off(self):
        # Synthetic 8 x 6 lattice. Exactly the same shift in every observed window.
        groups = [[], []]
        for i in range(6):
            for j in range(8):
                groups[(i+j) % 2].append(((i >= 3, j >= 4), complex(192*j, 192*i), 2+3j, (i, j)))
        fit, check = groups
        upper = fit[:9]
        spread = fit[:8]+[fit[-1]]
        six, eight = check[:5]+[check[-1]], check[:7]+[check[-1]]
        status, counts, model, _ = ref.geometry(upper, six)
        self.assertEqual((status, counts["consensus"], model), ("fit", 9, None))
        self.assertEqual(ref.geometry(spread, six)[0], "holdout")
        self.assertEqual(ref.geometry(spread, eight)[0], "pass")

    def test_backward_peak_sign_is_independent(self):
        base = pattern(192, 192)
        small = np.roll(base, (5, -3), axis=(0, 1))[48:144, 48:144]/4
        self.assertLess(abs(bracket.backward(small, base)-(3-5j)), .15)
        self.assertIsNone(bracket.backward(small, np.full_like(base, .01)))


if __name__ == "__main__":
    unittest.main()
