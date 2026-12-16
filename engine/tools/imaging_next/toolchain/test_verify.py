"""Failures here must not turn a partial run into a successful B0 supplement."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import verify


def outcome(nodeid="a", **changes):
    fields = {"nodeid": nodeid, "failed": False, "passed": True, "skipped": False, "when": "call"}
    return SimpleNamespace(**{**fields, **changes})


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.coverage = verify.Coverage()
        self.coverage.pytest_collection_finish(SimpleNamespace(items=[outcome(), outcome("new")]))

    def test_inventory_is_pinned(self):
        self.assertEqual(len(verify.baseline()), 161)
        with (
            patch.object(verify, "BASELINE_SHA256", "0" * 64),
            self.assertRaisesRegex(ValueError, "inventory"),
        ):
            verify.baseline()

    def test_additions_and_subtests(self):
        for report in (outcome(when="setup"), outcome(context="part"), outcome(), outcome("new")):
            self.coverage.pytest_runtest_logreport(report)
        summary = self.coverage.summarize({"a"}, 0)
        self.assertTrue(summary["complete"])
        self.assertEqual(summary["baseline_passed"], 1)
        self.assertEqual(summary["passed"], 2)
        self.assertFalse(self.coverage.summarize({"a"}, 1)["complete"])
        missing = self.coverage.summarize({"a", "old"}, 0)
        self.assertFalse(missing["complete"])
        self.assertEqual(missing["missing"], ["old"])

    def test_zero_or_collection_only(self):
        self.assertFalse(verify.Coverage().summarize(set(), 0)["complete"])
        self.assertFalse(self.coverage.summarize({"a"}, 0)["complete"])

    def test_module_skipped_at_collection_or_item_deselected(self):
        self.coverage.pytest_runtest_logreport(outcome())
        self.coverage.pytest_runtest_logreport(outcome("new"))
        self.coverage.pytest_collectreport(outcome("test_extra.py", skipped=True))
        summary = self.coverage.summarize({"a"}, 0)
        self.assertFalse(summary["complete"])
        self.assertEqual(summary["skipped"], ["test_extra.py"])
        self.coverage.skipped.clear()
        self.coverage.pytest_deselected([outcome("filtered")])
        self.assertFalse(self.coverage.summarize({"a"}, 0)["complete"])

    def test_skip_failure_duplicate_and_missing_call(self):
        for extra in (
            outcome("new", when="setup"),
            outcome("new", skipped=True, passed=False),
            outcome("new", failed=True, passed=False),
            outcome("new", wasxfail="expected"),
            outcome("new", context="part"),
            outcome(),
        ):
            with self.subTest(extra=extra):
                run = verify.Coverage()
                run.collected = self.coverage.collected
                run.pytest_runtest_logreport(outcome())
                run.pytest_runtest_logreport(extra)
                self.assertFalse(run.summarize({"a"}, 0)["complete"])

    def test_failed_teardown_or_skipped_subtest_invalidates_pass(self):
        for extra in (outcome(when="teardown", failed=True), outcome(context="part", skipped=True)):
            run = verify.Coverage()
            run.collected = ["a"]
            run.pytest_runtest_logreport(outcome())
            run.pytest_runtest_logreport(extra)
            self.assertFalse(run.summarize({"a"}, 0)["complete"])

    def test_duplicate_collection_or_execution(self):
        self.coverage.pytest_runtest_logreport(outcome())
        self.coverage.pytest_runtest_logreport(outcome("new"))
        self.coverage.collected.append("a")
        self.assertFalse(self.coverage.summarize({"a"}, 0)["complete"])
        self.coverage.collected.pop()
        self.coverage.pytest_runtest_logreport(outcome())
        self.assertFalse(self.coverage.summarize({"a"}, 0)["complete"])


class EnvironmentTests(unittest.TestCase):
    def test_temp_paths_are_canonical_and_restored(self):
        previous = tempfile.gettempdir(), os.environ.get("TEMP")
        with tempfile.TemporaryDirectory() as tmp:
            child = Path(tmp) / "child"
            child.mkdir()
            with verify.isolated_environment(child / ".."):
                expected = str(Path(tmp).resolve() / "TEMP")
                self.assertEqual(tempfile.gettempdir(), expected)
                self.assertEqual(os.environ["TEMP"], expected)
                self.assertTrue(Path(expected).is_dir())
        self.assertEqual((tempfile.gettempdir(), os.environ.get("TEMP")), previous)

    def test_installed_package_drift(self):
        lock = {"package": [{"name": "numpy", "version": "0.0.1", "source": {"registry": "example"}}]}
        with self.assertRaisesRegex(ValueError, "numpy version mismatch"):
            verify.locked_packages(lock)

    def test_reject_incomplete_or_obsolete_b0(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            for number, error in ((1, "B0 v2"), (2, "inventory")):
                path.write_text(json.dumps({"identity": {"format": number, "cases": []}}), encoding="utf8")
                with self.assertRaisesRegex(ValueError, error):
                    verify.historical_receipt(path, path.parent)

    def test_historical_receipt_bound_to_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "manifest.json"
            identity = {"format": 2, "cases": ["one"], "production_tree_sha256": "p", "toolchain": {}}
            manifest.write_text(json.dumps({"commit": "c", "identity": identity}), encoding="utf8")
            xml = root / "ctest.xml"
            xml.write_text(
                '<testsuite tests="1"><testcase name="one" status="run"/></testsuite>', encoding="utf8"
            )
            log = root / "ctest.log"
            log.write_bytes(b"ok")
            receipt = {
                "manifest_sha256": verify.sha(manifest),
                "junit_sha256": verify.sha(xml),
                "log_sha256": verify.sha(log),
                "passed": 1,
            }
            (root / "verified.json").write_text(json.dumps(receipt), encoding="utf8")
            with patch("cross_build.validate_cases") as inventory:
                result = verify.historical_receipt(manifest, root)
                inventory.assert_called_once_with(["one"])
                self.assertEqual(result["manifest_sha256"], receipt["manifest_sha256"])
                log.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "incorrect CTest receipt"):
                    verify.historical_receipt(manifest, root)


if __name__ == "__main__":
    unittest.main()
