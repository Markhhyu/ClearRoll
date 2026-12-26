#!/usr/bin/env python3
"""Static synthetic tests for DIR-24 V24 iir24 module.

These tests exercise only pure-Python planning, models, CPU references and
stats validation on synthetic data.  They never start processes, compile
shaders/host, load Vulkan devices, touch the network or write files.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import math
from pathlib import Path
import re
import struct
import sys
import unittest

_HERE = Path(__file__).resolve().parent
_MODULE_PATH = _HERE / "iir24.py"
_MODULE_NAME = "_iir24_test_target"
_spec = importlib.util.spec_from_file_location(
    _MODULE_NAME, str(_MODULE_PATH))
if _spec is None or _spec.loader is None:
    raise RuntimeError("cannot load iir24.py from %s" % _MODULE_PATH)
iir24 = importlib.util.module_from_spec(_spec)
sys.modules[_MODULE_NAME] = iir24
_spec.loader.exec_module(iir24)
_CONTRACT_SECTIONS = iir24.model()["report_sections"]
_FULL_PROCESS_OWNER = _CONTRACT_SECTIONS["full_process"]["owner"]
_REFERENCE_OWNER = _CONTRACT_SECTIONS["correctness"][
    "reference_comparison_owner"]


TIER_EXPECT = {
    (37, 341, "device"): {
        "tile_x": 12, "tile_y": 85, "x_tiles": 4, "y_tiles": 5,
        "x_tail": 1, "y_tail": 1, "chunk_rows": 341, "chunk_count": 1,
        "max_chunk_bytes": 151404, "checkpoints_total_bytes": 0,
        "checkpoints_device_bytes": 16, "checkpoints_host_bytes": 0,
        "requested_total_bytes": 608488,
        "device_requested_bytes": 305584,
        "staging_requested_bytes": 302904,
        "external_arrays_bytes": 302808,
        "upload_bytes": 454308, "readback_bytes": 151404,
        "total_transfer_bytes": 605712, "copies": 4,
        "commands": 4, "submissions": 2, "barriers": 8,
        "host_pack_calls": 3, "host_pack_bytes": 454212,
        "host_unpack_calls": 1, "host_unpack_bytes": 151404,
        "map_calls": 2, "staging_blocks": 2,
        "max_requested_block_bytes": 302808,
    },
    (37, 341, "host"): {
        "tile_x": 12, "tile_y": 85, "x_tiles": 4, "y_tiles": 5,
        "x_tail": 1, "y_tail": 1, "chunk_rows": 341, "chunk_count": 1,
        "max_chunk_bytes": 151404, "checkpoints_total_bytes": 0,
        "checkpoints_device_bytes": 0, "checkpoints_host_bytes": 0,
        "requested_total_bytes": 613800,
        "device_requested_bytes": 308232,
        "staging_requested_bytes": 305568,
        "external_arrays_bytes": 302808,
        "upload_bytes": 454308, "readback_bytes": 151404,
        "total_transfer_bytes": 605712, "copies": 4,
        "commands": 4, "submissions": 2, "barriers": 8,
        "host_pack_calls": 3, "host_pack_bytes": 454212,
        "host_unpack_calls": 1, "host_unpack_bytes": 151404,
        "map_calls": 3, "staging_blocks": 3,
        "max_requested_block_bytes": 302808,
    },
    (512, 512, "device"): {
        "tile_x": 105, "tile_y": 105, "x_tiles": 5, "y_tiles": 5,
        "x_tail": 92, "y_tail": 92, "chunk_rows": 153, "chunk_count": 4,
        "max_chunk_bytes": 940032,
        "checkpoints_total_bytes": 110592,
        "checkpoints_device_bytes": 110592, "checkpoints_host_bytes": 0,
        "requested_total_bytes": 3907776,
        "device_requested_bytes": 2027616,
        "staging_requested_bytes": 1880160,
        "external_arrays_bytes": 6291456,
        "upload_bytes": 9437280, "readback_bytes": 3145728,
        "total_transfer_bytes": 12583008, "copies": 13,
        "commands": 16, "submissions": 8, "barriers": 32,
        "host_pack_calls": 12, "host_pack_bytes": 9437184,
        "host_unpack_calls": 4, "host_unpack_bytes": 3145728,
        "map_calls": 2, "staging_blocks": 2,
        "max_requested_block_bytes": 1880064,
    },
    (512, 512, "host"): {
        "tile_x": 105, "tile_y": 105, "x_tiles": 5, "y_tiles": 5,
        "x_tail": 92, "y_tail": 92, "chunk_rows": 153, "chunk_count": 4,
        "max_chunk_bytes": 940032,
        "checkpoints_total_bytes": 110592,
        "checkpoints_device_bytes": 0, "checkpoints_host_bytes": 110592,
        "requested_total_bytes": 3870912,
        "device_requested_bytes": 1953888,
        "staging_requested_bytes": 1917024,
        "external_arrays_bytes": 6402048,
        "upload_bytes": 9547872, "readback_bytes": 3256320,
        "total_transfer_bytes": 12804192, "copies": 19,
        "commands": 16, "submissions": 8, "barriers": 38,
        "host_pack_calls": 15, "host_pack_bytes": 9547776,
        "host_unpack_calls": 7, "host_unpack_bytes": 3256320,
        "map_calls": 3, "staging_blocks": 3,
        "max_requested_block_bytes": 1880064,
    },
    (1024, 1024, "device"): {
        "tile_x": 52, "tile_y": 52, "x_tiles": 20, "y_tiles": 20,
        "x_tail": 36, "y_tail": 36, "chunk_rows": 45, "chunk_count": 23,
        "max_chunk_bytes": 552960,
        "checkpoints_total_bytes": 1622016,
        "checkpoints_device_bytes": 1622016, "checkpoints_host_bytes": 0,
        "requested_total_bytes": 3907776,
        "device_requested_bytes": 2801760,
        "staging_requested_bytes": 1106016,
        "external_arrays_bytes": 25165824,
        "upload_bytes": 37748832, "readback_bytes": 12582912,
        "total_transfer_bytes": 50331744, "copies": 70,
        "commands": 92, "submissions": 46, "barriers": 184,
        "host_pack_calls": 69, "host_pack_bytes": 37748736,
        "host_unpack_calls": 23, "host_unpack_bytes": 12582912,
        "map_calls": 2, "staging_blocks": 2,
        "max_requested_block_bytes": 1622016,
    },
    (1024, 1024, "host"): {
        "tile_x": 52, "tile_y": 52, "x_tiles": 20, "y_tiles": 20,
        "x_tail": 36, "y_tail": 36, "chunk_rows": 45, "chunk_count": 23,
        "max_chunk_bytes": 552960,
        "checkpoints_total_bytes": 1622016,
        "checkpoints_device_bytes": 0, "checkpoints_host_bytes": 1622016,
        "requested_total_bytes": 2433216,
        "device_requested_bytes": 1253472,
        "staging_requested_bytes": 1179744,
        "external_arrays_bytes": 26787840,
        "upload_bytes": 39370848, "readback_bytes": 14204928,
        "total_transfer_bytes": 53575776, "copies": 114,
        "commands": 92, "submissions": 46, "barriers": 228,
        "host_pack_calls": 91, "host_pack_bytes": 39370752,
        "host_unpack_calls": 45, "host_unpack_bytes": 14204928,
        "map_calls": 3, "staging_blocks": 3,
        "max_requested_block_bytes": 1105920,
    },
    (2048, 2048, "host"): {
        "tile_x": 25, "tile_y": 25, "x_tiles": 82, "y_tiles": 82,
        "x_tail": 23, "y_tail": 23, "chunk_rows": 35, "chunk_count": 59,
        "max_chunk_bytes": 860160,
        "checkpoints_total_bytes": 8552448,
        "checkpoints_device_bytes": 0, "checkpoints_host_bytes": 8552448,
        "requested_total_bytes": 3883200,
        "device_requested_bytes": 2015328,
        "staging_requested_bytes": 1867872,
        "external_arrays_bytes": 109215744,
        "upload_bytes": 159547488, "readback_bytes": 58884096,
        "total_transfer_bytes": 218431584, "copies": 294,
        "commands": 236, "submissions": 118, "barriers": 588,
        "host_pack_calls": 235, "host_pack_bytes": 159547392,
        "host_unpack_calls": 117, "host_unpack_bytes": 58884096,
        "map_calls": 3, "staging_blocks": 3,
        "max_requested_block_bytes": 1720320,
    },
    (1021, 1031, "device"): {
        "tile_x": 51, "tile_y": 51, "x_tiles": 21, "y_tiles": 21,
        "x_tail": 1, "y_tail": 11, "chunk_rows": 47, "chunk_count": 22,
        "max_chunk_bytes": 575844,
        "checkpoints_total_bytes": 1543752,
        "checkpoints_device_bytes": 1543752, "checkpoints_host_bytes": 0,
        "requested_total_bytes": 3920832,
        "device_requested_bytes": 2769048,
        "staging_requested_bytes": 1151784,
        "external_arrays_bytes": 25263624,
        "upload_bytes": 37895532, "readback_bytes": 12631812,
        "total_transfer_bytes": 50527344, "copies": 67,
        "commands": 88, "submissions": 44, "barriers": 176,
        "host_pack_calls": 66, "host_pack_bytes": 37895436,
        "host_unpack_calls": 22, "host_unpack_bytes": 12631812,
        "map_calls": 2, "staging_blocks": 2,
        "max_requested_block_bytes": 1543752,
    },
    (1021, 1031, "host"): {
        "tile_x": 51, "tile_y": 51, "x_tiles": 21, "y_tiles": 21,
        "x_tail": 1, "y_tail": 11, "chunk_rows": 47, "chunk_count": 22,
        "max_chunk_bytes": 575844,
        "checkpoints_total_bytes": 1543752,
        "checkpoints_device_bytes": 0, "checkpoints_host_bytes": 1543752,
        "requested_total_bytes": 2524104,
        "device_requested_bytes": 1298808,
        "staging_requested_bytes": 1225296,
        "external_arrays_bytes": 26807376,
        "upload_bytes": 39439284, "readback_bytes": 14175564,
        "total_transfer_bytes": 53614848, "copies": 109,
        "commands": 88, "submissions": 44, "barriers": 218,
        "host_pack_calls": 87, "host_pack_bytes": 39439188,
        "host_unpack_calls": 43, "host_unpack_bytes": 14175564,
        "map_calls": 3, "staging_blocks": 3,
        "max_requested_block_bytes": 1151688,
    },
}


def _expected_barrier_breakdown(plan):
    k = plan["chunk_count"]
    if plan["checkpoint_store"] == "device":
        return {
            "upload_transfer_to_compute": 2 * k,
            "compute_global": 4 * k,
            "compute_to_transfer": k,
            "transfer_to_host": k,
        }
    return {
        "upload_transfer_to_compute": 2 * k,
        "compute_global": 4 * k,
        "compute_to_transfer": 2 * k - 1,
        "transfer_to_host": 2 * k - 1,
    }


def _expected_copy_breakdown(plan):
    k = plan["chunk_count"]
    host = plan["checkpoint_store"] == "host"
    return {
        "coeffs": 1,
        "phase_a_frame_upload": k,
        "phase_b_frame_old_upload": k,
        "phase_b_readback": k,
        "checkpoint_readback": (k - 1) if host else 0,
        "checkpoint_upload": (k - 1) if host else 0,
    }


def _synthetic_stats(width=512, height=512, mode="exact", variant="auto",
                     repeat_count=1):
    plan = iir24.tile_plan(width, height, iir24.STRIP_ROWS, variant)
    scale = repeat_count
    w, h = plan["width"], plan["height"]
    p = plan["n_bytes"]
    store_device = plan["checkpoint_store"] == "device"
    allocs = []
    total_alloc = 0
    total_local = 0
    for entry in plan["entries"]:
        allocated = entry["requested_bytes"]
        total_alloc += allocated
        if entry["device_local"]:
            total_local += allocated
        allocs.append({
            "purpose": entry["purpose"],
            "requested_bytes": entry["requested_bytes"],
            "allocation_bytes": allocated,
            "memory_type_index": 0 if entry["device_local"] else 1,
            "heap_index": 0 if entry["device_local"] else 1,
            "device_local": entry["device_local"],
            "active_bytes_after": total_alloc,
            "peak_bytes_after": total_alloc,
            "active_local_after": total_local,
            "peak_local_after": total_local,
        })
    elapsed = 10.0 * scale
    fence_ms = 5.0 * scale
    map_ms = 1.0
    unmap_ms = 1.0
    pack_ms = 2.0 * scale
    unpack_ms = 2.0 * scale
    stream_wall = 15.0 * scale + 2.0
    drain_ms = 1.0
    timing = {
        "boundary": iir24.BOUNDARY,
        "stream_wall_boundary": iir24.STREAM_WALL_BOUNDARY,
        "timing_is_pure_wait": False,
        "elapsed_scope": iir24.ELAPSED_SCOPE,
        "fence_wait_scope": iir24.FENCE_WAIT_SCOPE,
        "stream_wall_scope": iir24.STREAM_WALL_SCOPE,
        "elapsed_ms": elapsed,
        "fence_wait_ms_total": fence_ms,
        "submit_count": plan["submissions"] * scale,
        "fence_wait_count": plan["fence_waits"] * scale,
        "map_ms_total": map_ms,
        "unmap_ms_total": unmap_ms,
        "host_pack_ms_total": pack_ms,
        "host_unpack_ms_total": unpack_ms,
        "host_pack_includes_first_coeff_load": True,
        "timing_components_note": iir24.TIMING_COMPONENTS_NOTE,
        "stream_wall_ms": stream_wall,
        "timing_components_precision_ms": (
            iir24.TIMING_COMPONENTS_PRECISION_MS),
    }
    max_allocated = max(a["allocation_bytes"] for a in allocs)
    stats = {
        "result": "ok",
        "prototype": iir24.PROTOTYPE,
        "module": iir24.MODULE_NAME,
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "mode": mode,
        "width": w,
        "height": h,
        "strip_rows": plan["strip_rows"],
        "strip_count": plan["y_tiles"],
        "lines": plan["lines"],
        "row_lines": plan["row_lines"],
        "flags": iir24.FLAGS_REQUIRED,
        "active_mask": iir24.ACTIVE_MASK_REQUIRED,
        "fused_fma": True,
        "input_format": iir24.INPUT_FORMAT,
        "output_format": iir24.OUTPUT_FORMAT,
        "output_count": plan["n_values"],
        "output_bytes": p,
        "tile_x": plan["tile_x"],
        "tile_y": plan["tile_y"],
        "dynamic_tiling": {
            "mode": plan["mode"],
            "dynamic": plan["dynamic"],
            "budget_bytes": iir24.BUDGET_BYTES,
            "budget_safety_margin_bytes": (
                iir24.BUDGET_SAFETY_MARGIN_BYTES),
            "requested_budget_limit_bytes": (
                iir24.REQUESTED_BUDGET_LIMIT_BYTES),
            "tile_x": plan["tile_x"],
            "tile_y": plan["tile_y"],
            "x_tiles": plan["x_tiles"],
            "y_tiles": plan["y_tiles"],
            "x_tail": plan["x_tail"],
            "y_tail": plan["y_tail"],
            "checkpoint_store": plan["checkpoint_store"],
            "chunk_rows": plan["chunk_rows"],
            "chunk_count": plan["chunk_count"],
            "max_chunk_bytes": plan["max_chunk_bytes"],
            "checkpoint_state_bytes": plan["checkpoint_state_bytes"],
            "checkpoints_total_bytes": plan["checkpoints_total_bytes"],
            "checkpoints_device_bytes": plan["checkpoints_device_bytes"],
            "checkpoints_host_bytes": plan["checkpoints_host_bytes"],
            "external_arrays_bytes": plan["external_arrays_bytes"],
        },
        "x_tiles": plan["x_tiles"],
        "y_tiles": plan["y_tiles"],
        "x_tail": plan["x_tail"],
        "y_tail": plan["y_tail"],
        "x_seams": list(plan["x_seams"]),
        "y_seams": list(plan["y_seams"]),
        "reset_x": mode == "reset-x",
        "reset_y": mode == "reset-y",
        "negative_control": mode != "exact",
        "protected_entry": True,
        "bare_execution_entry": False,
        "transfer": {
            "upload_bytes": plan["upload_bytes"] * scale,
            "readback_bytes": plan["readback_bytes"] * scale,
            "total_transfer_bytes": plan["total_transfer_bytes"] * scale,
            "copies": plan["copies"] * scale,
            "copy_breakdown": {
                k: v * scale
                for k, v in _expected_copy_breakdown(plan).items()},
            "coeffs_copy_count": scale,
            "tile_upload_bytes": (plan["upload_bytes"] - 96) * scale,
            "tile_readback_bytes": plan["readback_bytes"] * scale,
        },
        "unpack": {
            "map_calls": plan["map_calls"],
            "unmap_calls": plan["unmap_calls"],
            "host_map_calls": plan["map_calls"],
            "host_unmap_calls": plan["unmap_calls"],
            "host_pack_calls": plan["host_pack_calls"] * scale,
            "host_pack_bytes": plan["host_pack_bytes"] * scale,
            "host_unpack_calls": plan["host_unpack_calls"] * scale,
            "host_unpack_bytes": plan["host_unpack_bytes"] * scale,
            "host_pack_includes_first_coeff_load": True,
            "persistent_mapping": True,
            "staging_blocks": plan["staging_blocks"],
        },
        "sync": {
            "commands": plan["commands"] * scale,
            "submissions": plan["submissions"] * scale,
            "fence_waits": plan["fence_waits"] * scale,
            "barriers": plan["barriers"] * scale,
            "barrier_breakdown": {
                k: v * scale
                for k, v in _expected_barrier_breakdown(plan).items()},
            "chunk_count": plan["chunk_count"],
            "chunk_rows": plan["chunk_rows"],
            "submissions_formula": "2*chunk_count",
            "commands_formula": "4*chunk_count",
            "barriers_formula": plan["barriers_formula"],
            "protected_handshake": list(iir24.HANDSHAKE),
        },
        "batching": {
            "chunk_count": plan["chunk_count"],
            "chunk_rows": plan["chunk_rows"],
            "max_chunk_bytes": plan["max_chunk_bytes"],
            "checkpoint_store": plan["checkpoint_store"],
            "submissions_formula": "2*chunk_count",
            "persistent_staging_mapping": True,
            "staging_blocks": plan["staging_blocks"],
            "chunked_staging": True,
            "map_calls": plan["map_calls"],
            "unmap_calls": plan["unmap_calls"],
            "host_pack_calls": plan["host_pack_calls"] * scale,
            "host_pack_bytes": plan["host_pack_bytes"] * scale,
            "host_unpack_calls": plan["host_unpack_calls"] * scale,
            "host_unpack_bytes": plan["host_unpack_bytes"] * scale,
        },
        "buffer_reuse": {
            "band_acc_reused_across_chunks_and_phases": True,
            "checkpoints_gpu_resident": store_device,
            "backward_carry_gpu_resident": True,
            "staging_reused_across_chunks": True,
            "external_old_acc_in_place": True,
        },
        "drain": {"drain_ms": drain_ms, "drain_scope": iir24.DRAIN_SCOPE},
        "full_process": {
            "stream_wall_ms": stream_wall,
            "stream_wall_boundary": iir24.STREAM_WALL_BOUNDARY,
            "stream_plus_drain_ms": stream_wall + drain_ms,
            "full_process_measured_in_host": False,
            "full_process_owner": _FULL_PROCESS_OWNER,
            "full_process_note": iir24.FULL_PROCESS_NOTE,
        },
        "correctness": {
            "verification_surface": "none",
            "host_output_finite_checked": True,
            "reference_comparison_owner": _REFERENCE_OWNER,
            "correctness_separate_from_timing": True,
            "correctness_note": iir24.CORRECTNESS_NOTE,
        },
        "timing": timing,
        "fixed_vram_budget": True,
        "budget_bytes": iir24.BUDGET_BYTES,
        "budget_safety_margin_bytes": iir24.BUDGET_SAFETY_MARGIN_BYTES,
        "requested_budget_limit_bytes": iir24.REQUESTED_BUDGET_LIMIT_BYTES,
        "budget_ok": True,
        "budget_headroom_bytes": iir24.BUDGET_BYTES - total_alloc,
        "requested_headroom_bytes": plan["requested_headroom_bytes"],
        "cumulative_budget_scope": iir24.CUMULATIVE_BUDGET_SCOPE,
        "buffer_count": len(allocs),
        "max_buffers": iir24.MAX_BUFFERS,
        "allocation_count": len(allocs),
        "requested_bytes_total": sum(
            e["requested_bytes"] for e in plan["entries"]),
        "device_memory_peak_bytes": total_alloc,
        "device_local_peak_bytes": total_local,
        "allocs": allocs,
        "external_arrays": list(plan["external_arrays"]),
        "external_arrays_bytes": plan["external_arrays_bytes"],
        "external_arrays_breakdown": dict(
            plan["external_arrays_breakdown"]),
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes": p,
        "write_final_output_serialization_excluded": True,
        "frame_and_old_acc_alive_during_write_final_output": True,
        "external_excludes": list(iir24.EXTERNAL_EXCLUDES),
        "external_scope_note": iir24.EXTERNAL_SCOPE_NOTE,
        "total_device_plus_external_peak_bytes": (
            total_alloc + plan["external_arrays_bytes"]),
        "total_device_plus_external_is_process_peak": False,
        "total_device_plus_external_scope_note": (
            iir24.TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE),
        "heap_usage_supported": False,
        "heap_usage_is_peak": False,
        "heap_usage_snapshot_note": iir24._HEAP_USAGE_NOTE,
        "memory_budget_extension_enabled": False,
        "heaps": [{
            "heap_index": 0,
            "size_bytes": iir24.BUDGET_BYTES,
            "device_local": True,
            "heap_usage_bytes": None,
            "heap_budget_bytes": None,
        }],
        "caps": {
            "max_storage_buffer_range": plan["max_requested_block_bytes"],
            "max_compute_work_group_count_x": max(
                plan["hgroups_max"], plan["vgroups_max"]),
            "max_compute_work_group_size_x": iir24.WORKGROUP_SIZE,
            "max_compute_shared_memory_size": 1,
            "max_memory_allocation_size": max_allocated,
        },
        "timeouts": dict(iir24.TIMEOUTS),
        "verification_surface": "none",
        "vendor_id": 0x10DE,
        "api_version": 4200000,
        "queue_family_index": 0,
        "memory_type_candidates": {
            "device_local_first_flags_match": 0,
            "staging_first_flags_match": 1,
            "authoritative_source": (
                iir24.MEMORY_TYPE_CANDIDATES_AUTHORITATIVE),
            "note": iir24.MEMORY_TYPE_CANDIDATES_NOTE,
        },
        "model_vs_measured": dict(iir24.MODEL_VS_MEASURED),
        "measurement_surface": iir24.MEASUREMENT_SURFACE,
        "repeat_verification": {
            "repeat_count": scale,
            "same_process": True,
            "fixed_workload": True,
            "input_restored_each_repeat": scale > 1,
            "coeffs_uploaded_each_repeat": True,
            "repeat_identical": True,
            "repeat_mismatch_words_total": 0,
            "phase_a_b_include_transfer_and_wait": True,
            "phase_a_b_scope_note": iir24.PHASE_AB_SCOPE_NOTE,
            "restore_ms_total": 0.5 * scale if scale > 1 else 0.0,
            "compare_ms_total": 0.1 * scale if scale > 1 else 0.0,
            "restore_array_bytes": p if scale > 1 else 0,
            "reference_array_bytes": p if scale > 1 else 0,
            "verification_only_host_arrays_note": (
                iir24.REPEAT_VERIFICATION_NOTE),
            "repeats": [{
                "index": index,
                "phase_a_ms": 6.0,
                "phase_b_ms": 8.0,
                "repeat_wall_ms": 14.0,
                "restore_ms": 0.5 if scale > 1 else 0.0,
                "pack_ms": 2.0,
                "unpack_ms": 2.0,
                "elapsed_ms": 10.0,
                "fence_wait_ms": 5.0,
                "commands": plan["commands"],
                "submissions": plan["submissions"],
                "fence_waits": plan["fence_waits"],
                "barriers": plan["barriers"],
                "copies": plan["copies"],
                "upload_bytes": plan["upload_bytes"],
                "readback_bytes": plan["readback_bytes"],
                "host_pack_calls": plan["host_pack_calls"],
                "host_pack_bytes": plan["host_pack_bytes"],
                "host_unpack_calls": plan["host_unpack_calls"],
                "host_unpack_bytes": plan["host_unpack_bytes"],
                "mismatch_words": 0,
                "identical_to_first": True,
            } for index in range(scale)],
        },
        "timing_breakdown": {
            "phase_a_wall_ms": 6.0 * scale,
            "phase_b_wall_ms": 8.0 * scale,
            "phase_a_scope": iir24.PHASE_A_SCOPE,
            "phase_b_scope": iir24.PHASE_B_SCOPE,
            "transfer_unpack": {
                "upload_bytes": plan["upload_bytes"] * scale,
                "readback_bytes": plan["readback_bytes"] * scale,
                "total_transfer_bytes": (
                    plan["total_transfer_bytes"] * scale),
                "copies": plan["copies"] * scale,
                "map_ms_total": map_ms,
                "unmap_ms_total": unmap_ms,
                "pack_ms_total": pack_ms,
                "unpack_ms_total": unpack_ms,
                "note": (
                    "copy payload bytes are measured; GPU copy time is inside "
                    "elapsed_ms and is not separable from compute on this "
                    "queue; host pack/unpack/map/unmap milliseconds are "
                    "separate"),
            },
            "sync": {
                "elapsed_ms": elapsed,
                "fence_wait_ms_total": fence_ms,
                "submissions": plan["submissions"] * scale,
                "fence_waits": plan["fence_waits"] * scale,
                "barriers": plan["barriers"] * scale,
                "note": (
                    "submit-to-wait elapsed includes submitted copies, "
                    "barriers, dispatches and fence wait; pure fence wait is "
                    "separate"),
            },
            "drain": {"drain_ms": drain_ms},
            "stream_wall_ms": stream_wall,
            "stream_plus_drain_ms": stream_wall + drain_ms,
            "guard_windows_ms": {
                "ready_after_ms": 6000, "drained_after_ms": 1450,
                "total_ms": 7450, "measured_in_host": False,
                "owner": "coordinator_external_measurement"},
            "process_whole": {
                "full_process_ms": None, "measured_in_host": False,
                "owner": "coordinator_external_measurement",
                "includes_guard_windows": True},
            "original_screening_5pct": {
                "policy": (
                    "per-pair full-process reduction >= 5% reported "
                    "separately"),
                "reported_separately": True, "measured_here": False,
                "owner": "coordinator_qa"},
            "note": iir24.TIMING_BREAKDOWN_NOTE,
        },
        "model_only": False,
        "measured": True,
    }
    return stats


class InterfaceTests(unittest.TestCase):
    def test_interface_json_matches_interface_list(self):
        on_disk = json.loads(
            (_HERE / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk, iir24.interface_list())

    def test_interface_contract(self):
        iface = iir24.interface_list()
        self.assertEqual(iface["modes"], ["exact", "reset-x", "reset-y"])
        self.assertEqual(iface["variants"], ["auto", "device", "host"])
        self.assertEqual(iface["checkpoint_stores"], ["device", "host"])
        self.assertEqual(iface["default_variant"], "auto")
        self.assertEqual(iface["budget_bytes"], 4 * 1024 * 1024)
        self.assertEqual(
            iface["requested_budget_limit_bytes"], 3932160)
        self.assertIn("--stats", iface["cli"])
        self.assertIn("--variant auto|device|host", iface["cli"])
        self.assertIn("--repeat 1..8", iface["cli"])
        self.assertTrue(iface["stats_required"])
        self.assertFalse(iface["stats_optional"])
        self.assertTrue(iface["stats_nonempty"])
        self.assertTrue(iface["stats_independent"])
        self.assertEqual(
            [t["width"] for t in iface["capability_tiers"]],
            [37, 512, 1024, 2048, 1021])
        self.assertEqual(
            [t["height"] for t in iface["capability_tiers"]],
            [341, 512, 1024, 2048, 1031])
        self.assertEqual(iface["balanced_repeat_sequence"],
                         list(iir24.BALANCED_REPEAT_SEQUENCE))
        self.assertEqual(iface["max_repeats"], iir24.MAX_REPEATS)
        self.assertTrue(iface["same_process_fixed_workload_repeats"])
        self.assertTrue(iface["timing_breakdown_separate"])
        self.assertTrue(
            iface["original_screening_5pct_reported_separately"])
        self.assertEqual(
            iface["guard_windows_ms"], iir24.GUARD_WINDOWS_MS)
        self.assertFalse(iface["candidate_policy"]["measured_here"])
        self.assertTrue(iface["candidate_policy"]["noise_judged_separately"])


class PlanTests(unittest.TestCase):
    def test_expected_plans(self):
        for (w, h, store), want in TIER_EXPECT.items():
            with self.subTest(w=w, h=h, store=store):
                variant = "device" if store == "device" else "host"
                plan = iir24.tile_plan(
                    w, h, iir24.STRIP_ROWS, variant)
                self.assertEqual(plan["checkpoint_store"], store)
                for key, value in want.items():
                    if key == "copies":
                        self.assertEqual(plan["copies"], value)
                    else:
                        self.assertEqual(
                            plan[key], value, msg=key)
                self.assertLessEqual(
                    plan["requested_total_bytes"],
                    iir24.REQUESTED_BUDGET_LIMIT_BYTES)
                self.assertEqual(
                    plan["requested_total_bytes"],
                    sum(e["requested_bytes"] for e in plan["entries"]))
                self.assertEqual(
                    plan["device_requested_bytes"] +
                    plan["staging_requested_bytes"],
                    plan["requested_total_bytes"])
                self.assertLessEqual(
                    plan["max_requested_block_bytes"],
                    iir24.REQUESTED_BUDGET_LIMIT_BYTES)
                self.assertEqual(
                    plan["external_arrays_bytes"],
                    sum(plan["external_arrays_breakdown"].values()))
                self.assertEqual(
                    plan["requested_headroom_bytes"],
                    iir24.REQUESTED_BUDGET_LIMIT_BYTES -
                    plan["requested_total_bytes"])
                self.assertEqual(
                    plan["total_transfer_bytes"],
                    plan["upload_bytes"] + plan["readback_bytes"])
                self.assertEqual(
                    plan["copies"],
                    sum(plan["copy_breakdown"].values()))
                self.assertEqual(
                    plan["barriers"],
                    sum(plan["barrier_breakdown"].values()))
                self.assertEqual(plan["submissions"], 2 * plan["chunk_count"])
                self.assertEqual(plan["fence_waits"], plan["submissions"])
                self.assertEqual(plan["commands"], 4 * plan["chunk_count"])

    def test_auto_resolution(self):
        for w, h in ((37, 341), (512, 512), (1024, 1024),
                     (1021, 1031)):
            with self.subTest(w=w, h=h):
                plan = iir24.tile_plan(w, h, 85, "auto")
                self.assertEqual(plan["variant"], "auto")
                self.assertEqual(plan["checkpoint_store"], "device")
        plan = iir24.tile_plan(2048, 2048, 85, "auto")
        self.assertEqual(plan["variant"], "auto")
        self.assertEqual(plan["checkpoint_store"], "host")
        with self.assertRaises(ValueError):
            iir24.tile_plan(2048, 2048, 85, "device")
        self.assertEqual(
            iir24.tile_plan(2048, 2048, 85, "host")["checkpoint_store"],
            "host")

    def test_chunk_geometry_and_checkpoints(self):
        for (w, h, store) in TIER_EXPECT:
            plan = iir24.tile_plan(
                w, h, 85, "device" if store == "device" else "host")
            chunks = plan["chunks"]
            self.assertEqual(len(chunks), plan["chunk_count"])
            self.assertEqual(chunks[0]["y0"], 0)
            self.assertEqual(chunks[-1]["y1"], h)
            for index, chunk in enumerate(chunks):
                self.assertEqual(chunk["index"], index)
                self.assertLess(chunk["y0"], chunk["y1"])
                self.assertLessEqual(chunk["rows"], plan["chunk_rows"])
                self.assertEqual(chunk["bytes"], chunk["rows"] * w * 12)
                if index:
                    self.assertEqual(chunk["y0"], chunks[index - 1]["y1"])
            self.assertEqual(
                plan["max_chunk_bytes"],
                max(c["bytes"] for c in chunks))
            self.assertEqual(
                plan["checkpoints_total_bytes"],
                (plan["chunk_count"] - 1) * w * 72)
            if store == "device":
                self.assertEqual(
                    plan["checkpoints_device_bytes"],
                    max(16, plan["checkpoints_total_bytes"]))
            else:
                self.assertEqual(
                    plan["checkpoints_host_bytes"],
                    plan["checkpoints_total_bytes"])
                self.assertEqual(plan["fwd_state_bytes"], w * 72)
                self.assertEqual(plan["staging_ckpt_bytes"], w * 72)

    def test_host_device_fixed_chunking(self):
        for w, h in ((37, 341), (512, 512), (1024, 1024),
                     (1021, 1031)):
            with self.subTest(w=w, h=h):
                device = iir24.tile_plan(w, h, 85, "device")
                host = iir24.tile_plan(w, h, 85, "host")
                self.assertEqual(device["chunk_rows"], host["chunk_rows"])
                self.assertEqual(device["chunk_count"], host["chunk_count"])
                self.assertEqual(
                    device["max_chunk_bytes"], host["max_chunk_bytes"])
                self.assertEqual(device["tile_x"], host["tile_x"])
                self.assertEqual(device["tile_y"], host["tile_y"])
                # _chunk_plan itself, not only tile_plan, uses common rows.
                d_rows, d_chunks, _ = iir24._chunk_plan(w, h, "device")
                h_rows, h_chunks, _ = iir24._chunk_plan(w, h, "host")
                self.assertEqual(d_rows, h_rows)
                self.assertEqual(len(d_chunks), len(h_chunks))
                self.assertEqual(
                    [c["bytes"] for c in d_chunks],
                    [c["bytes"] for c in h_chunks])
        # 2048x2048: device infeasible; auto/host use independent host max.
        self.assertEqual(
            iir24.tile_plan(2048, 2048, 85, "host")["chunk_rows"], 35)
        self.assertEqual(
            iir24.tile_plan(2048, 2048, 85, "auto")["chunk_rows"], 35)
        with self.assertRaises(ValueError):
            iir24.tile_plan(2048, 2048, 85, "device")
        with self.assertRaises(ValueError):
            iir24._chunk_plan(2048, 2048, "device")
        iso = iir24.single_variable_isolations(1024, 1024)
        self.assertTrue(iso["single_variable"])
        self.assertTrue(iso["chunk_plan_fixed"])
        self.assertEqual(
            iso["control_summary"]["chunk_rows"],
            iso["treatment_summary"]["chunk_rows"])

    def test_common_chunking_counterexample(self):
        expected = {
            (37, 341): (341, 341, True, True, False),
            (512, 512): (153, 155, True, False, True),
            (1024, 1024): (45, 75, True, False, True),
            (1021, 1031): (47, 75, True, False, True),
        }
        for (w, h), (common, host_only, host_fits, device_fits,
                     differs) in (
                expected.items()):
            with self.subTest(w=w, h=h):
                c = iir24.common_chunking_counterexample(w, h)
                self.assertEqual(c["common_rows"], common)
                self.assertEqual(c["device_rows"], common)
                self.assertEqual(c["host_rows"], common)
                self.assertEqual(c["host_only_max_rows"], host_only)
                self.assertEqual(
                    c["host_only_differs_from_common"], differs)
                self.assertEqual(
                    c["host_only_fits_host_budget"], host_fits)
                self.assertEqual(
                    c["host_only_fits_device_budget"], device_fits)
                self.assertTrue(c["host_plan_matches_common"])
                self.assertTrue(c["host_plan_matches_device"])
        big = iir24.common_chunking_counterexample(2048, 2048)
        self.assertFalse(big["device_feasible"])
        self.assertIsNone(big["common_rows"])
        self.assertIsNone(big["device_rows"])
        self.assertEqual(big["host_rows"], 35)
        self.assertEqual(big["host_only_max_rows"], 35)
        self.assertIsNone(big["host_only_differs_from_common"])
        self.assertTrue(big["host_only_fits_host_budget"])
        self.assertFalse(big["host_only_fits_device_budget"])
        self.assertTrue(big["host_plan_matches_common"])
        self.assertIsNone(big["host_plan_matches_device"])

    def test_budget_boundaries_and_invalid_inputs(self):
        self.assertEqual(iir24.tile_plan(37, 341)["tile_x"], 12)
        self.assertEqual(iir24.tile_plan(37, 341)["tile_y"], 85)
        self.assertEqual(iir24.tile_plan(512, 512)["tile_x"], 105)
        for args in ((0, 512), (512, 0), (2049, 512), (512, 2049)):
            with self.assertRaises(ValueError):
                iir24.tile_plan(*args)
        with self.assertRaises(ValueError):
            iir24.tile_plan(512, 512, 84)
        with self.assertRaises(ValueError):
            iir24.tile_plan(512, 512, 85, "stream")
        with self.assertRaises(TypeError):
            iir24.tile_plan(512, 512, 85, "host",
                            chunk_rows_override=153)
        p = iir24.tile_plan(512, 512, 85, "host")
        self.assertEqual(p["chunk_rows"], 153)
        self.assertEqual(p["chunk_count"], 4)
        self.assertLessEqual(
            p["requested_total_bytes"],
            iir24.REQUESTED_BUDGET_LIMIT_BYTES)
        self.assertEqual(
            iir24.tile_plan(1024, 1024)["checkpoint_store"], "device")
        self.assertEqual(
            iir24.tile_plan(1021, 1031)["checkpoint_store"], "device")
        self.assertEqual(
            iir24.tile_plan(53, 71)["chunk_count"], 1)
        # 37x341 is the single-chunk qualification negative control.
        primary = iir24.tile_plan(37, 341, 85, "auto")
        self.assertEqual(primary["chunk_count"], 1)
        self.assertEqual(primary["chunk_rows"], 341)


class ModelTests(unittest.TestCase):
    def test_models_match_plan(self):
        for w, h in ((37, 341), (512, 512), (1024, 1024),
                     (2048, 2048), (1021, 1031)):
            for variant in ("auto", "host"):
                with self.subTest(w=w, h=h, variant=variant):
                    plan = iir24.tile_plan(w, h, 85, variant)
                    alloc = iir24.allocations(w, h, 85, variant)
                    transfer = iir24.transfer_model(w, h, 85, variant)
                    unpack = iir24.unpack_model(w, h, 85, variant)
                    sync = iir24.sync_model(w, h, 85, variant)
                    peak = iir24.peak_model(w, h, 85, variant)
                    cost = iir24.cost_model(w, h, 85, variant)
                    traffic = iir24.logical_traffic(w, h, 85, variant)
                    model = iir24.model(w, h, 85, variant)
                    self.assertEqual(
                        alloc["total_requested_bytes"],
                        plan["requested_total_bytes"])
                    self.assertEqual(
                        alloc["entries"], plan["entries"])
                    self.assertEqual(
                        transfer["total_transfer_bytes"],
                        plan["total_transfer_bytes"])
                    self.assertEqual(
                        transfer["copies"], plan["copies"])
                    self.assertEqual(
                        unpack["host_unpack_bytes"],
                        plan["host_unpack_bytes"])
                    self.assertEqual(
                        unpack["host_unpack_calls"],
                        plan["host_unpack_calls"])
                    self.assertEqual(sync["commands"], plan["commands"])
                    self.assertEqual(sync["barriers"], plan["barriers"])
                    self.assertEqual(
                        peak["external_arrays_bytes"],
                        plan["external_arrays_bytes"])
                    self.assertEqual(
                        cost["device_requested_bytes"],
                        plan["requested_total_bytes"])
                    self.assertEqual(
                        traffic["full_plane_read_bytes"],
                        8 * plan["n_bytes"])
                    self.assertEqual(
                        traffic["full_plane_write_bytes"],
                        6 * plan["n_bytes"])
                    self.assertEqual(
                        traffic["total_full_plane_bytes"],
                        14 * plan["n_bytes"])
                    self.assertEqual(
                        traffic["total_state_bytes"],
                        4 * (plan["chunk_count"] - 1) *
                        plan["checkpoint_state_bytes"])
                    self.assertEqual(
                        model["plan"]["requested_total_bytes"],
                        plan["requested_total_bytes"])
                    sections = model["report_sections"]
                    self.assertTrue(sections["separate_sections"])
                    self.assertEqual(
                        sections["transfer"]["total_transfer_bytes"],
                        plan["total_transfer_bytes"])
                    self.assertEqual(
                        sections["unpack"]["host_unpack_calls"],
                        plan["host_unpack_calls"])
                    self.assertEqual(
                        sections["sync"]["barriers"], plan["barriers"])
                    self.assertIsNone(sections["drain"]["drain_ms"])
                    self.assertFalse(
                        sections["full_process"]["modeled"])
                    self.assertEqual(
                        sections["full_process"]["owner"],
                        _FULL_PROCESS_OWNER)
                    self.assertTrue(
                        sections["correctness"]["separate_from_timing"])
                    self.assertFalse(
                        sections["candidate_policy"]["measured_here"])

    def test_logical_traffic_mode_validation(self):
        with self.assertRaises(ValueError):
            iir24.logical_traffic(512, 512, 85, "auto", "bad")
        with self.assertRaises(ValueError):
            iir24.model(512, 512, 85, "auto", "bad")


class ComparisonTests(unittest.TestCase):
    def test_full_v20_v24_comparison(self):
        for w, h in ((37, 341), (512, 512)):
            with self.subTest(w=w, h=h):
                cmp = iir24.compare_full_v20_v24(w, h)
                e18 = cmp["entries"]["18"]
                e20 = cmp["entries"]["20"]
                e24 = cmp["entries"]["24"]
                self.assertEqual(e24["checkpoint_store"], "device")
                self.assertEqual(e24["host_unpack_bytes"], w * h * 12)
                self.assertEqual(e20["host_unpack_bytes"], 4 * w * h * 12)
                self.assertEqual(e20["total_transfer_bytes"],
                                 96 + 9 * w * h * 12)
                self.assertEqual(e24["total_transfer_bytes"],
                                 96 + 4 * w * h * 12)
                self.assertEqual(e18["total_transfer_bytes"],
                                 96 + 3 * w * h * 12)
                self.assertEqual(e24["external_arrays_bytes"],
                                 2 * w * h * 12)
                self.assertEqual(e20["external_arrays_bytes"],
                                 3 * w * h * 12)
                self.assertTrue(cmp["same_condition"])
                self.assertEqual(
                    cmp["fairness_fields"]["output_bytes"], w * h * 12)
                self.assertEqual(
                    cmp["ratios"]["24_vs_20_total_transfer_ratio"],
                    (96 + 9 * w * h * 12) / (96 + 4 * w * h * 12))
                self.assertEqual(
                    cmp["ratios"]["24_vs_20_host_unpack_bytes_ratio"], 4.0)
                self.assertEqual(
                    cmp["ratios"]["24_vs_20_copies_ratio"],
                    e20["copies"] / e24["copies"])
                self.assertFalse(cmp["measured"])
                self.assertFalse(cmp["candidate_policy"]["measured_here"])
        with self.assertRaises(ValueError):
            iir24.compare_full_v20_v24(1024, 1024)

    def test_512_comparison_anchor_numbers(self):
        cmp = iir24.compare_full_v20_v24(512, 512)
        e18 = cmp["entries"]["18"]
        e20 = cmp["entries"]["20"]
        e24 = cmp["entries"]["24"]
        self.assertEqual(e18["total_transfer_bytes"], 9437280)
        self.assertEqual(e20["total_transfer_bytes"], 28311648)
        self.assertEqual(e24["total_transfer_bytes"], 12583008)
        self.assertEqual(e24["copies"], 13)
        self.assertEqual(e20["copies"], 46)
        self.assertEqual(e24["submissions"], 8)
        self.assertEqual(e20["submissions"], 14)
        self.assertEqual(e24["commands"], 16)
        self.assertEqual(e20["commands"], 20)
        self.assertEqual(e24["barriers"], 32)
        self.assertEqual(e20["barriers"], 80)
        self.assertEqual(e24["host_unpack_calls"], 4)
        self.assertEqual(e20["host_unpack_calls"], 20)
        self.assertEqual(e24["host_unpack_bytes"], 3145728)
        self.assertEqual(e20["host_unpack_bytes"], 12582912)
        self.assertEqual(e24["device_requested_bytes"], 2027616)
        self.assertEqual(e20["device_requested_bytes"], 1327200)
        self.assertEqual(e24["total_device_plus_external_requested_bytes"],
                         10199232)
        self.assertEqual(e20["total_device_plus_external_requested_bytes"],
                         13344960)
        self.assertEqual(e24["external_arrays_bytes"], 6291456)
        self.assertEqual(e20["external_arrays_bytes"], 9437184)
        self.assertEqual(e18["device_requested_bytes"], 9474144)
        self.assertEqual(e18["total_device_plus_external_requested_bytes"],
                         18911424)

    def test_single_variable_isolation(self):
        iso = iir24.single_variable_isolations(512, 512)
        self.assertTrue(iso["single_variable"])
        self.assertTrue(iso["device_feasible"])
        self.assertEqual(iso["variable"], "checkpoint_store")
        self.assertTrue(iso["chunk_plan_fixed"])
        self.assertEqual(
            iso["control_summary"]["chunk_rows"],
            iso["treatment_summary"]["chunk_rows"])
        self.assertEqual(
            iso["control_summary"]["chunk_count"],
            iso["treatment_summary"]["chunk_count"])
        self.assertEqual(iso["treatment_summary"]["copies"], 13)
        self.assertEqual(iso["control_summary"]["copies"], 19)
        d = iso["deltas"]
        self.assertEqual(d["copies_delta"], -6)
        self.assertEqual(d["host_pack_calls_delta"], -3)
        self.assertEqual(d["host_unpack_calls_delta"], -3)
        self.assertEqual(d["map_calls_delta"], -1)
        self.assertEqual(d["barriers_delta"], -6)
        self.assertEqual(d["device_requested_bytes_delta"], 36864)
        self.assertEqual(d["external_arrays_bytes_delta"], -110592)
        self.assertEqual(d["total_transfer_bytes_delta"], -221184)
        for key, value in iso["expected_deltas"].items():
            self.assertEqual(d[key], value, msg=key)
        iso_small = iir24.single_variable_isolations(37, 341)
        self.assertTrue(iso_small["single_variable"])
        self.assertEqual(iso_small["treatment_summary"]["chunk_count"], 1)
        for key, value in iso_small["expected_deltas"].items():
            self.assertEqual(iso_small["deltas"][key], value, msg=key)
        iso_big = iir24.single_variable_isolations(2048, 2048)
        self.assertFalse(iso_big["single_variable"])
        self.assertFalse(iso_big["device_feasible"])
        self.assertIsNone(iso_big["deltas"])


class ValidatorTests(unittest.TestCase):
    def test_accepts_synthetic_stats(self):
        for w, h in ((37, 341), (512, 512), (1024, 1024),
                     (2048, 2048), (1021, 1031)):
            for variant in ("auto", "device", "host"):
                if (w, h) == (2048, 2048) and variant == "device":
                    continue
                for mode in ("exact", "reset-x", "reset-y"):
                    with self.subTest(w=w, h=h, variant=variant, mode=mode):
                        stats = _synthetic_stats(w, h, mode, variant)
                        out = iir24.validate_measured_stats(
                            stats, w, h, 85)
                        self.assertTrue(out["separate_sections"])
                        self.assertEqual(
                            out["measured"]["checkpoint_store"],
                            iir24.tile_plan(
                                w, h, 85, variant)["checkpoint_store"])
                        self.assertEqual(
                            out["measured"]["device_memory_peak_bytes"],
                            out["model"]["plan"]["requested_total_bytes"])
        host512 = iir24.validate_measured_stats(
            _synthetic_stats(512, 512, "exact", "host"), 512, 512, 85)
        self.assertEqual(
            host512["model"]["plan"]["chunk_rows"], 153)
        self.assertEqual(
            host512["model"]["plan"]["requested_total_bytes"], 3870912)

    def test_accepts_same_process_repeat_stats(self):
        for w, h in ((37, 341), (512, 512), (1024, 1024),
                     (2048, 2048), (1021, 1031)):
            for repeat_count in (1, 2, 3):
                with self.subTest(w=w, h=h, repeat_count=repeat_count):
                    stats = _synthetic_stats(
                        w, h, "exact", "auto", repeat_count)
                    out = iir24.validate_measured_stats(stats, w, h, 85)
                    self.assertEqual(
                        out["measured"]["repeat_count"], repeat_count)
                    self.assertTrue(out["measured"]["repeat_identical"])
                    self.assertEqual(
                        out["measured"]["repeat_mismatch_words_total"], 0)
                    self.assertEqual(
                        out["measured"]["commands"],
                        out["model"]["plan"]["commands"] * repeat_count)
                    self.assertEqual(
                        out["measured"]["phase_a_wall_ms_total"],
                        6.0 * repeat_count)
                    self.assertEqual(
                        out["measured"]["phase_b_wall_ms_total"],
                        8.0 * repeat_count)
                    self.assertEqual(
                        out["sections"]["timing_breakdown"][
                            "guard_windows_ms"]["total_ms"], 7450)
                    self.assertTrue(
                        out["sections"]["timing_breakdown"][
                            "original_screening_5pct"]["reported_separately"])

    def test_rejects_repeat_verification_mutations(self):
        base = _synthetic_stats(512, 512, "exact", "auto", 3)

        def mutate(fn):
            s = copy.deepcopy(base)
            fn(s)
            return s

        mutations = [
            ("repeat count missing", lambda s: s.pop("repeat_verification")),
            ("repeat count zero",
             lambda s: s["repeat_verification"].update({"repeat_count": 0})),
            ("repeat count over max",
             lambda s: s["repeat_verification"].update({"repeat_count": 9})),
            ("repeat identical false",
             lambda s: s["repeat_verification"].update(
                 {"repeat_identical": False})),
            ("repeat mismatch words",
             lambda s: s["repeat_verification"].update(
                 {"repeat_mismatch_words_total": 1})),
            ("repeat list short",
             lambda s: s["repeat_verification"]["repeats"].pop()),
            ("repeat entry mismatch",
             lambda s: s["repeat_verification"]["repeats"][1].update(
                 {"mismatch_words": 1})),
            ("repeat entry count",
             lambda s: s["repeat_verification"]["repeats"][1].update(
                 {"submissions": 1})),
            ("repeat entry identical",
             lambda s: s["repeat_verification"]["repeats"][1].update(
                 {"identical_to_first": False})),
            ("repeat restore flag",
             lambda s: s["repeat_verification"].update(
                 {"input_restored_each_repeat": False})),
            ("repeat note",
             lambda s: s["repeat_verification"].update(
                 {"verification_only_host_arrays_note": "bad"})),
            ("repeat array bytes",
             lambda s: s["repeat_verification"].update(
                 {"restore_array_bytes": 0})),
            ("timing breakdown missing",
             lambda s: s.pop("timing_breakdown")),
            ("timing breakdown effective",
             lambda s: s["timing_breakdown"].update(
                 {"phase_a_wall_ms": 1.0})),
            ("timing breakdown recompute",
             lambda s: s["timing_breakdown"].update(
                 {"phase_b_wall_ms": 1.0})),
            ("timing breakdown guard",
             lambda s: s["timing_breakdown"]["guard_windows_ms"].update(
                 {"total_ms": 0})),
            ("timing breakdown screening",
             lambda s: s["timing_breakdown"][
                 "original_screening_5pct"].update(
                     {"reported_separately": False})),
            ("timing breakdown transfer",
             lambda s: s["timing_breakdown"]["transfer_unpack"].update(
                 {"upload_bytes": 0})),
            ("timing breakdown sync",
             lambda s: s["timing_breakdown"]["sync"].update(
                 {"elapsed_ms": 1.0})),
            ("timing breakdown drain",
             lambda s: s["timing_breakdown"]["drain"].update(
                 {"drain_ms": 0.0})),
        ]
        for name, fn in mutations:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    iir24.validate_measured_stats(
                        mutate(fn), 512, 512, 85)

    def test_rejects_separate_host_chunking_counterexample(self):
        # A stats payload claiming the old host-only 155-row plan at 512x512
        # must be rejected by validate_measured_stats (common max is 153).
        stats = _synthetic_stats(512, 512, "exact", "host")
        stats["dynamic_tiling"]["chunk_rows"] = 155
        stats["dynamic_tiling"]["max_chunk_bytes"] = 952320
        stats["batching"]["chunk_rows"] = 155
        stats["batching"]["max_chunk_bytes"] = 952320
        stats["sync"]["chunk_rows"] = 155
        with self.assertRaises(ValueError):
            iir24.validate_measured_stats(stats, 512, 512, 85)
        stats2 = _synthetic_stats(1024, 1024, "exact", "host")
        self.assertEqual(
            stats2["batching"]["chunk_rows"], 45)
        stats2["batching"]["chunk_rows"] = 75
        with self.assertRaises(ValueError):
            iir24.validate_measured_stats(stats2, 1024, 1024, 85)

    def test_rejects_mutations(self):
        base = _synthetic_stats(512, 512, "exact", "auto")

        def mutate(fn):
            s = copy.deepcopy(base)
            fn(s)
            return s

        mutations = [
            ("missing top key", lambda s: s.pop("mode")),
            ("extra top key", lambda s: s.update({"extra": 1})),
            ("bad mode", lambda s: s.update({"mode": "bad"})),
            ("bad variant", lambda s: s.update({"variant": "stream"})),
            ("checkpoint store mismatch",
             lambda s: s.update({"checkpoint_store": "host"})),
            ("chunk rows mismatch",
             lambda s: s["batching"].update({"chunk_rows": 999})),
            ("sync copies mismatch",
             lambda s: s["transfer"].update({"copies": 12})),
            ("upload bytes mismatch",
             lambda s: s["transfer"].update({"upload_bytes": 1})),
            ("copy breakdown mismatch",
             lambda s: s["transfer"]["copy_breakdown"].update(
                 {"coeffs": 2})),
            ("unpack calls mismatch",
             lambda s: s["unpack"].update({"host_unpack_calls": 5})),
            ("barrier breakdown mismatch",
             lambda s: s["sync"]["barrier_breakdown"].update(
                 {"compute_global": 0})),
            ("barriers mismatch",
             lambda s: s["sync"].update({"barriers": 1})),
            ("buffer reuse mismatch",
             lambda s: s["buffer_reuse"].update(
                 {"checkpoints_gpu_resident": False})),
            ("allocation purpose mismatch",
             lambda s: s["allocs"][0].update({"purpose": "bad"})),
            ("allocation requested mismatch",
             lambda s: s["allocs"][0].update({"requested_bytes": 1})),
            ("allocation requested over limit",
             lambda s: s["allocs"][1].update(
                 {"requested_bytes": 5000000})),
            ("allocation below requested",
             lambda s: s["allocs"][0].update({"allocation_bytes": 1})),
            ("single actual over budget",
             lambda s: s["allocs"][1].update(
                 {"allocation_bytes": iir24.BUDGET_BYTES + 1})),
            ("cumulative over budget", lambda s: (
                s["allocs"][0].update(
                    {"allocation_bytes": 2000000,
                     "active_bytes_after": 2000000,
                     "peak_bytes_after": 2000000,
                     "active_local_after": 2000000,
                     "peak_local_after": 2000000}),
                s["allocs"][1].update(
                    {"allocation_bytes": 2500000,
                     "active_bytes_after": 4500000,
                     "peak_bytes_after": 4500000,
                     "active_local_after": 4500000,
                     "peak_local_after": 4500000}),
                s.update({"device_memory_peak_bytes": 4500000,
                          "device_local_peak_bytes": 4500000,
                          "budget_headroom_bytes": 0}))),
            ("peak mismatch",
             lambda s: s.update({"device_memory_peak_bytes": 1})),
            ("local peak mismatch",
             lambda s: s.update({"device_local_peak_bytes": 1})),
            ("budget headroom mismatch",
             lambda s: s.update({"budget_headroom_bytes": 1})),
            ("requested headroom mismatch",
             lambda s: s.update({"requested_headroom_bytes": 1})),
            ("external breakdown mismatch",
             lambda s: s["external_arrays_breakdown"].update(
                 {"frame": 1})),
            ("device+external peak mismatch",
             lambda s: s.update(
                 {"total_device_plus_external_peak_bytes": 1})),
            ("allocs length mismatch",
             lambda s: s["allocs"].pop()),
            ("allocs key mismatch",
             lambda s: s["allocs"][0].pop("purpose")),
            ("buffer count mismatch",
             lambda s: s.update({"buffer_count": 1})),
            ("requested total mismatch",
             lambda s: s.update({"requested_bytes_total": 1})),
            ("caps range too small",
             lambda s: s["caps"].update(
                 {"max_storage_buffer_range": 1})),
            ("caps group count too small",
             lambda s: s["caps"].update(
                 {"max_compute_work_group_count_x": 1})),
            ("caps workgroup size too small",
             lambda s: s["caps"].update(
                 {"max_compute_work_group_size_x": 1})),
            ("caps alloc size too small",
             lambda s: s["caps"].update(
                 {"max_memory_allocation_size": 1})),
            ("heaps empty", lambda s: s.update({"heaps": []})),
            ("heap key mismatch",
             lambda s: s["heaps"][0].pop("device_local")),
            ("heap negative usage",
             lambda s: s["heaps"][0].update(
                 {"heap_usage_bytes": -1})),
            ("heap usage type",
             lambda s: s["heaps"][0].update(
                 {"heap_usage_bytes": "x"})),
            ("memory type candidates mismatch",
             lambda s: s["memory_type_candidates"].update(
                 {"authoritative_source": "bad"})),
            ("memory type candidates note",
             lambda s: s["memory_type_candidates"].update(
                 {"note": "bad"})),
            ("drain negative",
             lambda s: s["drain"].update({"drain_ms": -1.0})),
            ("drain scope mismatch",
             lambda s: s["drain"].update({"drain_scope": "bad"})),
            ("timing key mismatch",
             lambda s: s["timing"].pop("elapsed_ms")),
            ("timing boundary mismatch",
             lambda s: s["timing"].update({"boundary": "bad"})),
            ("fence wait exceeds elapsed",
             lambda s: s["timing"].update(
                 {"fence_wait_ms_total": 11.0})),
            ("stream wall below elapsed",
             lambda s: s["timing"].update({"stream_wall_ms": 9.0})),
            ("components exceed wall", lambda s: s["timing"].update(
                {"host_pack_ms_total": 20.0})),
            ("timing submit count",
             lambda s: s["timing"].update({"submit_count": 1})),
            ("timing fence count",
             lambda s: s["timing"].update({"fence_wait_count": 1})),
            ("full process flag",
             lambda s: s["full_process"].update(
                 {"full_process_measured_in_host": True})),
            ("full process owner",
             lambda s: s["full_process"].update(
                 {"full_process_owner": "host"})),
            ("full process note",
             lambda s: s["full_process"].update(
                 {"full_process_note": "bad"})),
            ("full process stream wall",
             lambda s: s["full_process"].update(
                 {"stream_wall_ms": 1.0})),
            ("stream plus drain mismatch",
             lambda s: s["full_process"].update(
                 {"stream_plus_drain_ms": 1.0})),
            ("correctness surface",
             lambda s: s["correctness"].update(
                 {"verification_surface": "host"})),
            ("correctness note",
             lambda s: s["correctness"].update(
                 {"correctness_note": "bad"})),
            ("model vs measured key",
             lambda s: s["model_vs_measured"].update(
                 {"logical_traffic": "measured"})),
            ("measurement surface",
             lambda s: s.update({"measurement_surface": "bad"})),
            ("model only",
             lambda s: s.update({"model_only": True})),
            ("measured",
             lambda s: s.update({"measured": False})),
            ("budget scope",
             lambda s: s.update({"cumulative_budget_scope": "bad"})),
            ("budget bytes",
             lambda s: s.update({"budget_bytes": 1})),
            ("timeouts",
             lambda s: s["timeouts"].update({"fence_seconds": 1})),
            ("x seams mismatch",
             lambda s: s.update({"x_seams": [1]})),
            ("y seams mismatch",
             lambda s: s.update({"y_seams": [1]})),
            ("dynamic tiling mismatch",
             lambda s: s["dynamic_tiling"].update({"chunk_rows": 1})),
            ("output bytes mismatch",
             lambda s: s.update({"output_bytes": 1})),
            ("negative control mismatch",
             lambda s: s.update({"negative_control": True})),
            ("reset flags mismatch",
             lambda s: s.update({"reset_x": True})),
            ("prototype mismatch",
             lambda s: s.update({"prototype": "bad"})),
            ("module mismatch",
             lambda s: s.update({"module": "bad"})),
            ("input format mismatch",
             lambda s: s.update({"input_format": "bad"})),
            ("output format mismatch",
             lambda s: s.update({"output_format": "bad"})),
            ("flags mismatch",
             lambda s: s.update({"flags": 0})),
            ("active mask mismatch",
             lambda s: s.update({"active_mask": 0})),
            ("fused fma mismatch",
             lambda s: s.update({"fused_fma": False})),
            ("protected entry mismatch",
             lambda s: s.update({"protected_entry": False})),
            ("bare execution mismatch",
             lambda s: s.update({"bare_execution_entry": True})),
            ("external arrays list mismatch",
             lambda s: s.update({"external_arrays": ["frame"]})),
            ("external process peak flag",
             lambda s: s.update(
                 {"external_full_frame_is_process_peak": True})),
            ("write final excluded",
             lambda s: s.update(
                 {"write_final_output_serialization_excluded": False})),
            ("external excludes mismatch",
             lambda s: s.update({"external_excludes": []})),
            ("external scope note",
             lambda s: s.update({"external_scope_note": "bad"})),
            ("device external scope flag",
             lambda s: s.update(
                 {"total_device_plus_external_is_process_peak": True})),
            ("device external scope note",
             lambda s: s.update(
                 {"total_device_plus_external_scope_note": "bad"})),
            ("heap usage supported type",
             lambda s: s.update({"heap_usage_supported": 1})),
            ("heap usage is peak",
             lambda s: s.update({"heap_usage_is_peak": True})),
            ("heap snapshot note",
             lambda s: s.update({"heap_usage_snapshot_note": "bad"})),
            ("memory budget flag type",
             lambda s: s.update(
                 {"memory_budget_extension_enabled": 1})),
            ("vendor id type",
             lambda s: s.update({"vendor_id": "x"})),
            ("api version",
             lambda s: s.update({"api_version": 0})),
            ("queue family",
             lambda s: s.update({"queue_family_index": -1})),
        ]
        for name, fn in mutations:
            with self.subTest(name=name):
                stats = mutate(fn)
                with self.assertRaises(ValueError):
                    iir24.validate_measured_stats(stats, 512, 512, 85)


class BatchPlanTests(unittest.TestCase):
    def test_repeat_verification_plan(self):
        plan = iir24.repeat_verification_plan()
        self.assertEqual(plan["repeat_count"], 3)
        self.assertTrue(plan["same_process"])
        self.assertTrue(plan["fixed_workload"])
        self.assertTrue(plan["order_balanced"])
        self.assertTrue(plan["aa_pairs"])
        self.assertEqual(
            plan["timing_components"],
            ["phase_a_wall_ms", "transfer_unpack", "sync",
             "phase_b_wall_ms", "drain_ms", "guard_windows_ms",
             "process_whole"])
        self.assertTrue(
            plan["original_screening_5pct"]["reported_separately"])
        self.assertFalse(plan["original_screening_5pct"]["measured_here"])
        for tier in plan["tiers"]:
            arms = tier["arms"]
            self.assertEqual(
                [row["arm"] for row in tier["normal_balanced_order"]],
                arms + list(reversed(arms)))
            self.assertTrue(tier["order_balanced"])
            self.assertTrue(
                tier["original_screening_5pct_reported_separately"])
            for pair in tier["aa_pairs"]:
                self.assertEqual(pair["kind"],
                                 "forward_reverse_same_arm")
                self.assertIn(pair["arm"], tier["v24_arms"])
        self.assertEqual(
            [t["arms"] for t in plan["tiers"]],
            [["18", "20", "host", "device"],
             ["18", "20", "host", "device"],
             ["18", "20", "host", "device"],
             ["20", "host"],
             ["18", "20", "host", "device"]])

    def test_batch_plan_tiers(self):
        plan = iir24.batch_plan()
        tiers = plan["tiers"]
        self.assertEqual(
            [(t["width"], t["height"]) for t in tiers],
            [(37, 341), (512, 512), (1024, 1024), (2048, 2048),
             (1021, 1031)])
        self.assertEqual(
            [t["chunk_count"] for t in tiers], [1, 4, 23, 59, 22])
        self.assertEqual(
            [t["multi_chunk"] for t in tiers],
            [False, True, True, True, True])
        self.assertEqual(
            [t["device_feasible"] for t in tiers],
            [True, True, True, False, True])
        self.assertEqual(
            [t["v18_eligible"] for t in tiers],
            [True, True, True, False, True])
        self.assertEqual(
            tiers[3]["checkpoint_store"], "host")
        self.assertEqual(tiers[3]["chunk_rows"], 35)
        self.assertEqual(tiers[2]["chunk_rows"], 45)
        self.assertEqual(tiers[4]["chunk_rows"], 47)
        for tier in tiers:
            self.assertLessEqual(
                tier["requested_total_bytes"],
                iir24.REQUESTED_BUDGET_LIMIT_BYTES)
            self.assertTrue(
                tier["original_screening_5pct_reported_separately"])
        self.assertEqual(
            plan["cumulative_actual_allocation_cap_bytes"],
            iir24.BUDGET_BYTES)
        self.assertTrue(plan["fp32_verbatim"])
        self.assertTrue(plan["seam_tail_disconnected_counterexample"])

    def test_timing_breakdown_model(self):
        plan = iir24.tile_plan(512, 512, 85, "auto")
        breakdown = iir24.timing_breakdown_model(plan)
        self.assertIsNone(breakdown["phase_a_wall_ms"])
        self.assertIsNone(breakdown["phase_b_wall_ms"])
        self.assertEqual(
            breakdown["transfer_unpack"]["total_transfer_bytes"],
            plan["total_transfer_bytes"])
        self.assertEqual(
            breakdown["sync"]["submissions"], plan["submissions"])
        self.assertEqual(
            breakdown["guard_windows_ms"]["total_ms"], 7450)
        self.assertTrue(
            breakdown["original_screening_5pct"]["reported_separately"])
        self.assertTrue(breakdown["model_only"])
        self.assertFalse(breakdown["measured"])


class ReferenceTests(unittest.TestCase):
    def test_reference_equivalence(self):
        ref = iir24.reference_equivalence()
        self.assertTrue(ref["full_byte_equal_to_baselines"])
        self.assertTrue(ref["seam_tail_both_sides_and_tail"])
        self.assertTrue(ref["negative_controls_disconnected"])
        self.assertTrue(ref["balanced_repeat"]["ok"])
        self.assertTrue(ref["non_divisible"]["ok"])
        self.assertEqual(
            ref["negative_control_modes"], ["reset-x", "reset-y"])
        seam = ref["seam_reset_checks"]
        self.assertTrue(seam["ok"])
        for mode in ("reset-x", "reset-y"):
            self.assertGreaterEqual(len(seam["checks"][mode]), 1)
            for item in seam["checks"][mode]:
                self.assertGreater(item["diff_word_count"], 0)
                self.assertTrue(item["ok"])
        balanced = ref["balanced_repeat"]
        self.assertTrue(balanced["plan"]["balanced_palindrome"])
        self.assertTrue(
            balanced["plan"]["normal_paired_forward_reverse_repeat"])
        self.assertTrue(balanced["normal_arms_all_exact"])
        self.assertTrue(
            balanced["disconnected_arms_match_own_reference"])
        self.assertTrue(
            balanced["disconnected_differ_from_exact_and_each_other"])
        self.assertEqual(
            balanced["plan"]["sequence"],
            list(iir24.BALANCED_REPEAT_SEQUENCE))
        non_div = ref["non_divisible"]
        self.assertTrue(non_div["exact_matches_iir11_full"])
        self.assertTrue(non_div["seam_tail_both_sides"])
        self.assertTrue(non_div["seam_tail_band_covered"])
        self.assertTrue(non_div["disconnected_negative_controls"])
        self.assertFalse(non_div["exact_vs_reset_x_equal"])

    def test_input_encoding_and_compare(self):
        case = iir24.primary_inputs()
        blob = iir24.encode_input(case)
        self.assertEqual(len(blob), 136 + 24 * 37 * 341)
        self.assertTrue(blob.startswith(b"IIR10IN1"))
        out = iir24.reference_mode("exact")
        packed = iir24.pack_output(out)
        self.assertEqual(len(packed), 37 * 341 * 12)
        cmp = iir24.compare_output(packed, out)
        self.assertTrue(cmp["exact"])
        self.assertEqual(cmp["mismatch_count"], 0)
        self.assertTrue(iir24.packed_bytes_equal(
            out, iir24.reference_mode("exact")))
        self.assertFalse(iir24.packed_bytes_equal(
            out, iir24.reference_mode("reset-x")))
        self.assertEqual(iir24.classify_run("exact"), "normal")
        self.assertEqual(iir24.classify_run("reset-x"),
                         "disconnected_negative_control")
        with self.assertRaises(ValueError):
            iir24.classify_run("bad")
        with self.assertRaises(ValueError):
            iir24.compare_output(b"", out)


class HygieneTests(unittest.TestCase):
    def test_no_forbidden_tokens_or_absolute_paths(self):
        files = [
            "iir24_vulkan.cpp", "iir24_horizontal.comp",
            "iir24_vertical.comp", "iir24.py", "test_iir24.py",
            "interface.json", "README.md",
        ]
        forbidden = [
            "input" + "_file", "output" + "_file", "device" + "_name",
            "C:" + "\\Users\\", "C:" + "/Users/", "hash" + "lib",
            "sha" + "256", "sub" + "process", "sock" + "et",
            "req" + "uests", "url" + "lib", "http" + "://",
            "https" + "://", "kDir24" + "BlockCap",
            "kDir24" + "ChunkMinBytes", "kMax" + "FrameBlocks",
            "frame" + "_blocks", "checkpoint" + "_alloc_bytes",
            "band" + "_bytes", "--variant " + "device|stream",
        ]
        for name in files:
            text = (_HERE / name).read_text(encoding="utf-8")
            for token in forbidden:
                with self.subTest(file=name, token=token):
                    self.assertNotIn(token, text)
        host = (_HERE / "iir24_vulkan.cpp").read_text(encoding="utf-8")
        for token in ("vulkan-1.lib", "-lvulkan"):
            self.assertNotIn(token, host)
        self.assertIn("LoadLibraryA", host)
        self.assertIn("vulkan-1.dll", host)
        self.assertIn("DIR10_READY", host)
        self.assertIn("DIR10_DRAINED", host)
        self.assertIn("--variant auto|device|host", host)
        self.assertIn(
            "active_bytes_ + allocated > kDir24BudgetBytes", host)
        self.assertIn(
            "cumulative actual allocations exceed fixed 4 MiB VRAM",
            host)
        self.assertNotIn("VkPhysicalDeviceFeatures", host)
        self.assertNotIn(
            "shaderStorageBufferArrayDynamicIndexing", host)
        self.assertIn("common_rows", host)
        self.assertIn("host_only_plan", host)
        self.assertNotIn("build_plan", host)

    def test_shader_tokens(self):
        horiz = (_HERE / "iir24_horizontal.comp").read_text(
            encoding="utf-8")
        vert = (_HERE / "iir24_vertical.comp").read_text(encoding="utf-8")
        for text in (horiz, vert):
            self.assertIn("SPK_FUSED_FMA", text)
            self.assertIn("precise", text)
            self.assertIn("fma", text)
            self.assertNotIn("barrier()", text)
            self.assertNotIn("shared", text)
            self.assertIn("band_acc", text)
        self.assertIn("tile_x", horiz)
        self.assertIn("reset_x", horiz)
        self.assertIn("tile_y", vert)
        self.assertIn("reset_y", vert)
        self.assertIn("checkpoint_store_device", vert)
        self.assertIn("band_offset", vert)
        self.assertNotIn("frame" + "_blocks", horiz)
        self.assertNotIn("frame" + "_blocks", vert)
        self.assertNotIn("use_frame" + "_blocks", horiz)

    def test_readme_and_interface_contract_and_scalar_bindings(self):
        readme = (_HERE / "README.md").read_text(encoding="utf-8")
        for token in (
                "glslangValidator", "g++", "--variant auto|device|host",
                "--stats", "4,194,304", "3,932,160",
                "common maximum chunk", "host-only maximum rows",
                "153/45/47", "2048x2048"):
            self.assertIn(token, readme)
        iface = json.loads(
            (_HERE / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(
            iface["modes"], ["exact", "reset-x", "reset-y"])
        self.assertEqual(
            iface["variants"], ["auto", "device", "host"])
        self.assertEqual(
            iface["checkpoint_stores"], ["device", "host"])
        self.assertEqual(iface["budget_bytes"], 4194304)
        self.assertEqual(
            iface["requested_budget_limit_bytes"], 3932160)
        self.assertIn(
            "common_chunking_counterexample(width, height, strip_rows)",
            iface["api"])
        host = (_HERE / "iir24_vulkan.cpp").read_text(encoding="utf-8")
        self.assertNotIn("VkPhysicalDeviceFeatures", host)
        self.assertNotIn(
            "shaderStorageBufferArrayDynamicIndexing", host)
        for name, count in (
                ("iir24_horizontal.comp", 2),
                ("iir24_vertical.comp", 4)):
            text = (_HERE / name).read_text(encoding="utf-8")
            bindings = re.findall(
                r"layout\(set = 0, binding = (\d+)", text)
            self.assertEqual(
                bindings, [str(i) for i in range(count)])

    def test_host_stats_keys_cover_validator(self):
        host = (_HERE / "iir24_vulkan.cpp").read_text(encoding="utf-8")
        start = host.index("void Prototype::write_stats")
        end = host.index("void Prototype::execute(")
        region = host[start:end]
        # Reconstruct the concatenated C++ string-literal stream so escaped
        # quotes (\") and multi-line adjacent literals match the emitted JSON.
        literals = []
        i = 0
        while i < len(region):
            if region[i] != '"':
                i += 1
                continue
            j = i + 1
            buf = []
            while j < len(region):
                ch = region[j]
                if ch == "\\" and j + 1 < len(region):
                    nxt = region[j + 1]
                    if nxt == "n":
                        buf.append("\n")
                    elif nxt == "t":
                        buf.append("\t")
                    elif nxt == "r":
                        buf.append("\r")
                    elif nxt == '"':
                        buf.append('"')
                    elif nxt == "\\":
                        buf.append("\\")
                    else:
                        buf.append(nxt)
                    j += 2
                elif ch == '"':
                    j += 1
                    break
                else:
                    buf.append(ch)
                    j += 1
            literals.append("".join(buf))
            i = j
        stream = "".join(literals)
        for key in iir24._TOP_LEVEL_KEYS:
            with self.subTest(key=key):
                self.assertTrue(
                    ('"%s":' % key) in stream,
                    msg="missing host stats key: %s" % key)
        for note in (
                iir24.PROTOTYPE, iir24.MODULE_NAME, iir24.INPUT_FORMAT,
                iir24.OUTPUT_FORMAT, iir24.CUMULATIVE_BUDGET_SCOPE,
                iir24.EXTERNAL_SCOPE_NOTE,
                iir24.TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE, iir24.BOUNDARY,
                iir24.STREAM_WALL_BOUNDARY, iir24.ELAPSED_SCOPE,
                iir24.FENCE_WAIT_SCOPE, iir24.STREAM_WALL_SCOPE,
                iir24.DRAIN_SCOPE, iir24.FULL_PROCESS_NOTE,
                iir24.TIMING_COMPONENTS_NOTE, iir24.CORRECTNESS_NOTE,
                iir24.MEMORY_TYPE_CANDIDATES_AUTHORITATIVE,
                iir24.MEMORY_TYPE_CANDIDATES_NOTE,
                iir24.MEASUREMENT_SURFACE):
            with self.subTest(note=note[:32]):
                self.assertTrue(
                    note in stream,
                    msg="missing host stats note: %s" % note[:32])

    def test_interface_json_valid(self):
        raw = (_HERE / "interface.json").read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertEqual(data["schema"], "iir24-interface-v1")
        self.assertEqual(data["module"], "iir24")
        self.assertEqual(data["variants"], ["auto", "device", "host"])
        self.assertEqual(data["budget_bytes"], 4194304)
        self.assertEqual(data["requested_budget_limit_bytes"], 3932160)
        self.assertFalse(data["dynamic_execution"])
        self.assertFalse(data["network"])
        self.assertFalse(data["device"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
