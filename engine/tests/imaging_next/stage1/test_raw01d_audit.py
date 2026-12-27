"""R3 RAW01D budget/threshold/path/identity audit tests; synthetic receipts only."""

import sys
import unittest
from pathlib import Path

TOOLS = (
    Path(__file__).resolve().parents[4] / "engine" / "tools" / "imaging_next" / "stage1"
)
sys.path.insert(0, str(TOOLS))
import raw01d_audit as ra


class Raw01dAudit(unittest.TestCase):
    def test_budget_arithmetic_and_strict_headroom(self):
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
        bounds = claims["boundaries"]
        self.assertTrue(bounds["continuous_host_3477_23"])
        self.assertFalse(bounds["continuous_host_3477_24"])
        self.assertFalse(bounds["continuous_host_3477_25"])
        self.assertTrue(bounds["continuous_desktop_4050_39"])
        self.assertFalse(bounds["continuous_desktop_4050_40"])
        self.assertFalse(bounds["continuous_desktop_4050_41"])
        self.assertTrue(bounds["strict_host_3475"])
        self.assertFalse(bounds["strict_host_3476"])
        self.assertFalse(bounds["strict_host_3476_01"])
        self.assertTrue(bounds["strict_desktop_4048"])
        self.assertFalse(bounds["strict_desktop_4049"])
        self.assertFalse(bounds["strict_desktop_4049_01"])
        self.assertTrue(claims["drain_boundaries"]["plus_128"]["accepted"])
        self.assertFalse(claims["drain_boundaries"]["plus_129"]["accepted"])
        for bad in (-1, "-1", float("-inf"), float("nan"), True):
            with self.subTest(bad=bad):
                self.assertFalse(
                    ra.admit_increment("host", bad, strict_conservative=True)[
                        "admitted"
                    ]
                )

    def test_thresholds_and_proofing_quantization(self):
        controls = ra.threshold_controls()
        self.assertFalse(controls["threshold_16"]["513"])
        self.assertTrue(controls["threshold_16"]["514"])
        self.assertFalse(controls["threshold_8"]["1"])
        self.assertTrue(controls["threshold_8"]["2"])
        self.assertEqual(
            controls["proofing_quantize"],
            {"0": 0, "128": 0, "129": 1, "385": 1, "386": 2, "65535": 255},
        )
        with self.assertRaises(ValueError):
            ra.over_line(12, 1)
        with self.assertRaises(ValueError):
            ra.over_line(16, float("nan"))
        with self.assertRaises(ValueError):
            ra.proofing_quantize(65536)
        with self.assertRaises(ValueError):
            ra.proofing_quantize(True)

    def test_pair_direction_and_sample_validation(self):
        tiff16 = ra.base_record(
            export_kind="tiff16", bit_depth=16, tiff_compression="uncompressed"
        )
        preview = ra.base_record()
        proofing = ra.base_record(export_kind="proofing8", bit_depth=8)
        p16 = ra.compare_pair(preview, tiff16)
        self.assertTrue(p16["valid"])
        self.assertEqual(p16["mode"], "16bit")
        self.assertEqual(
            ra.compare_pixels([513], [0], pair=p16)["over_line_samples"], 0
        )
        self.assertEqual(
            ra.compare_pixels([514], [0], pair=p16)["over_line_samples"], 1
        )
        same = ra.compare_pair(tiff16, tiff16)
        self.assertTrue(same["valid"])
        self.assertEqual(same["mode"], "16bit_same")
        self.assertEqual(
            ra.compare_pixels([514], [0], pair=same)["over_line_samples"], 1
        )
        forward = ra.compare_pair(proofing, tiff16)
        self.assertTrue(forward["valid"])
        self.assertEqual(forward["mode"], "proofing8_quantized")
        self.assertEqual(forward["u16_side"], "right")
        self.assertEqual(
            (forward["left_bit_depth"], forward["right_bit_depth"]), (8, 16)
        )
        self.assertEqual(ra.compare_pixels([255], [65535], pair=forward)["max_abs"], 0)
        reverse = ra.compare_pair(tiff16, proofing)
        self.assertTrue(reverse["valid"])
        self.assertEqual(reverse["u16_side"], "left")
        self.assertEqual(
            (reverse["left_bit_depth"], reverse["right_bit_depth"]), (16, 8)
        )
        self.assertEqual(ra.compare_pixels([65535], [255], pair=reverse)["max_abs"], 0)
        self.assertEqual(
            ra.compare_pixels([0, 1, 1, 2], [128, 129, 385, 386], pair=forward)[
                "over_line_samples"
            ],
            0,
        )
        self.assertEqual(
            ra.compare_pixels([0, 1, 1, 0], [128, 129, 385, 386], pair=forward)[
                "over_line_samples"
            ],
            1,
        )
        v16 = list(range(65536))
        v8 = [(n + 128) // 257 for n in v16]
        for pair, left, right in (
            (forward, v8, v16),
            (reverse, v16, v8),
        ):
            got = ra.compare_pixels(left, right, pair=pair)
            self.assertEqual(got["max_abs"], 0)
            self.assertEqual(got["over_line_samples"], 0)
            self.assertEqual(got["total_samples"], 65536)
        for bad in ([-1], [256], [2.5], [float("nan")], [True], []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ra.compare_pixels(bad, [0] * len(bad), pair=forward)
        with self.assertRaises(ValueError):
            ra.compare_pixels([1], [1, 2], pair=forward)
        with self.assertRaises(ValueError):
            ra.compare_pixels([1], [1], pair={"valid": False})
        with self.assertRaises(ValueError):
            ra.compare_pixels([1], [1], pair={"valid": True, "mode": "other"})
        for corrupt in (
            {**forward, "u16_side": "left"},
            {**forward, "mode": "16bit_same"},
            {**reverse, "u16_side": "right"},
            {**reverse, "mode": "16bit_same"},
            {**p16, "u16_side": "left"},
            {**p16, "mode": "proofing8_quantized"},
        ):
            with self.subTest(corrupt=corrupt), self.assertRaises(ValueError):
                ra.compare_pixels([1], [1], pair=corrupt)

    def test_path_validation_and_version_identity_controls(self):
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
            "pv_bool_true": "pv_invalid",
            "half_frame": "not_full_frame",
            "fit_frame": "not_full_frame",
            "raw_mode_headroom": "raw_mode_path_mismatch",
            "lens_on": "lens_path_mismatch",
            "profile_on": "profile_path_mismatch",
            "camera_ssf_auto": "camera_ssf_path_mismatch",
            "wrong_stock": "recipe_mismatch",
            "wrong_seed": "recipe_mismatch",
            "seed_bool": "recipe_mismatch",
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
            "missing_source": "source_identity_mismatch",
            "missing_source_sha": "source_identity_mismatch",
            "generation_zero": "generation_mismatch",
            "orientation_invalid": "orientation_mismatch",
            "tiff_compressed": "tiff_compression_mismatch",
            "tiff_compression_missing": "tiff_compression_mismatch",
            "partial_file": "partial_file_not_allowed",
        }
        cases = ra.path_counterexamples()
        self.assertEqual(
            set(cases),
            set(expected)
            | {
                "original_claims_rheap_numbers",
                "rheap_claims_original",
            },
        )
        for name, reason in expected.items():
            with self.subTest(case=name):
                result = ra.validate_path(cases[name])
                self.assertFalse(result["valid"])
                self.assertIn(reason, result["reasons"])
        for name in ("original_claims_rheap_numbers", "rheap_claims_original"):
            with self.subTest(case=name):
                result = ra.validate_path(cases[name])
                self.assertFalse(result["valid"])
                self.assertIn(
                    "rheap_numbers_for_original"
                    if name == "original_claims_rheap_numbers"
                    else "original_numbers_for_rheap",
                    result["reasons"],
                )

    def test_pair_controls(self):
        base = ra.base_record()
        tiff16 = ra.base_record(
            export_kind="tiff16", bit_depth=16, tiff_compression="uncompressed"
        )
        proofing = ra.base_record(export_kind="proofing8", bit_depth=8)
        self.assertTrue(ra.compare_pair(base, tiff16)["valid"])
        self.assertTrue(ra.compare_pair(proofing, tiff16)["valid"])
        self.assertTrue(ra.compare_pair(tiff16, proofing)["valid"])
        self.assertTrue(ra.compare_pair(tiff16, tiff16)["valid"])
        for name, pair in ra.pair_counterexamples().items():
            with self.subTest(case=name):
                result = ra.compare_pair(*pair)
                self.assertFalse(result["valid"])
                self.assertTrue(result["reasons"])

    def test_admission_separates_heap_missing_and_strict_headroom(self):
        missing = ra.admit_record(ra.base_record(), "host")
        self.assertFalse(missing["valid"])
        self.assertEqual(missing["reasons"], ("increment_missing",))
        self.assertIsNone(missing["decision"])
        self.assertFalse(missing["current_batch_permitted"])
        for bad in (-1, "-1", float("-inf"), float("nan"), True):
            record = ra.base_record(increment_mib=bad)
            with self.subTest(bad=bad):
                result = ra.admit_record(record, "host")
                self.assertFalse(result["valid"])
                self.assertIn("increment_invalid", result["reasons"])
        original = ra.admit_record(
            ra.base_record(heap="original", increment_mib=3900), "host"
        )
        self.assertFalse(original["valid"])
        self.assertFalse(original["decision"]["admitted"])
        self.assertFalse(original["current_batch_permitted"])
        self.assertIn("original_increment_over_cap", original["reasons"])
        no_headroom = ra.admit_record(
            ra.base_record(
                heap="r_heap",
                increment_mib=3476,
                baseline_commit=ra.RAW01D_BASELINE,
                historical_only=True,
            ),
            "host",
        )
        self.assertFalse(no_headroom["decision"]["admitted"])
        self.assertEqual(no_headroom["decision"]["reason"], "budget_no_headroom")
        self.assertFalse(no_headroom["valid"])
        accepted = ra.admit_record(
            ra.base_record(
                heap="r_heap",
                increment_mib=3475,
                baseline_commit=ra.RAW01D_BASELINE,
                historical_only=True,
            ),
            "host",
        )
        self.assertTrue(accepted["decision"]["admitted"])
        self.assertFalse(accepted["current_batch_permitted"])
        self.assertIn("rheap_historical_arithmetic_only", accepted["reasons"])
        self.assertNotIn("version_path_mismatch", accepted["reasons"])
        desktop_no = ra.admit_record(
            ra.base_record(
                heap="r_heap",
                increment_mib=4049,
                baseline_commit=ra.RAW01D_BASELINE,
                historical_only=True,
            ),
            "desktop",
        )
        self.assertFalse(desktop_no["decision"]["admitted"])
        desktop_ok = ra.admit_record(
            ra.base_record(
                heap="r_heap",
                increment_mib=4048,
                baseline_commit=ra.RAW01D_BASELINE,
                historical_only=True,
            ),
            "desktop",
        )
        self.assertTrue(desktop_ok["decision"]["admitted"])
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

    def test_s01_public_summary_and_split_stops(self):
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
        self.assertEqual(
            summary["host_pv1_original"]["recovery_preview_vs_tiff16_l1"],
            33426597952,
        )
        self.assertEqual(
            summary["host_pv1_original"]["recovery_preview_vs_tiff16_over_line_pixels"],
            10101964,
        )
        self.assertTrue(summary["host_pv2_original"]["zero_diff"])
        stop = summary["stop_s02"]
        self.assertTrue(stop["drain_over"])
        self.assertTrue(stop["batch_sealed"])
        self.assertFalse(stop["resume_allowed"])
        extra = summary["stop_s01_pv2_extra"]
        self.assertTrue(extra["extra_over"])
        self.assertTrue(extra["batch_sealed"])
        self.assertFalse(extra["resume_allowed"])
        self.assertNotIn("extra_aggregate_mib", stop)
        self.assertFalse(summary["heap_separation"]["original_admitted"])
        self.assertFalse(summary["heap_separation"]["r_heap_current_batch_permitted"])


if __name__ == "__main__":
    unittest.main()
