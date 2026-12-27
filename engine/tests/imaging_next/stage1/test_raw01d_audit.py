"""R3 RAW01D budget/threshold/path audit tests; synthetic receipts only."""

import sys
import unittest
from pathlib import Path

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import raw01d_audit as ra


class Raw01dAudit(unittest.TestCase):
    def test_budget_arithmetic(self):
        claims = ra.budget_claims()
        caps = claims["caps"]
        self.assertEqual(caps["host_cap_mib"], "3477.24")
        self.assertEqual(caps["desktop_cap_mib"], "4050.40")
        self.assertEqual(caps["conservative_integer"]["host_cap_mib"], 3476)
        self.assertEqual(caps["conservative_integer"]["desktop_cap_mib"], 4049)
        for item in claims["original_estimates"].values():
            self.assertFalse(item["admission"]["admitted"])
        self.assertTrue(claims["r_heap_caps"]["host"]["arithmetic_admitted"])
        self.assertTrue(claims["r_heap_caps"]["desktop"]["arithmetic_admitted"])
        for item in claims["r_heap_caps"].values():
            self.assertFalse(item["current_batch_permitted"])
        self.assertTrue(claims["wrong_margin_formula"]["would_admit_desktop_pv1"])
        self.assertTrue(claims["boundaries"]["host_3477_24"])
        self.assertFalse(claims["boundaries"]["host_3477_25"])
        self.assertTrue(claims["boundaries"]["desktop_4050_40"])
        self.assertFalse(claims["boundaries"]["desktop_4050_41"])
        self.assertTrue(claims["boundaries"]["conservative_host_3476"])
        self.assertFalse(claims["boundaries"]["conservative_host_3476_01"])
        self.assertTrue(claims["drain_boundaries"]["plus_128"]["accepted"])
        self.assertFalse(claims["drain_boundaries"]["plus_129"]["accepted"])

    def test_thresholds_and_proofing_quantization(self):
        controls = ra.threshold_controls()
        self.assertFalse(controls["threshold_16"]["513"])
        self.assertTrue(controls["threshold_16"]["514"])
        self.assertFalse(controls["threshold_8"]["1"])
        self.assertTrue(controls["threshold_8"]["2"])
        self.assertEqual(
            controls["proofing_quantize"],
            {
                "0": 0,
                "128": 0,
                "129": 1,
                "385": 1,
                "386": 2,
                "65535": 255,
            },
        )
        with self.assertRaises(ValueError):
            ra.over_line(12, 1)
        with self.assertRaises(ValueError):
            ra.proofing_quantize(65536)
        self.assertEqual(
            ra.compare_pixels([513, 514], [0, 0], mode="16bit")["over_line"], 1
        )
        self.assertEqual(
            ra.compare_pixels(
                [128, 129, 385, 386], [0, 1, 1, 2], mode="proofing8_quantized"
            )["over_line"],
            0,
        )
        self.assertEqual(
            ra.compare_pixels(
                [128, 129, 385, 386], [0, 3, 1, 2], mode="proofing8_quantized"
            )["over_line"],
            1,
        )
        with self.assertRaises(ValueError):
            ra.compare_pixels([1], [1], mode="other")

    def test_path_validation_and_version_controls(self):
        self.assertTrue(ra.validate_path(ra.base_record())["valid"])
        historical = ra.base_record(baseline_commit=ra.RAW01D_BASELINE)
        self.assertTrue(ra.validate_path(historical, historical_only=True)["valid"])
        self.assertIn(
            "historical_receipt_not_current_permission",
            ra.validate_path(historical)["reasons"],
        )
        expected = {
            "pv1_declared_rcd": "pv_demosaic_mismatch",
            "pv2_declared_malvar": "pv_demosaic_mismatch",
            "half_frame": "not_full_frame",
            "fit_frame": "not_full_frame",
            "raw_mode_headroom": "raw_mode_path_mismatch",
            "lens_on": "lens_path_mismatch",
            "profile_on": "profile_path_mismatch",
            "camera_ssf_auto": "camera_ssf_path_mismatch",
            "wrong_stock": "recipe_mismatch",
            "wrong_seed": "recipe_mismatch",
            "grain_on": "recipe_mismatch",
            "output_p3": "output_mismatch",
            "native_wrong": "native_size_mismatch",
            "baseline_main_claimed_current": "version_path_mismatch",
            "historical_receipt_claimed_current": "historical_receipt_not_current_permission",
            "tiff16_claims_8bit": "bit_depth_path_mismatch",
            "preview16_claims_8bit": "bit_depth_path_mismatch",
            "tiff8_claims_16bit": "bit_depth_path_mismatch",
            "missing_session": "session_frame_missing",
            "missing_icc": "icc_mismatch",
            "missing_recipe": "recipe_mismatch",
        }
        cases = ra.path_counterexamples()
        for name, reason in expected.items():
            with self.subTest(case=name):
                result = ra.validate_path(cases[name])
                self.assertFalse(result["valid"])
                self.assertIn(reason, result["reasons"])

    def test_pair_controls(self):
        base = ra.base_record()
        tiff16 = ra.base_record(export_kind="tiff16", bit_depth=16)
        proofing = ra.base_record(export_kind="proofing8", bit_depth=8)
        valid16 = ra.compare_pair(base, tiff16)
        self.assertTrue(valid16["valid"])
        self.assertEqual(valid16["mode"], "16bit")
        valid_proof = ra.compare_pair(proofing, tiff16)
        self.assertTrue(valid_proof["valid"])
        self.assertEqual(valid_proof["mode"], "proofing8_quantized")
        self.assertEqual(valid_proof["u16_side"], "right")
        for name, pair in ra.pair_counterexamples().items():
            with self.subTest(case=name):
                result = ra.compare_pair(*pair)
                self.assertFalse(result["valid"])
                self.assertTrue(result["reasons"])

    def test_admission_separates_heap_and_permission(self):
        original = ra.admit_record(
            ra.base_record(heap="original", increment_mib=3900), "host"
        )
        self.assertFalse(original["valid"])
        self.assertFalse(original["decision"]["admitted"])
        self.assertFalse(original["current_batch_permitted"])
        self.assertIn("original_increment_over_cap", original["reasons"])
        rheap = ra.admit_record(
            ra.base_record(
                heap="r_heap",
                increment_mib=2560,
                baseline_commit=ra.RAW01D_BASELINE,
                historical_only=True,
            ),
            "host",
        )
        self.assertTrue(rheap["decision"]["admitted"])
        self.assertFalse(rheap["current_batch_permitted"])
        self.assertIn("rheap_historical_arithmetic_only", rheap["reasons"])
        self.assertNotIn("version_path_mismatch", rheap["reasons"])
        swapped = ra.admit_record(
            ra.base_record(heap="original", increment_mib=2560), "host"
        )
        self.assertFalse(swapped["valid"])
        self.assertIn("rheap_numbers_for_original", swapped["reasons"])
        self.assertIn("original_estimate_must_not_admit", swapped["reasons"])
        swapped2 = ra.admit_record(
            ra.base_record(
                heap="r_heap",
                increment_mib=3900,
                baseline_commit=ra.RAW01D_BASELINE,
                historical_only=True,
            ),
            "host",
        )
        self.assertIn("original_numbers_for_rheap", swapped2["reasons"])

    def test_s01_public_summary_and_stop(self):
        summary = ra.s01_public_summary()
        self.assertTrue(summary["pixel_count_matches"])
        self.assertEqual(summary["native_size"], [7028, 4688])
        self.assertTrue(summary["pv1_over_line"])
        self.assertTrue(summary["pv2_zero_diff"])
        self.assertAlmostEqual(summary["pv1_over_fraction"], 10101964 / 32947264)
        self.assertTrue(summary["host_pv1_original"]["mae_recomputed_matches_reported"])
        self.assertAlmostEqual(
            summary["host_pv1_original"]["mae_recomputed_8bit"], 1.315887, places=6
        )
        self.assertTrue(summary["host_pv2_original"]["zero_diff"])
        self.assertTrue(summary["desktop_preview_tiff16"]["same_version_required"])
        self.assertEqual(
            summary["desktop_preview_tiff16"]["proofing_quantization"],
            "(u16 + 128) // 257",
        )
        stop = summary["stop_s02"]
        self.assertTrue(stop["drain_over"])
        self.assertTrue(stop["extra_over"])
        self.assertTrue(stop["batch_sealed"])
        self.assertFalse(stop["resume_allowed"])
        self.assertFalse(summary["heap_separation"]["original_admitted"])
        self.assertFalse(summary["heap_separation"]["r_heap_current_batch_permitted"])


if __name__ == "__main__":
    unittest.main()
