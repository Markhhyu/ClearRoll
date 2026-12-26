#!/usr/bin/env python3
"""DIR-19 fixed-VRAM-budget tiled residency IIR model, reference and interface.

Static geometry, budget/allocation, transfer/sync/peak/cost models and the
independent CPU exact/reset-x/reset-y references.  The executable Vulkan host
is built/run only by the coordinator gate; host stats report measured
allocations, copy payload bytes, sync counts, stream wall and fence-wait
times, while logical traffic and cost estimates here are model-only.
"""

from __future__ import annotations

import math
from pathlib import Path
import sys


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
if str(_VRAM) not in sys.path:
    sys.path.insert(0, str(_VRAM))

import iir11  # noqa: E402


WIDTH = 37
HEIGHT = 341
PRIMARY_TILE_Y = 85
TILE_X = 12
TILE_Y = 85
MAX_DIM = 512
MAX_PIXELS = 512 * 512
ORIGINAL_MAX_DIM = 4096
ORIGINAL_MAX_PIXELS = 1_000_000
MAX_INPUT_BYTES = 128 * 1024 * 1024
WORKGROUP_SIZE = 64
MODES = ("exact", "reset-x", "reset-y")
CAPABILITY_TIERS = (
    (37, 341, 85),
    (512, 512, 85),
)
BUDGET_BYTES = 4 * 1024 * 1024
MAX_BUFFERS = 7
BUFFER_PURPOSES = (
    "coeffs",
    "tile_a",
    "tile_b",
    "carry_slot_reused",
    "staging_upload",
    "staging_readback",
)
EXTERNAL_ARRAYS = ("frame", "old_acc", "plane")
PRIMARY = {"width": WIDTH, "height": HEIGHT, "strip_rows": PRIMARY_TILE_Y}
SIGMAS = (3.2, 6.0, 10.0)
ACTIVE = (True, True, True)
WEIGHT = (0.25, 0.5, 0.75)
BOUNDARY = (
    "host steady_clock per tile from immediately before vkQueueSubmit to "
    "immediately after vkWaitForFences, summed over all tile submissions; "
    "includes the submitted upload copies, barriers, compute dispatch, "
    "readback copy and fence wait; excludes host staging map/pack/unmap, "
    "DIR10_READY/G and DIR10_DRAINED/X handshake waits, final output/stats "
    "writes, CPU finite validation and vkQueueWaitIdle drain; it is "
    "submit-to-wait elapsed time, not pure fence wait")
STREAM_WALL_BOUNDARY = (
    "host steady_clock from immediately before first tile staging map/pack to "
    "immediately after final tile readback copy/unmap; includes per-tile host "
    "staging map/unmap, packing, submit, fence wait and readback/unpack; "
    "excludes handshake waits, final output/stats writes, CPU finite "
    "validation and vkQueueWaitIdle drain")
ELAPSED_SCOPE = (
    "sum of per-tile host steady_clock from immediately before vkQueueSubmit "
    "to immediately after vkWaitForFences")
FENCE_WAIT_SCOPE = "sum of pure host vkWaitForFences durations"
STREAM_WALL_SCOPE = (
    "host steady_clock from immediately before first tile staging map/pack to "
    "immediately after final tile readback copy/unmap")
TIMEOUTS = {
    "handshake_seconds": 30,
    "fence_seconds": 30,
    "total_stream_seconds": 100,
}
EXTERNAL_EXCLUDES = (
    "write_final_output P-byte serialization vector",
    "input parsing temporaries",
    "Vulkan driver/runtime/allocator overhead",
    "heap fragmentation/metadata",
    "other process memory",
)
EXTERNAL_SCOPE_NOTE = (
    "external_full_frame_bytes/external_streaming_logical_bytes are the 3P "
    "streaming logical arrays frame+old_acc+plane; this is not a full-process "
    "host peak and excludes write_final_output's separate P-byte serialization "
    "vector, input parsing temporaries, Vulkan driver/runtime/allocator "
    "overhead, heap fragmentation/metadata and other process memory")
TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE = (
    "total_device_plus_external_peak_bytes is measured device peak plus the 3P "
    "streaming logical external arrays; it is not a full-process host peak and "
    "excludes write_final_output's separate P-byte serialization vector, input "
    "parsing temporaries, Vulkan driver/runtime/allocator overhead, heap "
    "fragmentation/metadata and other process memory")
MODEL_VS_MEASURED = {
    "device_allocations": "measured",
    "transfer_bytes": "measured_from_recorded_copy_payload_bytes",
    "sync_counts": "measured_from_recorded_vk_commands",
    "elapsed_ms": "measured_host_submit_to_wait_elapsed",
    "fence_wait_ms_total": "measured_pure_host_vkWaitForFences",
    "stream_wall_ms": "measured_host_stream_wall",
    "external_full_frame_bytes": "host_allocation_not_vram",
    "logical_traffic": "model_only_in_iir19_py",
    "cost_model": "model_only_in_iir19_py",
}
MEASUREMENT_SURFACE = (
    "device allocations, copy payload bytes, sync counts, submit-to-wait "
    "elapsed, stream wall and pure fence-wait time are host-measured; logical "
    "traffic and cost estimates are model-only in iir19.py")


