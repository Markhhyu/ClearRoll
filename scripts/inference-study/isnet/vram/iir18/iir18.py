#!/usr/bin/env python3
"""DIR-18 synthetic IIR Vulkan dual-axis tiled prototype model and interface.

All values here are static geometry, allocation, traffic, transfer and sync
models, plus the independent CPU full-frame reference.  They are not GPU
measurements; the protected Vulkan host is executed only by the coordinator
under the experiment gate.
"""

from __future__ import annotations

import math
from pathlib import Path
import struct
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
PRIMARY = {"width": WIDTH, "height": HEIGHT, "strip_rows": PRIMARY_TILE_Y}
SIGMAS = (3.2, 6.0, 10.0)
ACTIVE = (True, True, True)
WEIGHT = (0.25, 0.5, 0.75)
BOUNDARY = (
    "host steady_clock from immediately before vkQueueSubmit to immediately "
    "after vkWaitForFences; includes upload copies, all tiled compute dispatches "
    "and final-output copy; DIR10_READY/G and DIR10_DRAINED/X handshake waits, "
    "CPU map, finite validation, file writes and vkQueueWaitIdle drain are "
    "outside the timer")


def align16(value: int) -> int:
    return (value + 15) & ~15


def _validate_geometry(width, height, strip_rows=None) -> tuple[int, int, int]:
    for name, value in (("width", width), ("height", height)):
        if type(value) is not int or value <= 0:
            raise ValueError("invalid %s" % name)
    if (width, height) not in ((37, 341), (512, 512)):
        raise ValueError(
            "DIR-18 supports only the 37x341 and 512x512 tiers")
    if width > ORIGINAL_MAX_DIM or height > ORIGINAL_MAX_DIM:
        raise ValueError("dimension exceeds original iir12 max_dim")
    if width * height > ORIGINAL_MAX_PIXELS:
        raise ValueError("pixels exceed original iir12 max_pixels")
    if width > MAX_DIM or height > MAX_DIM or width * height > MAX_PIXELS:
        raise ValueError("DIR-18 prototype supports up to 512x512")
    if strip_rows is None:
        strip_rows = PRIMARY_TILE_Y
    if type(strip_rows) is not int or strip_rows != PRIMARY_TILE_Y:
        raise ValueError("DIR-18 requires strip_rows == 85")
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
    commands = 2 * (x_tiles + y_tiles)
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
        "barriers": commands + 3,
        "submissions": 1,
        "n_values": n_values,
        "n_bytes": n_bytes,
        "upload_bytes": 24 * 4 + 2 * n_bytes,
        "readback_bytes": n_bytes,
        "total_transfer_bytes": 24 * 4 + 3 * n_bytes,
    }


