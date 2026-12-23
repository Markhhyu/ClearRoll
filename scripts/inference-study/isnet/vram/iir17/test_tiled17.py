#!/usr/bin/env python3
"""Offline CPU tests for the DIR-17 dual-axis tiled FP32 prototype."""

from __future__ import annotations

import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
for _path in (_VRAM, _HERE):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import iir11  # noqa: E402
import tiled17  # noqa: E402


class Tiled17Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = tiled17.default_case()
        cls.width = cls.case["width"]
        cls.height = cls.case["height"]
        cls.words = cls.width * cls.height * 3
        cls.reference = tiled17.reference_full(
            cls.case["frame"], cls.width, cls.height,
            cls.case["sigmas"], cls.case["active"],
            cls.case["weight"], cls.case["accumulator"],
            fused_fma=cls.case["fused_fma"])
        cls.default_result = tiled17.run_tiled(
            cls.case["frame"], cls.width, cls.height,
            cls.case["sigmas"], cls.case["active"],
            cls.case["weight"], cls.case["accumulator"],
            tile_width=17, tile_height=23,
            fused_fma=cls.case["fused_fma"],
            collect_carry_states=True)

    def test_synthetic_default_case_is_37x341_nontrivial(self):
        case = self.case
        self.assertEqual((case["width"], case["height"]), (37, 341))
        self.assertEqual(len(case["frame"]), self.words)
        self.assertEqual(len(case["accumulator"]), self.words)
        self.assertEqual(case["sigmas"], (3.2, 6.0, 10.0))
        self.assertEqual(case["active"], (True, True, True))
        self.assertEqual(case["weight"], (0.25, 0.5, 0.75))
        self.assertTrue(case["fused_fma"])
        self.assertEqual(len(self.reference), self.words)
        self.assertTrue(all(iir11.f32(v) == v for v in self.reference))
        # A real filter must not be an identity/pass-through shell.
        self.assertNotEqual(self.reference, case["frame"])
        self.assertNotEqual(self.default_result["output"], case["frame"])
        self.assertNotEqual(
            self.default_result["output"], case["accumulator"])

    def test_tiling_plan_nondivisible_37x341(self):
        plan = tiled17.tiling_plan(37, 341, 17, 23)
        self.assertEqual(plan["grid_cols"], 3)
        self.assertEqual(plan["grid_rows"], 15)
        self.assertEqual(plan["tile_count"], 45)
        self.assertEqual(plan["x_ranges"],
                         [[0, 17], [17, 34], [34, 37]])
        self.assertEqual(plan["x_seams"], [17, 34])
        self.assertEqual(plan["x_boundaries"], [0, 17, 34, 37])
        self.assertEqual(plan["y_ranges"][0], [0, 23])
        self.assertEqual(plan["y_ranges"][-1], [322, 341])
        self.assertEqual(len(plan["y_seams"]), 14)
        self.assertEqual(plan["y_seams"][0], 23)
        self.assertEqual(plan["y_seams"][-1], 322)
        self.assertEqual(plan["tail_width"], 3)
        self.assertEqual(plan["tail_height"], 19)
        self.assertEqual(plan["tail_word_count"], 3 * 19 * 3)
        self.assertEqual(plan["seam_count"], 16)
        self.assertEqual(plan["first_row_words"], 37 * 3)
        self.assertEqual(plan["last_row_words"], 37 * 3)
        self.assertEqual(plan["first_column_words"], 341 * 3)
        self.assertEqual(plan["last_column_words"], 341 * 3)
        full = tiled17.tiling_plan(37, 341, 37, 341)
        self.assertEqual((full["grid_cols"], full["grid_rows"]), (1, 1))
        self.assertEqual(full["seam_count"], 0)
        self.assertEqual(full["tail_width"], 37)
        self.assertEqual(full["tail_height"], 341)
        for (tw, th), count, tail in (
                ((12, 85), 20, (1, 1)),
                ((16, 128), 9, (5, 85)),
                ((37, 341), 1, (37, 341))):
            plan = tiled17.tiling_plan(37, 341, tw, th)
            self.assertEqual(plan["tile_count"], count)
            self.assertEqual((plan["tail_width"], plan["tail_height"]), tail)
            self.assertEqual(
                plan["seam_count"],
                len(plan["x_seams"]) + len(plan["y_seams"]))
        for bad in (0, -1, 17.0, True, 38):
            with self.assertRaises(ValueError):
                tiled17.tiling_plan(37, 341, bad, 23)
        for bad in (0, -1, 23.0, False, 342):
            with self.assertRaises(ValueError):
                tiled17.tiling_plan(37, 341, 17, bad)

    def test_default_tiled_bitwise_matches_independent_full_reference(self):
        report = tiled17.endpoint_tail_seam_report(
            self.default_result["output"], self.reference,
            37, 341, 17, 23)
        self.assertTrue(report["ok"])
        self.assertTrue(report["bitwise_exact"])
        self.assertTrue(report["all_exact"])
        self.assertEqual(report["compare"]["mismatch_count"], 0)
        self.assertEqual(report["compare"]["first_mismatch_word"], None)
        self.assertTrue(report["compare"]["all_finite"])
        self.assertEqual(report["compare"]["words"], self.words)
        self.assertTrue(report["endpoints"]["exact"])
        self.assertTrue(report["endpoints"]["first_row_exact"])
        self.assertTrue(report["endpoints"]["last_row_exact"])
        self.assertTrue(report["endpoints"]["first_column_exact"])
        self.assertTrue(report["endpoints"]["last_column_exact"])
        self.assertEqual(report["tail"]["x0"], 34)
        self.assertEqual(report["tail"]["y0"], 322)
        self.assertEqual((report["tail"]["width"],
                          report["tail"]["height"]), (3, 19))
        self.assertTrue(report["tail"]["exact"])
        self.assertEqual(report["seams"]["count"], 16)
        self.assertTrue(report["seams"]["exact"])
        self.assertTrue(all(s["exact"] for s in report["seams"]["x"]))
        self.assertTrue(all(s["exact"] for s in report["seams"]["y"]))
        self.assertTrue(all(s["left_column_exact"]
                            and s["right_column_exact"]
                            for s in report["seams"]["x"]))
        self.assertTrue(all(s["row_before_exact"]
                            and s["row_after_exact"]
                            for s in report["seams"]["y"]))

    def test_actual_dual_axis_cross_tile_carries(self):
        report = self.default_result["report"]
        self.assertEqual(report["schema"], tiled17.SCHEMA)
        self.assertEqual(report["tiling"]["grid_cols"], 3)
        self.assertEqual(report["tiling"]["grid_rows"], 15)
        self.assertEqual(report["tiling"]["tile_count"], 45)
        carries = report["cross_tile_carries"]
        active_channels = 3
        active_lines = 37 * 3
        self.assertEqual(
            carries["horizontal_forward"]["state_count"],
            341 * (3 - 1) * active_channels)
        self.assertEqual(
            carries["horizontal_backward"]["state_count"],
            341 * (3 - 1) * active_channels)
        self.assertEqual(
            carries["horizontal_forward"]["state_words"],
            341 * (3 - 1) * active_channels * 6)
        self.assertEqual(
            carries["horizontal_backward"]["state_words"],
            341 * (3 - 1) * active_channels * 6)
        self.assertEqual(carries["vertical_forward"]["state_count"], 14)
        self.assertEqual(carries["vertical_backward"]["state_count"], 14)
        self.assertEqual(
            carries["vertical_forward"]["state_words"],
            14 * active_lines * 6)
        self.assertEqual(
            carries["vertical_backward"]["state_words"],
            14 * active_lines * 6)
        self.assertEqual(carries["total_state_count"],
                         2 * 341 * 2 * 3 + 2 * 14)
        self.assertEqual(carries["total_state_words"],
                         2 * 341 * 2 * 3 * 6 + 2 * 14 * active_lines * 6)
        self.assertGreater(carries["total_nonzero_state_words"], 0)
        for key in ("horizontal_forward", "horizontal_backward",
                    "vertical_forward", "vertical_backward"):
            self.assertEqual(len(carries[key]["sha256"]), 64)
            self.assertGreater(carries[key]["nonzero_state_words"], 0)
        self.assertEqual(len(carries["horizontal_forward"]["sha256"]), 64)

    def test_cross_tile_carry_states_match_independent_full_frame_traces(self):
        case = self.case
        tiling = self.default_result["report"]["tiling"]
        report = self.default_result["report"]
        self.assertTrue(report["carry_states_collected"])
        self.assertEqual(
            report["carry_state_report_bytes"],
            report["cross_tile_carries"]["total_state_words"] * 4)
        coeffs, active_eff = iir11._prepare_coefficients(
            case["sigmas"], case["active"])
        weight_v = iir11._validate_weight(case["weight"])
        full = iir11._run_full_component(
            case["frame"], 37, 341, case["sigmas"], case["active"],
            case["weight"], case["accumulator"],
            fused_fma=True, trace_states=True)
        transposed = [
            case["frame"][3 * (y * 37 + x) + c]
            for x in range(37) for y in range(341) for c in range(3)
        ]
        horiz = iir11._vertical_plane(
            transposed, 341, 37, coeffs, active_eff, weight_v, True,
            accumulator=None, capture_states=True)
        expected = {}
        for s in tiling["x_seams"]:
            expected[("x", "+", s)] = horiz["forward_state_rows"][s - 1]
            expected[("x", "-", s)] = horiz["backward_state_rows"][s]
        for s in tiling["y_seams"]:
            expected[("y", "+", s)] = full[
                "vertical_forward_state_rows"][s - 1]
            expected[("y", "-", s)] = full[
                "vertical_backward_state_rows"][s]
        actual = report["carry_states"]
        self.assertEqual(set(actual), set(expected))
        total_words = 0
        for key, values in expected.items():
            self.assertEqual(len(actual[key]), len(values))
            self.assertTrue(
                tiled17.bitwise_compare(actual[key], values)["exact"],
                "carry mismatch at %r" % (key,))
            total_words += len(values)
        self.assertEqual(total_words, 36 * (
            341 * len(tiling["x_seams"]) + 37 * len(tiling["y_seams"])))
        self.assertEqual(
            total_words, report["cross_tile_carries"]["total_state_words"])

    def test_single_channel_filter_and_second_tiling(self):
        sigmas = (2.5, 0.0, 0.0)
        active = (True, False, False)
        weight = (0.5, 0.5, 0.5)
        case = tiled17.synthetic_case(
            sigmas=sigmas, active=active, weight=weight)
        result = tiled17.run_tiled(
            case["frame"], case["width"], case["height"],
            case["sigmas"], case["active"], case["weight"],
            case["accumulator"], tile_width=11, tile_height=13,
            fused_fma=case["fused_fma"])
        reference = tiled17.reference_full(
            case["frame"], case["width"], case["height"],
            case["sigmas"], case["active"], case["weight"],
            case["accumulator"], fused_fma=case["fused_fma"])
        report = tiled17.endpoint_tail_seam_report(
            result["output"], reference, 37, 341, 11, 13)
        self.assertTrue(report["bitwise_exact"])
        self.assertTrue(report["all_exact"])
        self.assertEqual(report["tiling"]["grid_cols"], 4)
        self.assertEqual(report["tiling"]["grid_rows"], 27)
        self.assertEqual(report["tiling"]["tail_width"], 4)
        self.assertEqual(report["tiling"]["tail_height"], 3)
        self.assertEqual(report["tiling"]["x_seams"], [11, 22, 33])
        self.assertEqual(report["tiling"]["y_seams"][-1], 338)
        self.assertEqual(
            result["report"]["filter"]["active_effective"],
            [True, False, False])
        carries = result["report"]["cross_tile_carries"]
        self.assertGreater(carries["horizontal_forward"]["state_count"], 0)
        self.assertGreater(carries["horizontal_backward"]["state_count"], 0)
        self.assertGreater(carries["vertical_forward"]["state_count"], 0)
        self.assertGreater(carries["vertical_backward"]["state_count"], 0)
        self.assertGreater(carries["total_nonzero_state_words"], 0)
        # Inactive channels bypass the IIR and only mix the old accumulator.
        frame = case["frame"]
        acc = case["accumulator"]
        out = result["output"]
        for idx in range(len(out)):
            c = idx % 3
            if c in (1, 2):
                expected = iir11.mix_accumulate(
                    acc[idx], iir11.f32(weight[c]), frame[idx])
                self.assertEqual(
                    struct.pack("<f", out[idx]),
                    struct.pack("<f", expected))
        # The active channel is a nontrivial filtered result.
        self.assertTrue(any(
            struct.pack("<f", out[i * 3]) !=
            struct.pack("<f", frame[i * 3])
            for i in range(37 * 341)))

    def test_cross_tile_carry_negative_controls(self):
        for fault in ("reset_x_carry", "reset_y_carry"):
            result = tiled17.run_tiled(
                self.case["frame"], 37, 341,
                self.case["sigmas"], self.case["active"],
                self.case["weight"], self.case["accumulator"],
                tile_width=17, tile_height=23,
                fused_fma=self.case["fused_fma"], fault=fault)
            report = tiled17.endpoint_tail_seam_report(
                result["output"], self.reference, 37, 341, 17, 23)
            self.assertFalse(report["bitwise_exact"])
            self.assertFalse(report["all_exact"])
            self.assertGreater(report["compare"]["mismatch_count"], 0)
            self.assertIsNotNone(
                report["compare"]["first_mismatch_word"])
            self.assertEqual(result["report"]["fault"], fault)
            self.assertGreater(
                result["report"]["cross_tile_carries"]
                ["total_nonzero_state_words"], 0)
            if fault == "reset_x_carry":
                self.assertTrue(any(
                    not seam["exact"] for seam in report["seams"]["x"]))
            else:
                self.assertTrue(any(
                    not seam["exact"] for seam in report["seams"]["y"]))

    def test_tempfile_external_storage_and_reclaim(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = tiled17.run_tiled(
                self.case["frame"], 37, 341,
                self.case["sigmas"], self.case["active"],
                self.case["weight"], self.case["accumulator"],
                tile_width=17, tile_height=23,
                fused_fma=self.case["fused_fma"],
                use_temp_file=True, temp_dir=temp_dir)
            self.assertEqual(list(Path(temp_dir).iterdir()), [])
        report = tiled17.endpoint_tail_seam_report(
            result["output"], self.reference, 37, 341, 17, 23)
        self.assertTrue(report["bitwise_exact"])
        self.assertTrue(report["all_exact"])
        rep = result["report"]
        temp = rep["temporary_storage"]
        self.assertEqual(temp["mode"], "tempfile")
        self.assertEqual(temp["bytes"], self.words * 4)
        self.assertEqual(temp["accounted_in"], "external_storage")
        self.assertEqual(temp["temp_file_bytes"], self.words * 4)
        self.assertEqual(
            temp["temp_file_write_bytes"], 2 * self.words * 4)
        self.assertTrue(temp["reclaimed"])
        self.assertTrue(temp["closed"])
        self.assertTrue(temp["temp_file_closed"])
        ws = rep["working_set"]
        self.assertEqual(ws["live_bytes"], 0)
        self.assertEqual(ws["allocated_bytes"], ws["reclaimed_bytes"])
        self.assertEqual(ws["live_buffers"], [])
        self.assertTrue(ws["model_only"])
        self.assertFalse(ws["measured"])
        self.assertGreater(ws["peak_bytes"], 0)
        self.assertGreaterEqual(
            ws["peak_bytes"], 2 * self.words * 4)
        self.assertFalse(ws["horizontal_plane_accounted_here"])
        breakdown = ws["buffer_breakdown"]
        self.assertEqual(
            breakdown["validated_frame_copy_bytes"], self.words * 4)
        self.assertEqual(
            breakdown["validated_accumulator_copy_bytes"], self.words * 4)
        self.assertEqual(
            breakdown["horizontal_plane_memory_bytes"], 0)
        self.assertEqual(
            breakdown["row_read_buffer_bytes"], 37 * 3 * 4)
        self.assertEqual(
            breakdown["vertical_row_bytes"], 37 * 3 * 4)
        memory_peak = self.default_result["report"]["working_set"]["peak_bytes"]
        self.assertLess(ws["peak_bytes"], memory_peak)
        ext = rep["external_storage"]
        self.assertEqual(ext["input_bytes"], self.words * 4)
        self.assertEqual(ext["accumulator_bytes"], self.words * 4)
        self.assertEqual(ext["output_bytes"], self.words * 4)
        self.assertEqual(ext["total_external_array_bytes"],
                         3 * self.words * 4)
        self.assertEqual(ext["temporary_storage_bytes"], self.words * 4)
        self.assertEqual(ext["temporary_storage_mode"], "tempfile")
        self.assertEqual(ext["total_external_bytes"], 4 * self.words * 4)
        self.assertIn("not measured", ext["note"])
        accounting = rep["accounting"]
        self.assertFalse(accounting["horizontal_plane_double_counted"])
        self.assertEqual(
            accounting["combined_logical_bytes"],
            ws["peak_bytes"] + ext["total_external_bytes"])
        self.assertEqual(accounting["external_temp_bytes"], self.words * 4)
        self.assertEqual(
            accounting["external_array_bytes"], 3 * self.words * 4)
        self.assertTrue(accounting["model_only"])
        self.assertFalse(accounting["measured"])

    def test_working_set_and_explicit_limitations(self):
        rep = self.default_result["report"]
        ws = rep["working_set"]
        self.assertTrue(ws["model_only"])
        self.assertFalse(ws["measured"])
        self.assertEqual(ws["live_bytes"], 0)
        self.assertEqual(ws["allocated_bytes"], ws["reclaimed_bytes"])
        self.assertEqual(ws["live_buffers"], [])
        self.assertGreater(ws["reclamations"], 0)
        self.assertGreater(ws["peak_bytes"], self.words * 4)
        self.assertGreaterEqual(
            ws["peak_bytes"],
            3 * self.words * 4 + 2 * 37 * 3 * 4)
        self.assertTrue(ws["horizontal_plane_accounted_here"])
        breakdown = ws["buffer_breakdown"]
        self.assertEqual(
            breakdown["validated_frame_copy_bytes"], self.words * 4)
        self.assertEqual(
            breakdown["validated_accumulator_copy_bytes"], self.words * 4)
        self.assertEqual(
            breakdown["horizontal_plane_memory_bytes"], self.words * 4)
        self.assertEqual(
            breakdown["row_read_buffer_bytes"], 37 * 3 * 4)
        self.assertEqual(
            breakdown["horizontal_row_bytes"], 37 * 3 * 4)
        self.assertEqual(
            breakdown["horizontal_forward_row_bytes"], 37 * 3 * 4)
        self.assertIn("validated_frame_copy", ws["includes"])
        self.assertIn("row_read_buffer", ws["includes"])
        self.assertIn("horizontal_plane", ws["includes"])
        self.assertIn("external tempfile storage", ws["excludes"])
        temp = rep["temporary_storage"]
        self.assertEqual(temp["mode"], "memory_arena")
        self.assertEqual(temp["bytes"], self.words * 4)
        self.assertEqual(temp["accounted_in"], "working_set")
        self.assertEqual(temp["temp_file_bytes"], 0)
        self.assertEqual(temp["temp_file_write_bytes"], 0)
        self.assertTrue(temp["reclaimed"])
        self.assertIsNone(temp["temp_file_closed"])
        ext = rep["external_storage"]
        self.assertEqual(ext["temporary_storage_bytes"], 0)
        self.assertEqual(ext["total_external_array_bytes"],
                         3 * self.words * 4)
        self.assertEqual(ext["total_external_bytes"], 3 * self.words * 4)
        self.assertEqual(ext["temporary_storage_mode"], "memory_arena")
        accounting = rep["accounting"]
        self.assertFalse(accounting["horizontal_plane_double_counted"])
        self.assertEqual(
            accounting["combined_logical_bytes"],
            ws["peak_bytes"] + ext["total_external_bytes"])
        self.assertEqual(accounting["external_temp_bytes"], 0)
        self.assertEqual(accounting["external_array_bytes"],
                         3 * self.words * 4)
        self.assertTrue(rep["model_only"])
        self.assertFalse(rep["measured"])
        self.assertFalse(rep["budget_measured"])
        self.assertFalse(rep["large_image_authorized"])
        self.assertTrue(rep["no_spill_or_occupancy_claim"])
        self.assertEqual(rep["spill_or_occupancy_inference"], "none")
        self.assertIn("iir11", rep["math_reuse"])
        self.assertIn("full-frame", rep["reference"])
        limitations = " ".join(rep["limitations"])
        self.assertGreaterEqual(len(rep["limitations"]), 5)
        self.assertIn("CPU Python prototype", limitations)
        self.assertIn("37x341", limitations)
        self.assertIn("not measured", limitations)
        self.assertIn("no large-image", limitations)
        self.assertIn("no spill", limitations)
        self.assertIn("double count", limitations)
        self.assertEqual(
            rep["endpoint_tail_seam"]["seam_count"], 16)
        self.assertEqual(
            rep["endpoint_tail_seam"]["tail_width"], 3)
        self.assertEqual(
            rep["endpoint_tail_seam"]["tail_height"], 19)

    def test_validation_and_independent_reference_identity(self):
        case = self.case
        args = (case["frame"], 37, 341,
                case["sigmas"], case["active"], case["weight"],
                case["accumulator"])
        reference2 = iir11.run_full_output(
            case["frame"], 37, 341, case["sigmas"], case["active"],
            case["weight"], case["accumulator"],
            fused_fma=case["fused_fma"])
        self.assertEqual(
            tiled17.bitwise_compare(self.reference, reference2)["exact"],
            True)
        with self.assertRaises(ValueError):
            tiled17.run_tiled(*args, tile_width=0, tile_height=23)
        with self.assertRaises(ValueError):
            tiled17.run_tiled(*args, tile_width=17, tile_height=342)
        with self.assertRaises(ValueError):
            tiled17.run_tiled(*args, tile_width=17, tile_height=23,
                              fault="unknown")
        with self.assertRaises(ValueError):
            tiled17.run_tiled(
                case["frame"], 37, 341, case["sigmas"], case["active"],
                case["weight"], case["frame"],
                tile_width=17, tile_height=23)
        with self.assertRaises(ValueError):
            tiled17.run_tiled(
                case["frame"][:-1], 37, 341, case["sigmas"],
                case["active"], case["weight"], case["accumulator"],
                tile_width=17, tile_height=23)
        with self.assertRaises(ValueError):
            tiled17.run_tiled(*args, tile_width=17, tile_height=23,
                              use_temp_file=1)
        with self.assertRaises(ValueError):
            tiled17.bitwise_compare([1.0], [1.0, 2.0])
        with self.assertRaises(ValueError):
            tiled17.bitwise_compare([], [])
        for bad in (math.inf, -math.inf, math.nan, True, 1e40, 10 ** 400):
            with self.assertRaises(ValueError):
                tiled17.bitwise_compare([bad], [bad])
        n = 3 * 37 * 341
        zeros = [0.0] * n
        with self.assertRaises(ValueError):
            tiled17.endpoint_tail_seam_report([], [], 37, 341, 17, 23)
        for length in (3, n - 1, n + 1):
            values = [0.0] * length
            with self.assertRaises(ValueError):
                tiled17.endpoint_tail_seam_report(
                    values, values, 37, 341, 17, 23)
        with self.assertRaises(ValueError):
            tiled17.endpoint_tail_seam_report(
                zeros, [0.0] * (n - 1), 37, 341, 17, 23)
        for bad in (math.inf, math.nan, True, 1e40, 10 ** 400):
            changed = list(zeros)
            changed[0] = bad
            with self.assertRaises(ValueError):
                tiled17.endpoint_tail_seam_report(
                    changed, zeros, 37, 341, 17, 23)
            with self.assertRaises(ValueError):
                tiled17.endpoint_tail_seam_report(
                    zeros, changed, 37, 341, 17, 23)
        finite_report = tiled17.endpoint_tail_seam_report(
            zeros, zeros, 37, 341, 17, 23)
        self.assertTrue(finite_report["all_exact"])
        self.assertTrue(finite_report["compare"]["all_finite"])
        changed = list(zeros)
        changed[-1] = 1.0
        finite_report = tiled17.endpoint_tail_seam_report(
            changed, zeros, 37, 341, 17, 23)
        self.assertFalse(finite_report["all_exact"])
        self.assertFalse(finite_report["bitwise_exact"])
        self.assertTrue(finite_report["compare"]["all_finite"])


if __name__ == "__main__":
    unittest.main()
