"""Synthetic in-memory self-tests for RAW01C RGB16 attribution tooling."""

import copy
import unittest
from unittest.mock import patch

import attribute as att
import numpy as np


def make_base(height=6, width=8):
    yy, xx = np.mgrid[0:height, 0:width]
    out = np.empty((height, width, 3), dtype=np.uint16)
    out[..., 0] = (100 + xx * 17 + yy * 31) % 20000
    out[..., 1] = (200 + xx * 23 + yy * 13) % 20000
    out[..., 2] = (300 + xx * 11 + yy * 29) % 20000
    return out


def add_offset(base, offsets):
    out = base.copy()
    for channel, delta in enumerate(offsets):
        out[..., channel] = out[..., channel] + np.uint16(delta)
    return out


def make_record(
    pixels,
    *,
    input_id="SYN-01",
    frame="F01",
    native=(0, 0),
    native_size=None,
    pv=1,
    surface="preview",
    transform="display",
    gamut="off",
    lightness=False,
    cache="cold",
    output=None,
):
    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    if native_size is None:
        native_size = (width, height)
    if output is None:
        output = {"color": "sRGB", "bit_depth": 16}
    return {
        "pixels": pixels,
        "native": native,
        "native_size": native_size,
        "input_id": input_id,
        "frame": frame,
        "pv": pv,
        "surface": surface,
        "transform": transform,
        "gamut_compress": gamut,
        "lightness_compression_active": lightness,
        "cache_state": cache,
        "output": output,
    }


def frozen_records(base):
    return {
        "pv1_preview_off": make_record(base.copy()),
        "pv1_export_on": make_record(
            add_offset(base, (12, 12, 12)),
            surface="export",
            transform="output",
            gamut="on",
        ),
        "pv1_export_off": make_record(
            add_offset(base, (2, 2, 2)),
            surface="export",
            transform="display",
            gamut="off",
        ),
        "pv1_preview_on": make_record(
            add_offset(base, (4, 4, 4)),
            transform="output",
            gamut="on",
        ),
        "aa_warm": make_record(base.copy(), cache="warm"),
        "aa_cold": make_record(base.copy(), cache="cold"),
        "pv2_preview": make_record(
            add_offset(base, (6, 6, 6)),
            pv=2,
            transform="output",
            gamut="on",
            lightness=True,
        ),
        "pv2_export": make_record(
            add_offset(base, (6, 6, 6)),
            pv=2,
            surface="export",
            transform="output",
            gamut="on",
            lightness=True,
        ),
    }


def declaration_of(record):
    return {
        "pv": record["pv"],
        "surface": record["surface"],
        "transform": record["transform"],
        "gamut_compress": record["gamut_compress"],
        "lightness_compression_active": record["lightness_compression_active"],
        "cache_state": record["cache_state"],
        "output": record["output"],
    }


