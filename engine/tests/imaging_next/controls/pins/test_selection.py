"""Fault injection for the interpretation of native evidence (no compiler required)."""
import unittest

import verify_selection as verify


def record(**delta):
    return dict({
        "stage": "selected", "request": "F0|P", "lookup": "F0|P", "declared": "F0|P",
        "output": "sRGB", "marker": 1, "side": 65, "error": "",
        "film_density": .11, "film_density40": .15,
    }, **delta)


class SelectionEvidenceTests(unittest.TestCase):
    def test_distinguish_numeric_material_and_space(self):
        self.assertEqual(verify.diagnose(record()), "matched")
        self.assertEqual(verify.diagnose(record(film_density40=.25)), "M01-old-table")
        self.assertEqual(verify.diagnose(record(marker=3)), "M02-material")
        self.assertEqual(verify.diagnose(record(marker=2)), "M02-space")
        self.assertEqual(verify.diagnose(record(output="Display P3", marker=2)), "matched")

    def test_effective_pair_overrides_table_coincidence(self):
        self.assertEqual(verify.diagnose(record(lookup="F1|P", marker=3)), "M06-redirect")
        self.assertEqual(verify.diagnose(record(request="X|P")), "M06-unexpected-hit")
        empty = record(lookup="X|P", stage="empty", marker=None, side=0)
        self.assertEqual(verify.diagnose(empty), "M06-bypass")
        self.assertEqual(verify.diagnose(dict(empty, request="X|P")), "unlisted")

    def test_unknown_error_and_incomplete_observations_are_not_passes(self):
        for delta in ({"stage": "load", "error": "unexpected"}, {"stage": "profile"},
                      {"marker": 4}, {"marker": None}, {"side": 0}, {"declared": "X|P"}):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                verify.check_observation(record(**delta), "anchor", "F0|P", 1, "matched")

    def test_wrong_rejection_or_wrong_marker_fails(self):
        with self.assertRaises(ValueError):
            verify.check_observation(record(stage="load", marker=None, error=verify.BAD_TABLE),
                                     "numeric", "F0|P", None, "profile-pin")
        with self.assertRaises(ValueError):
            verify.check_observation(record(marker=1), "swap", "F0|P", 2, "M02-space")


if __name__ == "__main__":
    unittest.main()