def align16(value: int) -> int:
    return (value + 15) & ~15


def _validate_geometry(width, height, strip_rows=None) -> tuple[int, int, int]:
    for name, value in (("width", width), ("height", height)):
        if type(value) is not int or value <= 0:
            raise ValueError("invalid %s" % name)
    if (width, height) not in ((37, 341), (512, 512)):
        raise ValueError(
            "DIR-19 supports only the 37x341 and 512x512 tiers")
    if width > ORIGINAL_MAX_DIM or height > ORIGINAL_MAX_DIM:
        raise ValueError("dimension exceeds original max_dim")
    if width * height > ORIGINAL_MAX_PIXELS:
        raise ValueError("pixels exceed original max_pixels")
    if width > MAX_DIM or height > MAX_DIM or width * height > MAX_PIXELS:
        raise ValueError("DIR-19 prototype supports up to 512x512")
    if strip_rows is None:
        strip_rows = PRIMARY_TILE_Y
    if type(strip_rows) is not int or strip_rows != PRIMARY_TILE_Y:
        raise ValueError("DIR-19 requires strip_rows == 85")
    return width, height, strip_rows


def tile_plan(width=WIDTH, height=HEIGHT, strip_rows=PRIMARY_TILE_Y) -> dict:
    width, height, strip_rows = _validate_geometry(width, height, strip_rows)
    x_ranges = []
    x = 0
    while x < width:
        x1 = min(width, x + TILE_X)
        x_ranges.append((x, x1))
        x = x1
    y_ranges = []
    y = 0
    while y < height:
        y1 = min(height, y + strip_rows)
        y_ranges.append((y, y1))
        y = y1
    x_tiles = len(x_ranges)
    y_tiles = len(y_ranges)
    x_seams = [x0 for x0, _ in x_ranges[1:]]
    y_seams = [y0 for y0, _ in y_ranges[1:]]
    x_tail = x_ranges[-1][1] - x_ranges[-1][0]
    y_tail = y_ranges[-1][1] - y_ranges[-1][0]
    n_values = width * height * 3
    n_bytes = n_values * 4
    lines = width * 3
    row_lines = height * 3
    hgroups = (row_lines + WORKGROUP_SIZE - 1) // WORKGROUP_SIZE
    vgroups = (lines + WORKGROUP_SIZE - 1) // WORKGROUP_SIZE
    horizontal_tile_bytes = TILE_X * height * 3 * 4
    vertical_tile_bytes = strip_rows * width * 3 * 4
    max_tile_bytes = max(horizontal_tile_bytes, vertical_tile_bytes)
    slot_stride = align16(max_tile_bytes)
    coeff_offset = 2 * slot_stride
    up_total = coeff_offset + 24 * 4
    rb_total = max(align16(max_tile_bytes), 16)
    carry_bytes = max(width, height) * 3 * 6 * 4
    commands = 2 * (x_tiles + y_tiles)
    submissions = commands
    barriers = 4 * commands
    copies = 2 * commands + y_tiles + 1
    return {
        "width": width,
        "height": height,
        "tile_x": TILE_X,
        "tile_y": strip_rows,
        "strip_rows": strip_rows,
        "strip_count": y_tiles,
        "x_tiles": x_tiles,
        "y_tiles": y_tiles,
        "tile_count": x_tiles * y_tiles,
        "x_ranges": [list(r) for r in x_ranges],
        "y_ranges": [list(r) for r in y_ranges],
        "x_seams": x_seams,
        "y_seams": y_seams,
        "x_tail": x_tail,
        "y_tail": y_tail,
        "seam_pixels": (
            2 * height * len(x_seams) + 2 * width * len(y_seams)
            - 4 * len(x_seams) * len(y_seams)),
        "tail_word_count": x_tail * y_tail * 3,
        "first_row_words": width * 3,
        "last_row_words": width * 3,
        "first_column_words": height * 3,
        "last_column_words": height * 3,
        "primary_tail_one": (x_tail == 1 and y_tail == 1),
        "lines": lines,
        "row_lines": row_lines,
        "workgroup_size": WORKGROUP_SIZE,
        "horizontal_groups": hgroups,
        "vertical_groups": vgroups,
        "total_groups": (
            2 * x_tiles * hgroups + 2 * y_tiles * vgroups),
        "horizontal_forward_dispatches": x_tiles,
        "horizontal_backward_dispatches": x_tiles,
        "vertical_forward_dispatches": y_tiles,
        "vertical_backward_dispatches": y_tiles,
        "commands": commands,
        "submissions": submissions,
        "fence_waits": submissions,
        "barriers": barriers,
        "copies": copies,
        "n_values": n_values,
        "n_bytes": n_bytes,
        "horizontal_tile_bytes": horizontal_tile_bytes,
        "vertical_tile_bytes": vertical_tile_bytes,
        "max_tile_bytes": max_tile_bytes,
        "slot_stride": slot_stride,
        "coeff_offset": coeff_offset,
        "staging_upload_bytes": up_total,
        "staging_readback_bytes": rb_total,
        "carry_bytes": carry_bytes,
        "external_full_frame_bytes": 3 * n_bytes,
        "upload_bytes": 24 * 4 + 5 * n_bytes,
        "readback_bytes": 4 * n_bytes,
        "total_transfer_bytes": 24 * 4 + 9 * n_bytes,
    }


