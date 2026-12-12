#!/usr/bin/env python3
"""Offline tests for the uncorrected HDR stage comparison."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

import hdr_peak_stress as stress

from hdr_peak_stages import evaluate, recover, trace


class StageTests(unittest.TestCase):
    def test_cli_resolves_paths_but_leaves_flags_alone(self):
        for flags, key in (([], "results"), (["--stages-only"], "stages")):
            with (patch.object(sys, "argv", ["stress", "--uhdr", __file__, *flags]),
                  patch.object(stress, "sys") as platform,
                  patch.object(stress, "write_base"),
                  patch.object(stress, "compare", return_value="old") as compare,
                  patch("hdr_peak_stages.evaluate", return_value="new") as evaluate,
                  patch.object(sys, "stdout", new_callable=io.StringIO) as output):
                platform.platform = "win32"
                stress.main()
                rows = [json.loads(line) for line in output.getvalue().splitlines()]
                self.assertEqual(rows, [{"phase": n, key: "new" if flags else "old"} for n in range(8)])
                used, unused = (evaluate, compare) if flags else (compare, evaluate)
                self.assertEqual(used.call_args.args[0], Path(__file__).resolve())
                unused.assert_not_called()

    def test_both_qualities_reuse_codes_and_reject_changed_metadata(self):
        for mismatch in (False, True):
            with (patch("hdr_peak_stages.gain_codes", return_value="codes") as generate,
                  patch("hdr_peak_stages.measure", side_effect=[(1, {"a": 0}), (2, {"a": int(mismatch)})]) as measure,
                  patch("hdr_peak_stages.read_stages", side_effect=["first", "second"])):
                if mismatch:
                    with self.assertRaisesRegex(ValueError, "metadata"):
                        evaluate("app", "dir", "target")
                else:
                    self.assertEqual(evaluate("app", "dir", "target"), {"q95": "first", "q100": "second"})
                generate.assert_called_once_with("dir", "target")
                self.assertEqual([call.kwargs["quality"] for call in measure.call_args_list], [95, 100])
                for call in measure.call_args_list:
                    self.assertEqual(call.args, ("app", "dir", "target", "codes", 1))

    def test_every_history_with_and_without_source_clipping(self):
        patterns = np.arange(32).reshape(2, 16)
        planes = []
        for bit in (16, 8, 4, 2, 1):
            rgb = np.full((2, 16, 3), 4.0)
            rgb[patterns & bit != 0] = [5, 6, 4]
            planes.append(rgb)
        result = trace(*planes)
        for group in ("source_over", "source_within"):
            row = result[group]
            self.assertEqual(row["histories"], {f"{i:04b}": 1 for i in range(16)})
            self.assertEqual(row["pixels"], 16)
            for stage in ("codes", "jpeg", "iso", "native"):
                self.assertEqual(row[stage]["over"], 8)
                self.assertEqual(row[stage]["entered"], 8 if stage == "codes" else 4)
                self.assertEqual(row[stage]["left"], 0 if stage == "codes" else 4)

    def test_reentry_and_changed_channels(self):
        low = np.array([[[4, 4, 4]]])
        red = np.array([[[5, 0, 0]]])
        green = np.array([[[0, 6, 0]]])
        result = trace(low, red, low, green, red)
        self.assertEqual(result["source_within"]["histories"], {"1011": 1})
        self.assertEqual(result["source_within"]["native"]["entered"], 0)
        self.assertEqual(result["source_over"]["pixels"], 0)
        self.assertEqual(result["source_over"]["histories"], {})

    def test_strict_threshold_and_error_against_clipped_float(self):
        plane = np.array([[[6, -1, 2.001], [4, 0, 1]]])
        actual = np.array([[[4, 0, 2], [4, 0, 1]]], dtype=np.float16)
        result = trace(plane, actual, actual, actual, actual)
        self.assertAlmostEqual(result["source_over"]["codes"]["l1"], .001)
        self.assertEqual(result["source_within"]["native"]["over"], 0)
        self.assertEqual(result["source_over"]["native"]["over"], 0)

    def test_code_only_and_jpeg_use_same_endpoints(self):
        target = np.array([[[0, 0, 0], [4.1, 4.2, 4.3]]])
        base = np.full_like(target, 0.5)
        codes = np.array([[[0]*3, [255]*3]], np.uint8)
        stored = codes.copy()
        stored[0, 1, 2] = 254
        before, after = recover(target, base, codes, stored)
        np.testing.assert_allclose(before, np.clip(target, 0, 4), atol=1e-7)
        self.assertFalse((before > 4).any())
        self.assertAlmostEqual(after[0, 1, 2], (257**(254/255) - 1)/64, places=6)
        np.testing.assert_array_equal(before[..., :2], after[..., :2])

    def test_rounding_can_cross_ceiling(self):
        base = np.full((1, 3, 3), 0.5)
        base[:, 1] = 0.501
        target = np.array([[[0]*3, [4]*3, [4]*3]], float)
        codes = np.array([[[0]*3, [255]*3, [255]*3]], np.uint8)
        before, after = recover(target, base, codes, codes)
        np.testing.assert_array_equal(before, after)
        self.assertTrue((before[0, 1] > 4).all())
        self.assertTrue((before[0, 2] == 4).all())

    def test_unmatched_control_and_degenerate_limits(self):
        base = np.full((1, 2, 3), 0.5)
        codes = np.zeros_like(base, dtype=np.uint8)
        with self.assertRaisesRegex(ValueError, "range"):
            recover(base, base, codes, codes)
        with self.assertRaisesRegex(ValueError, "control"):
            recover(np.array([[[0]*3, [1]*3]]), base, codes, codes)

    def test_reject_nonfinite_and_mismatched_planes(self):
        a = np.ones((2, 3, 3))
        for bad in (a[0], a[:1], a * np.nan, a * np.inf):
            with self.assertRaises(ValueError):
                trace(a, a, bad, a, a)


if __name__ == "__main__":
    unittest.main()
