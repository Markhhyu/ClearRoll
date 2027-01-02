import unittest

import numpy as np

import chart
from edge_scene import BASE, panel
from local_color import restore
from local_study import apply_patchwise, scenes
from replay import old


def edge(kind="V"):
    rgb, _, _ = panel(0, BASE[0], kind)
    return rgb[chart.ROI].astype("<f4")


def sample(rgb):
    return old.sample_image("RGGB", rgb)[0]


class LocalColor(unittest.TestCase):
    def setUp(self):
        self.phase = (0, 1, 1, 2)
        self.codes = sample(edge())
        self.gray = edge("gray")

    def test_refuse_bad_evidence(self):
        for codes, phase, f in ((self.codes, (1, 1, 0, 2), self.gray),
                                (self.codes[:35], self.phase, self.gray),
                                (self.codes.astype(float), self.phase, self.gray),
                                (self.codes, self.phase, self.gray*float("nan")),
                                (self.codes, self.phase, self.gray[..., 1:])):
            with self.assertRaises(ValueError):
                restore(codes, phase, f)

    def test_sealed_signs(self):
        for name in ("rv4", "rv4s"):
            image, rows = scenes(name)
            self.assertEqual(len(rows), 72)
            for i in range(0, 72, 3):
                self.assertEqual([r[2] for r in rows[i:i+3]], [0, 1, -1])
                true, plus, minus = (chart.tile(image, j).astype(float) for j in range(i, i+3))
                self.assertLess(abs((plus+minus)*.5-true).max(), 1e-7)
                self.assertGreater(abs(plus-true).max(), .002)
            if name == "rv4s":
                # Opposite directions share signal parameters but draw new noise.
                for i in range(0, 36, 3):
                    a, b = (chart.tile(image, j) for j in (i, i+36))
                    np.testing.assert_array_equal(a[1:, 1:], b[:0:-1, :0:-1])

    def test_interruption_does_not_disappear_in_an_average(self):
        from interrupted import study
        thin, wider = study(0, 0), study(1, 0)
        self.assertEqual(thin["peak_regressions"], [32, 20])
        self.assertEqual(wider["peak_regressions"], [32, 0])
        self.assertEqual(wider["worse_outside"], 32)
        self.assertEqual(wider["wins"], 0)
        self.assertEqual(wider["both_idle"], 0)

    def test_local_limit_and_recovery(self):
        actual, row = restore(self.codes, self.phase, self.gray)
        self.assertEqual(row["label"], "V")
        self.assertLess(abs(actual[:, 18]-edge()[:, 18]).max(), .0001)
        np.testing.assert_array_equal(self.gray[:, :13], actual[:, :13])
        np.testing.assert_array_equal(self.gray[:, 23:], actual[:, 23:])
        self.assertLess(abs((actual.astype(float)-self.gray) @ chart.LUMA).max(), 2e-6)
        f = self.gray.copy()
        f[:, 18] = (.99, .02, .99)
        limited, _ = restore(self.codes, self.phase, f)
        self.assertLess(abs(limited-f).max(), .060001)
        self.assertTrue(0 < limited.min() < limited.max() < 1)

    def test_local_counterevidence(self):
        broken = self.codes.copy()
        broken[18, 18] += 1800
        local, row = restore(broken, self.phase, self.gray)
        whole, other = restore(broken, self.phase, self.gray, uniform=True)
        self.assertEqual(row, other)
        np.testing.assert_array_equal(local[17:20, 17:20], self.gray[17:20, 17:20])
        self.assertGreater(whole[18, 18, 0]-self.gray[18, 18, 0], .02)
        self.assertGreater(local[6, 18, 0]-self.gray[6, 18, 0], .02)

    def test_competing_hypotheses_and_flat(self):
        for kind in ("gray", "dip", "C", "unequal", "ambiguous"):
            f = edge(kind)
            result, row = restore(sample(f), self.phase, f)
            np.testing.assert_array_equal(result, f)
            self.assertNotEqual(row["label"], "V")
        f = np.full_like(self.gray, .3)
        np.testing.assert_array_equal(restore(sample(f), self.phase, f)[0], f)

    def test_repeat_shuffle_and_outside(self):
        atlas = np.full(chart.SHAPE, .4, dtype="<f4")
        raw = sample(atlas)
        for i in (13, 51):
            chart.tile(raw, i)[chart.ROI] = self.codes
            chart.tile(atlas, i)[chart.ROI] = self.gray
        chart.tile(raw, 51)[:18] = 65000
        chart.tile(atlas, 13)[54:] = .18
        before = atlas.copy()
        result, choices = apply_patchwise(raw, self.phase, atlas)
        np.testing.assert_array_equal(before, atlas)
        self.assertEqual(choices[13], choices[51])
        expected = restore(self.codes, self.phase, self.gray)[0]
        for i in (13, 51):
            np.testing.assert_array_equal(chart.tile(result, i)[chart.ROI], expected)
            chart.tile(before, i)[chart.ROI] = expected
        np.testing.assert_array_equal(result, before)
