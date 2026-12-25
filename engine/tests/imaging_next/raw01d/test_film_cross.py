import copy
import unittest
import unittest.mock

import film_cross as vf
import numpy as np


def make_base(height=6, width=8):
    return (
        (np.arange(height * width * 3, dtype=np.int64) % 200)
        .astype(np.uint16)
        .reshape(height, width, 3)
    )


def make_record(spec, arm_id, pixels, *, omit_dispatch=False):
    arm = spec["arms"][arm_id]
    identity = spec["identity"]
    record = {
        "pixels": pixels,
        "native": (0, 0),
        "native_size": identity["native_size"],
        "input_id": identity["input_id"],
        "frame": identity["frame"],
        "pv": spec["pv"],
        "variant": arm["variant"],
        "cache_state": arm["cache_state"],
        "repeat": arm["repeat"],
        "full_frame": True,
        "stock": "50D",
        "paper": "2383",
        "seed": 211,
        "auto_exposure": False,
        "grain": False,
        "glow": False,
        "haze": False,
        "upstream_id": identity["upstream_id"],
        "output": {"color": "sRGB", "bit_depth": 16},
    }
    if arm["variant"] == "instrumented" and not omit_dispatch:
        record.update(
            surface=arm["surface"],
            transform=arm["transform"],
            gamut_compress=arm["gamut_compress"],
            lightness_compression_active=arm[
                "lightness_compression_active"
            ],
        )
    return record


def pixel_map(pv, zero_baseline=False):
    base = make_base()
    if pv == 1:
        offsets = {
            "pv1_preview_off": 0,
            "pv1_export_off": 0,
            "pv1_preview_on": 12,
            "pv1_export_on": 12,
            "pv1_original_preview": 0,
            "pv1_original_export": 12,
            "pv1_warm_preview_a": 0,
            "pv1_warm_preview_b": 0,
            "pv1_warm_export_a": 12,
            "pv1_warm_export_b": 12,
            "pv1_restore_preview": 0,
            "pv1_restore_export": 12,
        }
    else:
        off = 0 if zero_baseline else 2
        offsets = {
            "pv2_preview_off": off,
            "pv2_export_off": off,
            "pv2_preview_on": 0,
            "pv2_export_on": 0,
            "pv2_original_preview": 0,
            "pv2_original_export": 0,
            "pv2_warm_preview_a": 0,
            "pv2_warm_preview_b": 0,
            "pv2_warm_export_a": 0,
            "pv2_warm_export_b": 0,
            "pv2_restore_preview": 0,
            "pv2_restore_export": 0,
        }
    return {
        arm_id: (base + np.uint16(offset))
        for arm_id, offset in offsets.items()
    }


def make_records(spec, *, zero_baseline=False):
    pix = pixel_map(spec["pv"], zero_baseline=zero_baseline)
    return {
        arm_id: make_record(spec, arm_id, pix[arm_id])
        for arm_id in spec["arms"]
    }