def allocations(width=WIDTH, height=HEIGHT,
                strip_rows=PRIMARY_TILE_Y) -> dict:
    width, height, strip_rows = _validate_geometry(width, height, strip_rows)
    n_values = width * height * 3
    n_bytes = n_values * 4
    carry_bytes = max(width, height) * 3 * 6 * 4
    entries = [
        ("coeffs", 24 * 4, "device"),
        ("input_frame", n_bytes, "device"),
        ("old_acc_inplace", n_bytes, "device"),
        ("plane_horiz_vert_inplace", n_bytes, "device"),
        ("carry_slot_reused", carry_bytes, "device"),
        ("staging_upload", align16(24 * 4 + 2 * n_bytes), "staging"),
        ("staging_readback", max(align16(n_bytes), 16), "staging"),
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
    return {
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "entries": items,
        "allocation_count": len(items),
        "device_requested_bytes": device_total,
        "staging_requested_bytes": staging_total,
        "total_requested_bytes": device_total + staging_total,
        "alignment": 16,
        "minimum_requested_allocation": 16,
        "model_only": True,
        "measured": False,
        "note": "requested VkBuffer sizes in host creation order; actual "
                "VkDeviceMemory alignment/minimum and driver overhead are "
                "reported separately by the host stats, not modeled here",
    }


def logical_traffic(width=WIDTH, height=HEIGHT,
                    strip_rows=PRIMARY_TILE_Y, mode="exact") -> dict:
    if mode not in MODES:
        raise ValueError("invalid mode")
    plan = tile_plan(width, height, strip_rows)
    p = plan["n_bytes"]
    lines_h = plan["row_lines"]
    lines_v = plan["lines"]
    h_bound = max(0, plan["x_tiles"] - 1)
    v_bound = max(0, plan["y_tiles"] - 1)
    h_state = h_bound * lines_h * 6 * 4
    v_state = v_bound * lines_v * 6 * 4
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
        "model_only": True,
        "measured": False,
        "not_dram_measurement": True,
        "exact_main_loop_only": exact,
        "carry_applied_to_exact_main_loops_only": exact,
        "boundary_initialization_counted": False,
        "note": (
            "exact main-loop model only: 9 full-plane equivalents plus "
            "full horizontal and vertical cross-tile carry; boundary "
            "initialization/endpoint seed reads and coefficient reads are "
            "not counted; cache effects are not modeled"
            if mode == "exact" else (
                "reset-x main-loop model: 9 full-plane equivalents plus "
                "vertical-only cross-tile carry (horizontal resets locally, "
                "no horizontal carry); boundary initialization/endpoint seed "
                "reads and coefficient reads are not counted; cache effects "
                "are not modeled"
                if mode == "reset-x" else
                "reset-y main-loop model: 9 full-plane equivalents plus "
                "horizontal-only cross-tile carry (vertical resets locally, "
                "no vertical carry); boundary initialization/endpoint seed "
                "reads and coefficient reads are not counted; cache effects "
                "are not modeled")),
    }


def transfer_model(width=WIDTH, height=HEIGHT,
                   strip_rows=PRIMARY_TILE_Y) -> dict:
    plan = tile_plan(width, height, strip_rows)
    return {
        "upload_bytes": plan["upload_bytes"],
        "readback_bytes": plan["readback_bytes"],
        "total_transfer_bytes": plan["total_transfer_bytes"],
        "coeffs_bytes": 24 * 4,
        "frame_bytes": plan["n_bytes"],
        "old_acc_bytes": plan["n_bytes"],
        "output_bytes": plan["n_bytes"],
        "model_only": True,
        "measured": False,
        "note": "exact host copy byte counts (coeffs + frame + old_acc "
                "upload; final output readback), excluding staging padding",
    }


def sync_model(width=WIDTH, height=HEIGHT,
               strip_rows=PRIMARY_TILE_Y) -> dict:
    plan = tile_plan(width, height, strip_rows)
    return {
        "commands": plan["commands"],
        "barriers": plan["barriers"],
        "submissions": plan["submissions"],
        "horizontal_forward_dispatches": plan[
            "horizontal_forward_dispatches"],
        "horizontal_backward_dispatches": plan[
            "horizontal_backward_dispatches"],
        "vertical_forward_dispatches": plan["vertical_forward_dispatches"],
        "vertical_backward_dispatches": plan["vertical_backward_dispatches"],
        "upload_barriers": 1,
        "compute_barriers": plan["commands"],
        "final_compute_to_transfer_barriers": 1,
        "transfer_to_host_barriers": 1,
        "barriers_formula": "commands + 3",
        "single_submission": True,
        "protected_handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "handshake_outside_timer": True,
        "groups_per_horizontal_dispatch": plan["horizontal_groups"],
        "groups_per_vertical_dispatch": plan["vertical_groups"],
        "total_groups": plan["total_groups"],
        "model_only": True,
        "measured": False,
    }


def peak_model(width=WIDTH, height=HEIGHT,
               strip_rows=PRIMARY_TILE_Y) -> dict:
    alloc = allocations(width, height, strip_rows)
    return {
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "allocations": alloc,
        "device_requested_bytes": alloc["device_requested_bytes"],
        "staging_requested_bytes": alloc["staging_requested_bytes"],
        "total_requested_bytes": alloc["total_requested_bytes"],
        "device_peak_is_measured_by_host": True,
        "model_only": True,
        "measured": False,
        "note": "host stats report actual VkDeviceMemory peaks; this entry "
                "is the requested-size model only",
    }