def allocations(width=WIDTH, height=HEIGHT,
                strip_rows=PRIMARY_TILE_Y) -> dict:
    width, height, strip_rows = _validate_geometry(width, height, strip_rows)
    plan = tile_plan(width, height, strip_rows)
    entries = [
        ("coeffs", 24 * 4, "device"),
        ("tile_a", plan["max_tile_bytes"], "device"),
        ("tile_b", plan["max_tile_bytes"], "device"),
        ("carry_slot_reused", plan["carry_bytes"], "device"),
        ("staging_upload", plan["staging_upload_bytes"], "staging"),
        ("staging_readback", plan["staging_readback_bytes"], "staging"),
    ]
    items = []
    for purpose, requested, kind in entries:
        items.append({
            "purpose": purpose,
            "requested_bytes": requested,
            "kind": kind,
            "device_local": kind == "device",
        })
    device_total = sum(i["requested_bytes"] for i in items
                       if i["kind"] == "device")
    staging_total = sum(i["requested_bytes"] for i in items
                        if i["kind"] == "staging")
    total = device_total + staging_total
    return {
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "entries": items,
        "allocation_count": len(items),
        "buffer_count": len(items),
        "max_buffers": MAX_BUFFERS,
        "device_requested_bytes": device_total,
        "staging_requested_bytes": staging_total,
        "total_requested_bytes": total,
        "budget_bytes": BUDGET_BYTES,
        "fits_budget": total <= BUDGET_BYTES,
        "budget_headroom_bytes": BUDGET_BYTES - total,
        "external_full_frame_bytes": plan["external_full_frame_bytes"],
        "total_device_plus_external_requested_bytes": (
            total + plan["external_full_frame_bytes"]),
        "alignment": 16,
        "minimum_requested_allocation": 16,
        "model_only": True,
        "measured": False,
        "note": "requested VkBuffer sizes in host creation order; actual "
                "VkDeviceMemory alignment/peak and fixed 4 MiB budget "
                "enforcement are measured/reported by the host stats",
    }


def logical_traffic(width=WIDTH, height=HEIGHT,
                    strip_rows=PRIMARY_TILE_Y, mode="exact") -> dict:
    if mode not in MODES:
        raise ValueError("invalid mode")
    plan = tile_plan(width, height, strip_rows)
    p = plan["n_bytes"]
    lines_h = plan["row_lines"]
    lines_v = plan["lines"]
    h_state = max(0, plan["x_tiles"] - 1) * lines_h * 6 * 4
    v_state = max(0, plan["y_tiles"] - 1) * lines_v * 6 * 4
    exact = mode == "exact"
    h_carry = h_state if mode in ("exact", "reset-y") else 0
    v_carry = v_state if mode in ("exact", "reset-x") else 0
    phases = {
        "horizontal_forward": {
            "plane_read_bytes": p,
            "plane_write_bytes": p,
            "carry_read_bytes": h_carry,
            "carry_write_bytes": h_carry,
        },
        "horizontal_backward": {
            "plane_read_bytes": p,
            "plane_write_bytes": p,
            "carry_read_bytes": h_carry,
            "carry_write_bytes": h_carry,
        },
        "vertical_forward": {
            "plane_read_bytes": p,
            "plane_write_bytes": p,
            "carry_read_bytes": v_carry,
            "carry_write_bytes": v_carry,
        },
        "vertical_backward": {
            "plane_read_bytes": p,
            "old_acc_read_bytes": p,
            "old_acc_write_bytes": p,
            "carry_read_bytes": v_carry,
            "carry_write_bytes": v_carry,
        },
    }
    full_plane_read = 5 * p
    full_plane_write = 4 * p
    carry_read = 2 * h_carry + 2 * v_carry
    carry_write = carry_read
    return {
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "mode": mode,
        "phases": phases,
        "full_plane_read_bytes": full_plane_read,
        "full_plane_write_bytes": full_plane_write,
        "total_full_plane_bytes": full_plane_read + full_plane_write,
        "full_plane_planes_equivalent": 9,
        "carry_read_bytes": carry_read,
        "carry_write_bytes": carry_write,
        "total_carry_bytes": carry_read + carry_write,
        "total_logical_bytes": (
            full_plane_read + full_plane_write + carry_read + carry_write),
        "exact_main_loop_only": exact,
        "carry_applied_to_exact_main_loops_only": exact,
        "boundary_initialization_counted": False,
        "model_only": True,
        "measured": False,
        "not_dram_measurement": True,
        "note": (
            "exact main-loop model only: 9 full-plane equivalents plus full "
            "horizontal and vertical cross-tile carry; boundary initialization/"
            "endpoint seed reads and coefficient reads are not counted"
            if mode == "exact" else (
                "reset-x main-loop model: 9 full-plane equivalents plus "
                "vertical-only cross-tile carry (horizontal resets locally, "
                "no horizontal carry); boundary initialization/endpoint seed "
                "reads and coefficient reads are not counted"
                if mode == "reset-x" else
                "reset-y main-loop model: 9 full-plane equivalents plus "
                "horizontal-only cross-tile carry (vertical resets locally, "
                "no vertical carry); boundary initialization/endpoint seed "
                "reads and coefficient reads are not counted")),
    }


