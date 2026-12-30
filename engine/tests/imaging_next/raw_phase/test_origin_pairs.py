"""Check that the selected metadata genuinely cannot resolve two different origins."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[3] / "tools/imaging_next/raw_phase"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    import paired_origin as pairs


class TestOriginPairs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(pairs.read(pairs.EVIDENCE))
        cls.result = pairs.assess(cls.rows)

    def test_only_four_sample_codes_separate_each_ambiguous_pair(self):
        comparisons = self.result["landed_metadata_pairs"]
        self.assertEqual(len(comparisons), 8)
        self.assertEqual(sorted(row["different_codes"] for row in comparisons), [0] * 4 + [4] * 4)
        for row in comparisons:
            if row["different_codes"]:
                self.assertEqual(row["identical_codes"], 1205)
                self.assertEqual(row["required_black"], [[960, 704, 576, 512], [512, 576, 704, 960]])
            else:
                self.assertEqual(row["identical_codes"], 1209)
                self.assertEqual(row["required_black"], [[512] * 4, [512] * 4])

    def test_floor_ceiling_and_lit_black(self):
        x = self.result["compatible16_input_arithmetic"]
        self.assertFalse(self.result["rendered"])
        self.assertEqual(x["positions"], 97304)
        self.assertEqual(x["changed"] + x["both_zero"] + x["both_one"], 28740)
        self.assertEqual(x["higher"] + x["lower"], x["changed"])
        # Regression counts for these signals, not real-image acceptance criteria.
        self.assertEqual((x["higher"], x["lower"], x["both_zero"], x["both_one"]),
                         (14239, 13726, 48, 727))
        self.assertEqual((x["black_sites"], x["positive_at_black"]), (320, 48))
        self.assertEqual(x["black_peak"], pairs.f32(448 * pairs.f32(3 / 32767)))
        self.assertEqual(pairs.signal(10, 12, 0.25), 0.0)
        self.assertEqual(pairs.signal(22, 12, 0.25), 1.0)
        self.assertEqual(pairs.signal(14, 12, 0.25), 0.5)

    def test_pair_rejects_mismatched_observations(self):
        controls = {}
        for case, record in zip(pairs.CASES, self.rows, strict=True):
            if case.key in ("RGGB-t1l1-40x32-b4", "BGGR-t2l2-39x31-b4"):
                result = pairs.inspect(case, record)
                controls[case.start] = (case, record, pairs.planes(case)[1], result["black"]["truth"])
        first = controls[(1, 1)]
        for index, expected in enumerate(("production metadata", "LibRaw metadata",
                                          "input differences", "ambiguity control")):
            other = deepcopy(controls[(2, 2)])
            if index == 0:
                other[1]["production"]["scale_bits"][0] += 1
            elif index == 1:
                other[1]["libraw"]["open"]["black"] += 1
            elif index == 2:
                other[2][0] += 1
            else:
                other[3][:] = first[3]
            with self.subTest(expected), self.assertRaisesRegex(ValueError, expected):
                pairs.prove_pair(first, other)

    def test_rejects_case_switch(self):
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            pairs.assess(reversed(self.rows))


if __name__ == "__main__":
    unittest.main()
