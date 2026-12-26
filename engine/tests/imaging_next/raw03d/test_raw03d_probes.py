"""CPU tests for RAW-03D low-light probes, zero origins and identity self-test."""
from __future__ import annotations

import json
import re
import unittest

import numpy as np

import raw03d_ops as ops
import raw03d_probes as probes


class ProbesTest(unittest.TestCase):
    def test_probe_shapes_and_near_zero_boundary(self):
        gray = probes.grayscale_probe(0)
        self.assertEqual(gray.shape[1], 3)
        self.assertTrue(np.any(gray[:, 0] == 0.0))
        self.assertTrue(np.any(gray[:, 0] < 0.0))
        thr = ops.min_resolvable_input(0)
        self.assertTrue(np.any(gray[:, 0] < thr))
        self.assertTrue(np.any(gray[:, 0] > thr))
        single, names = probes.single_channel_probe()
        self.assertEqual(single.shape[1], 3)
        self.assertEqual(len(single), len(names))
        # Each nonzero single-channel sample has exactly two zero channels.
        nonzero_rows = single[np.any(single != 0.0, axis=1)]
        self.assertTrue(np.all(np.sum(nonzero_rows == 0.0, axis=1) == 2))
        colors = probes.color_patch_probe()
        self.assertTrue(np.any(np.all(colors == 0.0, axis=1)))
        self.assertTrue(np.any(np.all(np.isclose(colors, 0.18, atol=1e-7), axis=1)))
        vals = probes.near_zero_values(0)
        self.assertIn(thr, vals)
        self.assertIn(0.0, vals)

    def test_zero_recipe_trace_identity_and_negative_clip(self):
        for arm in ops.ARMS:
            trace = probes.trace_no_film_probes("zero", arm, mode=0, color=False)
            self.assertFalse(trace["requires_stage_dump"])
            self.assertEqual(trace["stages"]["linear_in"]["negative_elements"],
                             trace["stages"]["grade"]["negative_elements"])
            self.assertEqual(trace["stages"]["linear_in"]["all_zero_pixels"], 5)
            self.assertGreaterEqual(trace["stages"]["out16"]["all_zero_pixels"], 5)
            self.assertGreater(trace["zero_origins"].get("negative_clip_linear_in", 0), 0)
            self.assertGreater(trace["zero_origins"].get("quantization_zero", 0), 0)
            self.assertGreater(trace["zero_origins"].get("true_zero", 0), 0)
            self.assertGreater(trace["zero_origins"].get("nonzero", 0), 0)
            self.assertIn("R", trace["per_channel_origins"])
            self.assertIn("G", trace["first_zero_by_channel"])
            self.assertIn("reversal_by_channel", trace)
            thr = ops.min_resolvable_input(0)
            self.assertLessEqual(trace["threshold"]["linear_in"]["max_positive_zero_code"], thr)
            self.assertGreaterEqual(trace["threshold"]["linear_in"]["min_positive_nonzero_code"], thr)
            self.assertGreater(trace["threshold"]["linear_in"]["below_threshold"], 0)
            self.assertGreater(trace["threshold"]["linear_in"]["above_threshold"], 0)
            samples = trace["threshold_samples"]
            self.assertTrue(any(s["value"] < thr and s["code"] == 0 for s in samples))
            self.assertTrue(any(s["value"] > thr and s["code"] > 0 for s in samples))

    def test_restore4_and_pure15_d2_vs_a(self):
        for recipe in ("restore4", "pure15"):
            a = probes.trace_no_film_probes(recipe, "A", mode=0)
            d2 = probes.trace_no_film_probes(recipe, "D2", mode=0)
            # A has negative grade values in low light; D2 protects them.
            self.assertGreater(a["stages"]["grade"]["negative_elements"], 0)
            self.assertGreaterEqual(d2["stages"]["grade"]["negative_elements"], 0)
            self.assertLessEqual(d2["stages"]["grade"]["negative_elements"],
                                 a["stages"]["grade"]["negative_elements"])
            self.assertGreater(a["zero_origins"].get("negative_clip_grade", 0), 0)
            self.assertLessEqual(d2["zero_origins"].get("negative_clip_grade", 0),
                                 a["zero_origins"].get("negative_clip_grade", 0))
            # Grade lift (shadows/exposure/contrast) can make a tiny positive
            # input resolve; record the positive minimum without assuming floor.
            if d2["min_positive_linear_in_nonzero_out16"] is not None:
                self.assertGreater(d2["min_positive_linear_in_nonzero_out16"], 0.0)
            self.assertGreater(d2["zero_origins"].get("nonzero", 0), 0)
        for arm in ops.ARMS:
            z = probes.trace_no_film_probes("zero", arm, mode=0, color=False)
            self.assertGreaterEqual(z["min_positive_linear_in_nonzero_out16"],
                                    ops.min_resolvable_input(0))

    def test_restore4_a_negative_clipping(self):
        a = probes.trace_no_film_probes("restore4", "A", mode=0)
        self.assertGreater(a["stages"]["grade"]["negative_elements"], 0)
        self.assertGreater(a["zero_origins"].get("negative_clip_grade", 0), 0)

    def test_identity_selftest_and_probe_summary(self):
        st = probes.identity_selftest()
        self.assertTrue(st["ok"], st["failures"])
        self.assertEqual(st["arms"], ["A", "D2"])
        report = probes.probe_report(0)
        self.assertEqual(report["schema"], "raw03d-cpu-probes-v1")
        self.assertEqual(len(report["probes"]), len(ops.RECIPES) * len(ops.ARMS))
        film_keys = [k for k in report["probes"] if k.startswith("film50d2383:")]
        self.assertEqual(len(film_keys), 2)
        for k in film_keys:
            self.assertTrue(report["probes"][k]["requires_stage_dump"])
        self.assertAlmostEqual(report["analytical_min_resolvable_input"],
                               ops.min_resolvable_input(0), delta=1e-15)
        text = json.dumps(report)
        self.assertIsNone(re.search(r"\b[0-9a-fA-F]{64}\b", text))
        self.assertNotIn("C:\\", text)
        self.assertNotIn("E:\\", text)

    def test_min_resolvable_all_modes(self):
        by_mode = probes.min_resolvable_by_mode()
        self.assertEqual(set(by_mode), {0, 1, 2, 3})
        for mode, value in by_mode.items():
            self.assertGreater(value, 0.0)
            self.assertAlmostEqual(value, ops.min_resolvable_input(mode), delta=1e-18)


if __name__ == "__main__":
    unittest.main()