def transfer_model(width=WIDTH, height=HEIGHT,
                   strip_rows=PRIMARY_TILE_Y) -> dict:
    plan = tile_plan(width, height, strip_rows)
    p = plan["n_bytes"]
    phases = {
        "horizontal_forward": {"upload_bytes": p, "readback_bytes": p},
        "horizontal_backward": {"upload_bytes": p, "readback_bytes": p},
        "vertical_forward": {"upload_bytes": p, "readback_bytes": p},
        "vertical_backward": {
            "upload_bytes": 2 * p,
            "readback_bytes": p,
        },
    }
    upload = 24 * 4 + 5 * p
    readback = 4 * p
    return {
        "upload_bytes": upload,
        "readback_bytes": readback,
        "total_transfer_bytes": upload + readback,
        "coeffs_upload_bytes": 24 * 4,
        "coeffs_upload_count": 1,
        "coeffs_first_upload": True,
        "tile_upload_bytes": 5 * p,
        "tile_readback_bytes": readback,
        "phases": phases,
        "external_full_frame_bytes": plan["external_full_frame_bytes"],
        "model_only": True,
        "measured": False,
        "note": "host-device copy payload bytes across all tile submissions "
                "(coeffs uploaded once, frame/plane/old_acc tiles streamed); "
                "excludes input file read, final output file write and staging "
                "padding; host stats report measured copy payload totals",
    }


def sync_model(width=WIDTH, height=HEIGHT,
               strip_rows=PRIMARY_TILE_Y) -> dict:
    plan = tile_plan(width, height, strip_rows)
    return {
        "commands": plan["commands"],
        "submissions": plan["submissions"],
        "fence_waits": plan["fence_waits"],
        "barriers": plan["barriers"],
        "barriers_per_tile": 4,
        "barrier_breakdown": {
            "upload_transfer_to_compute": plan["commands"],
            "carry_compute_to_compute_global": plan["commands"],
            "compute_to_transfer": plan["commands"],
            "transfer_to_host": plan["commands"],
        },
        "copies": plan["copies"],
        "horizontal_forward_dispatches": plan[
            "horizontal_forward_dispatches"],
        "horizontal_backward_dispatches": plan[
            "horizontal_backward_dispatches"],
        "vertical_forward_dispatches": plan["vertical_forward_dispatches"],
        "vertical_backward_dispatches": plan["vertical_backward_dispatches"],
        "upload_barriers_per_tile": 1,
        "carry_compute_to_compute_global_per_tile": 1,
        "compute_to_transfer_barriers_per_tile": 1,
        "transfer_to_host_barriers_per_tile": 1,
        "barriers_formula": "4 * commands",
        "copies_formula": "2 * commands + y_tiles + 1",
        "carry_global_dependency": (
            "compute shader write -> compute shader read/write global memory "
            "barrier per tile"),
        "coeffs_upload_count": 1,
        "coeffs_first_upload": True,
        "coeffs_upload_bytes": 24 * 4,
        "single_submission": False,
        "multi_submission": True,
        "tile_streaming": True,
        "submission_policy": "one tile per vkQueueSubmit/vkWaitForFences",
        "protected_handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "handshake_outside_timer": True,
        "timing_boundary": BOUNDARY,
        "timing_is_pure_wait": False,
        "fence_wait_reported_separately": True,
        "stream_wall_reported": True,
        "timeouts": dict(TIMEOUTS),
        "groups_per_horizontal_dispatch": plan["horizontal_groups"],
        "groups_per_vertical_dispatch": plan["vertical_groups"],
        "total_groups": plan["total_groups"],
        "model_only": True,
        "measured": False,
    }


def peak_model(width=WIDTH, height=HEIGHT,
               strip_rows=PRIMARY_TILE_Y) -> dict:
    plan = tile_plan(width, height, strip_rows)
    alloc = allocations(width, height, strip_rows)
    return {
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "allocations": alloc,
        "device_requested_bytes": alloc["device_requested_bytes"],
        "staging_requested_bytes": alloc["staging_requested_bytes"],
        "total_requested_bytes": alloc["total_requested_bytes"],
        "budget_bytes": BUDGET_BYTES,
        "fits_budget": alloc["fits_budget"],
        "budget_headroom_bytes": alloc["budget_headroom_bytes"],
        "external_full_frame_bytes": plan["external_full_frame_bytes"],
        "external_streaming_logical_bytes": plan["external_full_frame_bytes"],
        "external_full_frame_is_process_peak": False,
        "external_arrays": list(EXTERNAL_ARRAYS),
        "write_final_output_serialization_bytes": plan["n_bytes"],
        "write_final_output_serialization_excluded": True,
        "plane_alive_during_write_final_output": True,
        "external_excludes": list(EXTERNAL_EXCLUDES),
        "external_scope_note": EXTERNAL_SCOPE_NOTE,
        "total_device_plus_external_requested_bytes": (
            alloc["total_requested_bytes"] + plan["external_full_frame_bytes"]),
        "total_device_plus_external_is_process_peak": False,
        "total_device_plus_external_scope_note": (
            TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE),
        "device_peak_is_measured_by_host": True,
        "external_memory_is_host_allocation_not_vram": True,
        "model_only": True,
        "measured": False,
        "note": "host stats report measured device allocations/peaks and fixed "
                "budget headroom; this entry is the requested-size model only",
    }


