#!/usr/bin/env python3
"""Static boundary, budget, model, interface and source tests for DIR-19."""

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
    from . import iir19  # noqa: E402
except ImportError:
    import iir19  # noqa: E402


_ABS_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.-]+\\|"
    r"(?<![A-Za-z0-9_.:-])/(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)")


def _synthetic_stats(mode="exact", width=37, height=341, strip_rows=85):
    plan = iir19.tile_plan(width, height, strip_rows)
    alloc = iir19.allocations(width, height, strip_rows)
    traffic = iir19.logical_traffic(width, height, strip_rows, mode)
    transfer = iir19.transfer_model(width, height, strip_rows)
    sync = iir19.sync_model(width, height, strip_rows)
    allocs = []
    total_allocated = 0
    total_local = 0
    requested_total = 0
    for entry in alloc["entries"]:
        count = entry["requested_bytes"]
        requested_total += count
        total_allocated += count
        if entry["device_local"]:
            total_local += count
        allocs.append({
            "purpose": entry["purpose"],
            "requested_bytes": entry["requested_bytes"],
            "allocation_bytes": count,
            "device_local": entry["device_local"],
            "active_bytes_after": total_allocated,
            "peak_bytes_after": total_allocated,
            "active_local_after": total_local,
            "peak_local_after": total_local,
        })
    elapsed = 1.0
    fence = 0.5
    stream_wall = 1.5
    return {
        "result": "ok",
        "prototype": "iir19_budget_v1",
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
        "commands": sync["commands"],
        "barriers": sync["barriers"],
        "barriers_per_tile": sync["barriers_per_tile"],
        "barrier_breakdown": dict(sync["barrier_breakdown"]),
        "copies": sync["copies"],
        "submissions": sync["submissions"],
        "fence_waits": sync["fence_waits"],
        "upload_bytes": transfer["upload_bytes"],
        "readback_bytes": transfer["readback_bytes"],
        "total_transfer_bytes": transfer["total_transfer_bytes"],
        "coeffs_upload_bytes": transfer["coeffs_upload_bytes"],
        "coeffs_upload_count": transfer["coeffs_upload_count"],
        "coeffs_first_upload": transfer["coeffs_first_upload"],
        "tile_upload_bytes": transfer["tile_upload_bytes"],
        "tile_readback_bytes": transfer["tile_readback_bytes"],
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "protected_entry": True,
        "single_submission": False,
        "multi_submission": True,
        "tile_streaming": True,
        "full_frame_external": True,
        "buffer_reuse": {
            "tile_a_tile_b_reused_across_all_sweeps": True,
            "carry_slot_reused_across_tiles_and_axes": True,
            "staging_reused_per_tile": True,
            "external_plane_reused_in_place": True,
            "external_old_acc_in_place": True,
        },
        "fixed_vram_budget": True,
        "budget_bytes": iir19.BUDGET_BYTES,
        "budget_enforced": True,
        "budget_ok": True,
        "budget_headroom_bytes": iir19.BUDGET_BYTES - total_allocated,
        "buffer_count": alloc["allocation_count"],
        "max_buffers": iir19.MAX_BUFFERS,
        "allocation_count": alloc["allocation_count"],
        "requested_bytes_total": requested_total,
        "allocs": allocs,
        "device_memory_peak_bytes": total_allocated,
        "device_local_peak_bytes": total_local,
        "external_full_frame_bytes": plan["external_full_frame_bytes"],
        "external_streaming_logical_bytes": plan["external_full_frame_bytes"],
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes": plan["n_bytes"],
        "write_final_output_serialization_excluded": True,
        "plane_alive_during_write_final_output": True,
        "external_excludes": list(iir19.EXTERNAL_EXCLUDES),
        "external_scope_note": iir19.EXTERNAL_SCOPE_NOTE,
        "timeouts": dict(iir19.TIMEOUTS),
        "external_arrays": list(iir19.EXTERNAL_ARRAYS),
        "total_device_plus_external_peak_bytes": (
            total_allocated + plan["external_full_frame_bytes"]),
        "total_device_plus_external_is_process_peak": False,
        "total_device_plus_external_scope_note": (
            iir19.TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE),
        "heap_usage_is_peak": False,
        "verification_surface": "none",
        "vendor_id": 0x10DE,
        "model_vs_measured": dict(iir19.MODEL_VS_MEASURED),
        "measurement_surface": iir19.MEASUREMENT_SURFACE,
        "model_only": False,
        "measured": True,
        "caps": {
            "max_storage_buffer_range": 128 * 1024 * 1024,
            "max_compute_work_group_count_x": 65535,
            "max_compute_work_group_size_x": 1024,
            "max_compute_shared_memory_size": 49152,
            "max_memory_allocation_size": 4 * 1024 ** 3,
        },
        "timing": {
            "boundary": iir19.BOUNDARY,
            "elapsed_ms": elapsed,
            "fence_wait_ms_total": fence,
            "submit_count": sync["submissions"],
            "fence_wait_count": sync["submissions"],
            "stream_wall_ms": stream_wall,
            "stream_wall_boundary": iir19.STREAM_WALL_BOUNDARY,
            "timing_is_pure_wait": False,
            "elapsed_scope": iir19.ELAPSED_SCOPE,
            "fence_wait_scope": iir19.FENCE_WAIT_SCOPE,
        },
    }


