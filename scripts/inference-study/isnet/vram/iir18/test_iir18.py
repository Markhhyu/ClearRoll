#!/usr/bin/env python3
"""Static boundary, budget, protocol and source tests for DIR-18 tiled IIR."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import re
import struct
import sys
import unittest


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
for _path in (_VRAM, _HERE):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import iir11  # noqa: E402
try:
    from . import iir18  # noqa: E402
except ImportError:
    import iir18  # noqa: E402


_ABS_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|"
    r"(?<![A-Za-z0-9_.:-])/(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)")


def _synthetic_stats(mode="exact", width=37, height=341, strip_rows=85):
    plan = iir18.tile_plan(width, height, strip_rows)
    alloc = iir18.allocations(width, height, strip_rows)
    transfer = iir18.transfer_model(width, height, strip_rows)
    sync = iir18.sync_model(width, height, strip_rows)
    allocs = []
    total_allocated = 0
    total_local = 0
    for entry in alloc["entries"]:
        count = entry["requested_bytes"]
        total_allocated += count
        if entry["device_local"]:
            total_local += count
        allocs.append({
            "purpose": entry["purpose"],
            "requested_bytes": entry["requested_bytes"],
            "allocation_bytes": entry["requested_bytes"],
            "device_local": entry["device_local"],
            "active_bytes_after": total_allocated,
            "peak_bytes_after": total_allocated,
            "active_local_after": total_local,
            "peak_local_after": total_local,
        })
    return {
        "result": "ok",
        "prototype": "iir18_tiled_v1",
        "mode": mode,
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "strip_count": plan["strip_count"],
        "lines": plan["lines"],
        "flags": 15,
        "active_mask": 7,
        "fused_fma": True,
        "input_format": "IIR10IN1",
        "output_format": "raw_f32_le",
        "output_count": plan["n_values"],
        "output_bytes": plan["n_bytes"],
        "tile_x": 12,
        "tile_y": strip_rows,
        "x_tiles": plan["x_tiles"],
        "y_tiles": plan["y_tiles"],
        "x_tail": plan["x_tail"],
        "y_tail": plan["y_tail"],
        "x_seams": plan["x_seams"],
        "y_seams": plan["y_seams"],
        "horizontal_forward_dispatches": plan[
            "horizontal_forward_dispatches"],
        "horizontal_backward_dispatches": plan[
            "horizontal_backward_dispatches"],
        "vertical_forward_dispatches": plan["vertical_forward_dispatches"],
        "vertical_backward_dispatches": plan["vertical_backward_dispatches"],
        "reset_x": mode == "reset-x",
        "reset_y": mode == "reset-y",
        "negative_control": mode != "exact",
        "groups_per_horizontal_dispatch": plan["horizontal_groups"],
        "groups_per_vertical_dispatch": plan["vertical_groups"],
        "total_groups": plan["total_groups"],
        "upload_bytes": transfer["upload_bytes"],
        "readback_bytes": transfer["readback_bytes"],
        "total_transfer_bytes": transfer["total_transfer_bytes"],
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "protected_entry": True,
        "single_submission": True,
        "buffer_reuse": {
            "plane_horizontal_then_vertical_forward": True,
            "carry_slot_horizontal_vertical_forward_backward": True,
            "old_acc_inplace_final_output": True,
        },
        "commands": sync["commands"],
        "barriers": sync["barriers"],
        "submissions": 1,
        "verification_surface": "none",
        "vendor_id": 0x10DE,
        "allocation_count": len(allocs),
        "heap_usage_is_peak": False,
        "allocs": allocs,
        "device_memory_peak_bytes": total_allocated,
        "device_local_peak_bytes": total_local,
        "caps": {
            "max_storage_buffer_range": 128 * 1024 * 1024,
            "max_compute_work_group_count_x": 65535,
            "max_compute_work_group_size_x": 1024,
            "max_compute_shared_memory_size": 49152,
            "max_memory_allocation_size": 4 * 1024 ** 3,
        },
        "timing": {
            "boundary": iir18.BOUNDARY,
            "elapsed_ms": 1.0,
        },
    }


class Iir18Tests(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        payload = json.loads(
            (_HERE / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(payload, iir18.interface_list())
        self.assertEqual(payload["modes"], ["exact", "reset-x", "reset-y"])
        self.assertEqual(payload["capability_tiers"], [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ])
        self.assertEqual(payload["handshake"],
                         ["DIR10_READY", "G", "DIR10_DRAINED", "X"])
        self.assertTrue(payload["protected_entry"])
        self.assertFalse(payload["bare_execution_entry"])
        self.assertTrue(payload["model_only"])
        self.assertFalse(payload["measured"])
        self.assertEqual(payload["logical_traffic_modes"],
                         ["exact", "reset-x", "reset-y"])
        self.assertTrue(payload["logical_traffic_exact_main_loops_only"])
        self.assertFalse(
            payload["logical_traffic_boundary_initialization_counted"])
        self.assertEqual(
            payload["logical_traffic_reset_carry"],
            "non-reset-axis carry only (reset-x: vertical; reset-y: horizontal)")
        self.assertIn("--stats <stats.json>", payload["cli"])
        self.assertNotIn("[--stats", payload["cli"])
        self.assertTrue(payload["stats_required"])
        self.assertFalse(payload["stats_optional"])
        self.assertTrue(payload["stats_nonempty"])
        self.assertTrue(payload["stats_independent"])

    def test_stats_required_rejections(self):
        host = (_HERE / "iir18_vulkan.cpp").read_text(encoding="utf-8")
        self.assertIn("if (!have_stats)", host)
        self.assertIn('throw std::runtime_error("--stats is required")', host)
        self.assertIn("if (args.stats.empty())", host)
        self.assertIn('throw std::runtime_error("--stats must not be empty")',
                      host)
        self.assertIn(
            '"--stats path is required and must not be empty"', host)
        self.assertNotIn("if (args.stats.empty()) return;", host)
        self.assertNotIn("[--stats", host)
        self.assertIn("--stats <stats.json>", host)
        self.assertIn('text.size(), "stats"', host)
        self.assertGreaterEqual(host.count("write_new_binary_file("), 3)
        readme = (_HERE / "README.md").read_text(encoding="utf-8")
        self.assertIn("--stats <stats.json>", readme)
        self.assertNotIn("[--stats", readme)
        self.assertIn("`--stats` is mandatory", readme)
        self.assertIn("not a silent no-op", readme)

    def test_primary_37x341_tile12x85_tail1(self):
        plan = iir18.tile_plan()
        self.assertEqual((plan["width"], plan["height"]), (37, 341))
        self.assertEqual((plan["tile_x"], plan["tile_y"]), (12, 85))
        self.assertEqual(plan["x_tiles"], 4)
        self.assertEqual(plan["y_tiles"], 5)
        self.assertEqual(plan["x_ranges"],
                         [[0, 12], [12, 24], [24, 36], [36, 37]])
        self.assertEqual(plan["y_ranges"],
                         [[0, 85], [85, 170], [170, 255],
                          [255, 340], [340, 341]])
        self.assertEqual(plan["x_seams"], [12, 24, 36])
        self.assertEqual(plan["y_seams"], [85, 170, 255, 340])
        self.assertEqual((plan["x_tail"], plan["y_tail"]), (1, 1))
        self.assertTrue(plan["primary_tail_one"])
        self.assertEqual(plan["tail_word_count"], 3)
        self.assertEqual(plan["first_row_words"], 37 * 3)
        self.assertEqual(plan["last_column_words"], 341 * 3)
        self.assertEqual(plan["tile_count"], 20)
        self.assertEqual(plan["commands"], 18)
        self.assertEqual(plan["barriers"], 21)
        self.assertEqual(plan["submissions"], 1)
        self.assertEqual(plan["horizontal_groups"], 16)
        self.assertEqual(plan["vertical_groups"], 2)
        self.assertEqual(plan["total_groups"], 148)
        self.assertEqual(plan["n_values"], 37 * 341 * 3)
        self.assertEqual(plan["n_bytes"], 37 * 341 * 3 * 4)

    def test_capability_tiers_and_limits(self):
        tiers = iir18.capability_tiers()
        self.assertEqual(len(tiers), 2)
        self.assertEqual(tiers[0], {"width": 37, "height": 341,
                                    "strip_rows": 85})
        self.assertEqual(tiers[-1], {"width": 512, "height": 512,
                                     "strip_rows": 85})
        for tier in tiers:
            plan = iir18.tile_plan(
                tier["width"], tier["height"], tier["strip_rows"])
            self.assertLessEqual(plan["width"], 512)
            self.assertLessEqual(plan["height"], 512)
            self.assertLessEqual(plan["n_values"], 512 * 512 * 3)
            self.assertEqual(plan["commands"], 2 * (
                plan["x_tiles"] + plan["y_tiles"]))
            self.assertEqual(plan["barriers"], plan["commands"] + 3)
        big = iir18.tile_plan(512, 512, 85)
        self.assertEqual((big["x_tiles"], big["y_tiles"]), (43, 7))
        self.assertEqual((big["x_tail"], big["y_tail"]), (8, 2))
        self.assertEqual(big["commands"], 100)
        self.assertEqual(big["barriers"], 103)
        self.assertEqual(big["total_transfer_bytes"], 96 + 3 * 3_145_728)
        big_alloc = iir18.allocations(512, 512, 85)
        self.assertEqual(big_alloc["total_requested_bytes"], 18_911_424)
        for args in ((0, 341, 85), (37, 0, 85), (513, 512, 85),
                     (512, 513, 85), (1024, 1024, 85), (64, 64, 64),
                     (128, 128, 85), (256, 256, 85), (512, 341, 85),
                     (341, 37, 85), (37.0, 341, 85),
                     (37, 341, 0), (37, 341, 342), (37, 341, 84),
                     (37, 341, 85.0), (True, 341, 85)):
            with self.assertRaises(ValueError):
                iir18.tile_plan(*args)

    def test_allocations_budget_and_buffer_reuse(self):
        alloc = iir18.allocations()
        entries = alloc["entries"]
        self.assertEqual([e["purpose"] for e in entries], [
            "coeffs", "input_frame", "old_acc_inplace",
            "plane_horiz_vert_inplace", "carry_slot_reused",
            "staging_upload", "staging_readback"])
        self.assertEqual([e["requested_bytes"] for e in entries], [
            96, 151404, 151404, 151404, 24552, 302912, 151408])
        self.assertEqual(alloc["allocation_count"], 7)
        self.assertEqual(alloc["device_requested_bytes"], 478860)
        self.assertEqual(alloc["staging_requested_bytes"], 454320)
        self.assertEqual(alloc["total_requested_bytes"], 933180)
        self.assertEqual(
            [e["device_local"] for e in entries],
            [True, True, True, True, True, False, False])
        self.assertTrue(alloc["model_only"])
        self.assertFalse(alloc["measured"])
        plan = iir18.tile_plan()
        transfer = iir18.transfer_model()
        self.assertEqual(transfer["upload_bytes"], 302904)
        self.assertEqual(transfer["readback_bytes"], 151404)
        self.assertEqual(transfer["total_transfer_bytes"], 454308)
        sync = iir18.sync_model()
        self.assertEqual(sync["commands"], 18)
        self.assertEqual(sync["barriers"], 21)
        self.assertEqual(sync["submissions"], 1)
        self.assertEqual(sync["upload_barriers"], 1)
        self.assertEqual(sync["compute_barriers"], 18)
        self.assertEqual(sync["total_groups"], 148)
        traffic = iir18.logical_traffic()
        self.assertEqual(traffic["full_plane_read_bytes"], 5 * 151404)
        self.assertEqual(traffic["full_plane_write_bytes"], 4 * 151404)
        self.assertEqual(traffic["total_full_plane_bytes"], 9 * 151404)
        self.assertEqual(traffic["carry_read_bytes"], 168624)
        self.assertEqual(traffic["carry_write_bytes"], 168624)
        self.assertEqual(traffic["total_carry_bytes"], 337248)
        self.assertEqual(traffic["total_logical_bytes"], 1699884)
        self.assertTrue(traffic["model_only"])
        self.assertFalse(traffic["measured"])
        self.assertTrue(traffic["not_dram_measurement"])
        self.assertEqual(traffic["mode"], "exact")
        self.assertTrue(traffic["exact_main_loop_only"])
        self.assertTrue(traffic["carry_applied_to_exact_main_loops_only"])
        self.assertFalse(traffic["boundary_initialization_counted"])
        self.assertIn("boundary initialization", traffic["note"])
        for mode in ("reset-x", "reset-y"):
            rt = iir18.logical_traffic(mode=mode)
            self.assertEqual(rt["mode"], mode)
            self.assertFalse(rt["exact_main_loop_only"])
            self.assertFalse(rt["carry_applied_to_exact_main_loops_only"])
            self.assertFalse(rt["boundary_initialization_counted"])
            self.assertEqual(rt["full_plane_read_bytes"], 5 * 151404)
            self.assertEqual(rt["full_plane_write_bytes"], 4 * 151404)
            self.assertEqual(rt["total_full_plane_bytes"], 9 * 151404)
            h_state = 3 * 341 * 3 * 6 * 4
            v_state = 4 * 37 * 3 * 6 * 4
            if mode == "reset-x":
                expected_carry = 2 * v_state
                h_carry, v_carry = 0, v_state
                self.assertIn("vertical-only cross-tile carry", rt["note"])
            else:
                expected_carry = 2 * h_state
                h_carry, v_carry = h_state, 0
                self.assertIn("horizontal-only cross-tile carry", rt["note"])
            self.assertLess(expected_carry, traffic["carry_read_bytes"])
            self.assertEqual(rt["carry_read_bytes"], expected_carry)
            self.assertEqual(rt["carry_write_bytes"], expected_carry)
            self.assertEqual(rt["total_carry_bytes"], 2 * expected_carry)
            self.assertEqual(
                rt["total_logical_bytes"], 9 * 151404 + 2 * expected_carry)
            self.assertEqual(
                rt["phases"]["horizontal_forward"]["carry_read_bytes"],
                h_carry)
            self.assertEqual(
                rt["phases"]["horizontal_backward"]["carry_write_bytes"],
                h_carry)
            self.assertEqual(
                rt["phases"]["vertical_forward"]["carry_read_bytes"],
                v_carry)
            self.assertEqual(
                rt["phases"]["vertical_backward"]["carry_write_bytes"],
                v_carry)
            self.assertIn("boundary initialization", rt["note"])
        with self.assertRaises(ValueError):
            iir18.logical_traffic(mode="bad")
        self.assertEqual(iir18.budget(mode="reset-x")["mode"], "reset-x")
        peak = iir18.peak_model()
        self.assertTrue(peak["model_only"])
        self.assertFalse(peak["measured"])
        self.assertTrue(peak["device_peak_is_measured_by_host"])
        self.assertEqual(peak["device_requested_bytes"], 478860)
        self.assertEqual(plan["n_values"], 37851)
        self.assertEqual(plan["upload_bytes"], 302904)
        self.assertEqual(plan["readback_bytes"], 151404)

    def test_primary_input_wire_and_cpu_reference(self):
        case = iir18.primary_inputs()
        self.assertEqual(case["width"], 37)
        self.assertEqual(case["height"], 341)
        self.assertEqual(case["strip_rows"], 85)
        blob = iir18.encode_primary_input()
        self.assertEqual(len(blob), 136 + 2 * 37851 * 4)
        self.assertEqual(blob[:8], b"IIR10IN1")
        magic, version, w, h, strip, flags = struct.unpack_from(
            "<8s5I", blob, 0)
        self.assertEqual((magic, version, w, h, strip, flags),
                         (b"IIR10IN1", 1, 37, 341, 85, 15))
        weights = struct.unpack_from("<3f", blob, 28)
        self.assertEqual(weights, (0.25, 0.5, 0.75))
        coeffs = struct.unpack_from("<24f", blob, 40)
        self.assertTrue(all(math.isfinite(c) for c in coeffs))
        ref = iir18.reference_full()
        self.assertEqual(len(ref), 37851)
        self.assertTrue(all(math.isfinite(v) for v in ref))
        self.assertNotEqual(ref, case["frames"]["input"])
        self.assertNotEqual(ref, case["frames"]["old_acc"])
        blob_out = iir18.pack_output(ref)
        self.assertEqual(len(blob_out), 37851 * 4)
        cmp = iir18.compare_output(blob_out, ref)
        self.assertTrue(cmp["exact"])
        for args in ((64, 64, 85), (37, 341, 84), (512, 341, 85)):
            with self.assertRaises(ValueError):
                iir18.reference_full(*args)
        with self.assertRaises(ValueError):
            iir18.compare_output(blob_out, ref, 512, 512)
        with self.assertRaises(ValueError):
            iir18.compare_output(blob_out[:-4], ref)
        with self.assertRaises(ValueError):
            iir18.compare_output(blob_out, ref[:-1])

    def test_cpu_local_reset_negative_controls(self):
        exact = iir18.reference_full()
        reset_x = iir18.reference_reset_x()
        reset_y = iir18.reference_reset_y()
        self.assertEqual(len(exact), 37 * 341 * 3)
        self.assertEqual(len(reset_x), len(exact))
        self.assertEqual(len(reset_y), len(exact))
        self.assertNotEqual(reset_x, exact)
        self.assertNotEqual(reset_y, exact)
        self.assertNotEqual(reset_x, reset_y)
        self.assertTrue(all(math.isfinite(v) for v in reset_x))
        self.assertTrue(all(math.isfinite(v) for v in reset_y))

        def changes(actual):
            x = [0] * 37
            y = [0] * 341
            for i, (a, b) in enumerate(zip(actual, exact)):
                if a != b:
                    row, column = divmod(i // 3, 37)
                    x[column] += 1
                    y[row] += 1
            return x, y

        x_changes, _ = changes(reset_x)
        for seam in iir18.tile_plan()["x_seams"]:
            self.assertGreater(x_changes[seam - 1] + x_changes[seam], 0)
        _, y_changes = changes(reset_y)
        for seam in iir18.tile_plan()["y_seams"]:
            self.assertGreater(y_changes[seam - 1] + y_changes[seam], 0)

    def test_measured_stats_validation_and_mutations(self):
        for mode in iir18.MODES:
            stats = _synthetic_stats(mode)
            result = iir18.validate_measured_stats(stats)
            self.assertEqual(result["measured"]["submissions"], 1)
            self.assertEqual(result["measured"]["commands"], 18)
            self.assertEqual(result["model"]["plan"]["x_tail"], 1)
        base = _synthetic_stats("exact")

        def mutate(fn):
            bad = copy.deepcopy(base)
            fn(bad)
            with self.assertRaises(ValueError):
                iir18.validate_measured_stats(bad)

        mutate(lambda s: s.__setitem__("mode", "bad"))
        mutate(lambda s: s.__setitem__("flags", 7))
        mutate(lambda s: s.__setitem__("active_mask", 3))
        mutate(lambda s: s.__setitem__("fused_fma", False))
        mutate(lambda s: s.__setitem__("strip_rows", 86))
        mutate(lambda s: s.__setitem__("strip_count", 4))
        mutate(lambda s: s.__setitem__("tile_x", 11))
        mutate(lambda s: s.__setitem__("tile_y", 86))
        mutate(lambda s: s.__setitem__("x_tiles", 3))
        mutate(lambda s: s.__setitem__("y_tiles", 4))
        mutate(lambda s: s.__setitem__("x_tail", 2))
        mutate(lambda s: s.__setitem__("y_tail", 2))
        mutate(lambda s: s.__setitem__("x_seams", [12, 24]))
        mutate(lambda s: s.__setitem__("y_seams", [85, 170, 255]))
        mutate(lambda s: s.__setitem__("reset_x", True))
        mutate(lambda s: s.__setitem__("reset_y", True))
        mutate(lambda s: s.__setitem__("negative_control", True))
        mutate(lambda s: s.__setitem__("commands", 17))
        mutate(lambda s: s.__setitem__("barriers", 20))
        mutate(lambda s: s.__setitem__("submissions", 2))
        mutate(lambda s: s.__setitem__("submissions", True))
        mutate(lambda s: s.__setitem__("reset_x", 0))
        mutate(lambda s: s.__setitem__("reset_y", 0))
        mutate(lambda s: s.__setitem__("negative_control", 0))
        mutate(lambda s: s.__setitem__("fused_fma", 1))
        mutate(lambda s: s.__setitem__("protected_entry", 1))
        mutate(lambda s: s.__setitem__("single_submission", 1))
        mutate(lambda s: s.__setitem__("heap_usage_is_peak", 0))
        mutate(lambda s: s.__setitem__("vendor_id", 0x1002))
        mutate(lambda s: s.__setitem__("vendor_id", True))
        mutate(lambda s: s.__setitem__("upload_bytes", 1))
        mutate(lambda s: s.__setitem__("readback_bytes", 1))
        mutate(lambda s: s.__setitem__("total_transfer_bytes", 1))
        mutate(lambda s: s.__setitem__("output_count", 1))
        mutate(lambda s: s.__setitem__("output_bytes", 1))
        mutate(lambda s: s.__setitem__("heap_usage_is_peak", True))
        mutate(lambda s: s.__setitem__("handshake", ["DIR10_READY"]))
        mutate(lambda s: s.__setitem__("protected_entry", False))
        mutate(lambda s: s.__setitem__("single_submission", False))
        mutate(lambda s: s["buffer_reuse"].__setitem__(
            "plane_horizontal_then_vertical_forward", False))
        mutate(lambda s: s["buffer_reuse"].__setitem__(
            "carry_slot_horizontal_vertical_forward_backward", 1))
        mutate(lambda s: s.__setitem__("allocation_count", 6))
        mutate(lambda s: s["allocs"][0].__setitem__("requested_bytes", 95))
        mutate(lambda s: s["allocs"][1].__setitem__("device_local", False))
        mutate(lambda s: s["allocs"][4].__setitem__("peak_local_after", 1))
        mutate(lambda s: s["allocs"][4].__setitem__("active_bytes_after", 1))
        mutate(lambda s: s["allocs"][0].__setitem__(
            "allocation_bytes", (256 << 20) + 1))
        mutate(lambda s: s["allocs"][0].__setitem__(
            "allocation_bytes", True))
        mutate(lambda s: s.__setitem__("device_local_peak_bytes", 1))
        mutate(lambda s: s.__setitem__("device_memory_peak_bytes", 1))
        mutate(lambda s: s["timing"].__setitem__("boundary", "fence only"))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", -1))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", 0))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", True))
        mutate(lambda s: s["timing"].__setitem__(
            "elapsed_ms", float("inf")))
        mutate(lambda s: s["caps"].__setitem__("max_storage_buffer_range", 1))
        mutate(lambda s: s["caps"].__setitem__(
            "max_compute_work_group_size_x", 32))
        mutate(lambda s: s["caps"].__setitem__(
            "max_compute_work_group_count_x", 1))
        mutate(lambda s: s["caps"].__setitem__(
            "max_memory_allocation_size", 1))
        mutate(lambda s: s["caps"].__setitem__(
            "max_storage_buffer_range", 2 ** 32))
        mutate(lambda s: s["caps"].__setitem__(
            "max_compute_work_group_count_x", 2 ** 32))
        mutate(lambda s: s["caps"].__setitem__(
            "max_compute_work_group_size_x", 2 ** 32))
        mutate(lambda s: s["caps"].__setitem__(
            "max_compute_shared_memory_size", 2 ** 32))
        mutate(lambda s: s["caps"].__setitem__(
            "max_memory_allocation_size", 2 ** 64))

    def test_source_protocol_tiling_reuse_and_no_bare_entry(self):
        host = (_HERE / "iir18_vulkan.cpp").read_text(encoding="utf-8")
        hsh = (_HERE / "iir18_horizontal_tile.comp").read_text(
            encoding="utf-8")
        vsh = (_HERE / "iir18_vertical_tile.comp").read_text(
            encoding="utf-8")
        for token in (
                "DIR10_READY", "DIR10_DRAINED", "wait_for_stdin_byte('G'",
                "wait_for_stdin_byte('X'", "vkQueueSubmit",
                "vkWaitForFences", "kFenceWaitNs", "submission_count_ != 1u",
                "kDir18MaxDim = 512u", "kTileX = 12u",
                "kTileY = 85u", "37x341 and 512x512 tiers",
                "strip_rows == 85",
                "kFenceWaitNs = 30ULL", "std::chrono::seconds(30)",
                "buf_coeffs_ = create_buffer",
                "buf_frame_ = create_buffer",
                "buf_oldacc_ = create_buffer",
                "buf_plane_ = create_buffer",
                "buf_carry_ = create_buffer",
                "buf_upload_ = create_buffer",
                "buf_readback_ = create_buffer",
                "copy_buffer(buf_oldacc_, 0u, buf_readback_, 0u, n_bytes_)",
                "buf_coeffs_, buf_frame_, buf_plane_, buf_carry_",
                "buf_coeffs_, buf_plane_, buf_oldacc_, buf_carry_",
                "write_new_binary_file", "CREATE_NEW",
                "O_WRONLY | O_CREAT | O_EXCL", "FlushFileBuffers",
                "CloseHandle", "::fsync", "::close(fd)",
                "DeleteFileA", "::unlink",
                "validate_io_paths", "paths_alias", "normalized_path_key",
                "weakly_canonical", "equivalent", "refusing to overwrite",
                "precheck_stdin_pipe", "GetFileType",
                "maxMemoryAllocationSize == 0",
                "kDir18AllocationCapBytes = 256ULL * 1024ULL * 1024ULL",
                "single actual allocation exceeds 256 MiB cap",
                "cumulative actual allocations exceed 256 MiB cap",
                "active_bytes_ > kDir18AllocationCapBytes",
                'write_new_binary_file(path, bytes.data(), bytes.size(), "output")',
                "flags must be exactly 15", "maxStorageBufferRange",
                "maxComputeWorkGroupCount", "maxComputeWorkGroupSize",
                "maxMemoryAllocationSize", "expected_commands",
                "expected_barriers", "protected_entry", "single_submission",
                "plane_horiz_vert_inplace", "carry_slot_reused",
                "old_acc_inplace", "iir18_horizontal_tile.spv",
                "iir18_vertical_tile.spv", "reset_x", "reset_y"):
            self.assertIn(token, host, token)
        self.assertNotIn("--no-handshake", host)
        self.assertNotIn("--skip-handshake", host)
        self.assertNotIn("--unsafe", host)
        self.assertNotIn("mode must be full", host)
        self.assertNotIn("full_hv", host)
        self.assertNotIn("buf_carry_, 0u, buf_readback_", host)
        self.assertNotIn("buf_plane_, 0u, buf_readback_", host)
        self.assertNotIn("input" + "_file", host)
        self.assertNotIn("output" + "_file", host)
        self.assertNotIn("device" + "_name", host)
        self.assertNotIn("numeric_limits<VkDeviceSize>", host)
        self.assertLess(host.index("precheck_stdin_pipe();"),
                        host.index("load_api_and_device(in);"))
        self.assertGreaterEqual(
            host.count("cmd_barrier(compute_stage, compute_access,"), 4)
        self.assertIn("2u * x_tiles_ + 2u * y_tiles_", host)
        self.assertIn("expected_commands + 3u", host)
        self.assertIn("#if !defined(_WIN32)", host)
        self.assertIn("stdin must be a pipe", host)
        for shader in (hsh, vsh):
            self.assertIn("precise float", shader)
            self.assertIn("fma(a, b, -p)", shader)
            self.assertIn("df_mul_f", shader)
            self.assertIn("df_add", shader)
            self.assertIn("carry.value", shader)
            self.assertIn("bool enabled =", shader)
            self.assertIsNone(re.search(r"\bactive\b", shader))
            self.assertNotIn("shared", shader)
            self.assertNotIn("barrier()", shader)
            self.assertNotIn("full_hv", shader)
        self.assertIn("reset_x", hsh)
        self.assertIn("pc.x1 < pc.width && pc.reset_x == 0u", hsh)
        self.assertIn("pc.x0 > 0u && pc.reset_x == 0u", hsh)
        self.assertIn("plane.value[idx] = v.x", hsh)
        self.assertIn("reset_y", vsh)
        self.assertIn("pc.y1 < pc.height && pc.reset_y == 0u", vsh)
        self.assertIn("pc.y0 > 0u && pc.reset_y == 0u", vsh)
        self.assertIn("accumulator.value[idx] = mixed", vsh)
        self.assertIn("precise float mixed = accumulator.value[idx] + prod;",
                      vsh)
        for name in ("iir18_horizontal_tile.spv",
                     "iir18_vertical_tile.spv"):
            self.assertIn(name, host)
        readme = (_HERE / "README.md").read_text(encoding="utf-8")
        self.assertIn("reference_reset_x()", readme)
        self.assertIn("reference_reset_y()", readme)
        self.assertIn("bit-for-bit", readme)
        self.assertIn("Boundary initialization", readme)
        self.assertIn("non-reset-axis carry", readme)
        self.assertIn("vertical-only cross-tile carry", readme)
        self.assertIn("horizontal-only cross-tile carry", readme)
        for name in ("iir18_vulkan.cpp", "iir18_horizontal_tile.comp",
                     "iir18_vertical_tile.comp", "iir18.py",
                     "test_iir18.py", "interface.json", "README.md"):
            text = (_HERE / name).read_text(encoding="utf-8")
            for line in text.splitlines():
                if line.startswith("#!"):
                    continue
                self.assertIsNone(_ABS_PATH_RE.search(line),
                                  "%s: %s" % (name, line))


if __name__ == "__main__":
    unittest.main()