def cost_model(width=WIDTH, height=HEIGHT,
               strip_rows=PRIMARY_TILE_Y, mode="exact") -> dict:
    plan = tile_plan(width, height, strip_rows)
    traffic = logical_traffic(width, height, strip_rows, mode)
    transfer = transfer_model(width, height, strip_rows)
    sync = sync_model(width, height, strip_rows)
    peak = peak_model(width, height, strip_rows)
    return {
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "mode": mode,
        "logical_main_loop_bytes": traffic["total_logical_bytes"],
        "host_device_transfer_bytes": transfer["total_transfer_bytes"],
        "total_data_movement_model_bytes": (
            traffic["total_logical_bytes"] + transfer["total_transfer_bytes"]),
        "commands": sync["commands"],
        "submissions": sync["submissions"],
        "fence_waits": sync["fence_waits"],
        "barriers": sync["barriers"],
        "copies": sync["copies"],
        "total_groups": sync["total_groups"],
        "budget_bytes": BUDGET_BYTES,
        "budget_headroom_bytes": peak["budget_headroom_bytes"],
        "external_full_frame_bytes": plan["external_full_frame_bytes"],
        "model_only": True,
        "measured": False,
        "not_measured_timing": True,
        "note": "static logical traffic + transfer + sync + peak cost model "
                "only; no measured timing or bandwidth claim; host stats "
                "report measured copy payload bytes, sync counts, stream wall "
                "and fence-wait times separately",
    }


def capability_tiers() -> list:
    return [
        {"width": w, "height": h, "strip_rows": s}
        for w, h, s in CAPABILITY_TIERS
    ]


def primary_inputs() -> dict:
    return iir11.input_arrays(
        WIDTH, HEIGHT, PRIMARY_TILE_Y,
        sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
        pattern="mixed", seed=2026, fused_fma=True)


def encode_primary_input() -> bytes:
    return iir11.encode_input(primary_inputs())


def _transpose_plane(values, width, height) -> list:
    if len(values) != width * height * 3:
        raise ValueError("plane shape mismatch")
    return [
        values[3 * (y * width + x) + c]
        for x in range(width)
        for y in range(height)
        for c in range(3)
    ]


def _columns(values, width, height, accumulator=None) -> list:
    coeffs, active = iir11._prepare_coefficients(SIGMAS, ACTIVE)
    return iir11._vertical_plane(
        values, width, height, coeffs, active, WEIGHT, True,
        accumulator=accumulator)["output"]


def _primary_frames(width=WIDTH, height=HEIGHT):
    case = iir11.input_arrays(
        width, height, PRIMARY_TILE_Y,
        sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
        pattern="mixed", seed=2026, fused_fma=True)
    return case["frames"]["input"], case["frames"]["old_acc"]


def reference_full(width=WIDTH, height=HEIGHT,
                   strip_rows=PRIMARY_TILE_Y) -> list:
    width, height, strip_rows = _validate_geometry(width, height, strip_rows)
    case = iir11.input_arrays(
        width, height, strip_rows,
        sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
        pattern="mixed", seed=2026, fused_fma=True)
    return iir11.run_full_output(
        case["frames"]["input"], width, height,
        SIGMAS, ACTIVE, WEIGHT, case["frames"]["old_acc"],
        fused_fma=True)


def reference_reset_x(width=WIDTH, height=HEIGHT) -> list:
    width, height, _ = _validate_geometry(width, height, PRIMARY_TILE_Y)
    frame, old = _primary_frames(width, height)
    transposed = _transpose_plane(frame, width, height)
    chunks = []
    for start in range(0, width, TILE_X):
        rows = min(TILE_X, width - start)
        base = 3 * height * start
        segment = transposed[base:base + 3 * height * rows]
        chunks.extend(_columns(segment, height, rows, None))
    horizontal = _transpose_plane(chunks, height, width)
    return _columns(horizontal, width, height, old)


def reference_reset_y(width=WIDTH, height=HEIGHT) -> list:
    width, height, _ = _validate_geometry(width, height, PRIMARY_TILE_Y)
    frame, old = _primary_frames(width, height)
    full = iir11._run_full_component(
        frame, width, height, SIGMAS, ACTIVE, WEIGHT, old,
        fused_fma=True)
    source = full["horizontal_plane"]
    data = []
    for start in range(0, height, PRIMARY_TILE_Y):
        rows = min(PRIMARY_TILE_Y, height - start)
        base = 3 * width * start
        segment = source[base:base + 3 * width * rows]
        acc = old[base:base + 3 * width * rows]
        data.extend(_columns(segment, width, rows, acc))
    return data


def reference_mode(mode, width=WIDTH, height=HEIGHT) -> list:
    if mode == "exact":
        return reference_full(width, height, PRIMARY_TILE_Y)
    if mode == "reset-x":
        return reference_reset_x(width, height)
    if mode == "reset-y":
        return reference_reset_y(width, height)
    raise ValueError("invalid mode")


