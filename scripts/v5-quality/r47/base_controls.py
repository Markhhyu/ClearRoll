"""Synthetic falsifiers, including a signed halo and a seam with zero border."""
from pathlib import Path
import sys
import unittest

import numpy as np

import capture
from base_chart import chart, phase, region
from base_trial import decide, excursions, profiles, ramp_check
from separate import RADIUS, render, separate, tiled
from shadow import LIMIT, codes
from shadow_chart import TEXTURE
from shadow_controls import scorecard


def fixture():
    rows = {k: scorecard() for k in ("0", "20", "base", "detail")}
    for row in rows.values():
        row.update(edge=[dict(far=[[0]*4, [1]*4]) for _ in range(2)],
                   halo=[[0., 0.], [0., 0.]])
    rows["base"].update(qualified=list(range(1, 7)))
    rows["detail"]["phase"]["2"] = [500.]*4
    return rows


class Checks(unittest.TestCase):
    def test_chart(self):
        ideal, bayer = chart()
        self.assertEqual(capture.sha(bayer.tobytes()),
                         "89135e5ed6adabb3ad896b4a77579cf25c77866240810a3b814d46e315367fe9")
        for i in TEXTURE:
            p = phase(i)[16:64, 16:64]
            cross = phase(i, True)[16:64, 16:64]
            self.assertEqual((p > 0).sum(), (2 if i == 6 else 1)*(p < 0).sum())
            self.assertEqual(cross[p > 0].mean(), cross[p < 0].mean())
            v = ideal[region(i)]
            self.assertTrue((v[p > 0].mean(0) > v[p < 0].mean(0)).all())
        for i, b, amp in ((7, 0, 15), (8, 3, 19)):
            np.testing.assert_array_equal(ideal[region(i)], ideal[region(b)])
            delta = bayer[region(i)].astype(float)-bayer[region(b)]
            self.assertEqual((delta.min(), delta.max()), (-amp, amp))
        for i, v in ((12, 512), (13, 15872)):
            self.assertTrue(np.all(bayer[region(i)] == v))

    def test_lift_and_controls(self):
        src = np.array([[[.00012]*3, [.55]*3, [.25, -.1, .1], [.91, .02, .01], [0.]*3]])
        target = np.full_like(src, .06)
        fields = separate(src, target)
        for mode in ("detail", "base"):
            result, n = render(src, fields, mode)
            self.assertEqual(n, 0)
            self.assertTrue((result[0, 0] > 32*src[0, 0]).all())
            np.testing.assert_array_equal(result[:, 1:], src[:, 1:])
            np.testing.assert_array_equal(codes(result[:, :1]), codes(target[:, :1]))
        self.assertEqual(render(src, fields, "off")[0].tobytes(), src.tobytes())
        self.assertEqual(render(src, separate(src, target*20), "base")[1], 1)

    def test_pair_conservation(self):
        for width in (60, 600, 6200):
            x = np.array([7000., 7000.+width])/65535
            src = np.repeat((((x+.055)/1.055)**2.4)[None, :, None], 3, axis=2)
            flux = separate(src, src*0+.06)[3]
            expected = width*min(1., (width/512)**2)/225 if width <= 6144 else 0.
            np.testing.assert_allclose(flux, [[-expected, expected]], atol=1e-10)

    def test_tile(self):
        src = np.random.default_rng(47).uniform(.02, .028, size=(25, 33, 3))
        t = src*.35+.03
        full = codes(render(src, separate(src, t), "detail")[0])
        for b in (RADIUS, 0):
            out, count = tiled(src, t, b, 13, 12)
            # The final tile has only one real row. Never pad beyond the frame.
            self.assertEqual(count, (33+4*b)*(25+3*b+min(b, 1)))
            self.assertEqual((codes(out) == full).all(), b == RADIUS)

    def test_signed_envelope(self):
        raw = np.full((240, 400, 3), 12000.)
        raw[79, 16, 0] += 812
        _, ref = profiles(raw)
        lift = raw.copy()
        lift[79, 16, 0] += 300
        _, raised = profiles(lift)
        self.assertEqual(excursions(ref, raised, ref)[0], [[0, 0], [0, 0]])
        trial = raw.copy()
        trial[79, 16, 0] = 11742
        trial[88, 303, 2] += 257
        _, actual = profiles(trial)
        halo, witness = excursions(ref, raised, actual)
        self.assertEqual(halo, [[258, 0], [0, 257]])
        self.assertEqual(witness[0]["values"][-1], -258)
        self.assertEqual(witness[1]["count"], 0)
        self.assertEqual((witness[1]["x"], witness[1]["y"]), (303, 88))

    def test_noise_and_edge_rejection(self):
        rows = fixture()
        row = rows["detail"]
        self.assertFalse(decide(rows, "detail")["reasons"])
        row["mean"][7] += LIMIT+1
        row["halo"][1][0] = LIMIT+1
        row["edge"][0]["far"][0][2] += 2
        row["noise"][0][0] += LIMIT+1
        self.assertCountEqual(decide(rows, "detail")["reasons"],
                              ["noise-brightness:7", "halo:1", "edge-order:0", "noise"])

    def test_detail_must_beat_ablation(self):
        rows = fixture()
        rows["base"]["phase"]["2"][3] = 500-LIMIT
        self.assertEqual(decide(rows, "detail")["reasons"], ["no-detail"])
        rows["base"]["phase"]["2"][3] -= 1
        self.assertEqual(decide(rows, "detail")["both"], [2])
        rows["base"]["qualified"].remove(2)
        self.assertEqual(decide(rows, "detail")["reasons"], ["no-detail"])

    def test_ramp_bound(self):
        frame = np.zeros((240, 400, 3))
        mask = np.ones((240, 400), dtype=bool)
        self.assertIsNone(ramp_check(frame, frame, mask))
        mask[region(14)][:, 1:] = False
        other = frame.copy()
        other[region(14)][:, 0] = 259
        self.assertAlmostEqual(ramp_check(frame, other, mask), 1.)

    def test_input_rejection(self):
        frame = np.ones((2, 2, 3))
        for x in (frame[:, :1], frame.astype("f"), frame*np.nan, frame*np.inf):
            with self.assertRaises(ValueError):
                separate(frame, x)
        with self.assertRaises(ValueError):
            capture.measure(None, None, None, separate=True, shadow=True)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        print(capture.identity(Path(sys.argv.pop()), chart))
    unittest.main(verbosity=2)
