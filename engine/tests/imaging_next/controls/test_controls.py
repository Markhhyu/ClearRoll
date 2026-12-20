"""No GPU, installed host, sample images or pre-existing output required."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import numpy as np

import run
from worker import scan_backend, scan_metrics


class ControlTests(unittest.TestCase):
    def test_original_requires_execution_marker_and_success(self):
        for name, (_, marker, failure) in run.ORIGINAL.items():
            self.assertEqual(run.classify(name, 0, marker + "\n", {}), "PASS")
            self.assertEqual(run.classify(name, 0, "0 tests collected", {}), "ERROR")
            self.assertEqual(run.classify(name, 1, failure, {}), "FAIL")
            self.assertEqual(run.classify(name, 1, "ImportError", {}), "ERROR")
            self.assertNotEqual(run.classify(name, 1, marker, {}), "PASS")

    def test_control_requires_own_evidence(self):
        name = "heads_optical"
        report = dict(id=name, checks={"actual_path": True, "all_pairs_over_5": True})
        self.assertEqual(run.classify(name, 0, "", report), "PASS")
        for bad in ({}, dict(report, id="heads_default"), dict(report, checks={}),
                    dict(report, checks={"actual_path": True}), dict(report, checks={"actual_path": False})):
            self.assertEqual(run.classify(name, 0, "", bad), "ERROR")
        report["checks"]["actual_path"] = False
        self.assertEqual(run.classify(name, 1, "", report), "FAIL")
        partial = dict(id="scan_chart", checks={k: True for k in run.SCAN if "pv1" not in k})
        self.assertEqual(run.classify("scan_chart", 0, "", partial), "ERROR")

    def test_failure_never_disappears_in_aggregate(self):
        rows = [dict(id=name, status="PASS") for name in run.CASES]
        self.assertEqual(run.exit_code(rows), 0)
        self.assertEqual(run.exit_code([]), 2)
        self.assertEqual(run.exit_code(rows[1:]), 2)
        rows[0]["status"] = "FAIL"
        self.assertEqual(run.exit_code(rows), 1)
        rows[1]["status"] = "NOT_RUN"
        self.assertEqual(run.exit_code(rows), 2)
        rows[2]["status"] = "TIMEOUT"
        self.assertEqual(run.exit_code(rows), 124)

    def test_missing_artifacts_leave_a_complete_nonpassing_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = argparse.Namespace(host=root / "host", library=root / "dll", resources=root / "absent",
                                      output=root / "out", timeout=30)
            with mock.patch("run.subprocess.Popen") as launch:
                self.assertEqual(run.run(args), 2)
                launch.assert_not_called()
            report = json.loads((args.output / "report.json").read_text())
            self.assertEqual([row["id"] for row in report["checks"]], list(run.CASES))
            self.assertTrue(all(row["status"] == "NOT_RUN" for row in report["checks"]))
            with self.assertRaises(ValueError):
                run.run(args)

    def test_timeout_is_not_an_assertion_failure(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("run.subprocess.Popen") as start:
            root = Path(tmp)
            (root / "minilab").mkdir()
            (root / "minilab/index.json").write_text("{}")
            args = argparse.Namespace(host=root, library=root, resources=root, output=root, timeout=1)
            child = start.return_value.__enter__.return_value
            child.wait.side_effect = [subprocess.TimeoutExpired("control", 1), -9]
            self.assertEqual(run.execute("catalog", args)["status"], "TIMEOUT")
            child.kill.assert_called_once()

    def test_legacy_flags_and_optimised_assertions_do_not_leak(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
                os.environ, SPK_V2_REFERENCE_OPTICAL="", SPK_REFERENCE_COUPLERS="1", PYTHONOPTIMIZE="1"):
            env = run.environment("phase1", Path(tmp))
            for key in ("SPK_V2_REFERENCE_OPTICAL", "SPK_REFERENCE_COUPLERS", "PYTHONOPTIMIZE"):
                self.assertNotIn(key, env)
            self.assertEqual(os.environ["SPK_REFERENCE_COUPLERS"], "1")

    def test_scan_reads_api_from_hello_and_version_from_capabilities(self):
        backend = {"api": "vulkan", "available": True, "render_core": "native-vulkan"}
        caps = {"backend": {"vulkan_api_version": "1.2", "render_core": "native-vulkan"}}
        native, actual = scan_backend({"backend": backend, "capabilities": caps})
        self.assertTrue(native)
        self.assertEqual(actual["api"], "vulkan")
        self.assertEqual(actual["vulkan_api_version"], "1.2")
        self.assertFalse(scan_backend({"backend": dict(backend, api="mock"), "capabilities": caps})[0])
        self.assertFalse(scan_backend({"backend": dict(backend, available=False), "capabilities": None})[0])
        caps["backend"]["render_core"] = "mock"
        self.assertFalse(scan_backend({"backend": backend, "capabilities": caps})[0])

    def test_scan_counts_samples_not_channels_and_checks_double_adaptation(self):
        base = np.zeros((24, 3))
        scan = base.copy()
        scan[0] = .002
        scan[1] = .003
        m = scan_metrics([base, scan, scan + .001, base + .02])
        self.assertEqual(m["over_002"], 1)
        self.assertAlmostEqual(m["same"], .001)
        self.assertAlmostEqual(m["view_a"], .02)
        self.assertEqual(scan_metrics([base] * 4)["peak"], 0)


if __name__ == "__main__":
    unittest.main()
