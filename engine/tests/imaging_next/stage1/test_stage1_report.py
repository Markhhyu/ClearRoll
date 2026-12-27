"""Evidence driver tests; deterministic synthetic receipt and exclusive output."""

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import stage1_report as sr


class Stage1Report(unittest.TestCase):
    def test_build_evidence_self_check(self):
        evidence = sr.build_evidence()
        self.assertEqual(evidence["format"], sr.FORMAT)
        self.assertEqual(sr.self_check(evidence), [])
        first = sr.canonical_sha256(evidence)
        second = sr.canonical_sha256(sr.build_evidence())
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)

    def test_self_check_detects_missing_cases_and_reversed_fields(self):
        base = sr.build_evidence()
        mutations = []

        for path in (
            ("r3_raw01d", "pair_counterexamples"),
            ("r4_print_stop", "narrow_counterexamples"),
            ("r4_print_stop", "extended_counterexamples"),
            ("r2_cfa_common_grid", "gate"),
            ("r1_highlight_qualification", "cases"),
        ):
            evidence = copy.deepcopy(base)
            target = evidence
            for key in path:
                target = target[key]
            target.clear()
            mutations.append((path, evidence))

        for path, value in (
            (
                ("r2_cfa_common_grid", "gate", "synthetic_cfa", "real_error_signed"),
                True,
            ),
            (("r2_cfa_common_grid", "gate", "positive", "nomination_allowed"), True),
            (("r2_cfa_common_grid", "probe", "baseline", "denominator"), 0.0),
            (("r2_cfa_common_grid", "probe", "baseline", "denominator"), float("nan")),
            (("r2_cfa_common_grid", "probe", "baseline", "valid_pixels"), 4867),
            (("r2_cfa_common_grid", "gate", "positive", "ci_upper"), 1.0),
            (("r2_cfa_common_grid", "gate", "missing_aa", "reasons"), []),
            (
                ("r3_raw01d", "pair_direction_controls", "invalid_sample_rejected"),
                {},
            ),
            (("r3_raw01d", "budget", "original_estimates"), {}),
            (("r3_raw01d", "budget", "r_heap_caps"), {}),
            (
                (
                    "r3_raw01d",
                    "s01_public_summary",
                    "heap_separation",
                    "original_admitted",
                ),
                True,
            ),
            (
                (
                    "r3_raw01d",
                    "s01_public_summary",
                    "heap_separation",
                    "r_heap_current_batch_permitted",
                ),
                True,
            ),
            (
                ("r3_raw01d", "s01_public_summary", "stop_s02", "batch_sealed"),
                False,
            ),
            (
                (
                    "r3_raw01d",
                    "s01_public_summary",
                    "stop_s01_pv2_extra",
                    "batch_sealed",
                ),
                False,
            ),
            (
                ("r4_print_stop", "extended", "drain_does_not_waive_admission"),
                False,
            ),
            (("r4_print_stop", "extended", "stop_maintained"), False),
            (("r4_print_stop", "narrow", "limited_p1_signed"), True),
            (
                (
                    "r1_highlight_qualification",
                    "study_empty_screen",
                    "qualification_unknown",
                ),
                False,
            ),
            (("source_audit", "all_found"), False),
        ):
            evidence = copy.deepcopy(base)
            target = evidence
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            mutations.append((path, evidence))

        for label, evidence in mutations:
            with self.subTest(mutation=label):
                self.assertNotEqual(sr.self_check(evidence), [])

    def test_cli_writes_new_exclusive_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            argv = sys.argv
            sys.argv = ["stage1_report.py", "--out", str(out)]
            buffer = io.StringIO()
            try:
                with contextlib.redirect_stdout(buffer):
                    code = sr.main()
            finally:
                sys.argv = argv
            self.assertEqual(code, 0)
            summary = json.loads(buffer.getvalue())
            self.assertEqual(summary["self_check"], "pass")
            self.assertEqual(summary["problems"], [])
            receipt = out / "stage1-receipt.json"
            self.assertTrue(receipt.is_file())
            data = json.loads(receipt.read_text(encoding="utf8"))
            self.assertEqual(data["format"], sr.FORMAT)
            self.assertEqual(summary["evidence_sha256"], sr.canonical_sha256(data))
            self.assertTrue(
                data["r1_highlight_qualification"]["study_empty_screen"][
                    "external_wait"
                ]
            )
            self.assertEqual(
                data["r3_raw01d"]["budget"]["caps"]["host_cap_mib"], "3477.24"
            )
            self.assertEqual(
                data["r4_print_stop"]["extended"]["first_failure_excess_mib"], 36
            )
            self.assertTrue(data["source_audit"]["all_found"])

    def test_existing_receipt_is_rejected_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            receipt = out / "stage1-receipt.json"
            receipt.write_text("KEEP", encoding="utf8")
            argv = sys.argv
            sys.argv = ["stage1_report.py", "--out", str(out)]
            err = io.StringIO()
            try:
                with contextlib.redirect_stderr(err):
                    code = sr.main()
            finally:
                sys.argv = argv
            self.assertEqual(code, 3)
            self.assertEqual(receipt.read_text(encoding="utf8"), "KEEP")
            self.assertIn("receipt_exists", err.getvalue())


if __name__ == "__main__":
    unittest.main()
