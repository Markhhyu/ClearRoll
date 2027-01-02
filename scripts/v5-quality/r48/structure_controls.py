"""Synthetic, CPU-only falsifiers for R-48S. Never consumes the held-out frames."""
from copy import deepcopy
import unittest

import numpy as np

from phase import surrogate
from structure import Model, offset, shuffle, signature, spectrum_pair
from structure_trial import CENTERS, HELD, PIN, assess
from structure_pair import A, B, mask, overlaps, pair, verdict, witness


def signal(seed=8, size=64):
    x = np.random.default_rng(seed).normal(size=(size, size, 3))
    return np.dstack((x, x + .3*x**2))


def item(s=.09, q=.50):
    return dict(s=s, q=q, skew=.2, affine_ratio=.1, quadratic_ratio=.1*(1-q))


def fixture():
    train = [dict(exposure=e, original=item(), repeat=item(), plain=item()) for e in range(3)]
    rows = [dict(seed=seed, exposure=e, x=x, original=item(), shift=item(),
                 shuffle=item(0), offset=item(q=0), phase=[
                     dict(key=480700+10*j+k, **item(.01, .01), correlation=.001,
                          spectral_error_fraction=.01, legacy_delta=[[0]*3]*4)
                     for k in range(4)]) for j, (seed, e, x) in enumerate(HELD)]
    return train, rows


class Controls(unittest.TestCase):
    def test_partition(self):
        self.assertEqual(len(HELD), 12)
        for seed in (317, 2027):
            windows = set()
            for e, x in enumerate(CENTERS):
                xs = [i for s, k, i in HELD if (s, k) == (seed, e)]
                self.assertEqual(xs, [x-256, x+256])
                for pos in [*xs, x]:
                    cols = set(range(pos-96, pos+96))
                    self.assertFalse(cols & windows)
                    windows.update(cols)
                    self.assertGreaterEqual(min(cols), [0, 850, 1750][e])
                    self.assertLess(max(cols), [850, 1750, 2600][e])

    def test_power_alone_insufficient(self):
        a = signal()
        b = surrogate(a, 72)
        spectrum_pair(a, b)
        # A channel-specific shift preserves all six auto-spectra but
        # breaks the complex negative-to-output cross terms.
        with self.assertRaisesRegex(ValueError, "cross spectrum"):
            spectrum_pair(a, offset(b))
        with self.assertRaisesRegex(ValueError, "trivial"):
            spectrum_pair(a, a)
        with self.assertRaisesRegex(ValueError, "shape/DC"):
            spectrum_pair(a, b+.01)

    def test_known_quadratic_and_blind_spot(self):
        m = Model.train(signal())
        v = signal(9)
        self.assertAlmostEqual(m.score(v)["q"], 1.)
        self.assertAlmostEqual(m.score(shuffle(v, 1))["q"], 1.)
        self.assertLess(m.score(surrogate(v, 83))["q"], .1)
        self.assertLess(m.score(offset(v))["q"], .1)
        self.assertEqual(m.score(v), m.score(v.copy()))

    def test_degenerate(self):
        a = signal()
        b = a.copy()
        b[..., 0] = b[..., 1]
        with self.assertRaisesRegex(ValueError, "ill-conditioned"):
            Model.train(b)
        for bad in (np.nan, np.inf):
            b[0, 0, 0] = bad
            with self.assertRaises(ValueError):
                Model.train(b)
        a[..., 3:] = a[..., :3]
        with self.assertRaisesRegex(ValueError, "uninformative"):
            Model.train(a).score(a)
        with self.assertRaises(ValueError):
            signature(np.zeros((5, 5, 3)))

    def test_signature(self):
        v = np.zeros((12, 12, 3))
        v[:, :3] = 1
        s, skew = signature(v)
        self.assertAlmostEqual(skew, 2/np.sqrt(3))
        self.assertAlmostEqual(s, skew*(1 - 2/9))
        self.assertAlmostEqual(signature(np.roll(v, 2, axis=1))[0], s)
        self.assertAlmostEqual(signature(-v)[0], s)

    def test_coverage_and_corruption(self):
        t, rows = fixture()
        self.assertEqual(assess(t, rows), dict(s=True, q=True))
        for action in (
            lambda r: r.pop(),
            lambda r: r[1].update(x=r[0]["x"]),
            lambda r: r[0]["phase"].pop(),
            lambda r: r[0]["phase"][2].update(key=480700),
            lambda r: r[0]["phase"][0].update(correlation=.1),
            lambda r: r[0]["phase"][0].update(spectral_error_fraction=1.01),
            lambda r: r[0]["original"].update(q=np.nan),
            lambda r: r[0]["shuffle"].update(**item(.01, .6)),
            lambda r: r[0]["offset"].update(s=.05),
            lambda r: r[1]["shift"].update(s=.089)
        ):
            bad = deepcopy(rows)
            action(bad)
            with self.assertRaises(ValueError):
                assess(t, bad)
        t[1]["repeat"]["s"] = .07
        with self.assertRaisesRegex(ValueError, "return"):
            assess(t, rows)

    def test_frequency_match_does_not_waive_correlation(self):
        v = signal(42, 192)
        x, y = pair(v)
        self.assertEqual(overlaps(mask(A)), overlaps(mask(B)))
        self.assertNotEqual(witness(mask(A)), witness(mask(B)))
        np.testing.assert_allclose(np.sort(x, axis=1), np.sort(y, axis=1))
        data = dict(source=PIN, overlap=overlaps(mask(A)), witnesses=[1, 0],
                    spectral_error_fraction=0., a=item(), b=item(), correlation=.1)
        self.assertTrue(verdict(data)["both_pass_q"])
        self.assertFalse(verdict(data)["counterexample"])
        data["correlation"] = .099
        self.assertTrue(verdict(data)["counterexample"])

    def test_single_failure_vetoes_one_method(self):
        t, rows = fixture()
        rows[0]["phase"][0].update(**item(.04, .01))
        self.assertEqual(assess(t, rows), dict(s=False, q=True))
        rows[0]["phase"][0].update(**item(.01, .10))
        self.assertEqual(assess(t, rows), dict(s=True, q=False))
        rows[0]["phase"][0].update(**item(.03, .08))
        for key in ("original", "shift", "offset"):
            rows[0][key]["s"] = .041
        for key in ("original", "shift", "shuffle"):
            rows[0][key].update(q=.11, quadratic_ratio=.089)
        self.assertEqual(assess(t, rows), dict(s=False, q=False))


if __name__ == "__main__":
    unittest.main(verbosity=2)
