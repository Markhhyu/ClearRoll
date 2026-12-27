"""Synthetic B2 witnesses. No renderer, external tables or R4 test imports."""

import json
import math
import unittest

import numpy as np

if __package__:
    from . import filter_witness as fw
else:
    import filter_witness as fw


def frames(rows):
    return np.array(rows, dtype=np.uint16)[:, None, None, :]


class FrameWitnessTests(unittest.TestCase):
    def test_optical_baselines_alone_clear_the_old_threshold(self):
        # As in filters/test_filter_heads.py, keep the synthetic optical
        # zero points but remove ALL response to the joint +0.4 shift.
        off = frames(
            [(29800, 21900, 14900), (29840, 21910, 14925), (29770, 21880, 14885), (29815, 21902, 14912)]
        )
        report = fw.measure(off, off.copy())
        self.assertEqual(report["heads"], ["custom", "durst_digital_light", "edmund_optics", "thorlabs"])
        self.assertEqual(
            report["pairs"],
            [
                "custom|durst_digital_light",
                "custom|edmund_optics",
                "custom|thorlabs",
                "durst_digital_light|edmund_optics",
                "durst_digital_light|thorlabs",
                "edmund_optics|thorlabs",
            ],
        )
        self.assertEqual(list(report["raw_pair_max_rgb16"].values()), [40, 30, 15, 70, 25, 45])
        self.assertTrue(report["original_all_pairs_over_5"])
        self.assertEqual(list(report["self_max_rgb16"].values()), [0] * 4)
        self.assertEqual(list(report["response_pair_max_rgb16"].values()), [0] * 6)
        self.assertFalse(any(report["diagnostic"].values()))
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

        # Head-specific motion can also cancel a pre-existing tint.
        same = np.full_like(off, 20000)
        reversed_case = fw.measure(off, same)
        self.assertFalse(reversed_case["original_all_pairs_over_5"])
        self.assertTrue(reversed_case["diagnostic"]["all_pairs_over_5"])

    def test_strict_five_boundary_and_one_unresponsive_head(self):
        off = np.full((4, 1, 1, 3), 20000, np.uint16)
        for gap in (5, 6):
            moved = off.copy()
            moved[:, 0, 0, 2] += np.array([0, 10, 20, 20 + gap], np.uint16)
            report = fw.measure(off, moved)
            self.assertEqual(report["original_all_pairs_over_5"], gap == 6)
            self.assertEqual(report["diagnostic"]["all_pairs_over_5"], gap == 6)
            self.assertTrue(report["diagnostic"]["identical_at_rest"])
            self.assertTrue(report["diagnostic"]["all_pairs_distinct"])
            self.assertFalse(report["diagnostic"]["all_heads_respond"])
            self.assertEqual(report["self_max_rgb16"]["custom"], 0)

    def test_pixelwise_signed_subtraction_precedes_maximum(self):
        off = np.zeros((4, 2, 3, 3), np.uint16)
        off[1, 1, 2, 1] = 65535
        moved = np.zeros_like(off)
        moved[0, 1, 2, 1] = moved[2, 0, 1, 0] = 65535
        off.flags.writeable = moved.flags.writeable = False
        report = fw.measure(off, moved)
        self.assertEqual(list(report["self_max_rgb16"].values()), [65535, 65535, 65535, 0])
        self.assertEqual(
            list(report["response_pair_max_rgb16"].values()), [131070, 65535, 65535, 65535, 65535, 65535]
        )
        self.assertEqual(report["raw_pair_max_rgb16"]["durst_digital_light|thorlabs"], 0)

    def test_frame_contract(self):
        good = np.zeros((4, 2, 3, 3), np.uint16)
        for wrong in (good.tolist(), good.astype(np.int16), good.astype(np.float64)):
            with self.assertRaises(TypeError):
                fw.measure(wrong, good)
        for wrong in (good[0], good[:3], good[:, :0], good[..., :2], good[:, :1]):
            with self.assertRaises(ValueError):
                fw.measure(good, wrong)