def pack_output(values) -> bytes:
    return iir11.pack_output(values)


def compare_output(actual_blob, expected, width=WIDTH,
                   height=HEIGHT) -> dict:
    width, height, _ = _validate_geometry(width, height, PRIMARY_TILE_Y)
    n = width * height * 3
    if type(actual_blob) not in (bytes, bytearray):
        raise ValueError("output must be bytes")
    if len(actual_blob) != n * 4:
        raise ValueError("output size mismatch")
    if type(expected) not in (list, tuple):
        raise ValueError("expected must be a sequence")
    if len(expected) != n:
        raise ValueError("expected count mismatch")
    return iir11.compare_output(actual_blob, expected, width, height)


def validate_measured_stats(stats: dict, width=None, height=None,
                            strip_rows=None) -> dict:
    if type(stats) is not dict:
        raise ValueError("stats must be a dict")
    mode = stats.get("mode")
    if type(mode) is not str or mode not in MODES:
        raise ValueError("invalid mode")
    w = stats.get("width") if width is None else width
    h = stats.get("height") if height is None else height
    s = stats.get("strip_rows") if strip_rows is None else strip_rows
    plan = tile_plan(w, h, s)
    w, h, s = plan["width"], plan["height"], plan["strip_rows"]
    alloc = allocations(w, h, s)
    traffic = logical_traffic(w, h, s, mode)
    transfer = transfer_model(w, h, s)
    sync = sync_model(w, h, s)
    peak = peak_model(w, h, s)
    expected = {
        "result": "ok",
        "prototype": "iir19_budget_v1",
        "mode": mode,
        "width": w,
        "height": h,
        "strip_rows": s,
        "strip_count": plan["strip_count"],
        "lines": plan["lines"],
        "flags": 15,
        "active_mask": 7,
        "fused_fma": True,
        "input_format": "IIR10IN1",
        "output_format": "raw_f32_le",
        "output_count": plan["n_values"],
        "output_bytes": plan["n_bytes"],
        "tile_x": TILE_X,
        "tile_y": s,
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
        "barrier_breakdown": sync["barrier_breakdown"],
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
        "fixed_vram_budget": True,
        "budget_bytes": BUDGET_BYTES,
        "budget_enforced": True,
        "budget_ok": True,
        "buffer_count": alloc["allocation_count"],
        "max_buffers": MAX_BUFFERS,
        "allocation_count": alloc["allocation_count"],
        "external_full_frame_bytes": plan["external_full_frame_bytes"],
        "external_streaming_logical_bytes": plan["external_full_frame_bytes"],
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes": plan["n_bytes"],
        "write_final_output_serialization_excluded": True,
        "plane_alive_during_write_final_output": True,
        "external_scope_note": EXTERNAL_SCOPE_NOTE,
        "total_device_plus_external_is_process_peak": False,
        "total_device_plus_external_scope_note": (
            TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE),
        "timeouts": dict(TIMEOUTS),
        "heap_usage_is_peak": False,
        "verification_surface": "none",
        "vendor_id": 0x10DE,
        "model_only": False,
        "measured": True,
    }
    for key, value in expected.items():
        got = stats.get(key)
        if type(got) is not type(value) or got != value:
            raise ValueError("stats mismatch for %s" % key)
    for dict_key in ("barrier_breakdown", "timeouts"):
        want_dict = expected[dict_key]
        got_dict = stats.get(dict_key)
        if type(got_dict) is not dict or set(got_dict) != set(want_dict):
            raise ValueError("%s mismatch" % dict_key)
        for key, value in want_dict.items():
            got = got_dict.get(key)
            if type(got) is not int or got != value:
                raise ValueError("%s mismatch for %s" % (dict_key, key))
    reuse = stats.get("buffer_reuse")
    if type(reuse) is not dict:
        raise ValueError("missing buffer_reuse")
    for key in ("tile_a_tile_b_reused_across_all_sweeps",
                "carry_slot_reused_across_tiles_and_axes",
                "staging_reused_per_tile",
                "external_plane_reused_in_place",
                "external_old_acc_in_place"):
        if reuse.get(key) is not True:
            raise ValueError("buffer_reuse mismatch")
    for key in ("x_seams", "y_seams"):
        seams = stats.get(key)
        if type(seams) is not list or not all(
                type(x) is int for x in seams):
            raise ValueError("seams type mismatch")
    arrays = stats.get("external_arrays")
    if (type(arrays) is not list or len(arrays) != len(EXTERNAL_ARRAYS)
            or any(type(x) is not str for x in arrays)
            or arrays != list(EXTERNAL_ARRAYS)):
        raise ValueError("external_arrays mismatch")
    excludes = stats.get("external_excludes")
    if (type(excludes) is not list
            or len(excludes) != len(EXTERNAL_EXCLUDES)
            or any(type(x) is not str for x in excludes)
            or excludes != list(EXTERNAL_EXCLUDES)):
        raise ValueError("external_excludes mismatch")
    mvm = stats.get("model_vs_measured")
    if type(mvm) is not dict or mvm != MODEL_VS_MEASURED:
        raise ValueError("model_vs_measured mismatch")
    surface = stats.get("measurement_surface")
    if type(surface) is not str or surface != MEASUREMENT_SURFACE:
        raise ValueError("measurement_surface mismatch")
    caps = stats.get("caps")
    if type(caps) is not dict:
        raise ValueError("missing caps")
    max_requested = max(i["requested_bytes"] for i in alloc["entries"])
    cap_bounds = {
        "max_storage_buffer_range": (max_requested, 2 ** 32 - 1),
        "max_compute_work_group_count_x": (
            max(plan["horizontal_groups"], plan["vertical_groups"]),
            2 ** 32 - 1),
        "max_compute_work_group_size_x": (WORKGROUP_SIZE, 2 ** 32 - 1),
        "max_compute_shared_memory_size": (1, 2 ** 32 - 1),
        "max_memory_allocation_size": (max_requested, 2 ** 64 - 1),
    }
    for key, (low, high) in cap_bounds.items():
        val = caps.get(key)
        if type(val) is not int or val < low or val > high:
            raise ValueError("invalid caps %s" % key)
    memory_cap = min(caps["max_memory_allocation_size"], BUDGET_BYTES)
    allocs = stats.get("allocs")
    if type(allocs) is not list or len(allocs) != len(alloc["entries"]):
        raise ValueError("allocs length mismatch")
    total_allocated = 0
    total_local = 0
    requested_total = 0
    for got, want in zip(allocs, alloc["entries"]):
        if type(got) is not dict:
            raise ValueError("allocation entry must be a dict")
        if (type(got.get("purpose")) is not str
                or got["purpose"] != want["purpose"]):
            raise ValueError("allocation purpose mismatch")
        req = got.get("requested_bytes")
        if type(req) is not int or req != want["requested_bytes"]:
            raise ValueError("allocation requested mismatch")
        requested_total += req
        local = got.get("device_local")
        if type(local) is not bool:
            raise ValueError("allocation device_local must be bool")
        if want["device_local"] and local is not True:
            raise ValueError("device allocation not device-local")
        count = got.get("allocation_bytes")
        if type(count) is not int or count < req:
            raise ValueError("allocation_bytes below requested")
        if count > memory_cap or count > BUDGET_BYTES:
            raise ValueError("allocation_bytes exceeds budget/cap")
        total_allocated += count
        if total_allocated > BUDGET_BYTES:
            raise ValueError("cumulative allocations exceed fixed budget")
        if local:
            total_local += count
        for prefix in ("active", "peak"):
            vb = got.get(prefix + "_bytes_after")
            vl = got.get(prefix + "_local_after")
            if type(vb) is not int or vb != total_allocated:
                raise ValueError("allocation cumulative bytes mismatch")
            if type(vl) is not int or vl != total_local:
                raise ValueError("allocation cumulative local mismatch")
    if stats.get("requested_bytes_total") != requested_total:
        raise ValueError("requested_bytes_total mismatch")
    if type(stats.get("requested_bytes_total")) is not int:
        raise ValueError("requested_bytes_total type mismatch")
    for key in ("device_memory_peak_bytes", "device_local_peak_bytes"):
        val = stats.get(key)
        if type(val) is not int or val < 0 or val > BUDGET_BYTES:
            raise ValueError("invalid measured peak")
    if stats["device_memory_peak_bytes"] != total_allocated:
        raise ValueError("device peak does not match cumulative allocations")
    if stats["device_local_peak_bytes"] != total_local:
        raise ValueError("local peak does not match cumulative local allocations")
    headroom = stats.get("budget_headroom_bytes")
    if (type(headroom) is not int or headroom < 0
            or headroom != BUDGET_BYTES - total_allocated):
        raise ValueError("budget headroom mismatch")
    total_dev_ext = stats.get("total_device_plus_external_peak_bytes")
    if (type(total_dev_ext) is not int or total_dev_ext < 0
            or total_dev_ext != (
                total_allocated + plan["external_full_frame_bytes"])):
        raise ValueError("device+external peak mismatch")
    timing = stats.get("timing")
    if type(timing) is not dict:
        raise ValueError("missing timing")
    if timing.get("boundary") != BOUNDARY:
        raise ValueError("timing boundary mismatch")
    if timing.get("stream_wall_boundary") != STREAM_WALL_BOUNDARY:
        raise ValueError("timing stream wall boundary mismatch")
    if timing.get("timing_is_pure_wait") is not False:
        raise ValueError("timing_is_pure_wait must be false")
    if timing.get("elapsed_scope") != ELAPSED_SCOPE:
        raise ValueError("timing elapsed scope mismatch")
    if timing.get("fence_wait_scope") != FENCE_WAIT_SCOPE:
        raise ValueError("timing fence wait scope mismatch")
    elapsed_ms = timing.get("elapsed_ms")
    if (type(elapsed_ms) not in (int, float)
            or not math.isfinite(elapsed_ms) or elapsed_ms <= 0):
        raise ValueError("invalid elapsed_ms")
    fence_ms = timing.get("fence_wait_ms_total")
    if (type(fence_ms) not in (int, float)
            or not math.isfinite(fence_ms) or fence_ms <= 0
            or fence_ms > elapsed_ms):
        raise ValueError("invalid fence_wait_ms_total: require 0 < wait <= elapsed")
    stream_wall_ms = timing.get("stream_wall_ms")
    if (type(stream_wall_ms) not in (int, float)
            or not math.isfinite(stream_wall_ms)
            or stream_wall_ms < elapsed_ms
            or stream_wall_ms > TIMEOUTS["total_stream_seconds"] * 1000.0):
        raise ValueError(
            "invalid stream_wall_ms: require elapsed <= stream <= total limit")
    for key in ("submit_count", "fence_wait_count"):
        val = timing.get(key)
        if type(val) is not int or val != sync["submissions"]:
            raise ValueError("timing %s mismatch" % key)
    return {
        "model": {
            "plan": plan,
            "allocations": alloc,
            "logical_traffic": traffic,
            "transfer": transfer,
            "sync": sync,
            "peak": peak,
        },
        "measured": {
            "device_memory_peak_bytes": stats["device_memory_peak_bytes"],
            "device_local_peak_bytes": stats["device_local_peak_bytes"],
            "external_full_frame_bytes": stats["external_full_frame_bytes"],
            "total_device_plus_external_peak_bytes": stats[
                "total_device_plus_external_peak_bytes"],
            "allocation_count": stats["allocation_count"],
            "buffer_count": stats["buffer_count"],
            "submissions": stats["submissions"],
            "copies": stats["copies"],
            "barriers": stats["barriers"],
            "upload_bytes": stats["upload_bytes"],
            "readback_bytes": stats["readback_bytes"],
            "elapsed_ms": elapsed_ms,
            "fence_wait_ms_total": fence_ms,
            "stream_wall_ms": stream_wall_ms,
        },
    }