def capability_tiers() -> list:
    return [
        {"width": w, "height": h, "strip_rows": s}
        for w, h, s in CAPABILITY_TIERS
    ]


def primary_inputs() -> dict:
    case = iir11.input_arrays(
        WIDTH, HEIGHT, PRIMARY_TILE_Y,
        sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
        pattern="mixed", seed=2026, fused_fma=True)
    return case


def encode_primary_input() -> bytes:
    case = primary_inputs()
    return iir11.encode_input(case)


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


def reference_reset_x(width=WIDTH, height=HEIGHT) -> list:
    """CPU local-restart reference for reset-x: each x chunk has its own
    forward/backward endpoints, then the normal full vertical pass applies."""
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
    """CPU local-restart reference for reset-y: the normal full horizontal
    plane feeds y chunks with independent forward/backward endpoints."""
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
    if mode not in MODES:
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
    expected = {
        "result": "ok",
        "prototype": "iir18_tiled_v1",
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
        "submissions": sync["submissions"],
        "verification_surface": "none",
        "vendor_id": 0x10DE,
        "allocation_count": alloc["allocation_count"],
        "heap_usage_is_peak": False,
    }
    for key, value in expected.items():
        got = stats.get(key)
        if type(got) is not type(value) or got != value:
            raise ValueError("stats mismatch for %s" % key)
    reuse = stats.get("buffer_reuse")
    if type(reuse) is not dict:
        raise ValueError("missing buffer_reuse")
    for key in ("plane_horizontal_then_vertical_forward",
                "carry_slot_horizontal_vertical_forward_backward",
                "old_acc_inplace_final_output"):
        if reuse.get(key) is not True:
            raise ValueError("buffer_reuse mismatch")
    for key in ("x_seams", "y_seams"):
        seams = stats.get(key)
        if type(seams) is not list or not all(
                type(s) is int for s in seams):
            raise ValueError("seams type mismatch")
    caps = stats.get("caps")
    if type(caps) is not dict:
        raise ValueError("missing caps")
    max_requested = max(
        i["requested_bytes"] for i in alloc["entries"])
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
    memory_cap = min(caps["max_memory_allocation_size"], 256 << 20)
    storage_cap = caps["max_storage_buffer_range"]
    allocs = stats.get("allocs")
    if type(allocs) is not list or len(allocs) != len(alloc["entries"]):
        raise ValueError("allocs length mismatch")
    total_allocated = 0
    total_local = 0
    for got, want in zip(allocs, alloc["entries"]):
        if type(got) is not dict:
            raise ValueError("allocation entry must be a dict")
        if (type(got.get("purpose")) is not str
                or got["purpose"] != want["purpose"]):
            raise ValueError("allocation mismatch for %s" % want["purpose"])
        req = got.get("requested_bytes")
        if type(req) is not int or req != want["requested_bytes"]:
            raise ValueError("allocation requested mismatch")
        local = got.get("device_local")
        if type(local) is not bool:
            raise ValueError("allocation device_local must be bool")
        if want["device_local"] and local is not True:
            raise ValueError("device allocation not device-local")
        count = got.get("allocation_bytes")
        if type(count) is not int or count < req:
            raise ValueError("allocation_bytes below requested")
        if (count > memory_cap or count > (256 << 20)
                or count > storage_cap):
            raise ValueError("allocation_bytes exceeds cap")
        total_allocated += count
        if total_allocated > (256 << 20):
            raise ValueError("cumulative allocations exceed 256 MiB cap")
        if local:
            total_local += count
        for prefix in ("active", "peak"):
            vb = got.get(prefix + "_bytes_after")
            vl = got.get(prefix + "_local_after")
            if type(vb) is not int or vb != total_allocated:
                raise ValueError("allocation cumulative bytes mismatch")
            if type(vl) is not int or vl != total_local:
                raise ValueError("allocation cumulative local mismatch")
    for key in ("device_memory_peak_bytes", "device_local_peak_bytes"):
        val = stats.get(key)
        if type(val) is not int or val < 0 or val > (256 << 20):
            raise ValueError("invalid measured peak")
    if stats["device_memory_peak_bytes"] != total_allocated:
        raise ValueError("device peak does not match cumulative allocations")
    if stats["device_local_peak_bytes"] != total_local:
        raise ValueError("local peak does not match cumulative local allocations")
    timing = stats.get("timing")
    if type(timing) is not dict:
        raise ValueError("missing timing")
    if timing.get("boundary") != BOUNDARY:
        raise ValueError("timing boundary mismatch")
    elapsed_ms = timing.get("elapsed_ms")
    if (type(elapsed_ms) not in (int, float)
            or not math.isfinite(elapsed_ms) or elapsed_ms <= 0):
        raise ValueError("invalid elapsed_ms")
    return {
        "model": {
            "plan": plan,
            "allocations": alloc,
            "logical_traffic": traffic,
            "transfer": transfer,
            "sync": sync,
        },
        "measured": {
            "device_memory_peak_bytes": stats["device_memory_peak_bytes"],
            "device_local_peak_bytes": stats["device_local_peak_bytes"],
            "allocation_count": stats["allocation_count"],
            "elapsed_ms": timing["elapsed_ms"],
            "commands": stats["commands"],
            "barriers": stats["barriers"],
            "submissions": stats["submissions"],
        },
    }


