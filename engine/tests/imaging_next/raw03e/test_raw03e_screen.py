"""The screen only counts. No image file or EXIF reader is used in tests."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw03e_screen as s


class Pairs(unittest.TestCase):
    def setUp(self):
        a = s.Capture(1, 12, datetime(2024, 1, 1, 23, 59, 59, tzinfo=timezone.utc),
                      timedelta(milliseconds=1), "X", "F", F(35), F(14, 10), 200, 1, F(1, 100))
        self.a = a
        self.b = replace(a, key=2, sequence=13, stamp=a.stamp+timedelta(seconds=1), seconds=F(1, 200))

    def test_exif_enum_is_not_missing(self):
        from enum import IntEnum

        class Orientation(IntEnum):
            RIGHTTOP = 6

        class Unrelated(IntEnum):
            WRONG = 6

        self.assertIs(type(s.orientation_code(Orientation.RIGHTTOP, Orientation)), int)
        self.assertEqual(s.orientation_code(Orientation.RIGHTTOP, Orientation), 6)
        for bad in (True, 6., "6", None, 0, 2, 4, 5, 7, 9, Unrelated.WRONG):
            self.assertIsNone(s.orientation_code(bad, Orientation))
        rows = [replace(a, orientation=None) for a in (self.a, self.b)]
        t = s.screen(rows)
        self.assertEqual(t["incomplete_files"], 2)
        self.assertEqual(t["first_exclusion"]["incomplete"], 1)

    def test_rational_boundaries(self):
        for denominator, expected in ((100, 0), (125, 1), (126, 2), (199, 2), (200, 3), (202, 3)):
            for x, y in ((self.a.seconds, F(1, denominator)), (F(1, denominator), self.a.seconds)):
                self.assertEqual(s.bucket(x, y), s.BINS[expected])
        for bad in (0, F(-1, 10), 0.01, None):
            with self.assertRaises(ValueError):
                s.bucket(bad, F(1))

    def test_one_wrong_setting_at_a_time(self):
        for key, value in dict(camera="XX", lens="FX", focal_mm=F(36),
                               f_number=F(18, 10), iso=400, orientation=6).items():
            with self.subTest(key=key):
                b = replace(self.b, **{key: value})
                self.assertEqual(s.classify(b, self.a), key)
                self.assertEqual(s.screen([self.a, b])["possible"]["any_difference"], 0)
        for key, value in dict(camera="", lens="Unknown", focal_mm=F(0), iso=True,
                               f_number=None, orientation=0, seconds=None, stamp=None).items():
            self.assertEqual(s.classify(*[replace(v, **{key: value}) for v in (self.a, self.b)]),
                             "incomplete")

    def test_order_not_timestamp_sort(self):
        a, b = self.a, self.b
        for row, expected in ((b, "forward"), (replace(b, sequence=11), "backwards"),
                              (replace(b, sequence=None), "order_unknown"),
                              (replace(b, sequence=a.sequence), "order_unknown"),
                              (replace(b, stamp=a.stamp), "tied"),
                              (replace(b, stamp=a.stamp+timedelta(seconds=30)), "coarse_boundary")):
            for pair in ((a, row), (row, a)):
                t = s.screen(pair)
                self.assertEqual(t["possible"]["one_stop_or_more"], 1)
                self.assertEqual(t["by_order"][expected]["at_least_one"], 1)
                self.assertEqual(t["with_order"]["one_stop_or_more"], int(expected == "forward"))
        c = replace(b, stamp=a.stamp+timedelta(seconds=30, microseconds=1))
        self.assertEqual(s.classify(a, c), "over_30s")
        for stamp in (b.stamp.replace(tzinfo=None), b.stamp.astimezone(timezone(timedelta(hours=2)))):
            self.assertEqual(s.classify(a, replace(b, stamp=stamp)), "clock_basis")

    def test_mixed_timestamp_precision(self):
        a = replace(self.a, quantum=timedelta(seconds=1))
        b = replace(self.b, stamp=a.stamp+timedelta(milliseconds=100))
        for rows in ([a, b], [b, a]):
            p = s.screen(rows)
            self.assertEqual(p["by_order"]["order_unknown"]["at_least_one"], 1)
            self.assertEqual(p["with_order"]["one_stop_or_more"], 0)
            self.assertEqual(p["possible"]["one_stop_or_more"], 1)
        self.assertEqual(s.order(a, replace(b, stamp=a.stamp+timedelta(seconds=1))), "forward")

    def test_complete_partition_and_no_inference(self):
        values = [100, 100, 125, 126, 200]
        rows = [replace(self.a, key=i, seconds=F(1, v)) for i, v in enumerate(values)]
        p = s.screen(rows)
        self.assertEqual(p["pairs"], 10)
        self.assertEqual(sum(p["first_exclusion"].values()), 10)
        self.assertEqual(p["shutter_bins"], dict(zip(s.BINS, (1, 3, 4, 2))))
        self.assertEqual(p["possible"], dict(any_difference=9, one_third_or_more=6, one_stop_or_more=2))
        self.assertFalse(p["establishes_unclipped_reference"] or p["establishes_independence"])
        self.assertEqual(p, s.screen(reversed(rows)))
        for bad in ([], [self.a], [self.a, self.a], [self.a, replace(self.b, key=self.a.key)]):
            with self.assertRaises(ValueError):
                s.screen(bad)


if __name__ == "__main__":
    unittest.main()