class Iir19Tests(unittest.TestCase):
    def test_interface_json_matches_payload(self):
        payload = json.loads(
            (_HERE / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(payload, iir19.interface_list())
        self.assertEqual(payload["schema"], "iir19-interface-v1")
        self.assertEqual(payload["modes"], ["exact", "reset-x", "reset-y"])
        self.assertEqual(payload["handshake"],
                         ["DIR10_READY", "G", "DIR10_DRAINED", "X"])
        self.assertIn("--stats <stats.json>", payload["cli"])
        self.assertNotIn("[--stats", payload["cli"])
        self.assertTrue(payload["stats_required"])
        self.assertFalse(payload["stats_optional"])
        self.assertTrue(payload["stats_nonempty"])
        self.assertTrue(payload["stats_independent"])
        self.assertTrue(payload["fixed_vram_budget"])
        self.assertEqual(payload["budget_bytes"], 4 * 1024 * 1024)
        self.assertEqual(payload["max_buffers"], 7)
        self.assertEqual(payload["buffer_order"], [
            "coeffs", "tile_a", "tile_b", "carry_slot_reused",
            "staging_upload", "staging_readback"])
        self.assertTrue(payload["external_full_frame"])
        self.assertEqual(payload["external_arrays"],
                         ["frame", "old_acc", "plane"])
        self.assertEqual(
            payload["external_streaming_logical_bytes_formula"], "3P")
        self.assertFalse(payload["external_full_frame_is_process_peak"])
        self.assertEqual(
            payload["write_final_output_serialization_bytes_formula"], "P")
        self.assertTrue(
            payload["write_final_output_serialization_excluded"])
        self.assertEqual(payload["external_excludes"],
                         list(iir19.EXTERNAL_EXCLUDES))
        self.assertEqual(payload["external_scope_note"],
                         iir19.EXTERNAL_SCOPE_NOTE)
        self.assertTrue(payload["multi_submission"])
        self.assertEqual(payload["barriers_per_tile"], 4)
        self.assertEqual(payload["barrier_breakdown"], [
            "upload_transfer_to_compute",
            "carry_compute_to_compute_global",
            "compute_to_transfer",
            "transfer_to_host"])
        self.assertTrue(payload["coeffs_first_upload"])
        self.assertEqual(payload["coeffs_upload_bytes"], 96)
        self.assertEqual(payload["timing_boundary"], iir19.BOUNDARY)
        self.assertFalse(payload["timing_is_pure_wait"])
        self.assertTrue(payload["fence_wait_reported_separately"])
        self.assertTrue(payload["stream_wall_reported"])
        self.assertEqual(payload["timeouts"], {
            "handshake_seconds": 30,
            "fence_seconds": 30,
            "total_stream_seconds": 100,
        })
        self.assertTrue(payload["protected_entry"])
        self.assertFalse(payload["bare_execution_entry"])
        self.assertTrue(payload["logical_traffic_model_only"])
        self.assertTrue(payload["cost_model_only"])
        self.assertTrue(payload["host_stats_measured"])

    def test_geometry_tiers_and_seams(self):
        plan = iir19.tile_plan()
        self.assertEqual((plan["width"], plan["height"]), (37, 341))
        self.assertEqual((plan["tile_x"], plan["tile_y"]), (12, 85))
        self.assertEqual((plan["x_tiles"], plan["y_tiles"]), (4, 5))
        self.assertEqual(plan["x_seams"], [12, 24, 36])
        self.assertEqual(plan["y_seams"], [85, 170, 255, 340])
        self.assertEqual((plan["x_tail"], plan["y_tail"]), (1, 1))
        self.assertEqual(plan["x_ranges"],
                         [[0, 12], [12, 24], [24, 36], [36, 37]])
        self.assertEqual(plan["y_ranges"],
                         [[0, 85], [85, 170], [170, 255],
                          [255, 340], [340, 341]])
        big = iir19.tile_plan(512, 512, 85)
        self.assertEqual((big["x_tiles"], big["y_tiles"]), (43, 7))
        self.assertEqual((big["x_tail"], big["y_tail"]), (8, 2))
        self.assertEqual(len(big["x_seams"]), 42)
        self.assertEqual(len(big["y_seams"]), 6)
        self.assertEqual(iir19.capability_tiers(), [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ])
        for args in ((64, 64, 64), (128, 128, 85), (256, 256, 85),
                     (512, 341, 85), (341, 37, 85), (1024, 1024, 85),
                     (37, 341, 84), (37, 341, 0), (37.0, 341, 85),
                     (True, 341, 85)):
            with self.assertRaises(ValueError):
                iir19.tile_plan(*args)

    def test_fixed_budget_allocations_and_external_memory(self):
        alloc = iir19.allocations()
        self.assertEqual([e["purpose"] for e in alloc["entries"]],
                         list(iir19.BUFFER_PURPOSES))
        self.assertEqual([e["requested_bytes"] for e in alloc["entries"]],
                         [96, 49104, 49104, 24552, 98304, 49104])
        self.assertEqual(alloc["allocation_count"], 6)
        self.assertEqual(alloc["buffer_count"], 6)
        self.assertEqual(alloc["max_buffers"], 7)
        self.assertLessEqual(alloc["buffer_count"], 7)
        self.assertEqual(alloc["device_requested_bytes"], 122856)
        self.assertEqual(alloc["staging_requested_bytes"], 147408)
        self.assertEqual(alloc["total_requested_bytes"], 270264)
        self.assertEqual(alloc["budget_bytes"], 4194304)
        self.assertTrue(alloc["fits_budget"])
        self.assertEqual(alloc["budget_headroom_bytes"], 3924040)
        self.assertEqual(alloc["external_full_frame_bytes"], 454212)
        self.assertEqual(
            alloc["total_device_plus_external_requested_bytes"], 724476)
        self.assertTrue(alloc["model_only"])
        self.assertFalse(alloc["measured"])
        big = iir19.allocations(512, 512, 85)
        self.assertEqual([e["requested_bytes"] for e in big["entries"]],
                         [96, 522240, 522240, 36864, 1044576, 522240])
        self.assertEqual(big["device_requested_bytes"], 1081440)
        self.assertEqual(big["staging_requested_bytes"], 1566816)
        self.assertEqual(big["total_requested_bytes"], 2648256)
        self.assertTrue(big["fits_budget"])
        self.assertEqual(big["budget_headroom_bytes"], 1546048)
        self.assertEqual(big["external_full_frame_bytes"], 9437184)
        self.assertEqual(
            big["total_device_plus_external_requested_bytes"], 12085440)

    def test_transfer_sync_peak_cost_models(self):
        plan = iir19.tile_plan()
        transfer = iir19.transfer_model()
        self.assertEqual(transfer["coeffs_upload_bytes"], 96)
        self.assertEqual(transfer["tile_upload_bytes"], 757020)
        self.assertEqual(transfer["upload_bytes"], 757116)
        self.assertEqual(transfer["readback_bytes"], 605616)
        self.assertEqual(transfer["total_transfer_bytes"], 1362732)
        self.assertEqual(transfer["phases"]["vertical_backward"], {
            "upload_bytes": 2 * 151404,
            "readback_bytes": 151404,
        })
        sync = iir19.sync_model()
        self.assertEqual(sync["commands"], 18)
        self.assertEqual(sync["submissions"], 18)
        self.assertEqual(sync["fence_waits"], 18)
        self.assertEqual(sync["barriers"], 72)
        self.assertEqual(sync["barriers_per_tile"], 4)
        self.assertEqual(sync["barrier_breakdown"], {
            "upload_transfer_to_compute": 18,
            "carry_compute_to_compute_global": 18,
            "compute_to_transfer": 18,
            "transfer_to_host": 18,
        })
        self.assertEqual(sync["barriers_formula"], "4 * commands")
        self.assertEqual(sync["coeffs_upload_count"], 1)
        self.assertTrue(sync["coeffs_first_upload"])
        self.assertEqual(sync["coeffs_upload_bytes"], 96)
        self.assertIn("compute shader write",
                      sync["carry_global_dependency"])
        self.assertEqual(sync["timeouts"], {
            "handshake_seconds": 30,
            "fence_seconds": 30,
            "total_stream_seconds": 100,
        })
        self.assertEqual(sync["copies"], 42)
        self.assertEqual(sync["total_groups"], 148)
        self.assertFalse(sync["single_submission"])
        self.assertTrue(sync["multi_submission"])
        self.assertTrue(sync["tile_streaming"])
        self.assertTrue(sync["model_only"])
        self.assertFalse(sync["measured"])
        big_transfer = iir19.transfer_model(512, 512, 85)
        self.assertEqual(big_transfer["tile_upload_bytes"], 15728640)
        self.assertEqual(big_transfer["upload_bytes"], 15728736)
        self.assertEqual(big_transfer["readback_bytes"], 12582912)
        self.assertEqual(big_transfer["total_transfer_bytes"], 28311648)
        big_sync = iir19.sync_model(512, 512, 85)
        self.assertEqual(big_sync["commands"], 100)
        self.assertEqual(big_sync["submissions"], 100)
        self.assertEqual(big_sync["barriers"], 400)
        self.assertEqual(big_sync["barrier_breakdown"], {
            "upload_transfer_to_compute": 100,
            "carry_compute_to_compute_global": 100,
            "compute_to_transfer": 100,
            "transfer_to_host": 100,
        })
        self.assertEqual(big_sync["copies"], 208)
        self.assertEqual(big_sync["total_groups"], 2400)
        self.assertEqual(iir19.logical_traffic()["total_logical_bytes"],
                         1699884)
        self.assertEqual(iir19.logical_traffic(mode="reset-x")[
            "total_logical_bytes"], 1405260)
        self.assertEqual(iir19.logical_traffic(mode="reset-y")[
            "total_logical_bytes"], 1657260)
        self.assertEqual(iir19.logical_traffic(512, 512, 85)[
            "total_logical_bytes"], 35389440)
        self.assertEqual(iir19.logical_traffic(512, 512, 85, "reset-x")[
            "total_logical_bytes"], 29196288)
        self.assertEqual(iir19.logical_traffic(512, 512, 85, "reset-y")[
            "total_logical_bytes"], 34504704)
        with self.assertRaises(ValueError):
            iir19.logical_traffic(mode="bad")
        peak = iir19.peak_model()
        self.assertEqual(peak["external_full_frame_bytes"], 454212)
        self.assertEqual(peak["external_streaming_logical_bytes"], 454212)
        self.assertFalse(peak["external_full_frame_is_process_peak"])
        self.assertEqual(peak["write_final_output_serialization_bytes"],
                         151404)
        self.assertTrue(peak["write_final_output_serialization_excluded"])
        self.assertTrue(peak["plane_alive_during_write_final_output"])
        self.assertEqual(peak["external_excludes"],
                         list(iir19.EXTERNAL_EXCLUDES))
        self.assertFalse(peak["total_device_plus_external_is_process_peak"])
        self.assertEqual(peak["budget_headroom_bytes"], 3924040)
        self.assertTrue(peak["model_only"])
        self.assertFalse(peak["measured"])
        cost = iir19.cost_model()
        self.assertEqual(cost["logical_main_loop_bytes"], 1699884)
        self.assertEqual(cost["host_device_transfer_bytes"], 1362732)
        self.assertEqual(cost["total_data_movement_model_bytes"], 3062616)
        self.assertTrue(cost["model_only"])
        self.assertFalse(cost["measured"])
        self.assertTrue(cost["not_measured_timing"])
        self.assertEqual(iir19.cost_model(512, 512, 85)[
            "total_data_movement_model_bytes"], 63701088)
        self.assertEqual(iir19.budget(mode="reset-x")["mode"], "reset-x")
        self.assertEqual(plan["n_values"], 37851)

    def test_primary_input_wire_and_cpu_references(self):
        blob = iir19.encode_primary_input()
        self.assertEqual(len(blob), 136 + 2 * 37851 * 4)
        magic, version, w, h, strip, flags = struct.unpack_from(
            "<8s5I", blob, 0)
        self.assertEqual((magic, version, w, h, strip, flags),
                         (b"IIR10IN1", 1, 37, 341, 85, 15))
        self.assertEqual(struct.unpack_from("<3f", blob, 28),
                         (0.25, 0.5, 0.75))
        coeffs = struct.unpack_from("<24f", blob, 40)
        self.assertTrue(all(math.isfinite(c) for c in coeffs))
        exact = iir19.reference_full()
        reset_x = iir19.reference_reset_x()
        reset_y = iir19.reference_reset_y()
        self.assertEqual(len(exact), 37851)
        self.assertEqual(len(reset_x), 37851)
        self.assertEqual(len(reset_y), 37851)
        self.assertTrue(all(math.isfinite(v) for v in exact))
        self.assertNotEqual(reset_x, exact)
        self.assertNotEqual(reset_y, exact)
        self.assertNotEqual(reset_x, reset_y)
        self.assertEqual(iir19.reference_mode("exact"), exact)
        self.assertEqual(iir19.reference_mode("reset-x"), reset_x)
        self.assertEqual(iir19.reference_mode("reset-y"), reset_y)
        blob_out = iir19.pack_output(exact)
        self.assertTrue(iir19.compare_output(blob_out, exact)["exact"])
        for args in ((64, 64, 85), (37, 341, 84), (512, 341, 85)):
            with self.assertRaises(ValueError):
                iir19.reference_full(*args)
        with self.assertRaises(ValueError):
            iir19.compare_output(blob_out[:-4], exact)
        with self.assertRaises(ValueError):
            iir19.compare_output(blob_out, exact[:-1])
        with self.assertRaises(ValueError):
            iir19.compare_output(blob_out, exact, 512, 512)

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
        for seam in iir19.tile_plan()["x_seams"]:
            self.assertGreater(x_changes[seam - 1] + x_changes[seam], 0)
        _, y_changes = changes(reset_y)
        for seam in iir19.tile_plan()["y_seams"]:
            self.assertGreater(y_changes[seam - 1] + y_changes[seam], 0)

    def test_measured_stats_validation_and_mutations(self):
        for mode in iir19.MODES:
            stats = _synthetic_stats(mode)
            result = iir19.validate_measured_stats(stats)
            self.assertEqual(result["measured"]["submissions"], 18)
            self.assertEqual(result["measured"]["copies"], 42)
            self.assertEqual(result["measured"]["barriers"], 72)
            self.assertEqual(result["model"]["peak"]["budget_headroom_bytes"],
                             3924040)
        big = _synthetic_stats("exact", 512, 512, 85)
        big_result = iir19.validate_measured_stats(big)
        self.assertEqual(big_result["measured"]["submissions"], 100)
        self.assertEqual(big_result["measured"]["copies"], 208)
        self.assertEqual(big_result["measured"]["barriers"], 400)
        base = _synthetic_stats("exact")
        boundary = copy.deepcopy(base)
        boundary["timing"]["stream_wall_ms"] = 100000.0
        iir19.validate_measured_stats(boundary)
        equal_wait = copy.deepcopy(base)
        equal_wait["timing"]["fence_wait_ms_total"] = 1.0
        equal_wait["timing"]["elapsed_ms"] = 1.0
        iir19.validate_measured_stats(equal_wait)

        def mutate(fn):
            bad = copy.deepcopy(base)
            fn(bad)
            with self.assertRaises(ValueError):
                iir19.validate_measured_stats(bad)

        mutate(lambda s: s.__setitem__("mode", "bad"))
        mutate(lambda s: s.__setitem__("prototype", "iir18_tiled_v1"))
        mutate(lambda s: s.__setitem__("flags", 7))
        mutate(lambda s: s.__setitem__("active_mask", 3))
        mutate(lambda s: s.__setitem__("fused_fma", False))
        mutate(lambda s: s.__setitem__("strip_rows", 86))
        mutate(lambda s: s.__setitem__("tile_x", 11))
        mutate(lambda s: s.__setitem__("tile_y", 86))
        mutate(lambda s: s.__setitem__("x_tail", 2))
        mutate(lambda s: s.__setitem__("x_seams", [12, 24]))
        mutate(lambda s: s.__setitem__("reset_x", 0))
        mutate(lambda s: s.__setitem__("reset_y", 0))
        mutate(lambda s: s.__setitem__("negative_control", 0))
        mutate(lambda s: s.__setitem__("commands", 17))
        mutate(lambda s: s.__setitem__("barriers", 71))
        mutate(lambda s: s.__setitem__("barriers_per_tile", 3))
        mutate(lambda s: s["barrier_breakdown"].__setitem__(
            "carry_compute_to_compute_global", 17))
        mutate(lambda s: s["barrier_breakdown"].__setitem__(
            "upload_transfer_to_compute", True))
        mutate(lambda s: s.__setitem__("coeffs_upload_count", 0))
        mutate(lambda s: s.__setitem__("coeffs_first_upload", False))
        mutate(lambda s: s["timeouts"].__setitem__("total_stream_seconds", 99))
        mutate(lambda s: s["timeouts"].__setitem__("total_stream_seconds", True))
        mutate(lambda s: s["timeouts"].__setitem__("fence_seconds", True))
        mutate(lambda s: s.__setitem__("copies", 41))
        mutate(lambda s: s.__setitem__("submissions", True))
        mutate(lambda s: s.__setitem__("fence_waits", 17))
        mutate(lambda s: s.__setitem__("upload_bytes", 1))
        mutate(lambda s: s.__setitem__("readback_bytes", 1))
        mutate(lambda s: s.__setitem__("total_transfer_bytes", 1))
        mutate(lambda s: s.__setitem__("single_submission", True))
        mutate(lambda s: s.__setitem__("multi_submission", False))
        mutate(lambda s: s.__setitem__("tile_streaming", False))
        mutate(lambda s: s.__setitem__("full_frame_external", False))
        mutate(lambda s: s.__setitem__("fixed_vram_budget", False))
        mutate(lambda s: s.__setitem__("budget_bytes", 4 * 1024 * 1024 + 1))
        mutate(lambda s: s.__setitem__("budget_enforced", False))
        mutate(lambda s: s.__setitem__("budget_ok", False))
        mutate(lambda s: s.__setitem__("budget_headroom_bytes", 1))
        mutate(lambda s: s.__setitem__("budget_headroom_bytes", True))
        mutate(lambda s: s.__setitem__(
            "budget_headroom_bytes", float(s["budget_headroom_bytes"])))
        mutate(lambda s: s.__setitem__("buffer_count", 8))
        mutate(lambda s: s.__setitem__("max_buffers", 8))
        mutate(lambda s: s.__setitem__("allocation_count", 5))
        mutate(lambda s: s.__setitem__("requested_bytes_total", 1))
        mutate(lambda s: s.__setitem__("external_full_frame_bytes", 1))
        mutate(lambda s: s.__setitem__(
            "total_device_plus_external_peak_bytes", 1))
        mutate(lambda s: s.__setitem__(
            "total_device_plus_external_peak_bytes", True))
        mutate(lambda s: s.__setitem__(
            "total_device_plus_external_peak_bytes",
            float(s["total_device_plus_external_peak_bytes"])))
        mutate(lambda s: s.__setitem__("external_streaming_logical_bytes", 1))
        mutate(lambda s: s.__setitem__(
            "external_full_frame_is_process_peak", True))
        mutate(lambda s: s.__setitem__(
            "write_final_output_serialization_bytes", 1))
        mutate(lambda s: s.__setitem__(
            "write_final_output_serialization_bytes", True))
        mutate(lambda s: s.__setitem__(
            "write_final_output_serialization_excluded", False))
        mutate(lambda s: s.__setitem__(
            "plane_alive_during_write_final_output", False))
        mutate(lambda s: s.__setitem__("external_excludes", ["driver"]))
        mutate(lambda s: s.__setitem__("external_scope_note", "full peak"))
        mutate(lambda s: s.__setitem__(
            "total_device_plus_external_is_process_peak", True))
        mutate(lambda s: s.__setitem__(
            "total_device_plus_external_scope_note", "full peak"))
        mutate(lambda s: s.__setitem__("vendor_id", 0x1002))
        mutate(lambda s: s.__setitem__("heap_usage_is_peak", True))
        mutate(lambda s: s["buffer_reuse"].__setitem__(
            "carry_slot_reused_across_tiles_and_axes", 1))
        mutate(lambda s: s.__setitem__("external_arrays", ["frame", "plane"]))
        mutate(lambda s: s["model_vs_measured"].__setitem__(
            "cost_model", "measured"))
        mutate(lambda s: s.__setitem__("measurement_surface", "all measured"))
        mutate(lambda s: s.__setitem__("model_only", True))
        mutate(lambda s: s.__setitem__("measured", False))
        mutate(lambda s: s["allocs"][0].__setitem__("requested_bytes", 95))
        mutate(lambda s: s["allocs"][1].__setitem__("device_local", False))
        mutate(lambda s: s["allocs"][2].__setitem__(
            "allocation_bytes", 4 * 1024 * 1024 + 1))
        mutate(lambda s: s["allocs"][3].__setitem__(
            "allocation_bytes", True))
        mutate(lambda s: s["allocs"][4].__setitem__("peak_local_after", 1))
        mutate(lambda s: s["allocs"][4].__setitem__("active_bytes_after", 1))
        mutate(lambda s: s.__setitem__("device_local_peak_bytes", 1))
        mutate(lambda s: s.__setitem__("device_memory_peak_bytes", 1))
        mutate(lambda s: s["timing"].__setitem__("boundary", "fence only"))
        mutate(lambda s: s["timing"].__setitem__(
            "stream_wall_boundary", "stream only"))
        mutate(lambda s: s["timing"].__setitem__("timing_is_pure_wait", True))
        mutate(lambda s: s["timing"].__setitem__("elapsed_scope", "x"))
        mutate(lambda s: s["timing"].__setitem__("fence_wait_scope", "x"))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", 0))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", True))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", -1))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", 0.4))
        mutate(lambda s: s["timing"].__setitem__("elapsed_ms", 2.0))
        mutate(lambda s: s["timing"].__setitem__(
            "fence_wait_ms_total", 2.0))
        mutate(lambda s: s["timing"].__setitem__(
            "fence_wait_ms_total", 0))
        mutate(lambda s: s["timing"].__setitem__(
            "fence_wait_ms_total", -0.1))
        mutate(lambda s: s["timing"].__setitem__(
            "fence_wait_ms_total", True))
        mutate(lambda s: s["timing"].__setitem__("stream_wall_ms", 0.5))
        mutate(lambda s: s["timing"].__setitem__("stream_wall_ms", True))
        mutate(lambda s: s["timing"].__setitem__(
            "stream_wall_ms", 100000.1))
        mutate(lambda s: s["timing"].__setitem__(
            "submit_count", 17))
        mutate(lambda s: s["timing"].__setitem__(
            "fence_wait_count", 17))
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
            "max_memory_allocation_size", 2 ** 64))

    def test_stats_required_budget_and_no_bare_entry(self):
        host = (_HERE / "iir19_vulkan.cpp").read_text(encoding="utf-8")
        for token in (
                "if (!have_stats)",
                'throw std::runtime_error("--stats is required")',
                'throw std::runtime_error("--stats must not be empty")',
                '"--stats path is required and must not be empty"',
                "if (args.stats.empty())",
                "--stats <stats.json>",
                "DIR10_READY", "DIR10_DRAINED",
                "wait_for_stdin_byte('G'", "wait_for_stdin_byte('X'",
                "write_new_binary_file", "CREATE_NEW",
                "O_WRONLY | O_CREAT | O_EXCL", "FlushFileBuffers",
                "CloseHandle", "::fsync", "::close(fd)", "DeleteFileA",
                "::unlink", "validate_io_paths", "paths_alias",
                "normalized_path_key", "weakly_canonical", "equivalent",
                "refusing to overwrite", "precheck_stdin_pipe", "GetFileType",
                "maxMemoryAllocationSize == 0",
                "kDir19VramBudgetBytes = 4ULL * 1024ULL * 1024ULL",
                "kDir19MaxBuffers = 7u",
                "kDir19TotalStreamTimeoutNs",
                "100ULL * 1000ULL * 1000ULL * 1000ULL",
                "remaining_stream_ns", "remaining_ns == 0u",
                "fence_timeout_ns",
                "std::min<uint64_t>(kFenceWaitNs, remaining_ns)",
                "100 s host deadline",
                "single actual allocation exceeds fixed 4 MiB VRAM budget",
                "cumulative actual allocations exceed fixed 4 MiB VRAM budget",
                "requested buffers exceed fixed 4 MiB VRAM budget",
                "fixed_vram_budget", "budget_bytes", "budget_enforced",
                "budget_ok", "budget_headroom_bytes", "buffer_count",
                "allocation_count", "external_full_frame_bytes",
                "external_streaming_logical_bytes",
                "external_full_frame_is_process_peak",
                "write_final_output_serialization_bytes",
                "write_final_output_serialization_excluded",
                "plane_alive_during_write_final_output",
                "external_excludes", "external_scope_note",
                "external_arrays", "total_device_plus_external_peak_bytes",
                "total_device_plus_external_is_process_peak",
                "total_device_plus_external_scope_note",
                "multi_submission", "tile_streaming", "full_frame_external",
                "iir19_budget_v1", "iir19_horizontal_tile.spv",
                "iir19_vertical_tile.spv", "vkResetCommandBuffer",
                "vkResetFences", "vkQueueSubmit", "vkWaitForFences",
                "kFenceWaitNs = 30ULL", "std::chrono::seconds(30)",
                "barriers_per_tile", "barrier_breakdown",
                "carry_compute_to_compute_global", "coeffs_upload_count",
                "coeffs_first_upload", "timeouts", "stream_wall_ms",
                "stream_wall_boundary", "timing_is_pure_wait",
                "wait_end - submit_start", "wait_end - wait_start",
                "4u * expected_commands",
                "model_vs_measured", "measurement_surface",
                "copy_buffer(buf_tile_b_, 0u, buf_readback_, 0u, tile_bytes, false)",
                "buf_tile_a_ = create_buffer", "buf_tile_b_ = create_buffer",
                "buf_carry_ = create_buffer", "buf_upload_ = create_buffer",
                "buf_readback_ = create_buffer"):
            self.assertIn(token, host, token)
        self.assertEqual(host.count("gpu_wait_failed_ = true;"), 1)
        self.assertIn("plane remains in scope", host)
        for token in ("iir18", "DIR-18", "kDir18", "IIR18", "[--stats",
                      "if (args.stats.empty()) return;", "--no-handshake",
                      "--skip-handshake", "--unsafe", "mode must be full"):
            self.assertNotIn(token, host, token)
        for token in ('"input' + '_file"', '"output' + '_file"',
                      '"device' + '_name"'):
            self.assertNotIn(token, host)
        self.assertLess(host.index("precheck_stdin_pipe();"),
                        host.index("load_api_and_device(in);"))
        self.assertLess(host.index("validate_io_paths(args);"),
                        host.index("load_input(args.input);"))
        self.assertGreaterEqual(host.count("write_new_binary_file("), 3)
        self.assertIn('text.size(), "stats"', host)
        self.assertRegex(
            host,
            r"cmd_barrier\(\s*VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,\s*"
            r"VK_ACCESS_SHADER_WRITE_BIT,\s*"
            r"VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,\s*"
            r"VK_ACCESS_SHADER_READ_BIT \| VK_ACCESS_SHADER_WRITE_BIT\);")
        readme = (_HERE / "README.md").read_text(encoding="utf-8")
        for token in ("--stats <stats.json>", "`--stats` is mandatory",
                      "not a silent no-op", "fixed device VRAM budget",
                      "4 MiB", "six", "external host memory",
                      "reference_reset_x()", "reference_reset_y()",
                      "bit-for-bit", "model-only", "measured",
                      "submit-to-wait", "pure fence wait", "100 s",
                      "Carry global barrier", "coeffs_upload_count=1",
                      "3P streaming logical arrays",
                      "not a full-process host peak",
                      "P-byte serialization vector",
                      "plane remains in scope",
                      "Vulkan driver/runtime/allocator overhead"):
            self.assertIn(token, readme, token)
        self.assertEqual(readme.count("`--stats` is mandatory"), 1)
        self.assertNotIn("must be a non-empty independent path", readme)
        self.assertNotIn("[--stats", readme)

    def test_shaders_and_source_hygiene(self):
        hsh = (_HERE / "iir19_horizontal_tile.comp").read_text(
            encoding="utf-8")
        vsh = (_HERE / "iir19_vertical_tile.comp").read_text(
            encoding="utf-8")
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
        self.assertIn("tile_input.value", hsh)
        self.assertIn("tile_output.value", hsh)
        self.assertIn("tile_acc.value", vsh)
        self.assertIn("pc.x1 < pc.width && pc.reset_x == 0u", hsh)
        self.assertIn("pc.x0 > 0u && pc.reset_x == 0u", hsh)
        self.assertIn("pc.y1 < pc.height && pc.reset_y == 0u", vsh)
        self.assertIn("pc.y0 > 0u && pc.reset_y == 0u", vsh)
        for name in ("iir19_vulkan.cpp", "iir19_horizontal_tile.comp",
                     "iir19_vertical_tile.comp", "iir19.py",
                     "test_iir19.py", "interface.json", "README.md"):
            text = (_HERE / name).read_text(encoding="utf-8")
            for line in text.splitlines():
                if line.startswith("#!"):
                    continue
                self.assertIsNone(_ABS_PATH_RE.search(line),
                                  "%s: %s" % (name, line))
            for bad in ("input" + "_file", "output" + "_file",
                        "device" + "_name"):
                self.assertNotIn(bad, text, name)


if __name__ == "__main__":
    unittest.main()
