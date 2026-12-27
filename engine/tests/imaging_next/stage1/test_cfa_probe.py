"""R2 synthetic CFA probe tests; no real RAW, no GPU."""

import sys
import unittest
from pathlib import Path

import numpy as np

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import cfa_probe as cp


class CfaProbe(unittest.TestCase):
    def test_demosaic_recovers_flat_scene(self):
        scene = np.full((16, 20, 3), 0.2, dtype=np.float64)
        raw = cp.build_raw(scene, 1.0, noise_seed=None)
        recon = cp.demosaic(raw)
        inner = recon[4:-4, 4:-4]
        self.assertLess(float(np.max(np.abs(inner - 0.2))), 1e-12)

    def test_parity_detection(self):
        even = cp.parity_check("RGGB", 0, 0, "RGGB")
        self.assertFalse(even["mismatch"])
        self.assertEqual(even["effective_pattern"], "RGGB")
        odd_left = cp.parity_check("RGGB", 0, 1, "RGGB")
        self.assertTrue(odd_left["mismatch"])
        self.assertEqual(odd_left["effective_pattern"], "GRBG")
        self.assertEqual(odd_left["reason"], "cfa_origin_parity_mismatch")
        odd_top = cp.parity_check("RGGB", 1, 0, "RGGB")
        self.assertTrue(odd_top["mismatch"])
        self.assertEqual(odd_top["effective_pattern"], "GBRG")
        even_two = cp.parity_check("RGGB", 2, 2, "RGGB")
        self.assertFalse(even_two["mismatch"])

    def test_dilate_erode_and_crop(self):
        mask = np.zeros((5, 5), dtype=bool)
        mask[2, 2] = True
        self.assertEqual(int(cp.dilate(mask, 1).sum()), 9)
        block = np.ones((5, 5), dtype=bool)
        self.assertEqual(int(cp.erode(block, 1).sum()), 9)
        array = np.arange(25).reshape(5, 5)
        self.assertEqual(cp.crop(array, 1).shape, (3, 3))

    def test_long_no_signal_uses_actual_green_support(self):
        height, width = 8, 8
        slots = cp.slot_grid("RGGB", 0, 0, height, width)
        raw = cp.DEFAULT_BLACK[slots].copy()
        raw[2, 3] = cp.DEFAULT_WHITE[slots[2, 3]]
        for dy, dx in cp.ORTHOGONAL:
            y, x = 2 + dy, 3 + dx
            raw[y, x] = cp.DEFAULT_WHITE[slots[y, x]]
        mask = cp.long_no_signal_mask(raw, cp.DEFAULT_WHITE, slots)
        self.assertTrue(bool(mask[2, 3]))
        self.assertFalse(bool(mask[2, 2]))
        self.assertEqual(int(cp.support_offsets(1).__len__()), 5)
        self.assertEqual(int(cp.support_offsets(0).__len__()), 9)

    def test_probe_detects_all_frozen_counterexamples(self):
        result = cp.probe_results()
        self.assertEqual(result["format"], cp.FORMAT)
        self.assertTrue(result["origin_shift_one_pixel"]["detected"])
        self.assertGreater(
            result["origin_shift_one_pixel"]["wrong_declared_rmse"],
            result["origin_shift_one_pixel"]["correct_effective_rmse"] * 1.5,
        )
        green = result["green_black_level_changed"]
        self.assertTrue(green["detected"])
        self.assertAlmostEqual(
            green["measured_bias"]["per_site_bias_codes"][1], 64.0, delta=2.0
        )
        self.assertGreater(green["green_imbalance"], 0.01)
        self.assertGreater(green["midgray_rmse"], green["baseline_midgray_rmse"])
        clip = result["short_single_channel_clip"]
        self.assertGreater(clip["clipped_site_pixels"], 0)
        self.assertGreater(clip["naive_mask_contaminated_pixels"], 0)
        self.assertEqual(clip["score_mask_contaminated_pixels"], 0)
        self.assertGreater(clip["support_excluded_pixels"], clip["clipped_site_pixels"])
        occlusion = result["occlusion_support"]
        self.assertGreater(occlusion["occlusion_pixels"], 0)
        self.assertGreater(occlusion["naive_mask_ring_pixels"], 0)
        self.assertEqual(occlusion["score_mask_ring_pixels"], 0)
        self.assertIsNotNone(occlusion["ring_long_short_mismatch"])
        long_signal = result["long_no_signal"]
        self.assertGreater(long_signal["no_signal_pixels"], 0)
        self.assertGreater(long_signal["artifact_only_pixels"], 0)
        self.assertTrue(long_signal["artifact_check"]["finite"])
        self.assertFalse(long_signal["injected_nonfinite_check"]["finite"])
        self.assertTrue(long_signal["zero_denominator_rejected"])
        baseline = result["baseline"]
        self.assertEqual(baseline["aa_same_seed_max_abs_code_diff"], 0.0)
        self.assertGreater(baseline["aa_other_seed_mean_abs_code_diff"], 0.0)
        self.assertTrue(np.isfinite(baseline["weighted_common_error"]))
        counts = result["mask_counts"]
        self.assertGreater(counts["geometric_valid"], 0)
        self.assertGreater(counts["positive_weight_valid"], 0)
        self.assertLessEqual(counts["positive_weight_valid"], counts["geometric_valid"])
        self.assertEqual(
            counts["zero_weight_geometric"],
            counts["geometric_valid"] - counts["positive_weight_valid"],
        )
        self.assertEqual(baseline["valid_pixels"], counts["positive_weight_valid"])
        self.assertIn("per-slot", result["normalization_note"])

    def test_secondary_drift_probes(self):
        result = cp.secondary_drift_probe()
        motion = result["motion_occlusion"]
        self.assertTrue(motion["detected"])
        self.assertGreater(motion["naive_contaminated_pixels"], 0)
        self.assertEqual(motion["score_contaminated_pixels"], 0)
        illumination = result["illumination_drift"]
        self.assertTrue(illumination["detected"])
        self.assertAlmostEqual(illumination["midgray_measured_ratio"], 2.2, delta=0.05)
        geometry = result["geometric_error"]
        self.assertTrue(geometry["detected"])
        self.assertGreater(
            geometry["shifted_long_short_mismatch"],
            geometry["clean_long_short_mismatch"] * 1.5,
        )

    def test_weighted_error_guards(self):
        recon = np.ones((4, 4, 3))
        reference = np.ones((4, 4, 3))
        mask = np.ones((4, 4), dtype=bool)
        weights = np.ones((4, 4))
        out = cp.weighted_error(recon, reference, mask, weights, 0.5)
        self.assertEqual(out["error"], 0.0)
        small = np.ones((1, 1, 3))
        small_mask = np.ones((1, 1), dtype=bool)
        small_weights = np.ones((1, 1))
        for threshold in (2.9, 3.0):
            value = cp.weighted_error(
                2 * small, small, small_mask, small_weights, threshold
            )
            self.assertEqual(value["denominator"], 3.0)
            self.assertEqual(value["error"], 1.0)
        with self.assertRaises(ValueError):
            cp.weighted_error(2 * small, small, small_mask, small_weights, 3.1)
        for dtype in (np.uint16, np.float32, np.float64):
            value = cp.weighted_error(
                np.zeros_like(small, dtype=dtype),
                small.astype(dtype),
                small_mask,
                small_weights,
                1.0,
            )
            self.assertEqual(value["error"], 1.0)
        with np.errstate(all="ignore"), self.assertRaises(ValueError):
            cp.weighted_error(small * 1e308, small, small_mask, small_weights, 1.0)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, weights, 100.0)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, weights, float("nan"))
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, weights, -1.0)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, weights, 0.0)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, np.zeros((4, 4)), 0.5)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, np.full((4, 4), np.nan), 0.5)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, np.full((4, 4), -1.0), 0.5)
        bad = recon.copy()
        bad[0, 0, 0] = np.nan
        with self.assertRaises(ValueError):
            cp.weighted_error(bad, reference, mask, weights, 0.5)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, np.ones((3, 3)), 0.5)
        with self.assertRaises(ValueError):
            cp.weighted_error(
                recon, reference, np.ones((4, 4), dtype=int), weights, 0.5
            )
        with self.assertRaises(ValueError):
            cp.weighted_error(
                recon, reference, np.zeros((4, 4), dtype=bool), weights, 0.5
            )
        # Reviewer counterexample: reference all 1, trial 2 then 1, weights [-1, 2].
        ref2 = np.ones((2, 1, 3))
        trial2 = ref2.copy()
        trial2[0] = 2.0
        weights2 = np.array([[-1.0], [2.0]])
        with self.assertRaises(ValueError):
            cp.weighted_error(trial2, ref2, np.ones((2, 1), dtype=bool), weights2, 0.5)


if __name__ == "__main__":
    unittest.main()
