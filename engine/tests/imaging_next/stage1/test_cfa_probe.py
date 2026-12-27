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

    def test_weighted_error_guards(self):
        recon = np.ones((4, 4, 3))
        reference = np.ones((4, 4, 3))
        mask = np.ones((4, 4), dtype=bool)
        weights = np.ones((4, 4))
        out = cp.weighted_error(recon, reference, mask, weights, 0.5)
        self.assertEqual(out["error"], 0.0)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, weights, 100.0)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, np.zeros((4, 4)), 0.5)
        bad = recon.copy()
        bad[0, 0, 0] = np.nan
        with self.assertRaises(ValueError):
            cp.weighted_error(bad, reference, mask, weights, 0.5)
        with self.assertRaises(ValueError):
            cp.weighted_error(recon, reference, mask, np.ones((3, 3)), 0.5)


if __name__ == "__main__":
    unittest.main()