class AttributeTests(unittest.TestCase):
    def assert_result(self, result, status=None):
        self.assertEqual(
            set(result),
            {"status", "reasons", "declarations", "comparisons", "summary"},
        )
        if status is not None:
            self.assertEqual(result["status"], status)
        self.assertIsInstance(result["reasons"], tuple)
        self.assertEqual(
            result["reasons"], tuple(sorted(set(result["reasons"])))
        )
        self.assertTrue(set(result["reasons"]) <= set(att.REASON_CODES))
        return result

    def test_frozen_plan_constants_and_reason_codes(self):
        self.assertEqual(len(att.REASON_CODES), len(set(att.REASON_CODES)))
        plan = att.FROZEN_PLAN
        self.assertEqual(set(plan), {"arms", "pairs"})
        expected_pairs = {
            "pv1_off_on": ("baseline", "pv1_preview_off", "pv1_export_on"),
            "pv1_off_off": (
                "counterfactual", "pv1_preview_off", "pv1_export_off"
            ),
            "pv1_on_on": ("counterfactual", "pv1_preview_on", "pv1_export_on"),
            "pv1_on_off": (
                "counterfactual", "pv1_preview_on", "pv1_export_off"
            ),
            "warm_cold_aa": ("aa", "aa_warm", "aa_cold"),
            "pv2_reference": ("reference", "pv2_preview", "pv2_export"),
        }
        self.assertEqual(set(plan["pairs"]), set(expected_pairs))
        for pair_id, (role, left, right) in expected_pairs.items():
            self.assertEqual(
                plan["pairs"][pair_id],
                {"left": left, "right": right, "role": role},
            )
        for arm_id in (
            "pv1_preview_off",
            "pv1_export_on",
            "pv1_export_off",
            "pv1_preview_on",
            "aa_warm",
            "aa_cold",
        ):
            arm = plan["arms"][arm_id]
            self.assertEqual(arm["pv"], 1)
            self.assertIs(arm["lightness_compression_active"], False)
            self.assertEqual(arm["output"], {"color": "sRGB", "bit_depth": 16})
        for arm_id in ("pv2_preview", "pv2_export"):
            arm = plan["arms"][arm_id]
            self.assertEqual(arm["pv"], 2)
            self.assertEqual(arm["transform"], "output")
            self.assertEqual(arm["gamut_compress"], "on")
            self.assertIs(arm["lightness_compression_active"], True)
        self.assertEqual(plan["arms"]["aa_warm"]["cache_state"], "warm")
        self.assertEqual(plan["arms"]["aa_cold"]["cache_state"], "cold")
        self.assertEqual(
            plan["arms"]["pv1_export_off"],
            {
                "pv": 1,
                "surface": "export",
                "transform": "display",
                "gamut_compress": "off",
                "lightness_compression_active": False,
                "cache_state": "cold",
                "output": {"color": "sRGB", "bit_depth": 16},
            },
        )
        self.assertEqual(plan["arms"]["pv1_preview_off"]["transform"], "display")
        self.assertEqual(plan["arms"]["pv1_export_on"]["transform"], "output")
        self.assertEqual(plan["arms"]["pv1_preview_on"]["transform"], "output")
        for reason in (
            "output_mismatch",
            "aa_nonzero",
            "baseline_zero",
            "plan_constraint",
            "invalid_pixels",
            "invalid_dtype",
        ):
            self.assertIn(reason, att.REASON_CODES)

    def test_roi_abs_diff_exact_and_different_origins(self):
        left = make_base(5, 7)
        right = add_offset(left, (3, 0, 7))
        right[2, 3, 1] = np.uint16(int(right[2, 3, 1]) + 5)
        left_rec = make_record(left)
        right_rec = make_record(right)
        roi = (1, 1, 4, 3)
        result = att.roi_abs_diff(left_rec, right_rec, roi)
        expected = np.abs(
            left[1:4, 1:5, :].astype(np.int64)
            - right[1:4, 1:5, :].astype(np.int64)
        ).astype(np.uint16)
        self.assertEqual(
            set(result),
            {
                "crops", "diff", "diff_sum", "changed_pixels",
                "total_pixels", "max_abs", "mean_abs",
            },
        )
        self.assertEqual(result["diff"].dtype, np.uint16)
        self.assertTrue(np.array_equal(result["diff"], expected))
        self.assertEqual(result["total_pixels"], 12)
        self.assertEqual(result["diff_sum"], int(expected.astype(np.int64).sum()))
        self.assertEqual(
            result["changed_pixels"],
            int(np.count_nonzero(np.any(expected != 0, axis=2))),
        )
        self.assertEqual(result["max_abs"], int(expected.max()))
        self.assertAlmostEqual(
            result["mean_abs"], result["diff_sum"] / (12 * 3)
        )
        self.assertEqual(
            result["crops"],
            {
                "left": {"native": roi, "rows": (1, 4), "cols": (1, 5)},
                "right": {"native": roi, "rows": (1, 4), "cols": (1, 5)},
            },
        )

        full = make_base(6, 7)
        left_rec = make_record(
            full, native=(0, 0), native_size=(7, 6)
        )
        right_rec = make_record(
            add_offset(full, (2, 2, 2))[2:6, 1:7],
            native=(1, 2),
            native_size=(7, 6),
        )
        roi = (2, 3, 4, 2)
        result = att.roi_abs_diff(left_rec, right_rec, roi)
        self.assertEqual(
            result["crops"]["left"],
            {"native": roi, "rows": (3, 5), "cols": (2, 6)},
        )
        self.assertEqual(
            result["crops"]["right"],
            {"native": roi, "rows": (1, 3), "cols": (1, 5)},
        )
        self.assertEqual(result["diff_sum"], 2 * 4 * 2 * 3)
        self.assertEqual(result["max_abs"], 2)

        for chunk_rows in (1, 2, None):
            chunked = att.roi_abs_diff(
                left_rec, right_rec, roi, chunk_rows=chunk_rows
            )
            self.assertEqual(chunked["diff_sum"], result["diff_sum"])
            self.assertTrue(np.array_equal(chunked["diff"], result["diff"]))
        with self.assertRaises(ValueError) as ctx:
            att.roi_abs_diff(left_rec, right_rec, roi, chunk_rows=0)
        self.assertEqual(str(ctx.exception), "invalid_chunk_rows")
        with self.assertRaises(ValueError) as ctx:
            att.roi_abs_diff(left_rec, right_rec, (0, 0, 1, 1))
        self.assertEqual(str(ctx.exception), "roi_out_of_bounds")
        with self.assertRaises(ValueError) as ctx:
            att.roi_abs_diff({"pixels": left}, right_rec, roi)
        self.assertEqual(str(ctx.exception), "invalid_record")
        masked = np.ma.array(left, mask=False)
        with self.assertRaises(ValueError) as ctx:
            att.roi_abs_diff(make_record(masked), right_rec, roi)
        self.assertEqual(str(ctx.exception), "invalid_pixels")
        with self.assertRaises(ValueError) as ctx:
            att.roi_abs_diff(
                make_record(left.astype(np.uint8)), right_rec, roi
            )
        self.assertEqual(str(ctx.exception), "invalid_dtype")
        with self.assertRaises(ValueError) as ctx:
            att.roi_abs_diff(
                make_record(left), make_record(right, native_size=(8, 5)), roi
            )
        self.assertEqual(str(ctx.exception), "native_size_mismatch")

    def test_frozen_valid_attribution_example(self):
        base = make_base(6, 8)
        records = frozen_records(base)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, (0, 0, 8, 6)), "pass"
        )
        self.assertEqual(result["reasons"], ())
        for arm_id in att.FROZEN_PLAN["arms"]:
            self.assertEqual(
                result["declarations"][arm_id],
                {"status": "pass", "reasons": ()},
            )
        n_samples = 6 * 8 * 3
        comparisons = result["comparisons"]
        expected_diffs = {
            "pv1_off_on": (12, 6 * 8),
            "pv1_off_off": (2, 6 * 8),
            "pv1_on_on": (8, 6 * 8),
            "pv1_on_off": (2, 6 * 8),
            "warm_cold_aa": (0, 0),
            "pv2_reference": (0, 0),
        }
        for pair_id, (delta, changed) in expected_diffs.items():
            entry = comparisons[pair_id]
            self.assertEqual(entry["diff_sum"], delta * n_samples)
            self.assertEqual(entry["changed_pixels"], changed)
            self.assertEqual(entry["total_pixels"], 6 * 8)
            self.assertEqual(entry["max_abs"], delta)
            self.assertEqual(entry["mean_abs"], delta)
            self.assertEqual(entry["dtype"], "uint16")
        baseline_sum = 12 * n_samples
        ratios = {
            "pv1_off_off": (10 / 12, 2 / 12, 2),
            "pv1_on_on": (4 / 12, 8 / 12, 8),
            "pv1_on_off": (10 / 12, 2 / 12, 2),
        }
        for pair_id, (eliminated, residual_ratio, residual_max) in ratios.items():
            entry = comparisons[pair_id]
            self.assertAlmostEqual(entry["eliminated_ratio"], eliminated)
            self.assertAlmostEqual(entry["residual_ratio"], residual_ratio)
            self.assertEqual(
                entry["residual_sum"], residual_max * n_samples
            )
            self.assertEqual(entry["residual_changed_pixels"], 6 * 8)
            self.assertEqual(entry["residual_max_abs"], residual_max)
        self.assertEqual(
            result["summary"],
            {
                "baseline_pair": "pv1_off_on",
                "baseline_diff_sum": baseline_sum,
                "aa_diff_sum": 0,
                "aa_zero": True,
                "pv2_reference_diff_sum": 0,
            },
        )

    def test_handoff_full_frame_chunked_example(self):
        height, width = 240, 320
        base = make_base(height, width)
        records = frozen_records(base)
        roi = (0, 0, width, height)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "pass"
        )
        n_samples = height * width * 3
        self.assertGreater(n_samples, 200000)
        self.assertEqual(
            result["comparisons"]["pv1_off_on"]["diff_sum"], 12 * n_samples
        )
        self.assertEqual(
            result["comparisons"]["pv1_off_off"]["diff_sum"], 2 * n_samples
        )
        self.assertAlmostEqual(
            result["comparisons"]["pv1_off_off"]["eliminated_ratio"], 5 / 6
        )
        self.assertEqual(result["summary"]["aa_diff_sum"], 0)
        self.assertEqual(result["summary"]["pv2_reference_diff_sum"], 0)
        chunked = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi, chunk_rows=17), "pass"
        )
        self.assertEqual(chunked["comparisons"], result["comparisons"])
        self.assertEqual(chunked["summary"], result["summary"])
        sub = att.roi_abs_diff(
            records["pv1_preview_off"], records["pv1_export_on"], roi,
            chunk_rows=17,
        )
        self.assertEqual(sub["diff_sum"], 12 * n_samples)
        self.assertEqual(sub["diff"].shape, (height, width, 3))
        self.assertEqual(sub["diff"].dtype, np.uint16)

    def test_design_handoff_example_runs(self):
        base = (
            (np.arange(240 * 320 * 3, dtype=np.int64) % 20000)
            .astype(np.uint16)
            .reshape(240, 320, 3)
        )
        records = {
            arm_id: {
                "pixels": base.copy(),
                "native": (0, 0),
                "native_size": (320, 240),
                "input_id": "SYN-01",
                "frame": "F01",
                **att.FROZEN_PLAN["arms"][arm_id],
            }
            for arm_id in att.FROZEN_PLAN["arms"]
        }
        records["pv1_export_on"]["pixels"] = base + np.uint16(12)
        records["pv1_preview_on"]["pixels"] = base + np.uint16(4)
        records["pv1_export_off"]["pixels"] = base + np.uint16(2)
        result = att.attribute(records, att.FROZEN_PLAN, (0, 0, 320, 240))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reasons"], ())
        self.assertEqual(
            result["comparisons"]["pv1_off_on"]["diff_sum"], 2_764_800
        )
        self.assertEqual(
            result["comparisons"]["pv1_off_off"]["diff_sum"], 460_800
        )
        self.assertEqual(
            result["comparisons"]["pv1_off_off"]["eliminated_ratio"], 5 / 6
        )
        self.assertEqual(
            result["comparisons"]["pv1_on_on"]["diff_sum"], 1_843_200
        )
        self.assertEqual(
            result["comparisons"]["pv1_on_on"]["eliminated_ratio"], 1 / 3
        )
        self.assertEqual(
            result["comparisons"]["pv1_on_off"]["diff_sum"], 460_800
        )
        self.assertEqual(
            result["comparisons"]["pv1_on_off"]["eliminated_ratio"], 5 / 6
        )
        self.assertEqual(result["comparisons"]["warm_cold_aa"]["diff_sum"], 0)
        self.assertEqual(
            result["comparisons"]["pv2_reference"]["diff_sum"], 0
        )
        self.assertTrue(result["summary"]["aa_zero"])

    def test_declaration_classification_tristate(self):
        expected = att.FROZEN_PLAN["arms"]["pv1_export_on"]
        observed = copy.deepcopy(expected)
        self.assertEqual(
            att.classify_declaration(expected, observed),
            {"status": "pass", "reasons": ()},
        )
        changes = {
            "pv": 2,
            "surface": "preview",
            "transform": "display",
            "gamut_compress": "off",
            "lightness_compression_active": True,
            "cache_state": "warm",
        }
        for field, value in changes.items():
            bad = copy.deepcopy(observed)
            bad[field] = value
            result = att.classify_declaration(expected, bad)
            self.assertEqual(result["status"], "fail")
            self.assertIn(f"{field}_mismatch", result["reasons"])
        for field, bad_value in (
            ("pv", True), ("surface", "raw"), ("transform", "other"),
            ("gamut_compress", "maybe"), ("lightness_compression_active", 1),
            ("cache_state", "hot"),
        ):
            bad = copy.deepcopy(observed)
            bad[field] = bad_value
            result = att.classify_declaration(expected, bad)
            self.assertEqual(result["status"], "unknown")
            self.assertIn(f"{field}_observed_unknown", result["reasons"])
        bad_expected = copy.deepcopy(expected)
        bad_expected["transform"] = "other"
        result = att.classify_declaration(bad_expected, observed)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("transform_expected_unknown", result["reasons"])

        bad = copy.deepcopy(observed)
        bad["output"] = {"color": "Display P3", "bit_depth": 16}
        result = att.classify_declaration(expected, bad)
        self.assertEqual(result["status"], "fail")
        self.assertIn("output_mismatch", result["reasons"])
        bad["output"] = {"color": "sRGB", "bit_depth": 8}
        result = att.classify_declaration(expected, bad)
        self.assertEqual(result["status"], "fail")
        self.assertIn("output_mismatch", result["reasons"])
        for bad_output in (
            None, {}, {"color": "sRGB"}, {"color": "sRGB", "bit_depth": 16,
                                          "icc": "sRGB"},
        ):
            bad = copy.deepcopy(observed)
            bad["output"] = bad_output
            result = att.classify_declaration(expected, bad)
            self.assertEqual(result["status"], "unknown")
            self.assertIn("output_observed_unknown", result["reasons"])
        self.assertEqual(
            att.classify_declaration([], observed),
            {"status": "unknown", "reasons": ("expected_invalid",)},
        )
        self.assertEqual(
            att.classify_declaration(expected, None),
            {"status": "unknown", "reasons": ("observed_invalid",)},
        )

    def test_identity_missing_masked_and_bitdepth_rejections(self):
        base = make_base(6, 8)
        roi = (0, 0, 8, 6)

        records = frozen_records(base)
        records["pv1_export_on"]["input_id"] = "SYN-02"
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("input_id_mismatch", result["reasons"])

        records = frozen_records(base)
        records["pv1_export_off"]["frame"] = "F02"
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("frame_mismatch", result["reasons"])

        records = frozen_records(base)
        records["pv1_preview_on"]["native_size"] = (9, 6)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("native_size_mismatch", result["reasons"])

        records = frozen_records(base)
        del records["pv1_export_off"]
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("arm_missing", result["reasons"])
        self.assertEqual(result["comparisons"], {})

        records = frozen_records(base)
        del records["pv1_export_off"]["transform"]
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("missing_measurement", result["reasons"])
        self.assertIn("transform_observed_unknown", result["reasons"])

        records = frozen_records(base)
        del records["pv1_preview_off"]["pixels"]
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("missing_measurement", result["reasons"])

        records = frozen_records(base)
        records["pv1_preview_off"]["pixels"] = np.ma.array(
            base, mask=np.zeros(base.shape, dtype=bool)
        )
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("invalid_pixels", result["reasons"])

        class ArraySubclass(np.ndarray):
            pass

        records = frozen_records(base)
        records["pv1_preview_off"]["pixels"] = base.view(ArraySubclass)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("invalid_pixels", result["reasons"])

        records = frozen_records(base)
        records["pv1_export_on"]["pixels"] = add_offset(
            base, (12, 12, 12)
        ).astype(np.uint8)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("invalid_dtype", result["reasons"])

        records = frozen_records(base)
        records["pv1_export_on"]["output"] = {"color": "sRGB", "bit_depth": 8}
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("output_mismatch", result["reasons"])

        records = frozen_records(base)
        records["pv1_export_on"]["output"] = {
            "color": "Display P3", "bit_depth": 16
        }
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("output_mismatch", result["reasons"])

        records = frozen_records(base)
        del records["pv1_export_on"]["output"]
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("output_observed_unknown", result["reasons"])

        records = frozen_records(base)
        records["pv1_preview_off"]["native"] = (1, 0)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
        )
        self.assertIn("native_out_of_frame", result["reasons"])

        records = frozen_records(base)
        records["pv1_preview_off"]["native"] = (0, 0)
        records["pv1_preview_off"]["native_size"] = (8, 6)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, (0, 0, 9, 6)), "unknown"
        )
        self.assertIn("roi_out_of_bounds", result["reasons"])

        result = self.assert_result(
            att.attribute(frozen_records(base), att.FROZEN_PLAN, (0, 0, 0, 6)),
            "unknown",
        )
        self.assertIn("invalid_roi", result["reasons"])
        result = self.assert_result(
            att.attribute(frozen_records(base), att.FROZEN_PLAN, roi,
                          chunk_rows=0),
            "unknown",
        )
        self.assertIn("invalid_chunk_rows", result["reasons"])

    def test_swap_requires_per_side_match(self):
        base = make_base(6, 8)
        roi = (0, 0, 8, 6)
        records = frozen_records(base)
        records["pv1_preview_off"], records["pv1_export_on"] = (
            records["pv1_export_on"],
            records["pv1_preview_off"],
        )
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        for reason in (
            "surface_mismatch",
            "transform_mismatch",
            "gamut_compress_mismatch",
        ):
            self.assertIn(reason, result["reasons"])

        records = frozen_records(base)
        records["aa_warm"], records["aa_cold"] = (
            records["aa_cold"],
            records["aa_warm"],
        )
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("cache_state_mismatch", result["reasons"])

        records = frozen_records(base)
        records["pv2_preview"], records["pv2_export"] = (
            records["pv2_export"],
            records["pv2_preview"],
        )
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("surface_mismatch", result["reasons"])

        plan = copy.deepcopy(att.FROZEN_PLAN)
        baseline = plan["pairs"]["pv1_off_on"]
        baseline["left"], baseline["right"] = baseline["right"], baseline["left"]
        result = self.assert_result(
            att.attribute(frozen_records(base), plan, roi), "fail"
        )
        self.assertIn("plan_constraint", result["reasons"])

        plan = copy.deepcopy(att.FROZEN_PLAN)
        aa = plan["pairs"]["warm_cold_aa"]
        aa["left"], aa["right"] = aa["right"], aa["left"]
        result = self.assert_result(
            att.attribute(frozen_records(base), plan, roi), "pass"
        )
        self.assertEqual(result["reasons"], ())

    def test_plan_constraints_and_pv2_reference_rules(self):
        base = make_base(6, 8)
        roi = (0, 0, 8, 6)
        mutations = []

        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv2_preview"]["lightness_compression_active"] = False
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv1_preview_off"]["lightness_compression_active"] = True
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv1_preview_on"]["gamut_compress"] = "off"
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv1_export_off"]["transform"] = "output"
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv1_export_off"]["gamut_compress"] = "on"
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv1_preview_off"]["gamut_compress"] = "on"
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv2_export"]["pv"] = 1
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["pairs"]["pv1_on_on"]["left"] = "pv2_preview"
        plan["pairs"]["pv1_on_on"]["right"] = "pv2_export"
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["pairs"]["pv2_reference"]["left"] = "pv1_preview_off"
        mutations.append(plan)
        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv1_preview_off"]["output"] = {
            "color": "Display P3", "bit_depth": 16
        }
        mutations.append(plan)
        for index, bad_plan in enumerate(mutations):
            with self.subTest(index=index):
                result = self.assert_result(
                    att.attribute(frozen_records(base), bad_plan, roi), "fail"
                )
                self.assertIn("plan_constraint", result["reasons"])

        plan = copy.deepcopy(att.FROZEN_PLAN)
        del plan["arms"]["pv1_preview_off"]["surface"]
        result = self.assert_result(
            att.attribute(frozen_records(base), plan, roi), "unknown"
        )
        self.assertIn("surface_expected_unknown", result["reasons"])

        result = self.assert_result(
            att.attribute(frozen_records(base), {"arms": {}}, roi), "unknown"
        )
        self.assertIn("plan_invalid", result["reasons"])

        records = frozen_records(base)
        records["pv2_export"]["pixels"] = add_offset(base, (7, 7, 7))
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "pass"
        )
        self.assertGreater(
            result["comparisons"]["pv2_reference"]["diff_sum"], 0
        )
        self.assertGreater(result["summary"]["pv2_reference_diff_sum"], 0)

    def test_aa_nonzero_rejected_and_baseline_zero_undefined(self):
        base = make_base(6, 8)
        roi = (0, 0, 8, 6)
        records = frozen_records(base)
        cold = records["aa_cold"]["pixels"]
        cold[0, 0, 0] = np.uint16(int(cold[0, 0, 0]) + 1)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("aa_nonzero", result["reasons"])
        self.assertFalse(result["summary"]["aa_zero"])
        self.assertEqual(result["summary"]["aa_diff_sum"], 1)
        self.assertEqual(
            result["comparisons"]["warm_cold_aa"]["diff_sum"], 1
        )

        zero_base = make_base(4, 5)
        zero_records = {}
        for arm_id in att.FROZEN_PLAN["arms"]:
            record = frozen_records(zero_base)[arm_id]
            record["pixels"] = zero_base.copy()
            zero_records[arm_id] = record
        result = self.assert_result(
            att.attribute(zero_records, att.FROZEN_PLAN, (0, 0, 5, 4)),
            "unknown",
        )
        self.assertIn("baseline_zero", result["reasons"])
        self.assertEqual(result["summary"]["baseline_diff_sum"], 0)
        for pair_id in ("pv1_off_off", "pv1_on_on", "pv1_on_off"):
            entry = result["comparisons"][pair_id]
            self.assertIsNone(entry["eliminated_ratio"])
            self.assertIsNone(entry["residual_ratio"])
            self.assertEqual(entry["residual_sum"], 0)

    def test_readonly_strided_builtin_arrays_accepted(self):
        base = make_base(6, 8)
        roi = (0, 0, 8, 6)
        normal = att.attribute(frozen_records(base), att.FROZEN_PLAN, roi)
        records = frozen_records(base)
        for record in records.values():
            array = record["pixels"]
            storage = np.zeros(
                (array.shape[0], array.shape[1] * 2, 3), dtype=np.uint16
            )
            storage[:, ::2, :] = array
            view = storage[:, ::2, :]
            self.assertIs(type(view), np.ndarray)
            self.assertFalse(view.flags.c_contiguous)
            view.setflags(write=False)
            record["pixels"] = view
        result = att.attribute(records, att.FROZEN_PLAN, roi)
        self.assertEqual(result, normal)

    def test_pure_memory_no_file_io_deterministic_no_mutation(self):
        base = make_base(6, 8)
        records = frozen_records(base)
        records_before = {
            arm_id: {
                key: value.copy() if key == "pixels" else copy.deepcopy(value)
                for key, value in record.items()
            }
            for arm_id, record in records.items()
        }
        with patch("builtins.open", side_effect=AssertionError("file I/O")):
            first = att.attribute(records, att.FROZEN_PLAN, (0, 0, 8, 6))
            second = att.attribute(records, att.FROZEN_PLAN, (0, 0, 8, 6))
            left = att.roi_abs_diff(
                records["pv1_preview_off"], records["pv1_export_on"],
                (0, 0, 8, 6),
            )
            right = att.roi_abs_diff(
                records["pv1_preview_off"], records["pv1_export_on"],
                (0, 0, 8, 6),
            )
        self.assertEqual(first, second)
        self.assertEqual(left["diff_sum"], right["diff_sum"])
        self.assertTrue(np.array_equal(left["diff"], right["diff"]))
        for arm_id, before in records_before.items():
            after = records[arm_id]
            self.assertTrue(np.array_equal(after["pixels"], before["pixels"]))
            self.assertEqual(
                {k: v for k, v in after.items() if k != "pixels"},
                {k: v for k, v in before.items() if k != "pixels"},
            )
        for forbidden in ("os", "pathlib", "socket", "subprocess", "open"):
            self.assertNotIn(forbidden, vars(att))
        result = att.attribute(
            {"bad": "not-a-dict"}, att.FROZEN_PLAN, (0, 0, 8, 6)
        )
        self.assertNotEqual(result["status"], "pass")

    def test_identity_checked_when_pixels_missing_or_invalid(self):
        base = make_base(6, 8)
        roi = (0, 0, 8, 6)

        records = frozen_records(base)
        del records["pv1_preview_off"]["pixels"]
        records["pv1_export_on"]["input_id"] = "SYN-02"
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("input_id_mismatch", result["reasons"])
        self.assertIn("missing_measurement", result["reasons"])
        self.assertEqual(result["comparisons"], {})

        records = frozen_records(base)
        records["pv1_preview_off"]["pixels"] = np.ma.array(
            base, mask=False
        )
        records["pv1_preview_off"]["frame"] = "F02"
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("frame_mismatch", result["reasons"])
        self.assertIn("invalid_pixels", result["reasons"])

        records = frozen_records(base)
        del records["pv1_preview_off"]["pixels"]
        records["pv1_preview_off"]["native_size"] = (9, 6)
        result = self.assert_result(
            att.attribute(records, att.FROZEN_PLAN, roi), "fail"
        )
        self.assertIn("native_size_mismatch", result["reasons"])
        self.assertIn("missing_measurement", result["reasons"])

    def test_c02_export_off_display_and_transform_surface_independence(self):
        plan = att.FROZEN_PLAN
        self.assertEqual(plan["arms"]["pv1_export_off"]["surface"], "export")
        self.assertEqual(plan["arms"]["pv1_export_off"]["transform"], "display")
        self.assertEqual(
            plan["arms"]["pv1_export_off"]["gamut_compress"], "off"
        )
        self.assertEqual(plan["arms"]["pv1_preview_off"]["surface"], "preview")
        self.assertEqual(plan["arms"]["pv1_preview_off"]["transform"], "display")
        self.assertEqual(plan["arms"]["pv1_preview_on"]["surface"], "preview")
        self.assertEqual(plan["arms"]["pv1_preview_on"]["transform"], "output")
        self.assertEqual(plan["arms"]["pv1_export_on"]["surface"], "export")
        self.assertEqual(plan["arms"]["pv1_export_on"]["transform"], "output")
        self.assertEqual(plan["pairs"]["pv1_off_off"]["right"], "pv1_export_off")
        self.assertEqual(plan["pairs"]["pv1_on_off"]["right"], "pv1_export_off")

        base = make_base(6, 8)
        records = frozen_records(base)
        result = self.assert_result(
            att.attribute(records, plan, (0, 0, 8, 6)), "pass"
        )
        self.assertEqual(result["reasons"], ())

        bad = copy.deepcopy(plan)
        bad["arms"]["pv1_export_off"]["transform"] = "output"
        result = self.assert_result(
            att.attribute(frozen_records(base), bad, (0, 0, 8, 6)), "fail"
        )
        self.assertIn("plan_constraint", result["reasons"])

        bad = copy.deepcopy(plan)
        bad["arms"]["pv1_export_off"]["gamut_compress"] = "on"
        result = self.assert_result(
            att.attribute(frozen_records(base), bad, (0, 0, 8, 6)), "fail"
        )
        self.assertIn("plan_constraint", result["reasons"])

    def test_c04_reserved_ids_rejected(self):
        base = make_base(6, 8)
        roi = (0, 0, 8, 6)
        reserved = (
            "unknown", "UNKNOWN", "missing", "Missing", "unmeasured",
            "null", "none", "undefined", "na",
        )
        for bad_id in reserved:
            with self.subTest(field="input_id", bad_id=bad_id):
                records = frozen_records(base)
                records["pv1_preview_off"]["input_id"] = bad_id
                result = self.assert_result(
                    att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
                )
                self.assertIn("input_id_observed_unknown", result["reasons"])
            with self.subTest(field="frame", bad_id=bad_id):
                records = frozen_records(base)
                records["pv1_export_on"]["frame"] = bad_id
                result = self.assert_result(
                    att.attribute(records, att.FROZEN_PLAN, roi), "unknown"
                )
                self.assertIn("frame_observed_unknown", result["reasons"])

    def test_c05_expected_extra_keys_not_silently_accepted(self):
        expected = copy.deepcopy(att.FROZEN_PLAN["arms"]["pv1_export_on"])
        observed = copy.deepcopy(expected)
        expected["extra_key"] = "must-not-pass"
        result = att.classify_declaration(expected, observed)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("expected_unsupported_field", result["reasons"])

        observed["pv"] = 2
        result = att.classify_declaration(expected, observed)
        self.assertEqual(result["status"], "fail")
        self.assertIn("expected_unsupported_field", result["reasons"])
        self.assertIn("pv_mismatch", result["reasons"])

        observed = copy.deepcopy(att.FROZEN_PLAN["arms"]["pv1_export_on"])
        observed["observed_extra"] = "allowed-metadata"
        self.assertEqual(
            att.classify_declaration(
                att.FROZEN_PLAN["arms"]["pv1_export_on"], observed
            ),
            {"status": "pass", "reasons": ()},
        )

        plan = copy.deepcopy(att.FROZEN_PLAN)
        plan["arms"]["pv1_export_on"]["extra_key"] = "must-not-pass"
        result = self.assert_result(
            att.attribute(frozen_records(make_base(6, 8)), plan, (0, 0, 8, 6)),
            "unknown",
        )
        self.assertIn("expected_unsupported_field", result["reasons"])

        records = frozen_records(make_base(6, 8))
        records["pv1_export_on"]["pv"] = 2
        result = self.assert_result(
            att.attribute(records, plan, (0, 0, 8, 6)), "fail"
        )
        self.assertIn("expected_unsupported_field", result["reasons"])
        self.assertIn("pv_mismatch", result["reasons"])


if __name__ == "__main__":
    unittest.main()
