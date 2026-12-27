"""Evidence driver tests; deterministic synthetic receipt only."""

import contextlib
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

    def test_cli_writes_deterministic_receipt(self):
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


if __name__ == "__main__":
    unittest.main()
