"""Counterexamples that do not require saved readbacks or a GPU."""
import unittest

import numpy as np

from response import restore, chart
from response_controls import cases, sample, checked, parameters, EPS
from weak_run import parameters as development, crossing_chart, old
from motion import vote, capture, render, offsets, guard


class ResponseTests(unittest.TestCase):
    def test_neutral(self):
        f = np.full((36, 36, 3), .375, dtype="<f4")
        for phase in old.LAYOUTS.values():
            frames, info = restore(np.full((36, 36), 24576, dtype="<u2"), phase, f)
            self.assertEqual(info[-2:], (0, 0))
            for a in frames:
                np.testing.assert_array_equal(a, f)

    def test_red_crossing_and_adjacent_perturbations(self):
        rgb, _ = crossing_chart(development("rv9"))
        raw = old.sample_image("GBRG", rgb)[0]
        for i in (12, 13, 14):
            f = chart.tile(rgb, i)[chart.ROI].astype("<f4")
            codes = chart.tile(raw, i)[chart.ROI]
            trace = {}
            (t, b, p, _), info = restore(codes, old.LAYOUTS["GBRG"], f, trace=trace)
            self.assertEqual(info[-2:], (int(i != 13), 1))
            np.testing.assert_array_equal(b, p)
            if i == 13:
                self.assertLess(trace["before"], .15)
                self.assertGreater(trace["after"], .90)
                self.assertEqual(restore(codes, old.LAYOUTS["GBRG"], f,
                                         disable_crossing=True)[1][-1], 0)
            else:
                np.testing.assert_array_equal(t, b)

    def test_one_sided_changes_preserve_opponent_signal(self):
        active = 0
        for role, phase, p, stripe, noise, full, gap, _ in cases(parameters("rv8w")[4:5]):
            gray = (full @ chart.LUMA)[chart.ROI]
            f = (gray[..., None]+.003*chart.PURPLE).astype("<f4")
            for v in (full, gap):
                raw = sample(role, v+noise+(p >= 6)[..., None]*stripe)
                (t, b, primary, limited), info = checked(raw, phase, f)
                np.testing.assert_array_equal(t, b)
                self.assertEqual(info[-2:], (0, 0))
                active += int(not np.array_equal(t, primary))
                for a in (primary, limited):
                    change = a.astype(float)-t
                    self.assertLessEqual(abs(change[..., 0]-change[..., 2]).max(), EPS)
        self.assertGreater(active, 0)

    def test_global_phase(self):
        def patch(color):
            return dict(p=np.pad(np.zeros((1, 1)), ((0, 35), (0, 35)), constant_values=1),
                        ix=np.zeros((36, 36), int),
                        line=np.array([.04]), vector=np.eye(3)[color], phase=(0, 1, 1, 2))
        # Top left is red. Only a diagonal shift observes blue.
        self.assertEqual(vote([patch(2)]*5+[patch(1)]*3), 3)
        self.assertEqual(vote([patch(1)]*5+[patch(2)]*3), 1)
        self.assertEqual(vote([{}]*8), 1)

    def test_exposure_and_displacement(self):
        phase = (0, 1, 1, 2)
        self.assertEqual(len(list(offsets())), 20)
        eligible = 0
        for g in development("rv9"):
            states, _, _, _ = capture(g, phase, 0)
            a = render(g, True)[0]
            for shift in (dict(normal=.25), dict(tangent=-.75), dict(local=1.)):
                self.assertGreater(abs(a-render(g, True, **shift)[0]).max(), EPS)
            for s in states:
                if "p" in s:
                    self.assertFalse(guard(s, s["codes"].astype(float)*1.03, phase, "through"))
                    eligible += 1
        self.assertGreater(eligible, 0)


if __name__ == "__main__":
    unittest.main()