class Raw01DFilmCrossTests(unittest.TestCase):
    def test_frozen_specs_fix_pv_semantics(self):
        pv1 = vf.frozen_spec(1)
        self.assertEqual(pv1["pv"], 1)
        off = pv1["arms"]["pv1_preview_off"]
        self.assertEqual(
            (off["surface"], off["transform"], off["gamut_compress"],
             off["lightness_compression_active"]),
            ("preview", "display", "off", False),
        )
        export_on = pv1["arms"]["pv1_export_on"]
        self.assertEqual(
            (export_on["surface"], export_on["transform"],
             export_on["gamut_compress"],
             export_on["lightness_compression_active"]),
            ("export", "output", "on", False),
        )
        export_off = pv1["arms"]["pv1_export_off"]
        self.assertEqual(
            (export_off["transform"], export_off["gamut_compress"]),
            ("display", "off"),
        )
        pv2 = vf.frozen_spec(2)
        for arm_id in ("pv2_preview_on", "pv2_export_on"):
            arm = pv2["arms"][arm_id]
            self.assertEqual(
                (arm["transform"], arm["gamut_compress"],
                 arm["lightness_compression_active"]),
                ("output", "on", True),
            )
        for arm_id in ("pv2_preview_off", "pv2_export_off"):
            arm = pv2["arms"][arm_id]
            self.assertEqual(
                (arm["transform"], arm["gamut_compress"],
                 arm["lightness_compression_active"]),
                ("output", "off", True),
            )
        self.assertEqual(
            set(pv1["arms"]["pv1_original_preview"]),
            {"variant", "cache_state", "repeat"},
        )
        self.assertEqual(pv1["arms"]["pv1_original_preview"]["variant"],
                         "original")
        roles = {pair["role"] for pair in pv1["pairs"].values()}
        self.assertEqual(
            roles,
            {"baseline", "reverse", "zero", "aa", "original", "restore"},
        )
        with self.assertRaises(ValueError):
            vf.frozen_spec(3)

    def test_pv1_full_cross_and_controls_pass(self):
        spec = vf.frozen_spec(1)
        records = make_records(spec)
        self.assertNotIn("surface", records["pv1_original_preview"])
        result = vf.verify_cross(
            records, spec, (0, 0, 8, 6), chunk_rows=2
        )
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reasons"], ())
        self.assertEqual(len(result["comparisons"]), 10)
        for declaration in result["declarations"].values():
            self.assertEqual(declaration["status"], "pass")
        comparisons = result["comparisons"]
        total = 8 * 6
        self.assertEqual(
            comparisons["pv1_off_on"]["diff_sum"], 12 * 3 * total
        )
        self.assertEqual(comparisons["pv1_off_on"]["max_abs"], 12)
        self.assertEqual(
            comparisons["pv1_off_on"]["changed_pixels"], total
        )
        self.assertEqual(comparisons["pv1_off_on"]["mean_abs"], 12.0)
        self.assertEqual(
            comparisons["pv1_on_off"]["diff_sum"],
            comparisons["pv1_off_on"]["diff_sum"],
        )
        self.assertEqual(comparisons["pv1_on_off"]["eliminated_ratio"], 0.0)
        self.assertEqual(comparisons["pv1_on_off"]["residual_ratio"], 1.0)
        self.assertEqual(comparisons["pv1_on_off"]["ratio_status"], "defined")
        self.assertEqual(comparisons["pv1_on_off"]["left_ref_diff_sum"], 0)
        self.assertEqual(comparisons["pv1_on_off"]["right_ref_diff_sum"], 0)
        for pair_id in (
            "pv1_same_off",
            "pv1_same_on",
            "pv1_original_preview",
            "pv1_original_export",
            "pv1_warm_preview",
            "pv1_warm_export",
            "pv1_restore_preview",
            "pv1_restore_export",
        ):
            self.assertEqual(comparisons[pair_id]["diff_sum"], 0)
        summary = result["summary"]
        self.assertEqual(summary["baseline_pair"], "pv1_off_on")
        self.assertEqual(
            summary["baseline_diff_sum"], 12 * 3 * total
        )
        self.assertTrue(summary["ratio_defined"])
        self.assertIsNone(summary["ratio_undefined_reason"])
        for key in (
            "zero_ok",
            "original_ok",
            "aa_ok",
            "restore_ok",
            "reverse_reference_ok",
        ):
            self.assertTrue(summary[key])
        again = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["comparisons"], again["comparisons"])
        self.assertEqual(result["summary"], again["summary"])
        single = vf.verify_cross(
            records, spec, (0, 0, 8, 6), chunk_rows=1
        )
        self.assertEqual(result["comparisons"], single["comparisons"])

    def test_pv2_full_cross_with_cam16_off_knee(self):
        spec = vf.frozen_spec(2)
        records = make_records(spec)
        result = vf.verify_cross(
            records, spec, (0, 0, 8, 6), chunk_rows=4
        )
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reasons"], ())
        baseline = result["comparisons"]["pv2_same_on"]
        self.assertEqual(baseline["diff_sum"], 0)
        self.assertEqual(result["summary"]["baseline_pair"], "pv2_same_on")
        self.assertEqual(result["summary"]["baseline_diff_sum"], 0)
        self.assertFalse(result["summary"]["ratio_defined"])
        self.assertEqual(
            result["summary"]["ratio_undefined_reason"], "baseline_zero"
        )
        comparison = result["comparisons"]["pv2_off_on"]
        self.assertEqual(comparison["diff_sum"], 2 * 3 * 48)
        self.assertFalse(comparison["ratio_defined"])
        self.assertEqual(
            comparison["ratio_status"], "undefined_baseline_zero"
        )
        self.assertIsNone(comparison["eliminated_ratio"])
        self.assertIsNone(comparison["residual_ratio"])
        self.assertEqual(comparison["residual_sum"], 2 * 3 * 48)
        self.assertEqual(
            result["comparisons"]["pv2_same_off"]["diff_sum"], 0
        )
        self.assertEqual(
            result["comparisons"]["pv2_on_off"]["diff_sum"],
            2 * 3 * 48,
        )
        self.assertFalse(
            result["comparisons"]["pv2_on_off"]["ratio_defined"]
        )
        self.assertTrue(result["summary"]["zero_ok"])
        self.assertTrue(result["summary"]["reverse_reference_ok"])
        bad = make_records(spec)
        bad["pv2_export_on"]["pixels"] = (
            bad["pv2_export_on"]["pixels"] + np.uint16(1)
        )
        failed = vf.verify_cross(bad, spec, (0, 0, 8, 6))
        self.assertEqual(failed["status"], "fail")
        self.assertIn("zero_nonzero", failed["reasons"])

    def test_pv2_zero_baseline_is_undefined_not_eliminated(self):
        spec = vf.frozen_spec(2)
        records = make_records(spec, zero_baseline=True)
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reasons"], ())
        summary = result["summary"]
        self.assertEqual(summary["baseline_pair"], "pv2_same_on")
        self.assertEqual(summary["baseline_diff_sum"], 0)
        self.assertFalse(summary["ratio_defined"])
        self.assertEqual(summary["ratio_undefined_reason"], "baseline_zero")
        self.assertTrue(summary["zero_ok"])
        reverse = result["comparisons"]["pv2_on_off"]
        self.assertFalse(reverse["ratio_defined"])
        self.assertEqual(
            reverse["ratio_status"], "undefined_baseline_zero"
        )
        self.assertIsNone(reverse["eliminated_ratio"])
        self.assertIsNone(reverse["residual_ratio"])
        self.assertEqual(reverse["residual_sum"], 0)

        pv1 = vf.frozen_spec(1)
        pv1_records = make_records(pv1)
        for record in pv1_records.values():
            record["pixels"] = make_base()
        pv1_result = vf.verify_cross(pv1_records, pv1, (0, 0, 8, 6))
        self.assertEqual(pv1_result["status"], "pass")
        self.assertFalse(pv1_result["summary"]["ratio_defined"])
        self.assertEqual(
            pv1_result["summary"]["ratio_undefined_reason"],
            "baseline_zero",
        )
        self.assertIsNone(
            pv1_result["comparisons"]["pv1_on_off"]["eliminated_ratio"]
        )
        self.assertTrue(pv1_result["summary"]["zero_ok"])

    def test_controls_nonzero_are_rejected(self):
        spec = vf.frozen_spec(1)
        cases = (
            ("pv1_export_off", "pixels", 1, "zero_nonzero"),
            ("pv1_warm_preview_b", "pixels", 1, "aa_nonzero"),
            ("pv1_original_preview", "pixels", 1, "original_mismatch"),
            ("pv1_restore_preview", "pixels", 1, "restore_mismatch"),
        )
        for arm_id, field, delta, reason in cases:
            records = make_records(spec)
            records[arm_id][field] = (
                records[arm_id][field] + np.uint16(delta)
            )
            result = vf.verify_cross(
                records, spec, (0, 0, 8, 6), chunk_rows=2
            )
            self.assertEqual(result["status"], "fail")
            self.assertIn(reason, result["reasons"])
        records = make_records(spec)
        records["pv1_preview_on"]["pixels"] = (
            records["pv1_preview_on"]["pixels"] + np.uint16(1)
        )
        result = vf.verify_cross(
            records, spec, (0, 0, 8, 6), chunk_rows=2
        )
        self.assertEqual(result["status"], "fail")
        self.assertIn("reverse_reference_mismatch", result["reasons"])
        self.assertIn("zero_nonzero", result["reasons"])
        pv2 = vf.frozen_spec(2)
        for arm_id, reason in (
            ("pv2_export_off", "zero_nonzero"),
            ("pv2_warm_export_b", "aa_nonzero"),
            ("pv2_original_export", "original_mismatch"),
            ("pv2_restore_export", "restore_mismatch"),
        ):
            records = make_records(pv2)
            records[arm_id]["pixels"] = (
                records[arm_id]["pixels"] + np.uint16(1)
            )
            result = vf.verify_cross(
                records, pv2, (0, 0, 8, 6), chunk_rows=2
            )
            self.assertEqual(result["status"], "fail", arm_id)
            self.assertIn(reason, result["reasons"], arm_id)

    def test_original_build_needs_no_dispatch_and_instrumented_needs_it(self):
        spec = vf.frozen_spec(1)
        records = make_records(spec)
        self.assertNotIn("transform", records["pv1_original_preview"])
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(
            result["declarations"]["pv1_original_preview"]["status"],
            "pass",
        )
        records["pv1_original_preview"]["transform"] = "output"
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "pass")
        self.assertNotIn(
            "surface", result["declarations"]["pv1_original_preview"]
        )
        records = make_records(spec)
        del records["pv1_export_on"]["transform"]
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "unknown")
        self.assertIn("transform_observed_unknown", result["reasons"])

    def test_identity_recipe_full_frame_and_declarations(self):
        spec = vf.frozen_spec(1)
        mutations = (
            ("frame", "F02", "frame_mismatch"),
            ("input_id", "SYN-02", "input_id_mismatch"),
            ("upstream_id", "UP02", "upstream_id_mismatch"),
            ("pv", 2, "pv_mismatch"),
            ("full_frame", False, "full_frame_mismatch"),
            ("native", (1, 0), "native_mismatch"),
            ("stock", "Ektar", "stock_mismatch"),
            ("paper", "2384", "paper_mismatch"),
            ("seed", 212, "seed_mismatch"),
            ("auto_exposure", True, "auto_exposure_mismatch"),
            ("grain", True, "grain_mismatch"),
            ("glow", True, "glow_mismatch"),
            ("haze", True, "haze_mismatch"),
            ("output", {"color": "Display P3", "bit_depth": 8},
             "output_mismatch"),
        )
        for field, value, reason in mutations:
            records = make_records(spec)
            records["pv1_export_on"][field] = value
            result = vf.verify_cross(records, spec, (0, 0, 8, 6))
            self.assertEqual(result["status"], "fail", field)
            self.assertIn(reason, result["reasons"], field)
        for field, value in (
            ("frame", "unknown"),
            ("input_id", "missing"),
            ("upstream_id", "none"),
        ):
            records = make_records(spec)
            records["pv1_export_on"][field] = value
            result = vf.verify_cross(records, spec, (0, 0, 8, 6))
            self.assertEqual(result["status"], "unknown", field)
            self.assertIn(f"{field}_observed_unknown", result["reasons"])
        records = make_records(spec)
        records["pv1_export_on"]["native_size"] = (9, 6)
        records["pv1_export_on"]["pixels"] = (
            np.zeros((6, 9, 3), dtype=np.uint16)
        )
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "fail")
        self.assertIn("native_size_mismatch", result["reasons"])
        records = make_records(spec)
        records["pv1_export_on"]["pixels"] = (
            records["pv1_export_on"]["pixels"][:3, :, :]
        )
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "fail")
        self.assertIn("not_full_frame", result["reasons"])
        records = make_records(spec)
        records["pv1_export_on"]["transform"] = "display"
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "fail")
        self.assertIn("transform_mismatch", result["reasons"])

    def test_known_mismatch_beats_invalid_pixels(self):
        spec = vf.frozen_spec(1)
        records = make_records(spec)
        records["pv1_export_on"]["pixels"] = (
            records["pv1_export_on"]["pixels"].astype(np.uint8)
        )
        records["pv1_preview_on"]["frame"] = "F02"
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "fail")
        self.assertIn("invalid_dtype", result["reasons"])
        self.assertIn("frame_mismatch", result["reasons"])
        records = make_records(spec)
        records["pv1_export_off"]["pixels"] = np.ma.array(
            records["pv1_export_off"]["pixels"]
        )
        records["pv1_export_off"]["seed"] = 212
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "fail")
        self.assertIn("invalid_pixels", result["reasons"])
        self.assertIn("seed_mismatch", result["reasons"])

    def test_missing_values_and_roi_errors(self):
        spec = vf.frozen_spec(1)
        records = make_records(spec)
        del records["pv1_preview_off"]
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "unknown")
        self.assertIn("arm_missing", result["reasons"])
        records = make_records(spec)
        del records["pv1_export_on"]["pixels"]
        result = vf.verify_cross(records, spec, (0, 0, 8, 6))
        self.assertEqual(result["status"], "unknown")
        self.assertIn("missing_measurement", result["reasons"])
        records = make_records(spec)
        result = vf.verify_cross(records, spec, (7, 0, 2, 2))
        self.assertEqual(result["status"], "unknown")
        self.assertIn("roi_out_of_bounds", result["reasons"])
        result = vf.verify_cross(records, spec, (0, 0, 8, 6),
                                 chunk_rows=0)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("invalid_chunk_rows", result["reasons"])

    def test_spec_constraints_and_unsupported_fields(self):
        base_spec = vf.frozen_spec(1)
        for pv, arm_id, field, value in (
            (1, "pv1_preview_on", "gamut_compress", "off"),
            (1, "pv1_preview_on", "lightness_compression_active", True),
            (1, "pv1_export_off", "transform", "output"),
            (2, "pv2_preview_off", "lightness_compression_active", False),
            (2, "pv2_preview_on", "transform", "display"),
        ):
            spec = vf.frozen_spec(pv)
            spec["arms"][arm_id][field] = value
            result = vf.verify_cross(
                make_records(vf.frozen_spec(pv)), spec, (0, 0, 8, 6)
            )
            self.assertEqual(result["status"], "fail", arm_id)
            self.assertIn("spec_constraint", result["reasons"])
        spec = copy.deepcopy(base_spec)
        spec["arms"]["pv1_preview_off"]["unexpected"] = 1
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "unknown")
        self.assertIn("expected_unsupported_field", result["reasons"])
        spec = copy.deepcopy(base_spec)
        spec["arms"]["pv1_original_preview"]["transform"] = "output"
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "unknown")
        self.assertIn("expected_unsupported_field", result["reasons"])
        spec = copy.deepcopy(base_spec)
        spec["pairs"]["pv1_original_preview"] = {
            "left": "pv1_preview_off",
            "right": "pv1_export_off",
            "role": "original",
        }
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "fail")
        self.assertIn("spec_constraint", result["reasons"])
        spec = copy.deepcopy(base_spec)
        spec["pairs"]["pv1_warm_preview"]["right"] = "pv1_warm_export_b"
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "fail")
        self.assertIn("spec_constraint", result["reasons"])
        spec = copy.deepcopy(base_spec)
        del spec["pairs"]["pv1_on_off"]["left_ref"]
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "unknown")
        self.assertIn("spec_invalid", result["reasons"])
        spec = copy.deepcopy(base_spec)
        del spec["pairs"]["pv1_off_on"]["role"]
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "unknown")
        self.assertIn("spec_invalid", result["reasons"])
        spec = copy.deepcopy(base_spec)
        spec["pairs"]["pv1_off_on"]["role"] = "cross"
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "fail")
        self.assertIn("spec_constraint", result["reasons"])
        spec = copy.deepcopy(base_spec)
        spec["extra"] = 1
        result = vf.verify_cross(
            make_records(base_spec), spec, (0, 0, 8, 6)
        )
        self.assertEqual(result["status"], "unknown")
        self.assertIn("spec_invalid", result["reasons"])

    def test_frozen_arms_pairs_and_references_are_strict(self):
        cases = (
            (
                "baseline_swap_pv1", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv1_off_on"].update(
                    left="pv1_export_on", right="pv1_preview_off"
                ),
            ),
            (
                "baseline_swap_pv2", 2, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv2_same_on"].update(
                    left="pv2_export_on", right="pv2_preview_on"
                ),
            ),
            (
                "aa_self_pair_pv1", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv1_warm_preview"].update(
                    right="pv1_warm_preview_a"
                ),
            ),
            (
                "aa_self_pair_pv2", 2, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv2_warm_export"].update(
                    right="pv2_warm_export_a"
                ),
            ),
            (
                "aa_swap_preview", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv1_warm_preview"].update(
                    left="pv1_warm_preview_b",
                    right="pv1_warm_preview_a",
                ),
            ),
            (
                "reverse_refs_swap", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv1_on_off"].update(
                    left_ref="pv1_preview_off",
                    right_ref="pv1_export_on",
                ),
            ),
            (
                "reverse_ref_wrong", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv1_on_off"].update(
                    left_ref="pv1_export_off"
                ),
            ),
            (
                "reverse_ref_tamper_pv2", 2, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv2_on_off"].update(
                    right_ref="pv2_export_off"
                ),
            ),
            (
                "extra_arm", 1, "fail", "spec_constraint",
                lambda spec: spec["arms"].update(
                    pv1_extra=dict(spec["arms"]["pv1_preview_off"])
                ),
            ),
            (
                "arm_swap_surface", 1, "fail", "spec_constraint",
                lambda spec: (
                    spec["arms"]["pv1_preview_off"].update(
                        surface="export"
                    ),
                    spec["arms"]["pv1_export_off"].update(
                        surface="preview"
                    ),
                ),
            ),
            (
                "missing_pair", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"].pop("pv1_restore_export"),
            ),
            (
                "extra_pair", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"].update(
                    pv1_extra={
                        "left": "pv1_preview_off",
                        "right": "pv1_export_on",
                        "role": "cross",
                    }
                ),
            ),
            (
                "same_on_swap", 1, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv1_same_on"].update(
                    left="pv1_export_on", right="pv1_preview_on"
                ),
            ),
            (
                "control_swap", 2, "fail", "spec_constraint",
                lambda spec: spec["pairs"]["pv2_original_preview"].update(
                    left="pv2_original_preview",
                    right="pv2_preview_on",
                ),
            ),
            (
                "add_ref_to_nonreverse", 1, "unknown", "spec_invalid",
                lambda spec: spec["pairs"]["pv1_same_off"].update(
                    left_ref="pv1_export_on"
                ),
            ),
            (
                "drop_reverse_ref", 2, "unknown", "spec_invalid",
                lambda spec: spec["pairs"]["pv2_on_off"].pop("left_ref"),
            ),
            (
                "missing_arm", 1, "unknown", "spec_invalid",
                lambda spec: spec["arms"].pop("pv1_restore_export"),
            ),
        )
        for name, pv, status, reason, mutate in cases:
            original = vf.frozen_spec(pv)
            records = make_records(original)
            spec = vf.frozen_spec(pv)
            mutate(spec)
            result = vf.verify_cross(records, spec, (0, 0, 8, 6))
            self.assertEqual(result["status"], status, name)
            self.assertIn(reason, result["reasons"], name)

    def test_classify_declaration_tristate(self):
        expected = {
            "variant": "instrumented",
            "cache_state": "cold",
            "repeat": "A",
            "surface": "preview",
            "transform": "display",
            "gamut_compress": "off",
            "lightness_compression_active": False,
        }
        self.assertEqual(
            vf.classify_declaration(expected, dict(expected, extra=1)),
            {"status": "pass", "reasons": ()},
        )
        mismatch = vf.classify_declaration(
            expected, dict(expected, transform="output")
        )
        self.assertEqual(mismatch["status"], "fail")
        self.assertIn("transform_mismatch", mismatch["reasons"])
        missing = dict(expected)
        del missing["surface"]
        unknown = vf.classify_declaration(expected, missing)
        self.assertEqual(unknown["status"], "unknown")
        self.assertIn("surface_observed_unknown", unknown["reasons"])
        extra = dict(expected, unexpected=1)
        result = vf.classify_declaration(extra, expected)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("expected_unsupported_field", result["reasons"])
        self.assertEqual(
            vf.classify_declaration([], {})["status"], "unknown"
        )
        output_expected = dict(expected, output={"color": "sRGB",
                                                 "bit_depth": 16})
        self.assertEqual(
            vf.classify_declaration(
                output_expected, dict(expected, output={"color": "sRGB",
                                                        "bit_depth": 16})
            )["status"],
            "pass",
        )
        self.assertEqual(
            vf.classify_declaration(
                output_expected, dict(expected, output={"color": "sRGB",
                                                        "bit_depth": 8})
            )["status"],
            "fail",
        )

    def test_roi_stats_exact_chunked_and_strict_inputs(self):
        native = (
            (np.arange(8 * 8 * 3, dtype=np.int64) % 200)
            .astype(np.uint16)
            .reshape(8, 8, 3)
        )
        left_pixels = native[2:6, 2:7, :]
        right_pixels = native.copy()
        right_pixels[3:5, 3:6, 0] = (
            right_pixels[3:5, 3:6, 0] + np.uint16(3)
        )
        left = {
            "pixels": left_pixels,
            "native": (2, 2),
            "native_size": (8, 8),
        }
        right = {
            "pixels": right_pixels,
            "native": (0, 0),
            "native_size": (8, 8),
        }
        roi = (3, 3, 3, 2)
        stats = vf.roi_stats(left, right, roi)
        expected = np.abs(
            left_pixels[1:3, 1:4, :].astype(np.int32)
            - right_pixels[3:5, 3:6, :].astype(np.int32)
        )
        self.assertEqual(stats["diff_sum"], int(expected.sum()))
        self.assertEqual(
            stats["changed_pixels"],
            int(np.count_nonzero(np.any(expected, axis=2))),
        )
        self.assertEqual(stats["total_pixels"], 6)
        self.assertEqual(stats["max_abs"], 3)
        self.assertEqual(
            stats["mean_abs"], stats["diff_sum"] / (6 * 3)
        )
        self.assertEqual(stats["dtype"], "uint16")
        self.assertEqual(stats["crops"]["left"]["native"], roi)
        self.assertEqual(
            vf.roi_stats(left, right, roi, chunk_rows=1),
            stats,
        )
        with self.assertRaisesRegex(ValueError, "native_size_mismatch"):
            vf.roi_stats(
                left, dict(right, native_size=(9, 8)), roi
            )
        with self.assertRaisesRegex(ValueError, "invalid_roi"):
            vf.roi_stats(left, right, (2, 2, 0, 2))
        with self.assertRaisesRegex(ValueError, "roi_out_of_bounds"):
            vf.roi_stats(left, right, (6, 3, 3, 2))
        with self.assertRaisesRegex(ValueError, "invalid_chunk_rows"):
            vf.roi_stats(left, right, roi, chunk_rows=True)
        with self.assertRaisesRegex(ValueError, "invalid_pixels"):
            vf.roi_stats(
                dict(left, pixels=np.ma.array(left_pixels)), right,
                roi,
            )
        with self.assertRaisesRegex(ValueError, "invalid_dtype"):
            vf.roi_stats(
                dict(left, pixels=left_pixels.astype(np.uint8)), right,
                roi,
            )

        readonly = left_pixels.copy()
        readonly.flags.writeable = False
        readonly_stats = vf.roi_stats(
            dict(left, pixels=readonly), right, roi
        )
        self.assertEqual(readonly_stats["diff_sum"], stats["diff_sum"])
        big = np.zeros((12, 12, 3), dtype=np.uint16)
        big[0:6, 0:6, :] = (
            (np.arange(6 * 6 * 3, dtype=np.int64) % 100)
            .astype(np.uint16)
            .reshape(6, 6, 3)
        )
        strided = big[::2, ::2, :]
        self.assertGreater(strided.strides[0], 0)
        strided_left = {
            "pixels": strided,
            "native": (0, 0),
            "native_size": (6, 6),
        }
        right_full = {
            "pixels": np.zeros((6, 6, 3), dtype=np.uint16),
            "native": (0, 0),
            "native_size": (6, 6),
        }
        strided_stats = vf.roi_stats(
            strided_left,
            right_full,
            (0, 0, 6, 6),
        )
        self.assertEqual(strided_stats["total_pixels"], 36)

        class SubArray(np.ndarray):
            pass

        subclass = np.asarray(left_pixels).view(SubArray)
        with self.assertRaisesRegex(ValueError, "invalid_pixels"):
            vf.roi_stats(
                dict(left, pixels=subclass), right, roi
            )
        with self.assertRaisesRegex(ValueError, "invalid_native_size"):
            vf.roi_stats(
                dict(left, native_size=(8, 8, 1)), right, roi
            )
        with self.assertRaisesRegex(ValueError, "native_out_of_frame"):
            vf.roi_stats(
                dict(left, native=(6, 2)), right, roi
            )

    def stage(self, measured, resident, overlap=0, temporary=0, driver=0,
              blind=None):
        if blind is None:
            blind = int(np.ceil(measured / 10))
        return {
            "measured_increment_mib": measured,
            "resident_mib": resident,
            "overlap_mib": overlap,
            "temporary_mib": temporary,
            "driver_mib": driver,
            "blind_mib": blind,
        }

    def test_budget_host_desktop_max_and_ceil_floor(self):
        spec = {
            "mode": "host",
            "total_mib": 1000,
            "idle_samples_mib": [100, 105, 103, 102, 101],
            "stages": {
                "s1": self.stage(100, 100, 10, 5, 5, 10),
                "s2": self.stage(150, 150, 10, 5, 5, 15),
            },
        }
        result = vf.budget_account(spec)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["reasons"], ())
        self.assertEqual(result["limit_mib"], 780)
        self.assertEqual(result["reserve_mib"], 50)
        self.assertEqual(
            result["stages"]["s1"]["conservative_increment_mib"], 130
        )
        self.assertEqual(
            result["stages"]["s2"]["conservative_increment_mib"], 185
        )
        self.assertEqual(result["conservative_mib"], 105 + 185 + 50)
        self.assertEqual(result["headroom_mib"], 780 - (105 + 185 + 50))
        desktop = dict(spec, mode="desktop")
        desktop_result = vf.budget_account(desktop)
        self.assertEqual(desktop_result["status"], "pass")
        self.assertEqual(desktop_result["limit_mib"], 850)
        self.assertEqual(
            desktop_result["conservative_mib"],
            result["conservative_mib"],
        )

        rounding = {
            "mode": "host",
            "total_mib": 1001,
            "idle_samples_mib": [100, 100, 100, 100, 100],
            "stages": {
                "r": self.stage(100.1, 100.1, 0.1, 0, 0, 11),
            },
        }
        rounded = vf.budget_account(rounding)
        self.assertEqual(rounded["status"], "pass")
        self.assertEqual(rounded["limit_mib"], 780)
        self.assertEqual(rounded["reserve_mib"], 51)
        self.assertEqual(
            rounded["stages"]["r"]["measured_increment_mib"], 101
        )
        self.assertEqual(
            rounded["stages"]["r"]["conservative_increment_mib"], 113
        )
        self.assertEqual(rounded["conservative_mib"], 100 + 113 + 51)
        self.assertEqual(rounded["headroom_mib"], 780 - 264)

    def test_budget_rejects_underreport_blind_and_zero_headroom(self):
        base = {
            "mode": "host",
            "total_mib": 1000,
            "idle_samples_mib": [100, 105, 103, 102, 101],
            "stages": {"s": self.stage(100, 100, 10, 5, 5, 10)},
        }
        blind = copy.deepcopy(base)
        blind["stages"]["s"] = self.stage(101, 101, 10, 5, 5, 10)
        result = vf.budget_account(blind)
        self.assertEqual(result["status"], "fail")
        self.assertIn("budget_blind_insufficient", result["reasons"])
        under = copy.deepcopy(base)
        under["stages"]["s"] = self.stage(100, 60, 0, 0, 0, 10)
        result = vf.budget_account(under)
        self.assertEqual(result["status"], "fail")
        self.assertIn("budget_underreported", result["reasons"])
        zero_headroom = copy.deepcopy(base)
        zero_headroom["stages"]["s"] = self.stage(560, 569, 0, 0, 0, 56)
        result = vf.budget_account(zero_headroom)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["headroom_mib"], 0)
        self.assertIn("budget_no_headroom", result["reasons"])
        over = copy.deepcopy(base)
        over["stages"]["s"] = self.stage(560, 570, 0, 0, 0, 56)
        result = vf.budget_account(over)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["headroom_mib"], -1)
        self.assertIn("budget_over", result["reasons"])

    def test_budget_rejects_missing_invalid_and_unmeasured(self):
        good = {
            "mode": "host",
            "total_mib": 1000,
            "idle_samples_mib": [100, 105, 103, 102, 101],
            "stages": {"s": self.stage(100, 100, 10, 5, 5, 10)},
        }
        cases = (
            ("mode", "invalid", "budget_invalid"),
            ("total_mib", True, "budget_invalid"),
            ("total_mib", -1, "budget_invalid"),
            ("total_mib", float("nan"), "budget_invalid"),
            ("total_mib", float("inf"), "budget_invalid"),
            ("idle_samples_mib", [100, 101, 102, 103],
             "budget_missing"),
            ("idle_samples_mib", [100, 101, 102, 103, True],
             "budget_invalid"),
            ("idle_samples_mib", [100, 101, 102, 103, -1],
             "budget_invalid"),
            ("stages", {}, "budget_missing"),
            ("stages", {"s": {"measured_increment_mib": 100}},
             "budget_missing"),
        )
        for field, value, reason in cases:
            spec = copy.deepcopy(good)
            spec[field] = value
            result = vf.budget_account(spec)
            self.assertEqual(result["status"], "unknown", field)
            self.assertIn(reason, result["reasons"])
        stage_mutations = (
            ("measured_increment_mib", None, "budget_invalid"),
            ("measured_increment_mib", -1, "budget_invalid"),
            ("measured_increment_mib", True, "budget_invalid"),
            ("measured_increment_mib", float("nan"), "budget_invalid"),
            ("measured_increment_mib", float("inf"), "budget_invalid"),
            ("resident_mib", -1, "budget_invalid"),
            ("overlap_mib", True, "budget_invalid"),
            ("temporary_mib", float("nan"), "budget_invalid"),
            ("driver_mib", float("inf"), "budget_invalid"),
            ("blind_mib", True, "budget_invalid"),
            ("extra_mib", 1, "budget_invalid"),
        )
        for field, value, reason in stage_mutations:
            spec = copy.deepcopy(good)
            spec["stages"]["s"][field] = value
            result = vf.budget_account(spec)
            self.assertEqual(result["status"], "unknown", field)
            self.assertIn(reason, result["reasons"])
        spec = copy.deepcopy(good)
        del spec["stages"]["s"]["measured_increment_mib"]
        result = vf.budget_account(spec)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("budget_missing", result["reasons"])
        spec = copy.deepcopy(good)
        spec["extra"] = 1
        result = vf.budget_account(spec)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("budget_invalid", result["reasons"])
        spec = copy.deepcopy(good)
        del spec["stages"]
        result = vf.budget_account(spec)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("budget_missing", result["reasons"])

    def test_pure_memory_determinism_no_mutation_no_io(self):
        spec = vf.frozen_spec(1)
        records = make_records(spec)
        before = {
            arm_id: record["pixels"].copy()
            for arm_id, record in records.items()
        }
        with unittest.mock.patch(
            "builtins.open", side_effect=AssertionError("file io")
        ):
            first = vf.verify_cross(records, spec, (0, 0, 8, 6))
            second = vf.verify_cross(records, spec, (0, 0, 8, 6))
            stats = vf.roi_stats(
                records["pv1_preview_off"],
                records["pv1_export_on"],
                (0, 0, 8, 6),
            )
            budget = vf.budget_account(
                {
                    "mode": "host",
                    "total_mib": 1000,
                    "idle_samples_mib": [100, 105, 103, 102, 101],
                    "stages": {
                        "s": self.stage(100, 100, 10, 5, 5, 10)
                    },
                }
            )
        self.assertEqual(first, second)
        self.assertEqual(stats["diff_sum"], 12 * 3 * 48)
        self.assertEqual(budget["status"], "pass")
        for arm_id, record in records.items():
            np.testing.assert_array_equal(record["pixels"], before[arm_id])
        copy_spec = vf.frozen_spec(1)
        copy_spec["arms"]["pv1_preview_off"]["surface"] = "export"
        fresh = vf.frozen_spec(1)
        self.assertEqual(fresh["arms"]["pv1_preview_off"]["surface"],
                         "preview")

    def test_design_stable_example_runs(self):
        spec = vf.frozen_spec(
            1, input_id="SYN-01", frame="F01", native_size=(4, 3),
            upstream_id="UP01",
        )
        base = (
            (np.arange(4 * 3 * 3, dtype=np.int64) % 200)
            .astype(np.uint16)
            .reshape(3, 4, 3)
        )
        offsets = {
            "pv1_preview_off": 0, "pv1_export_off": 0,
            "pv1_preview_on": 12, "pv1_export_on": 12,
            "pv1_original_preview": 0, "pv1_original_export": 12,
            "pv1_warm_preview_a": 0, "pv1_warm_preview_b": 0,
            "pv1_warm_export_a": 12, "pv1_warm_export_b": 12,
            "pv1_restore_preview": 0, "pv1_restore_export": 12,
        }

        def record(arm_id):
            arm = spec["arms"][arm_id]
            item = {
                "pixels": base + np.uint16(offsets[arm_id]),
                "native": (0, 0),
                "native_size": spec["identity"]["native_size"],
                "input_id": spec["identity"]["input_id"],
                "frame": spec["identity"]["frame"],
                "pv": spec["pv"],
                "variant": arm["variant"],
                "cache_state": arm["cache_state"],
                "repeat": arm["repeat"],
                "full_frame": True,
                "stock": "50D", "paper": "2383", "seed": 211,
                "auto_exposure": False, "grain": False, "glow": False,
                "haze": False,
                "upstream_id": spec["identity"]["upstream_id"],
                "output": {"color": "sRGB", "bit_depth": 16},
            }
            if arm["variant"] == "instrumented":
                item.update(
                    surface=arm["surface"],
                    transform=arm["transform"],
                    gamut_compress=arm["gamut_compress"],
                    lightness_compression_active=arm[
                        "lightness_compression_active"
                    ],
                )
            return item

        records = {arm_id: record(arm_id) for arm_id in spec["arms"]}
        result = vf.verify_cross(records, spec, (0, 0, 4, 3))
        self.assertEqual(result["status"], "pass")
        self.assertEqual(
            result["comparisons"]["pv1_off_on"]["diff_sum"],
            12 * 3 * 4 * 3,
        )
        self.assertEqual(
            result["comparisons"]["pv1_on_off"]["eliminated_ratio"], 0.0
        )
        self.assertTrue(result["summary"]["ratio_defined"])
        budget = vf.budget_account({
            "mode": "host",
            "total_mib": 1000,
            "idle_samples_mib": [100, 105, 103, 102, 101],
            "stages": {
                "open": {
                    "measured_increment_mib": 100,
                    "resident_mib": 100,
                    "overlap_mib": 10,
                    "temporary_mib": 5,
                    "driver_mib": 5,
                    "blind_mib": 10,
                },
            },
        })
        self.assertEqual(budget["status"], "pass")
        self.assertEqual(budget["limit_mib"], 780)
        self.assertEqual(budget["reserve_mib"], 50)
        self.assertEqual(budget["conservative_mib"], 285)
        self.assertEqual(budget["headroom_mib"], 495)


if __name__ == "__main__":
    unittest.main()