def interface_list() -> dict:
    primary = tile_plan()
    return {
        "schema": "iir19-interface-v1",
        "host": "iir19_vulkan.cpp",
        "shaders": [
            "iir19_horizontal_tile.comp",
            "iir19_vertical_tile.comp",
        ],
        "spv": [
            "iir19_horizontal_tile.spv",
            "iir19_vertical_tile.spv",
        ],
        "cli": (
            "iir19_vulkan <exact|reset-x|reset-y> --input <in.bin> "
            "--output <out.bin> [--spv-dir <dir>] --stats <stats.json>"),
        "stats_required": True,
        "stats_optional": False,
        "stats_nonempty": True,
        "stats_independent": True,
        "modes": list(MODES),
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "input_format": "IIR10IN1",
        "output_format": "raw_f32_le",
        "flags_required": 15,
        "tile_x": TILE_X,
        "tile_y": TILE_Y,
        "capability_tiers": [
            {"width": w, "height": h, "strip_rows": s}
            for w, h, s in CAPABILITY_TIERS
        ],
        "primary": {
            "width": WIDTH,
            "height": HEIGHT,
            "strip_rows": PRIMARY_TILE_Y,
            "x_tiles": primary["x_tiles"],
            "y_tiles": primary["y_tiles"],
            "x_tail": primary["x_tail"],
            "y_tail": primary["y_tail"],
        },
        "fixed_vram_budget": True,
        "budget_bytes": BUDGET_BYTES,
        "max_buffers": MAX_BUFFERS,
        "buffer_order": list(BUFFER_PURPOSES),
        "external_full_frame": True,
        "external_arrays": list(EXTERNAL_ARRAYS),
        "external_streaming_logical_bytes_formula": "3P",
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes_formula": "P",
        "write_final_output_serialization_excluded": True,
        "external_excludes": list(EXTERNAL_EXCLUDES),
        "external_scope_note": EXTERNAL_SCOPE_NOTE,
        "multi_submission": True,
        "submission_policy": "one tile per vkQueueSubmit/vkWaitForFences",
        "barriers_per_tile": 4,
        "barrier_breakdown": [
            "upload_transfer_to_compute",
            "carry_compute_to_compute_global",
            "compute_to_transfer",
            "transfer_to_host",
        ],
        "coeffs_first_upload": True,
        "coeffs_upload_bytes": 24 * 4,
        "timing_boundary": BOUNDARY,
        "timing_is_pure_wait": False,
        "fence_wait_reported_separately": True,
        "stream_wall_reported": True,
        "timeouts": dict(TIMEOUTS),
        "protected_entry": True,
        "bare_execution_entry": False,
        "logical_traffic_model_only": True,
        "cost_model_only": True,
        "host_stats_measured": True,
    }


def budget(width=WIDTH, height=HEIGHT, strip_rows=PRIMARY_TILE_Y,
           mode="exact") -> dict:
    return {
        "mode": mode,
        "plan": tile_plan(width, height, strip_rows),
        "allocations": allocations(width, height, strip_rows),
        "logical_traffic": logical_traffic(width, height, strip_rows, mode),
        "transfer": transfer_model(width, height, strip_rows),
        "sync": sync_model(width, height, strip_rows),
        "peak": peak_model(width, height, strip_rows),
        "cost": cost_model(width, height, strip_rows, mode),
        "model_only": True,
        "measured": False,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(budget(), indent=2, sort_keys=True))
