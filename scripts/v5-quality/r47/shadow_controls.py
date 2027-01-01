"""Frozen acceptance and rejection controls for the two R-47S alternatives."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

import capture
from shadow import Y, LIMIT, apply, codes, endpoints, fit, judge, volume
from shadow_chart import NOISE, TEXTURE, chart, phase, region
from shadow_trial import blend_bound, candidate


def scorecard():
    return dict(mean=[12000.]*15, rgb=[[3000., 2000., 1000.]]*15,
                phase={str(i): [50.]*4 for i in TEXTURE},
                cross={str(i): [0.]*4 for i in TEXTURE}, ratios=[[1., 1.]]*6,
                noise=[[100.]*4]*2, flat=[True]*3, endpoints=[0, 0], slope=[100.]*47)


class ShadowChecks(unittest.TestCase):
    def test_input(self):
        ideal, raw = chart()
        self.assertEqual(raw.shape, (240, 400))
        self.assertEqual(raw.tobytes(), chart()[1].tobytes())
        self.assertNotEqual(raw.tobytes(), capture.chart()[1].tobytes())
        for a, b in NOISE:
            np.testing.assert_array_equal(ideal[region(a)], ideal[region(b)])
            error = raw[region(a)].astype(float) - raw[region(b)]
            self.assertEqual((error.min(), error.max()), (-12, 12))
        for i, v in ((12, 512), (13, 15872)):
            self.assertTrue((raw[region(i)] == v).all())
            self.assertGreater(np.ptp(ideal[region(i)]), 0)
        for i in TEXTURE:
            p = phase(i)[16:64, 16:64]
            # The line has four reference rows per two dark ones. The
            # estimator is a difference of *means*, not an unweighted sum.
            cross = phase(i, True)[16:64, 16:64]
            self.assertEqual(np.sum(p > 0), (2 if i == 6 else 1)*np.sum(p < 0))
            self.assertGreater(np.sum(p < 0), 0)
            self.assertEqual(cross[p > 0].mean(), cross[p < 0].mean())
            np.testing.assert_array_equal(p, p[::2, ::2].repeat(2, 0).repeat(2, 1))

    def test_curves(self):
        x = np.linspace(0, 1, 8193)
        src = np.repeat(x[:, None], 3, axis=1)
        bound = apply(src, "bound", .30)
        for k, value in (("A", 31.), ("B", .30)):
            out = candidate(src, k, value)
            self.assertTrue((np.diff(out, axis=0) >= -1e-14).all())
            self.assertTrue((out <= bound).all() and (out >= src-1e-14).all())
            self.assertTrue((bound <= 32*src).all())
            np.testing.assert_array_equal(out[x >= .30], src[x >= .30])
            for v in ([-.01, .01, .03], [.91, .01, .01]):
                a = np.array([v])
                np.testing.assert_array_equal(apply(a, k, value), a)

    def test_scalar_only(self):
        src = np.array([[[.02, .03, .01]]])
        for kind in "AB":
            k = fit(src, 16500, kind)
            whole = np.tile(src, (5, 3, 1))
            whole[3, 2] = .50
            mapped = candidate(whole, kind, k)
            np.testing.assert_array_equal(mapped[:1, :1], apply(src, kind, k))
            self.assertLessEqual(abs(float(codes(mapped[0, 0]) @ Y)-16500), 1)
            np.testing.assert_allclose(mapped[0, 0]/src[0, 0], mapped[0, 0, 0]/src[0, 0, 0])

    def test_phase_noise_and_endpoints(self):
        q = np.full((240, 400, 3), 20000.)
        q[region(3, 0)] += 300*phase(3)[..., None]
        q[region(8, 0)] = q[region(3, 0)] + 20*phase(3, True)[..., None]
        stats = volume(q/65535, q, q)
        np.testing.assert_allclose(stats["noise"][1], 20)
        np.testing.assert_allclose(stats["phase"]["3"], 600)
        np.testing.assert_array_equal(stats["cross"]["3"], 0)
        q2 = q.copy()
        q2[1, 2, 0], q2[3, 4, 2] = 0, 65535
        self.assertEqual(endpoints(q2, np.roll(q2, 1, axis=1)), [1, 1])
        q2[1, 2, 0] = 65535
        self.assertEqual(endpoints(q, q2), [0, 2])

    def test_reject(self):
        ref = scorecard()
        good = deepcopy(ref)
        good["phase"]["1"] = [400.]*4
        self.assertFalse(judge(ref, ref, good)["reasons"])

        def check(problem, mutate):
            r = deepcopy(good)
            mutate(r)
            self.assertIn(problem, judge(ref, ref, r)["reasons"])

        check("anchor", lambda r: r["mean"].__setitem__(0, 12002))
        check("no-win", lambda r: r["phase"].update({"1": [50.+LIMIT]*4}))
        check("brightness:2", lambda r: r["mean"].__setitem__(2, 12258))
        check("phase:3", lambda r: r["phase"]["3"].__setitem__(2, -1))
        check("order:1", lambda r: r["rgb"].__setitem__(1, [50., 30., 100.]))
        check("noise", lambda r: r["noise"][1].__setitem__(2, 358))
        check("flat", lambda r: r["flat"].__setitem__(2, False))
        check("cross:4", lambda r: r["cross"]["4"].__setitem__(0, -258))
        check("ratios", lambda r: r["ratios"][3].__setitem__(1, 1.06))
        check("ramp", lambda r: r["slope"].__setitem__(4, -1))
        check("highlight:11", lambda r: r["rgb"].__setitem__(11, [3300., 2000., 1000.]))
        check("endpoints", lambda r: r.update(endpoints=[0, 1]))

    def test_off_and_return(self):
        src = np.full((5, 5, 3), .01)
        for label, bad in (("off", 1), ("return", 2)):
            seq = [2*src, src.copy(), 2*src]
            seq[bad][0, 0, 0] = 0.
            with self.subTest(label), patch("shadow_trial.apply", side_effect=seq):
                with self.assertRaisesRegex(ValueError, "off or return"):
                    candidate(src, "A", 1.)

    def test_mixture(self):
        rows = {k: scorecard() for k in ("0", "20", "A", "B")}
        rows["20"]["mean"][6] += 1030.
        rows["A"]["phase"]["2"][3] += 800.
        rows["B"]["phase"]["5"][3] += 1024.
        weight, upper = blend_bound(rows)
        self.assertEqual(weight, .25)
        self.assertEqual(upper, [1., 201., 1., 1., 257., 1.])
        # Including the 0 arm can invalidate the certificate.
        rows["0"]["mean"][6] += 1040.
        self.assertEqual(blend_bound(rows)[0], 1.)

    def test_invalid(self):
        for v in (np.nan, np.inf, -np.inf):
            with self.assertRaises(ValueError):
                apply(np.array([[v]*3]), "A", 0)
        with self.assertRaises(ValueError):
            apply(np.zeros((1, 3)), "B", .31)
        with self.assertRaises(ValueError):
            fit(np.zeros((1, 3)), 15000, "bound")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        print(capture.identity(Path(sys.argv.pop()), chart))
    unittest.main(verbosity=2)