class AxisWitnessTests(unittest.TestCase):
    def test_known_ratio_and_independent_exposure_units(self):
        # Differences of -8, -4, -2 give q = 1/2 with no CC input.
        curve = np.array([16, 8, 4, 2], np.float64)
        columns = curve[:, None] * np.array([1e-250, 1, 1e250])
        report = fw.single_axis(columns)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["resolved_columns"], 3)
        self.assertAlmostEqual(report["step_cc"], 100 * math.log10(2), delta=1e-9)
        self.assertEqual(report["columns"][1]["d2_squared"], 1 / 16)
        self.assertEqual(report["columns"][1]["d1_d3"], 1 / 16)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_signed_steps_with_offset_and_uninformative_wavelength(self):
        # The last wavelength transmits equally at all four settings.
        for step in (0.4, -0.4, 16.0, -16.0):
            levels = 10.0 ** (-step * np.arange(-1, 3) / 100.0)
            values = [0.0, 0.1, 0.7] + levels[:, None] * [0.5, 0.25, 0.0]
            report = fw.single_axis(values)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["resolved_columns"], 2)
            self.assertEqual(report["columns"][2]["status"], "INDETERMINATE")
            self.assertAlmostEqual(report["step_cc"], step, delta=1e-8)
            lo, hi = report["step_cc_interval"]
            self.assertLessEqual(lo, step)
            self.assertGreaterEqual(hi, step)

    def test_flat_or_unresolved_is_neither_pass_nor_zero_cc(self):
        tiny = math.ulp(0.0)
        for values in (
            [0] * 4,
            [1] * 4,
            [0, 0, tiny, tiny],
            [1, 1, 1, 1 + math.ulp(1.0)],
            1 - np.arange(4) * 1e-9,
        ):
            report = fw.single_axis(np.array(values, np.float64)[:, None])
            self.assertEqual(report["status"], "INDETERMINATE")
            self.assertIsNone(report["step_cc"])
            self.assertIsNone(report["columns"][0]["step_cc"])
            json.dumps(report, allow_nan=False)

    def test_broken_ratio_sign_and_nonphysical_ramps(self):
        for values, reason in (
            ([16, 8, 4, 2.125], "non_geometric_differences"),
            ([3, 2, 3, 2], "sign_reversal"),
            ([8, 7, 5, 1], "negative_curvature"),
            ([4, 3, 2, 1], "negative_intercept"),
        ):
            report = fw.single_axis(np.array(values, np.float64)[:, None])
            self.assertEqual(report["status"], "FAIL")
            self.assertEqual(report["columns"][0]["reason"], reason)
            self.assertIsNone(report["step_cc"])

    def test_columns_must_share_a_step(self):
        for bad, reason in (
            ([64, 16, 4, 1], "inconsistent_steps"),
            ([1, 1, 1, 1.001], "inconsistent_weak_column"),
        ):
            samples = np.array([[16, 8, 4, 2], bad], np.float64).T
            report = fw.single_axis(samples)
            self.assertEqual(report["status"], "FAIL")
            self.assertEqual(report["reason"], reason)
            self.assertIsNone(report["step_cc"])

    def test_axis_contract(self):
        good = np.ones((4, 3), np.float64)
        for wrong in (good.tolist(), good.astype(np.float32), good.astype(np.uint16)):
            with self.assertRaises(TypeError):
                fw.single_axis(wrong)
        for wrong in (good[0], good.T, good[:, :0], good[..., None]):
            with self.assertRaises(ValueError):
                fw.single_axis(wrong)
        for value in (-0.01, np.nan, np.inf, -np.inf):
            wrong = good.copy()
            wrong[1, 0] = value
            with self.assertRaises(ValueError):
                fw.single_axis(wrong)


if __name__ == "__main__":
    unittest.main()
