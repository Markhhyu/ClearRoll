"""CPU-only tests of stage analysis, attribution and desensitisation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

import raw03a_metrics as metrics
import raw03a_model as model
import raw03a_synth as synth


def _write_pv1_counterexample(directory):
    w, h = 8, 6
    raw = np.full((h, w), 1000, dtype=np.uint16)
    raw[0, 2] = 65535      # saturated CFA sample
    raw[0, 3] = 0          # active zero
    meta = synth.default_meta(raw, headroom=False, black=[0] * 4, white=[65535] * 4)
    demosaic = np.full((h, w, 3), 0.5, dtype=np.float32)
    demosaic[0, 0] = (-0.1, 0.5, 0.5)
    demosaic[0, 3] = (0.25, 0.25, 0.25)
    flags = np.zeros((h, w), dtype=np.uint32)
    flags[0, 0] |= np.uint32((1 << 8) | (1 << 14))          # matrix negative, clamped low
    flags[0, 1] |= np.uint32((1 << 3) | (1 << 4) | (1 << 5) | (1 << 7))
    print_rgb = model.prophoto_oetf(demosaic)
    grade_rgb = (np.round(np.clip(print_rgb, 0.0, 1.0) * 65535.0) / 65535.0).astype(np.float32)
    grade_flags = np.zeros((h, w), dtype=np.uint32)
    grade_flags[:] |= np.uint32(1 << 8)
    grade_flags[0, 0] |= np.uint32((1 << 0) | (1 << 6) | (1 << 8) | (1 << 9))
    grade_flags[0, 3] |= np.uint32((1 << 0) | (1 << 1) | (1 << 2) | (1 << 6) | (1 << 8)
                                   | (1 << 9) | (1 << 10))
    matrix_rgb = np.full((h, w, 3), 0.5, dtype=np.float32)
    matrix_rgb[0, 0] = (-0.2, 0.5, 0.5)
    matrix_rgb[0, 4] = (1.2, 0.5, 0.5)
    cam16_rgb = np.full((h, w, 3), 0.5, dtype=np.float32)
    cam16_rgb[0, 0] = (-0.1, -0.2, 0.5)
    cam16_rgb[0, 1] = (2.0, 0.5, 0.5)
    cam16_rgb[0, 3] = (0.0, 0.0, 0.0)
    cam16_rgb[0, 4] = (1.5, 0.5, 0.5)
    cam16_rgb[0, 5] = (0.0, 0.0, 0.0)
    cam16_rgb[0, 6] = (1e-8, 0.5, 0.5)
    cam16_rgb[0, 7] = (0.9999999, 0.5, 0.5)
    cam16_rgb[1, 1] = (0.5, np.nan, 0.5)
    packed = model.pack_codes(cam16_rgb, 0, 16)
    path = {
        "stage": "path", "call": 1, "process_version": 1,
        "working_linear": False, "export_intent": True, "no_film": True,
        "rgba16": True, "linear_output": False, "proof_long_edge": 0,
        "target_space": "sRGB", "source_color_space": "ProPhoto RGB",
        "target_color_space": "sRGB", "grade_kernel": "spk_view_grade_float",
        "matrix_applied": True, "gamut_applied": True, "source_linear": False,
        "gamut_algorithm": "cam16ucs", "lightness_compression_active": False,
        "adjustments_enabled": True, "geometry_steps": 0,
        "print_w": w, "print_h": h, "print_c": 3, "w": w, "h": h,
        "output_channels": 3, "bits": 16, "encode_mode": 0,
    }
    synth.write_stage_dir(
        directory, raw=raw, meta=meta, headroom=False, rcd=False,
        demosaic=demosaic, print_rgb=print_rgb, grade_rgb=grade_rgb,
        grade_flags=grade_flags, matrix_rgb=matrix_rgb, cam16_rgb=cam16_rgb,
        pack_mode=0, target="sRGB", path=path, flags=flags, packed=packed)
    return dict(w=w, h=h, raw=raw, meta=meta, demosaic=demosaic, flags=flags,
                print_rgb=print_rgb, grade_rgb=grade_rgb, grade_flags=grade_flags,
                matrix_rgb=matrix_rgb, cam16_rgb=cam16_rgb, packed=packed, path=path)


class MetricsTest(unittest.TestCase):
    def test_clean_pv2_linear_dir(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            w, h = 10, 8
            raw = np.full((h, w), 20000, dtype=np.uint16)
            meta = synth.default_meta(raw, headroom=True, wb=(2.0, 1.0, 1.0, 1.0))
            demosaic = np.full((h, w, 3), 0.2, dtype=np.float32)
            flags = np.zeros((h, w), dtype=np.uint32)
            grade_rgb = demosaic * 1.1
            matrix_rgb = grade_rgb * 0.9
            cam16_rgb = matrix_rgb * 1.05
            packed = model.pack_codes(cam16_rgb, 0, 16)
            synth.write_stage_dir(tmp, raw=raw, meta=meta, headroom=True, rcd=True,
                                  demosaic=demosaic, grade_rgb=grade_rgb,
                                  matrix_rgb=matrix_rgb, cam16_rgb=cam16_rgb,
                                  pack_mode=0, flags=flags, packed=packed)
            summary, masks = metrics.analyze_dir(tmp, run="pv2_clean")
            self.assertTrue(summary["path"]["path_ok"], summary["path"]["path_errors"])
            self.assertTrue(summary["checks"]["ok"])
            self.assertEqual(summary["demosaic"]["kernel"], "rcd")
            self.assertEqual(summary["demosaic"]["flags_scope"], "pre_chroma_filter")
            self.assertEqual(summary["demosaic"]["demosaic_scope"], "post_chroma_filter")
            self.assertEqual(summary["pack"]["pixels_any_channel_at_max"], 0)
            self.assertEqual(summary["pack"]["pixels_all_channels_zero"], 0)
            self.assertTrue(summary["equivalence"]["pack_model"]["exact"])
            self.assertTrue(summary["equivalence"]["malvar_oracle"] is None)
            self.assertEqual(summary["active_area"]["legal_border_pixels"], 0)
            self.assertEqual(summary["raw"]["sensor_saturated_pixels"], 0)
            self.assertIsNone(summary["first_loss"]["first_pipeline_clamp_stage"])
            self.assertTrue(summary["path"]["adjustments_enabled"])
            self.assertTrue(summary["grade"]["adjustments"]["enabled"])
            self.assertEqual(masks["pixels"], w * h)
            metrics.validate_summary(summary)

    def test_pv1_counterexample_counts_and_attribution(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            info = _write_pv1_counterexample(tmp)
            summary, masks = metrics.analyze_dir(tmp, run="pv1_counter")
            self.assertTrue(summary["path"]["path_ok"], summary["path"]["path_errors"])
            self.assertTrue(summary["checks"]["ok"])
            self.assertTrue(summary["equivalence"]["pack_model"]["exact"])
            self.assertTrue(summary["equivalence"]["print_oetf"]["close"])
            self.assertLessEqual(summary["equivalence"]["print_oetf"]["max_abs_diff"], 2e-5)
            self.assertEqual(summary["raw"]["sensor_saturated_pixels"], 1)
            self.assertEqual(summary["raw"]["active_zero_pixels"], 1)
            self.assertEqual(summary["demosaic"]["kernel"], "malvar")
            self.assertEqual(summary["demosaic"]["pre_clamp"]["camera_above_one_pixels"], 1)
            self.assertEqual(summary["demosaic"]["pre_clamp"]["matrix_negative_pixels"], 1)
            self.assertEqual(summary["grade"]["pre_clamp"]["negative_pixels"], 2)
            self.assertEqual(summary["grade"]["pre_clamp"]["clamped_low_pixels"], 2)
            self.assertEqual(summary["grade"]["off_16bit_grid_channels"], 0)
            self.assertGreater(summary["grade"]["input_vs_output"]["changed_pixels"], 0)
            self.assertGreater(summary["grade"]["input_vs_output"]["max_abs_diff"], 1.0)
            self.assertGreaterEqual(summary["grade"]["input_vs_output"]["input_negative_pixels"], 1)
            self.assertEqual(summary["pack"]["pixels_any_channel_at_max"], 3)
            self.assertEqual(summary["pack"]["pixels_all_channels_zero"], 2)
            self.assertEqual(summary["pack"]["pixels_any_channel_zero"], 5)
            self.assertAlmostEqual(summary["pack"]["clip_ratio"], 3 / 48.0)
            self.assertAlmostEqual(summary["pack"]["black_ratio"], 2 / 48.0)
            loss = summary["pack"]["prepack_loss"]
            self.assertEqual(loss["negative_channels"], 2)
            self.assertEqual(loss["negative_pixels"], 1)
            self.assertEqual(loss["negative_to_zero_channels"], 2)
            self.assertEqual(loss["negative_to_black_pixels"], 0)
            self.assertEqual(loss["above_one_channels"], 2)
            self.assertEqual(loss["above_one_to_max_channels"], 2)
            self.assertEqual(loss["above_one_to_clip_pixels"], 2)
            self.assertEqual(loss["nonfinite_channels"], 1)
            self.assertEqual(loss["rounding_to_zero_channels"], 1)
            self.assertEqual(loss["rounding_to_max_channels"], 1)
            same = summary["same_coordinate"]
            self.assertEqual(same["raw_saturated_pixels"], 1)
            self.assertEqual(same["raw_saturated_to_clip"], 0)
            self.assertEqual(same["raw_below_black_pixels"], 0)
            self.assertEqual(same["recovered_used_pixels"], 0)
            self.assertEqual(same["camera_above_one_to_clip"], 1)
            self.assertEqual(same["matrix_negative_to_black"], 0)
            self.assertEqual(same["grade_pre_negative_to_black"], 1)
            self.assertEqual(same["grade_post_all_zero_to_final_black"], 1)
            self.assertEqual(same["prepack_negative_to_black"], 0)
            self.assertEqual(same["prepack_above_one_to_clip"], 2)
            first = summary["first_loss"]
            self.assertEqual(first["sensor_saturated_pixels"], 1)
            self.assertEqual(first["first_pipeline_clamp_stage"], "demosaic_camera_clamp")
            self.assertEqual(first["first_stage_reaching_final_clip"], "demosaic_camera_clamp")
            self.assertEqual(first["first_stage_reaching_final_black"], "grade_clamp")
            self.assertEqual(first["stage_event_counts"]["grade_quantize16"], 48)
            # Same-coordinate masks agree with the hand-built coordinates.
            self.assertTrue(masks["clip"][0, 1] and masks["clip"][0, 4])
            self.assertTrue(masks["black"][0, 3] and masks["black"][0, 5])
            metrics.validate_summary(summary)

    def test_controlled_mapping_arms(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            w, h = 8, 6
            raw = np.full((h, w), 20000, dtype=np.uint16)
            meta = synth.default_meta(raw, headroom=True, wb=(2.0, 1.0, 1.0, 1.0))
            demosaic = np.full((h, w, 3), 0.2, dtype=np.float32)
            grade = demosaic * 1.1
            matrix = grade * 0.9
            packed = model.pack_codes(matrix, 0, 16)
            path = {
                "stage": "path", "call": 1, "process_version": 2,
                "working_linear": True, "export_intent": True, "no_film": True,
                "rgba16": True, "linear_output": False, "proof_long_edge": 0,
                "target_space": "sRGB", "source_color_space": "ProPhoto RGB",
                "target_color_space": "sRGB", "grade_kernel": "spk_view_grade_linear",
                "matrix_applied": True, "gamut_applied": False, "source_linear": True,
                "gamut_algorithm": "off", "lightness_compression_active": False,
                "adjustments_enabled": True, "geometry_steps": 0, "local_layers": 0,
                "look_lut": False, "demosaic_arm": "malvar", "output_arm": "matrix_only",
                "prepack_stage": "matrix",
                "adjustments": {"enabled": True, "exposure": 0.18, "contrast": 25.0,
                                "brightness": 0.0, "highlights": 0.0, "shadows": 0.0,
                                "blackPoint": 0.0, "whitePoint": 0.0, "saturation": 0.0,
                                "temperature": 0.0, "tint": 0.0},
                "print_w": w, "print_h": h, "print_c": 3, "w": w, "h": h,
                "output_channels": 3, "bits": 16, "encode_mode": 0,
            }
            synth.write_stage_dir(tmp, raw=raw, meta=meta, headroom=True, rcd=False,
                                  demosaic=demosaic, grade_rgb=grade,
                                  matrix_rgb=matrix, cam16_rgb=None, pack_mode=0,
                                  path=path, flags=np.zeros((h, w), dtype=np.uint32),
                                  packed=packed)
            summary, _ = metrics.analyze_dir(tmp, run="arms")
            self.assertTrue(summary["path"]["path_ok"], summary["path"]["path_errors"])
            self.assertEqual(summary["demosaic"]["kernel"], "malvar")
            self.assertEqual(summary["path"]["demosaic_arm"], "malvar")
            self.assertEqual(summary["path"]["output_arm"], "matrix_only")
            self.assertIsNone(summary["path"]["lightness_compression_active"])
            self.assertFalse(summary["path"]["lightness_compression_applicable"])
            self.assertEqual(summary["path"]["lightness_compression_status"], "not_applicable")
            self.assertEqual(summary["pack"]["prepack_stage"], "matrix")
            self.assertFalse(summary["cam16"]["present"])
            self.assertEqual(summary["grade"]["adjustments"]["contrast"], 25.0)
            self.assertEqual(summary["grade"]["input_vs_output"]["changed_pixels"], w * h)
            metrics.validate_summary(summary)

            cam16 = matrix * 1.02
            packed_lc = model.pack_codes(cam16, 0, 16)
            path_lc = dict(path, gamut_applied=True, gamut_algorithm="cam16ucs",
                           lightness_compression_active=False, output_arm="lc_off",
                           prepack_stage="cam16")
            d_lc = tmp / "lc_off"
            synth.write_stage_dir(d_lc, raw=raw, meta=meta, headroom=True, rcd=False,
                                  demosaic=demosaic, grade_rgb=grade,
                                  matrix_rgb=matrix, cam16_rgb=cam16, pack_mode=0,
                                  path=path_lc, flags=np.zeros((h, w), dtype=np.uint32),
                                  packed=packed_lc)
            s_lc, _ = metrics.analyze_dir(d_lc, run="lc_off")
            self.assertTrue(s_lc["path"]["path_ok"], s_lc["path"]["path_errors"])
            self.assertEqual(s_lc["pack"]["prepack_stage"], "cam16")
            self.assertFalse(s_lc["path"]["lightness_compression_active"])
            self.assertTrue(s_lc["path"]["lightness_compression_applicable"])
            self.assertEqual(s_lc["path"]["lightness_compression_status"], "off")

            bad = tmp / "bad"
            path_bad = dict(path, gamut_applied=True, gamut_algorithm="cam16ucs",
                            lightness_compression_active=False, output_arm="matrix_only",
                            prepack_stage="cam16")
            synth.write_stage_dir(bad, raw=raw, meta=meta, headroom=True, rcd=False,
                                  demosaic=demosaic, grade_rgb=grade,
                                  matrix_rgb=matrix, cam16_rgb=cam16, pack_mode=0,
                                  path=path_bad, flags=np.zeros((h, w), dtype=np.uint32),
                                  packed=packed_lc)
            s_bad, _ = metrics.analyze_dir(bad, run="bad")
            self.assertFalse(s_bad["path"]["path_ok"])
            self.assertIn("matrix_only_gamut_present", s_bad["path"]["path_errors"])
            self.assertIn("matrix_only_cam16_present", s_bad["path"]["path_errors"])

    def test_preview_forced_lc_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            info = _write_pv1_counterexample(tmp / "src")
            preview = tmp / "preview"
            path = dict(info["path"], export_intent=False, output_arm="lc_on")
            synth.write_stage_dir(
                preview, raw=info["raw"], meta=info["meta"], headroom=False, rcd=False,
                demosaic=info["demosaic"], print_rgb=info["print_rgb"],
                grade_rgb=info["grade_rgb"], grade_flags=info["grade_flags"],
                matrix_rgb=info["matrix_rgb"], cam16_rgb=info["cam16_rgb"],
                pack_mode=0, path=path, flags=info["flags"], packed=info["packed"])
            summary, _ = metrics.analyze_dir(preview, run="preview_lc")
            self.assertFalse(summary["path"]["path_ok"])
            self.assertIn("output_arm_preview_lc_not_applicable",
                          summary["path"]["path_errors"])
            self.assertFalse(summary["checks"]["ok"])
            self.assertEqual(summary["pack"]["pixels_any_channel_at_max"], 3)
            metrics.validate_summary(summary)

    def test_8bit_rounding_uses_8bit_codes(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            w, h = 8, 6
            raw = np.full((h, w), 20000, dtype=np.uint16)
            meta = synth.default_meta(raw, headroom=True, wb=(2.0, 1.0, 1.0, 1.0))
            demosaic = np.full((h, w, 3), 0.3, dtype=np.float32)
            demosaic[0, 0] = (-2.91e-11, 0.3, 0.3)  # post-chroma filter rounding negative
            grade = demosaic
            matrix = grade
            cam16 = np.full((h, w, 3), 0.5, dtype=np.float32)
            cam16[0, 0] = (0.001, 0.5, 0.5)   # 8-bit code 0
            cam16[0, 1] = (0.999, 0.5, 0.5)   # 8-bit code 255
            packed = model.pack_codes(cam16, 4, 8)
            path = {
                "stage": "path", "call": 1, "process_version": 2,
                "working_linear": True, "export_intent": True, "no_film": True,
                "rgba16": True, "linear_output": False, "proof_long_edge": 0,
                "target_space": "sRGB", "source_color_space": "ProPhoto RGB",
                "target_color_space": "sRGB", "grade_kernel": "spk_view_grade_linear",
                "matrix_applied": True, "gamut_applied": True, "source_linear": True,
                "gamut_algorithm": "cam16ucs", "lightness_compression_active": True,
                "adjustments_enabled": True, "geometry_steps": 0, "local_layers": 0,
                "look_lut": False, "demosaic_arm": "default", "output_arm": "default",
                "prepack_stage": "cam16",
                "adjustments": {"enabled": True, "exposure": 0.0, "contrast": 0.0,
                                "brightness": 0.0, "highlights": 0.0, "shadows": 0.0,
                                "blackPoint": 0.0, "whitePoint": 0.0, "saturation": 0.0,
                                "temperature": 0.0, "tint": 0.0},
                "print_w": w, "print_h": h, "print_c": 3, "w": w, "h": h,
                "output_channels": 3, "bits": 8, "encode_mode": 4,
            }
            synth.write_stage_dir(tmp, raw=raw, meta=meta, headroom=True, rcd=True,
                                  demosaic=demosaic, grade_rgb=grade, matrix_rgb=matrix,
                                  cam16_rgb=cam16, pack_mode=4, path=path,
                                  flags=np.zeros((h, w), dtype=np.uint32), packed=packed)
            summary, _ = metrics.analyze_dir(tmp, run="8bit")
            self.assertEqual(summary["pack"]["bits"], 8)
            self.assertEqual(summary["pack"]["prepack_loss"]["rounding_to_zero_channels"], 1)
            self.assertEqual(summary["pack"]["prepack_loss"]["rounding_to_max_channels"], 1)
            self.assertTrue(summary["equivalence"]["pack_model"]["exact"])
            metrics.validate_summary(summary)

    def test_comparison_same_coordinate(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            left = Path(tmp) / "left"
            right = Path(tmp) / "right"
            info = _write_pv1_counterexample(left)
            cam_b = info["cam16_rgb"].copy()
            cam_b[0, 1] = (0.5, 0.5, 0.5)   # remove clip at (1,0)
            cam_b[0, 4] = (0.5, 0.5, 0.5)   # remove clip at (4,0)
            cam_b[0, 2] = (0.0, 0.0, 0.0)   # add black at (2,0)
            packed_b = model.pack_codes(cam_b, 0, 16)
            flags_b = np.zeros_like(info["flags"])
            path_b = dict(info["path"])
            synth.write_stage_dir(
                right, raw=info["raw"], meta=info["meta"], headroom=False, rcd=False,
                demosaic=info["demosaic"], print_rgb=info["print_rgb"],
                grade_rgb=info["grade_rgb"], grade_flags=info["grade_flags"],
                matrix_rgb=info["matrix_rgb"], cam16_rgb=cam_b, pack_mode=0,
                path=path_b, flags=flags_b, packed=packed_b)
            ls, lm = metrics.analyze_dir(left, run="left")
            rs, rm = metrics.analyze_dir(right, run="right")
            lp = metrics.load_packed_rgb(left)
            rp = metrics.load_packed_rgb(right)
            comp = metrics.compare_pair(lm, rm, lp, rp, variable="process_version")
            self.assertEqual(comp["left"]["clip_pixels"], 3)
            self.assertEqual(comp["right"]["clip_pixels"], 1)
            self.assertEqual(comp["left"]["black_pixels"], 2)
            self.assertEqual(comp["right"]["black_pixels"], 3)
            same = comp["same_coordinate"]
            self.assertEqual(same["clip_both"], 1)
            self.assertEqual(same["clip_left_only"], 2)
            self.assertEqual(same["clip_right_only"], 0)
            self.assertEqual(same["black_left_only"], 0)
            self.assertEqual(same["black_right_only"], 1)
            self.assertEqual(same["black_both"], 2)
            self.assertGreater(same["changed_pixels"], 0)
            self.assertEqual(comp["reversible_candidates"]["clip_removed_by_right"], 2)
            self.assertEqual(comp["reversible_candidates"]["black_added_by_right"], 1)

    def test_legal_black_border_is_excluded_from_active_counts(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            w, h, border = 12, 8, 4
            raw = np.full((h, w), 20000, dtype=np.uint16)
            raw[1, 1] = 65535
            raw[2, 2] = 0
            meta = synth.default_meta(raw, headroom=False, raw_w=w + 2 * border,
                                      raw_h=h + 2 * border, left_margin=border,
                                      top_margin=border)
            demosaic = np.full((h, w, 3), 0.3, dtype=np.float32)
            packed = model.pack_codes(demosaic, 0, 16)
            print_rgb = model.prophoto_oetf(demosaic)
            synth.write_stage_dir(tmp, raw=raw, meta=meta, headroom=False, rcd=False,
                                  demosaic=demosaic, print_rgb=print_rgb,
                                  grade_rgb=print_rgb,
                                  matrix_rgb=demosaic, cam16_rgb=demosaic,
                                  pack_mode=0, packed=packed)
            summary, _ = metrics.analyze_dir(tmp, run="border")
            area = summary["active_area"]
            self.assertEqual(area["legal_border_pixels"], (w + 8) * (h + 8) - w * h)
            self.assertEqual(area["left_margin"], border)
            self.assertEqual(area["top_margin"], border)
            self.assertEqual(area["active_pixels"], w * h)
            self.assertTrue(area["bayer_shape_matches_active"])
            self.assertEqual(summary["raw"]["sensor_saturated_pixels"], 1)
            self.assertEqual(summary["raw"]["active_zero_pixels"], 1)
            self.assertTrue(summary["path"]["path_ok"], summary["path"]["path_errors"])

    def test_highlight_stage_counts(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            w, h = 8, 6
            raw = np.full((h, w), 30000, dtype=np.uint16)
            raw[1, 1] = 65535
            raw[2, 2] = 65535
            meta = synth.default_meta(raw, headroom=True, black=[0] * 4, white=[65535] * 4)
            highlight = np.maximum(raw.astype(np.float32) / 65535.0, 0.0)
            highlight[1, 1] = 1.2      # reconstructed above white in headroom
            highlight[2, 2] = 65535.0 / 65535.0  # left at base
            demosaic = np.full((h, w, 3), 0.3, dtype=np.float32)
            packed = model.pack_codes(demosaic, 0, 16)
            synth.write_stage_dir(tmp, raw=raw, meta=meta, headroom=True, rcd=True,
                                  highlight=highlight, demosaic=demosaic,
                                  grade_rgb=demosaic, matrix_rgb=demosaic,
                                  cam16_rgb=demosaic, pack_mode=0, packed=packed)
            summary, _ = metrics.analyze_dir(tmp, run="hl")
            hl = summary["highlight"]
            self.assertTrue(hl["applied"])
            self.assertEqual(hl["clipped_samples"], 2)
            self.assertEqual(hl["recovered_changed_samples"], 1)
            self.assertEqual(hl["recovered_changed_up"], 1)
            self.assertEqual(hl["recovered_changed_down"], 0)
            self.assertEqual(hl["recovered_to_one_from_below"], 0)
            self.assertEqual(hl["recovered_above_one"], 1)
            self.assertEqual(hl["recovered_still_base"], 1)
            self.assertTrue(summary["path"]["path_ok"], summary["path"]["path_errors"])

    def test_rcd_highlight_cpu_flags_and_direction(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            w, h = 8, 6
            raw = np.full((h, w), 1000, dtype=np.uint16)
            for y, x in ((0, 1), (0, 2), (0, 3), (0, 4), (1, 1), (1, 2)):
                raw[y, x] = 65535
            meta = synth.default_meta(raw, headroom=True, wb=(2.0, 1.0, 1.0, 1.0))
            highlight = raw.astype(np.float32) / 65535.0
            highlight[0, 1] = 0.8      # base 0.5: changed up
            highlight[0, 2] = 0.2      # base 1.0: changed down
            highlight[0, 3] = 0.5      # base 0.5: still base
            highlight[0, 4] = 1.0      # base 1.0: at one, not from below
            highlight[1, 1] = 1.0      # base 0.5: at one from below
            highlight[1, 2] = 1.2      # base 0.5: above one
            demosaic = np.full((h, w, 3), 0.3, dtype=np.float32)
            demosaic[0, 0] = (-2.91e-11, 0.3, 0.3)  # post-chroma filter rounding negative
            packed = model.pack_codes(demosaic, 0, 16)
            synth.write_stage_dir(tmp, raw=raw, meta=meta, headroom=True, rcd=True,
                                  highlight=highlight, demosaic=demosaic,
                                  grade_rgb=demosaic, matrix_rgb=demosaic,
                                  cam16_rgb=demosaic, pack_mode=0, packed=packed)
            summary, _ = metrics.analyze_dir(tmp, run="hl_cpu")
            hl = summary["highlight"]
            self.assertEqual(hl["clipped_samples"], 6)
            self.assertEqual(hl["recovered_changed_up"], 3)
            self.assertEqual(hl["recovered_changed_down"], 1)
            self.assertEqual(hl["recovered_still_base"], 2)
            self.assertEqual(hl["recovered_at_one"], 2)
            self.assertEqual(hl["recovered_to_one_from_below"], 1)
            self.assertEqual(hl["recovered_above_one"], 1)
            self.assertEqual(hl["recovered_below_zero"], 0)
            self.assertEqual(summary["demosaic"]["recovered_used_pixels"], 3)
            self.assertEqual(summary["same_coordinate"]["recovered_used_pixels"], 3)
            self.assertEqual(summary["demosaic"]["raw_at_white_pixels"], 6)
            self.assertEqual(summary["demosaic"]["gpu_flag_bits_unavailable"],
                             ["recovered_used", "raw_at_white"])
            self.assertEqual(summary["demosaic"]["recovered_used_source"],
                             "cpu_raw_bayer_and_highlight")
            self.assertEqual(summary["demosaic"]["flags_scope"], "pre_chroma_filter")
            self.assertEqual(summary["demosaic"]["demosaic_scope"], "post_chroma_filter")
            self.assertEqual(summary["demosaic"]["pre_clamp"]["camera_negative_pixels"], 0)
            self.assertEqual(summary["demosaic"]["post"]["negative_pixels"], 1)
            self.assertNotIn("raw_at_white_flag_mismatch", summary["checks"]["warnings"])
            self.assertNotIn("gpu_raw_highlight_flag_bits_ignored", summary["checks"]["warnings"])
            # Stale GPU bits must be ignored with an explicit warning.
            flags = np.zeros((h, w), dtype=np.uint32)
            flags[0, 0] = np.uint32((1 << 16) | (1 << 17))
            np.asarray(flags, dtype=np.uint32).tofile(tmp / "demosaic_flags.u32")
            summary2, _ = metrics.analyze_dir(tmp, run="hl_cpu_stale")
            self.assertIn("gpu_raw_highlight_flag_bits_ignored", summary2["checks"]["warnings"])
            self.assertEqual(summary2["same_coordinate"]["recovered_used_pixels"], 3)
            self.assertEqual(summary2["demosaic"]["raw_at_white_pixels"], 6)

    def test_path_and_model_failures_are_reported(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            info = _write_pv1_counterexample(Path(tmp) / "bad")
            bad_path = dict(info["path"], working_linear=True, grade_kernel="spk_view_grade_linear")
            cam = info["cam16_rgb"].copy()
            packed = model.pack_codes(cam, 0, 16)
            packed[0, 0, 0] = np.uint16((int(packed[0, 0, 0]) + 7) % 65536)
            synth.write_stage_dir(
                Path(tmp) / "bad", raw=info["raw"], meta=info["meta"], headroom=False,
                rcd=False, demosaic=info["demosaic"], print_rgb=info["print_rgb"],
                grade_rgb=info["grade_rgb"], grade_flags=info["grade_flags"],
                matrix_rgb=info["matrix_rgb"], cam16_rgb=cam, pack_mode=0,
                path=bad_path, flags=info["flags"], packed=packed)
            summary, _ = metrics.analyze_dir(Path(tmp) / "bad", run="bad")
            self.assertFalse(summary["path"]["path_ok"])
            self.assertIn("process_version_working_linear_mismatch", summary["path"]["path_errors"])
            self.assertFalse(summary["equivalence"]["pack_model"]["exact"])
            self.assertFalse(summary["checks"]["ok"])

    def test_validate_summary_rejects_leaks_and_bad_counts(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            info = _write_pv1_counterexample(Path(tmp) / "ok")
            summary, _ = metrics.analyze_dir(Path(tmp) / "ok", run="ok")
            metrics.validate_summary(summary)
            leaked = json.loads(json.dumps(summary))
            leaked["path"]["decoder"] = "C:\\Users\\private\\sample.dng"
            with self.assertRaises(ValueError):
                metrics.validate_summary(leaked)
            neg = json.loads(json.dumps(summary))
            neg["pack"]["pixels_any_channel_at_max"] = -1
            with self.assertRaises(ValueError):
                metrics.validate_summary(neg)
            big = json.loads(json.dumps(summary))
            big["pack"]["clip_ratio"] = 0.5
            with self.assertRaises(ValueError):
                metrics.validate_summary(big)
            long_list = json.loads(json.dumps(summary))
            long_list["raw"]["slots"] = [0] * 65
            with self.assertRaises(ValueError):
                metrics.validate_summary(long_list)
            hash_leak = json.loads(json.dumps(summary))
            hash_leak["equivalence"]["packed"] = "a" * 64
            with self.assertRaises(ValueError):
                metrics.validate_summary(hash_leak)
            digest_key = json.loads(json.dumps(summary))
            digest_key["equivalence"]["packed_sha256"] = True
            with self.assertRaises(ValueError):
                metrics.validate_summary(digest_key)
            non_path_error = json.loads(json.dumps(summary))
            non_path_error["checks"]["errors"] = ["highlight_file_missing"]
            non_path_error["checks"]["ok"] = False
            metrics.validate_summary(non_path_error)
            false_ok = json.loads(json.dumps(non_path_error))
            false_ok["checks"]["ok"] = True
            with self.assertRaises(ValueError):
                metrics.validate_summary(false_ok)
            for leaked_value in ("D:/private/sample", "E:\\private\\sample",
                                 "sample.tif", "sample.tiff", "sample.png",
                                 "sample.nef", "sample.cr3"):
                leak = json.loads(json.dumps(summary))
                leak["path"]["decoder"] = leaked_value
                with self.assertRaises(ValueError, msg=leaked_value):
                    metrics.validate_summary(leak)
            signed = json.loads(json.dumps(summary))
            signed["path"]["adjustments"] = {
                "enabled": True, "exposure": -2, "contrast": -10, "brightness": -5,
                "highlights": -56, "shadows": -4, "blackPoint": -3, "whitePoint": -2,
                "saturation": -8, "temperature": -12, "tint": -6,
            }
            signed["grade"]["adjustments"] = dict(signed["path"]["adjustments"])
            metrics.validate_summary(signed)
            bad_adjustment = json.loads(json.dumps(signed))
            bad_adjustment["path"]["adjustments"]["unknown"] = -1
            with self.assertRaises(ValueError):
                metrics.validate_summary(bad_adjustment)
            bad_grade = json.loads(json.dumps(signed))
            bad_grade["grade"]["adjustments"]["unknown"] = -1
            with self.assertRaises(ValueError):
                metrics.validate_summary(bad_grade)

    def test_conditionally_absent_files_and_old_names(self):
        with tempfile.TemporaryDirectory(prefix="raw03a-") as tmp:
            tmp = Path(tmp)
            info = _write_pv1_counterexample(tmp / "case")
            case = tmp / "case"
            # Old *_rgb.f32 names must not satisfy the analyzer contract.
            broken = tmp / "oldname"
            synth.write_stage_dir(
                broken, raw=info["raw"], meta=info["meta"], headroom=False, rcd=False,
                demosaic=info["demosaic"], print_rgb=info["print_rgb"],
                grade_rgb=info["grade_rgb"], grade_flags=info["grade_flags"],
                matrix_rgb=info["matrix_rgb"], cam16_rgb=info["cam16_rgb"],
                pack_mode=0, path=info["path"], flags=info["flags"],
                packed=info["packed"])
            (broken / "demosaic.f32").rename(broken / "demosaic_rgb.f32")
            with self.assertRaises(ValueError):
                metrics.analyze_dir(broken, run="oldname")
            # Optional stage payload missing while its metadata exists.
            for stage, filename, expected in (
                ("matrix", "matrix.f32", "matrix_file_missing"),
                ("cam16", "cam16.f32", "cam16_file_missing"),
                ("print", "print.f32", "print_file_missing"),
            ):
                sub = tmp / f"missing-{stage}"
                synth.write_stage_dir(
                    sub, raw=info["raw"], meta=info["meta"], headroom=False, rcd=False,
                    demosaic=info["demosaic"], print_rgb=info["print_rgb"],
                    grade_rgb=info["grade_rgb"], grade_flags=info["grade_flags"],
                    matrix_rgb=info["matrix_rgb"], cam16_rgb=info["cam16_rgb"],
                    pack_mode=0, path=info["path"], flags=info["flags"],
                    packed=info["packed"])
                (sub / filename).unlink()
                summary, _ = metrics.analyze_dir(sub, run=stage)
                self.assertIn(expected, summary["checks"]["errors"])
                self.assertFalse(summary["checks"]["ok"])
            # Highlight payload missing while applied.
            hl = tmp / "missing-highlight"
            raw = np.full((6, 8), 65535, dtype=np.uint16)
            meta = synth.default_meta(raw, headroom=True)
            demosaic = np.full((6, 8, 3), 0.3, dtype=np.float32)
            synth.write_stage_dir(
                hl, raw=raw, meta=meta, headroom=True, rcd=True,
                highlight=np.ones((6, 8), dtype=np.float32), demosaic=demosaic,
                grade_rgb=demosaic, matrix_rgb=demosaic, cam16_rgb=demosaic,
                pack_mode=0, flags=np.zeros((6, 8), dtype=np.uint32))
            (hl / "highlight.f32").unlink()
            summary, _ = metrics.analyze_dir(hl, run="hl-missing")
            self.assertIn("highlight_file_missing", summary["checks"]["errors"])
            metrics.validate_summary(summary)


if __name__ == "__main__":
    unittest.main()
