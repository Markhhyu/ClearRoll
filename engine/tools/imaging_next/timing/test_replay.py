"""Exercise A/A pairing and failure handling without a GPU."""

import unittest

from replay import FILMS, summary


class PairTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(pair=i, arm=arm, film=film, switch_ms=10 if arm == "A" else 11,
                          repeat_ms=2, pixel_sha256=film)
                     for i, order in enumerate(("AB", "BA")) for arm in order for film in FILMS]

    def test_paired_order(self):
        for result in summary(self.rows, 2).values():
            self.assertAlmostEqual(result["paired_delta_percent"]["p50"], 10)
            self.assertEqual(result["switch_ms"], {"p50": 10.5, "p95": 11})

    def test_missing_or_reordered(self):
        for data in (self.rows[:-1], self.rows[::-1]):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                summary(data, 2)

    def test_wrong_or_identical_pixels(self):
        self.rows[0]["pixel_sha256"] = "other"
        with self.assertRaisesRegex(ValueError, "drift"):
            summary(self.rows, 2)
        with self.assertRaisesRegex(ValueError, "no effect"):
            summary([{**r, "pixel_sha256": "same"} for r in self.rows], 2)


if __name__ == "__main__":
    unittest.main()
