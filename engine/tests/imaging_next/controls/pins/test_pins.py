"""Small CPU checks for the independent pin review's rejection conditions."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import check_pins as pins


class Pins(unittest.TestCase):
    def test_truncated_and_reformatted_indexes_fail_before_copy(self):
        data = b'{"version":1,"pairs":{"film|paper":{}}}'
        for raw in (data, data + b"\n"):
            with self.assertRaisesRegex(ValueError, "index SHA"):
                pins.pinned_index(raw)

    def test_only_one_density_changes(self):
        density = [None] * 20 + [0.7613]
        lf = json.dumps({"data": {"base_density": density}}, indent=2).encode() + b"\n"
        crlf = pins.normalize(lf, True)
        self.assertNotEqual(lf, crlf)
        self.assertEqual(pins.normalize(crlf, False), lf)
        self.assertEqual(pins.normalize(crlf, True), crlf)
        self.assertEqual(pins.change_density(crlf), crlf.replace(b"0.7613", b"0.7713"))
        with self.assertRaisesRegex(ValueError, "line endings"):
            pins.normalize(lf + b"\r", False)

    def test_exit_one_does_not_prove_stale(self):
        def missing_table():
            print("missing or changed", file=sys.stderr)
            return 1

        with patch.object(pins.rebake, "main", missing_table), patch.object(pins, "snapshot", return_value={}):
            with self.assertRaisesRegex(ValueError, "wrong tool outcome"):
                pins.tool(Path("."), {}, "stale", ["changed"])

    def test_error_must_leave_every_byte_intact(self):
        def missing_table():
            print("missing or changed", file=sys.stderr)
            return 1

        snapshots = [{"minilab/index.json": s} for s in ("old", "changed")]
        with patch.object(pins.rebake, "main", missing_table), patch.object(pins, "snapshot", side_effect=snapshots):
            with self.assertRaisesRegex(ValueError, "unexpected file changes"):
                pins.tool(Path("."), {}, "missing", [], write=True, errors=["missing or changed"])

    def test_catalog_requires_exact_coverage_and_failure_reasons(self):
        for result in (([], 21, 12), ([], 22, 11), (["other error"], 22, 12)):
            with patch.object(pins.catalog, "check", return_value=result):
                with self.assertRaisesRegex(ValueError, "wrong catalog outcome"):
                    pins.verify_catalog(Path("."), {"raw": {}}, "raw")

    def test_never_create_fixture_inside_resources(self):
        with patch.object(sys, "argv", ["check", "--resources", ".", "--out", "child"]), \
                patch.object(Path, "mkdir") as mkdir, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as rejected:
                pins.main()
            self.assertEqual(rejected.exception.code, 2)
            mkdir.assert_not_called()


if __name__ == "__main__":
    unittest.main()
