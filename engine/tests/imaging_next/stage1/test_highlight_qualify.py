"""R1 synthetic qualification screener tests; no real capture data."""

import sys
import unittest
from pathlib import Path

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import highlight_qualify as hq


class HighlightQualification(unittest.TestCase):
    def test_positive_control_is_logic_only(self):
        result = hq.evaluate_pair(hq.make_pair())
        self.assertTrue(result["eligible_for_qualification_review"])
        self.assertEqual(result["truth_status"], "synthetic_fixture_not_truth")
        self.assertEqual(result["reasons"], ())

    def test_all_frozen_rejections(self):
        expected = {
            "iso_bool_false": "invalid_iso",
            "iso_bool_true": "invalid_iso",
            "shutter_1_199": "shutter_ratio_below_one_stop",
            "same_shutter": "same_shutter",
            "iso_changed": "changed_iso",
            "midgray_missing": "midgray_missing",
            "seen_burst": "seen_group",
            "cross_person": "cross_association",
            "license_unknown": "license_unknown",
            "usage_unsigned": "usage_not_signed",
            "no_dual_approval": "dual_approval_missing",
            "dedup_failed": "joint_dedup_failed",
            "highlight_missing": "highlight_detail_missing",
            "short_highlight_clipped": "short_highlight_clipped",
            "aperture_changed": "changed_aperture",
            "lighting_changed": "changed_lighting",
            "white_point_changed": "changed_white_point",
            "source_312_truth": "truth_source_forbidden",
            "source_918_truth": "truth_source_forbidden",
            "source_24_truth": "truth_source_forbidden",
            "unknown_record_field": "unknown_record_field",
            "empty_pair_id": "invalid_pair_id",
            "empty_group_id": "invalid_group_id",
        }
        for field in hq.SAME_CAPTURE_FIELDS:
            expected[f"empty_{field}"] = (
                "invalid_iso" if field == "iso" else "empty_capture_field"
            )
        cases = hq.counterexample_cases()
        self.assertEqual(set(cases), set(expected) | {"positive_one_stop"})
        for name, reason in expected.items():
            with self.subTest(case=name):
                result = hq.evaluate_pair(cases[name])
                self.assertFalse(result["eligible_for_qualification_review"])
                self.assertIn(reason, result["reasons"])
                self.assertEqual(result["truth_status"], "synthetic_fixture_not_truth")
        self.assertIn(
            "burst_not_independent", hq.evaluate_pair(cases["seen_burst"])["reasons"]
        )

    def test_other_field_changes_and_shutter_order(self):
        for field in ("focus", "camera_position"):
            record = hq.make_pair()
            record["long"][field] = "changed"
            result = hq.evaluate_pair(record)
            self.assertIn(f"changed_{field}", result["reasons"])
        reverse = hq.make_pair(long_shutter="1/200", short_shutter="1/100")
        self.assertIn("shutter_order_invalid", hq.evaluate_pair(reverse)["reasons"])
        weak = hq.make_pair(long_shutter="1/100", short_shutter="1/125")
        self.assertIn("shutter_ratio_below_one_stop", hq.evaluate_pair(weak)["reasons"])
        bad = hq.make_pair(short_shutter="1/0")
        self.assertIn("invalid_shutter", hq.evaluate_pair(bad)["reasons"])
        missing = hq.make_pair()
        missing.pop("long")
        result = hq.evaluate_pair(missing)
        self.assertIn("missing_record_field", result["reasons"])

    def test_study_waits_externally_and_synthetic_never_counts(self):
        empty = hq.screen([])
        self.assertTrue(empty["external_wait"])
        self.assertTrue(empty["qualification_unknown"])
        self.assertEqual(empty["qualified_count"], 0)
        self.assertEqual(empty["decision"], "external_wait")
        synthetic = hq.screen(list(hq.counterexample_cases().values()))
        self.assertTrue(synthetic["external_wait"])
        self.assertEqual(synthetic["qualified_count"], 0)
        self.assertEqual(synthetic["authorized_groups_seen"], 0)
        self.assertEqual(synthetic["synthetic_checked"], len(hq.counterexample_cases()))

    def test_only_authorized_group_counts_and_dedup(self):
        record = hq.make_pair(
            origin="authorized_group", truth_source="authorized_independent_group"
        )
        result = hq.screen([record])
        self.assertFalse(result["external_wait"])
        self.assertEqual(result["qualified_count"], 1)
        self.assertEqual(result["qualified_pairs"], 1)
        self.assertEqual(result["decision"], "enter_qualification_review")
        duplicate = hq.screen([record, dict(record)])
        self.assertEqual(duplicate["qualified_count"], 1)
        self.assertEqual(duplicate["qualified_pairs"], 1)
        self.assertEqual(duplicate["duplicate_pair_ids"], ["SYN-R1-01"])
        same_group = hq.screen([record, {**record, "pair_id": "SYN-R1-02"}])
        self.assertEqual(same_group["qualified_count"], 1)
        self.assertEqual(same_group["qualified_pairs"], 2)
        self.assertEqual(same_group["same_group_additional_pairs"], 1)
        conflict = {**record, "pair_id": "SYN-R1-03"}
        conflict["long"] = {**record["long"], "source": "S02"}
        conflict["short"] = {**record["short"], "source": "S02"}
        conflicted = hq.screen([record, conflict])
        self.assertEqual(conflicted["qualified_count"], 0)
        self.assertEqual(conflicted["qualified_pairs"], 0)
        self.assertTrue(conflicted["external_wait"])
        for result in conflicted["results"]:
            self.assertIn("group_identity_conflict", result["reasons"])
        reverse = hq.screen([conflict, record])
        self.assertEqual(reverse["qualified_count"], 0)
        self.assertTrue(reverse["external_wait"])
        other = {**record, "pair_id": "SYN-R1-04", "group_id": "SYN-G2"}
        mixed = hq.screen([record, conflict, other])
        self.assertEqual(mixed["qualified_count"], 1)
        self.assertEqual(mixed["results"][2]["group_id"], "SYN-G2")
        self.assertTrue(mixed["results"][2]["eligible_for_qualification_review"])
        self.assertFalse(mixed["external_wait"])
        for field in ("pair_id", "group_id"):
            illtyped = hq.screen([{**record, field: []}])
            self.assertTrue(illtyped["external_wait"])
            self.assertEqual(illtyped["qualified_count"], 0)
            self.assertIn(f"invalid_{field}", illtyped["results"][0]["reasons"])
        forbidden = hq.make_pair(origin="authorized_group", truth_source="raw03e_312")
        result = hq.screen([forbidden])
        self.assertTrue(result["external_wait"])
        self.assertEqual(result["qualified_count"], 0)
        self.assertIn("truth_source_forbidden", hq.evaluate_pair(forbidden)["reasons"])


if __name__ == "__main__":
    unittest.main()
