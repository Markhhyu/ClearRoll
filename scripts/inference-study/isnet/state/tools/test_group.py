"""Offline tests for the frozen three-way classifier in group.py."""

from __future__ import annotations

import copy
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import group  # noqa: E402

classify = group.classify


def trace(values, step_ms=500.0, start_ms=500.0):
    return [[start_ms + i * step_ms, value] for i, value in enumerate(values)]


class TestGroupClassifier(unittest.TestCase):
    def test_malformed_and_non_monotonic_are_uncertain(self):
        bad_inputs = [
            [],
            None,
            "bad",
            123,
            [[500.0]],
            [[500.0, 180.0, 1.0]],
            ["not-a-row"],
            [[True, 180.0], [1000.0, 180.0], [1500.0, 180.0],
             [2000.0, 180.0], [2500.0, 180.0]],
            [[-1.0, 180.0], [1000.0, 180.0], [1500.0, 180.0],
             [2000.0, 180.0], [2500.0, 180.0]],
            [[500.0, 180.0], [500.0, 180.0], [1500.0, 180.0],
             [2000.0, 180.0], [2500.0, 180.0]],
            [[500.0, 180.0], [400.0, 180.0], [1500.0, 180.0],
             [2000.0, 180.0], [2500.0, 180.0]],
        ]
        for bad_value in (True, False, math.nan, math.inf, -math.inf, -0.1, "180"):
            bad_inputs.append(trace([180.0, 180.0, bad_value, 180.0, 180.0]))
        for sample in bad_inputs:
            with self.subTest(sample=sample):
                self.assertEqual(classify(sample), "uncertain")

    def test_huge_integers_are_uncertain_without_overflow(self):
        huge = 10**400
        cases = [
            [[500, huge]],
            [[500, -huge]],
            trace([180.0, 180.0, huge, 180.0, 180.0]),
            [
                [huge, 180.0],
                [huge + 500, 180.0],
                [huge + 1000, 180.0],
                [huge + 1500, 180.0],
                [huge + 2000, 180.0],
            ],
            [[0, 180.0], [500, 180.0], [1000, 180.0], [1500, 180.0], [2000, 180.0], [huge, 180.0]],
        ]
        for sample in cases:
            with self.subTest(sample=sample):
                self.assertEqual(classify(sample), "uncertain")

    def test_input_is_not_mutated(self):
        samples = trace([180.0, 180.0, 65.0, 180.0, 180.0, None, 180.0])
        snapshot = copy.deepcopy(samples)
        self.assertEqual(classify(samples), "normal")
        self.assertEqual(samples, snapshot)

    def test_missing_gates(self):
        self.assertEqual(classify(trace([None] * 12)), "uncertain")
        ok_75 = trace([180.0, None, 180.0, 180.0, None, 180.0, 180.0, 180.0])
        self.assertEqual(classify(ok_75), "normal")
        bad_ratio = trace(
            [180.0, None, 180.0, 180.0, None, 180.0, 180.0, None,
             180.0, 180.0, None, 180.0, 180.0, 180.0, 180.0]
        )
        self.assertEqual(classify(bad_ratio), "uncertain")
        ok_gap = [[500, 180], [1000, 180], [3000, 180], [3500, 180], [4000, 180]]
        bad_gap = [[500, 180], [1000, 180], [3001, 180], [3500, 180], [4000, 180]]
        self.assertEqual(classify(ok_gap), "normal")
        self.assertEqual(classify(bad_gap), "uncertain")
        ok_two_none = trace([180.0, 180.0, None, None, 180.0, 180.0, 180.0, 180.0])
        bad_three_none = trace(
            [180.0, 180.0, None, None, None, 180.0, 180.0, 180.0, 180.0, 180.0]
        )
        self.assertEqual(classify(ok_two_none), "normal")
        self.assertEqual(classify(bad_three_none), "uncertain")

    def test_short_window_boundaries(self):
        self.assertEqual(classify(trace([180.0])), "uncertain")
        self.assertEqual(classify(trace([70.0] * 4)), "uncertain")
        self.assertEqual(
            classify([[500, 180], [1000, 180], [1500, 180], [2500, 180]]),
            "uncertain",
        )
        short_span = [[500, 180], [1000, 180], [1500, 180], [2000, 180], [2499, 180]]
        self.assertEqual(classify(short_span), "uncertain")
        exact = [[500, 180], [1000, 180], [1500, 180], [2000, 180], [2500, 180]]
        self.assertEqual(classify(exact), "normal")
        exact_low = [[500, 70], [1000, 70], [1500, 70], [2000, 70], [2500, 70]]
        self.assertEqual(classify(exact_low), "abnormal")

    def test_false_positive_guards(self):
        self.assertEqual(classify(trace([102.0, 105.0, 110.0, 115.0, 120.0, 118.0])), "normal")
        self.assertEqual(
            classify(trace([198.0, 195.0, 160.0, 130.0, 112.0, 108.0, 105.0, 105.0])),
            "normal",
        )
        self.assertEqual(classify(trace([180.0] * 9 + [68.0])), "normal")
        self.assertEqual(classify(trace([92.0] * 10)), "uncertain")
        self.assertEqual(classify(trace([180.0] * 4 + [90.0] * 6)), "uncertain")

    def test_isolated_outliers_and_raw_outlier_fraction(self):
        for values in (
            [65.0, 180.0, 180.0, 180.0, 180.0],
            [180.0, 180.0, 65.0, 180.0, 180.0],
            [180.0, 180.0, 180.0, 180.0, 65.0],
        ):
            self.assertEqual(classify(trace(values)), "normal")
        for values in (
            [180.0, 70.0, 70.0, 70.0, 70.0],
            [70.0, 70.0, 180.0, 70.0, 70.0],
            [70.0, 70.0, 70.0, 70.0, 180.0],
        ):
            self.assertEqual(classify(trace(values)), "abnormal")
        self.assertEqual(classify(trace([99.0, 180.0, 180.0, 180.0, 180.0])), "normal")
        self.assertEqual(classify(trace([99.0, 180.0, 180.0, 180.0, 180.0, 99.0])), "uncertain")
        self.assertEqual(classify(trace([180.0, 180.0, 70.0, 70.0, 180.0, 180.0])), "uncertain")

    def test_recovery_and_oscillation_are_uncertain(self):
        for values in (
            [70.0] * 5 + [175.0] * 5,
            [180.0] * 3 + [70.0] * 4 + [180.0] * 4,
            [70.0] * 6 + [170.0, 170.0],
            [70.0] * 4 + [180.0] * 4 + [70.0] * 4,
            [180.0, 70.0, 180.0, 70.0, 180.0],
        ):
            self.assertEqual(classify(trace(values)), "uncertain")

    def test_exact_value_and_tail_boundaries(self):
        self.assertEqual(classify(trace([100.0] * 5, start_ms=0.0)), "normal")
        self.assertEqual(classify(trace([99.99] * 5)), "uncertain")
        self.assertEqual(classify(trace([85.0] * 5)), "abnormal")
        self.assertEqual(classify(trace([85.01] * 5)), "uncertain")
        tail_ok = trace([100.0, 100.0, 100.0, 85.0, 85.0, 85.0, 85.0])
        self.assertEqual(classify(tail_ok), "abnormal")
        tail_short_span = trace([100.0, 100.0, 100.0, 85.0, 85.0, 85.0, 85.0], step_ms=499.0)
        self.assertEqual(classify(tail_short_span), "uncertain")
        tail_short_count = trace([100.0, 100.0, 100.0, 100.0, 85.0, 85.0, 85.0])
        self.assertEqual(classify(tail_short_count), "uncertain")


if __name__ == "__main__":
    unittest.main()