def interface_list() -> dict:
    primary = tile_plan()
    return {
        "schema": "iir18-interface-v1",
        "host": "iir18_vulkan.cpp",
        "shaders": [
            "iir18_horizontal_tile.comp",
            "iir18_vertical_tile.comp",
        ],
        "spv": [
            "iir18_horizontal_tile.spv",
            "iir18_vertical_tile.spv",
        ],
        "cli": (
            "iir18_vulkan <exact|reset-x|reset-y> --input <in.bin> "
            "--output <out.bin> [--spv-dir <dir>] --stats <stats.json>"),
        "stats_required": True,
        "stats_optional": False,
        "stats_nonempty": True,
        "stats_independent": True,
        "modes": list(MODES),
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "submissions": 1,
        "input_format": "IIR10IN1",
        "output_format": "raw_f32_le",
        "flags_required": 15,
        "tile_x": TILE_X,
        "tile_y": "fixed 85 (header strip_rows must be 85)",
        "max_dim": MAX_DIM,
        "max_pixels": MAX_PIXELS,
        "original_limits": {
            "max_dim": ORIGINAL_MAX_DIM,
            "max_pixels": ORIGINAL_MAX_PIXELS,
            "max_input_bytes": MAX_INPUT_BYTES,
        },
        "primary": {
            "width": WIDTH,
            "height": HEIGHT,
            "strip_rows": PRIMARY_TILE_Y,
            "x_tiles": primary["x_tiles"],
            "y_tiles": primary["y_tiles"],
            "x_tail": primary["x_tail"],
            "y_tail": primary["y_tail"],
        },
        "capability_tiers": [
            {"width": w, "height": h, "strip_rows": s}
            for w, h, s in CAPABILITY_TIERS
        ],
        "buffer_order": [
            "coeffs",
            "input_frame",
            "old_acc_inplace",
            "plane_horiz_vert_inplace",
            "carry_slot_reused",
            "staging_upload",
            "staging_readback",
        ],
        "buffer_reuse": {
            "plane_horizontal_then_vertical_forward": True,
            "carry_slot_horizontal_vertical_forward_backward": True,
            "old_acc_inplace_final_output": True,
        },
        "logical_traffic_modes": list(MODES),
        "logical_traffic_exact_main_loops_only": True,
        "logical_traffic_boundary_initialization_counted": False,
        "logical_traffic_reset_carry": (
            "non-reset-axis carry only (reset-x: vertical; reset-y: horizontal)"),
        "protected_entry": True,
        "bare_execution_entry": False,
        "model_only": True,
        "measured": False,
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
        "model_only": True,
        "measured": False,
    }


if __name__ == "__main__":
    import json
    print(json.dumps(budget(), indent=2, sort_keys=True))
