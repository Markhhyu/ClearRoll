#!/usr/bin/env python3
"""DIR-24 V24 band-fused checkpoint streaming IIR static module.

Static synthetic module only.  It models and validates the V24 host/shaders
and provides CPU exact/reset references, seam/tail checks, balanced-repeat
normal checks, full-frame/V20 comparison models and single-variable
checkpoint-store isolation.  It never starts a process, compiles, loads a
device, uses the network, or writes files.  All dynamic build/test/device
work belongs to the coordinator experiment gate double-lock.
"""
from __future__ import annotations

import copy
import importlib
import json
import math
import os
from pathlib import Path
import struct
import sys

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent


def _load_module(full_name: str):
    if full_name in sys.modules:
        return sys.modules[full_name]
    saved_path = list(sys.path)
    candidates = [str(_VRAM)]
    env = os.environ.get("IIR24_VRAM_DIR")
    if env and env not in candidates:
        candidates.append(env)
    try:
        for candidate in candidates:
            if candidate not in sys.path:
                sys.path.insert(0, candidate)
        return importlib.import_module(full_name)
    finally:
        sys.path[:] = saved_path


iir11 = _load_module("iir11")
_BASELINES = {}


def _baseline(version: str):
    if version not in _BASELINES:
        if version == "18":
            _BASELINES[version] = _load_module("iir18.iir18")
        elif version == "20":
            _BASELINES[version] = _load_module("iir20.iir20")
        elif version == "21":
            _BASELINES[version] = _load_module("iir21.iir21")
        else:
            raise ValueError("unsupported baseline version")
    return _BASELINES[version]


WIDTH = 37
HEIGHT = 341
STRIP_ROWS = 85
PRIMARY = {"width": 37, "height": 341, "strip_rows": 85}
TIERS = (
    {"width": 37, "height": 341, "strip_rows": 85},
    {"width": 512, "height": 512, "strip_rows": 85},
    {"width": 1024, "height": 1024, "strip_rows": 85},
    {"width": 2048, "height": 2048, "strip_rows": 85},
    {"width": 1021, "height": 1031, "strip_rows": 85},
)
COMPARISON_TIER = {"width": 512, "height": 512, "strip_rows": 85}
MAX_DIM = 2048
MAX_PIXELS = 2048 * 2048
ORIGINAL_MAX_DIM = 4096
ORIGINAL_MAX_PIXELS = 1_000_000
MAX_INPUT_BYTES = 128 * 1024 * 1024
WORKGROUP_SIZE = 64
MODES = ("exact", "reset-x", "reset-y")
VARIANTS = ("auto", "device", "host")
CHECKPOINT_STORES = ("device", "host")
BUDGET_BYTES = 4 * 1024 * 1024
BUDGET_SAFETY_MARGIN_BYTES = 256 * 1024
REQUESTED_BUDGET_LIMIT_BYTES = (
    BUDGET_BYTES - BUDGET_SAFETY_MARGIN_BYTES)
MAX_BUFFERS = 8
MAX_CHUNKS = 64
MAX_REPEATS = 8
MIB_BYTES = 1024 * 1024
MB_BYTES = 1000 * 1000
RATE_UNIT = "MiB (1048576 bytes; decimal MB=1000000 bytes is not used)"
SIGMAS = (3.2, 6.0, 10.0)
ACTIVE = (True, True, True)
WEIGHT = (0.25, 0.5, 0.75)
SEED = 2026
PRIMARY_TILE_X = 12
PRIMARY_TILE_Y = 85
V20_COMPARISON_TILE_X = 105
V20_COMPARISON_TILE_Y = 105
TIMEOUTS = {
    "handshake_seconds": 30,
    "fence_seconds": 30,
    "total_stream_seconds": 100,
}
EXTERNAL_EXCLUDES = [
    "write_final_output P-byte serialization vector",
    "input parsing temporaries",
    "Vulkan driver/runtime/allocator overhead",
    "heap fragmentation/metadata",
    "other process memory",
]
PROTOTYPE = "iir24_band_fused_v1"
MODULE_NAME = "iir24"
INPUT_FORMAT = "IIR10IN1"
OUTPUT_FORMAT = "raw_f32_le"
FLAGS_REQUIRED = 15
ACTIVE_MASK_REQUIRED = 7
HANDSHAKE = ["DIR10_READY", "G", "DIR10_DRAINED", "X"]
CUMULATIVE_BUDGET_SCOPE = (
    "cumulative actual Vulkan allocations across all device and staging "
    "blocks must stay within the 4 MiB budget with a 256 KiB safety margin; "
    "each block is also capped at 4 MiB; external host arrays and the "
    "sampled process peak are reported separately")
EXTERNAL_SCOPE_NOTE = (
    "external_arrays_bytes is the sum of the host external arrays listed in "
    "external_arrays_breakdown (frame+old_acc, plus checkpoints when "
    "checkpoint_store=host); this is not a full-process host peak and "
    "excludes write_final_output's separate P-byte serialization vector, "
    "input parsing temporaries, Vulkan driver/runtime/allocator overhead, "
    "heap fragmentation/metadata and other process memory")
TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE = (
    "total_device_plus_external_peak_bytes is measured cumulative device peak "
    "plus the external host arrays; it is not a full-process host peak and "
    "excludes write_final_output's separate P-byte serialization vector, "
    "input parsing temporaries, Vulkan driver/runtime/allocator overhead, "
    "heap fragmentation/metadata and other process memory")
BOUNDARY = (
    "host steady_clock per submission from immediately before vkQueueSubmit to "
    "immediately after vkWaitForFences, summed over all chunk submissions; "
    "includes the submitted upload copies, barriers, compute dispatches, "
    "readback copies and fence wait; excludes host persistent map/unmap, "
    "staging packing/unpacking, DIR10_READY/G and DIR10_DRAINED/X handshake "
    "waits, final output/stats writes, CPU finite validation and "
    "vkQueueWaitIdle drain; it is submit-to-wait elapsed time, not pure fence "
    "wait")
STREAM_WALL_BOUNDARY = (
    "host steady_clock from immediately before persistent staging map to "
    "immediately after final readback unmap; includes persistent staging map/"
    "unmap, per-chunk host staging packing/unpacking, vkQueueSubmit, "
    "vkWaitForFences, submitted copies/barriers/dispatches; excludes handshake "
    "waits, final output/stats writes, CPU finite validation and "
    "vkQueueWaitIdle drain")
ELAPSED_SCOPE = (
    "sum over chunk submissions of per-submission host steady_clock from "
    "immediately before vkQueueSubmit to immediately after vkWaitForFences")
FENCE_WAIT_SCOPE = "sum of pure host vkWaitForFences durations"
STREAM_WALL_SCOPE = (
    "host steady_clock from immediately before persistent staging map to "
    "immediately after final readback unmap")
DRAIN_SCOPE = (
    "host steady_clock of vkQueueWaitIdle after stream_wall end; drain is "
    "outside stream_wall_ms and outside the submit-to-wait elapsed sum; full "
    "process timing is measured externally by the coordinator")
FULL_PROCESS_NOTE = (
    "stream_plus_drain_ms is only the host stream wall plus queue-idle drain "
    "subtotal; full process time includes startup, admission, handshake waits, "
    "final output/stats writes and teardown and is measured externally by the "
    "coordinator; host stats do not claim a full-process measurement")
TIMING_COMPONENTS_NOTE = (
    "map/unmap and host pack/unpack durations are separately measured actual "
    "host steady_clock milliseconds; host_pack includes first-chunk "
    "coefficient loading; map+unmap+pack+unpack+elapsed must not exceed "
    "stream_wall_ms (1e-6 ms precision tolerance)")
TIMING_COMPONENTS_PRECISION_MS = 1e-6
TIMING_COMPONENTS = (
    "map_ms_total",
    "unmap_ms_total",
    "host_pack_ms_total",
    "host_unpack_ms_total",
)
GUARD_WINDOWS_MS = {
    "ready_after_ms": 6000,
    "drained_after_ms": 1450,
    "total_ms": 7450,
}
PHASE_A_SCOPE = (
    "sum over repeats of the Phase A top-down forward/checkpoint pass host "
    "wall window; includes host pack, upload copies, barriers, dispatches, "
    "fence wait and host unpack, not a pure compute time")
PHASE_B_SCOPE = (
    "sum over repeats of the Phase B bottom-up horizontal recompute plus "
    "vertical forward recompute/backward/mix pass host wall window; includes "
    "host pack, upload copies, barriers, dispatches, fence wait, readback and "
    "host unpack, not a pure compute time")
REPEAT_VERIFICATION_NOTE = (
    "restore and reference arrays are allocated only when repeat_count > 1 "
    "for same-process fixed-workload determinism checks; they are host "
    "verification arrays excluded from the cumulative device 4 MiB budget "
    "and from external_arrays_bytes, and are reported here separately")
PHASE_AB_SCOPE_NOTE = (
    "per-repeat phase_a_ms and phase_b_ms are host steady_clock wall windows "
    "that include host pack, upload copies, barriers, dispatches, fence wait, "
    "readback and host unpack; they are not pure compute times")
TIMING_BREAKDOWN_NOTE = (
    "Phase A/Phase B wall windows (including transfer and wait), "
    "transfer/unpack, sync, drain, 6 s + 1.45 s guard windows and "
    "whole-process time are reported separately and are not added together; "
    "V18/V20 have no recompute phase and no separate queue-idle drain; the "
    "original 5% full-process screening is reported separately")
CORRECTNESS_NOTE = (
    "host stats verify output finiteness only (verification_surface none); "
    "bitwise FP32 reference comparison, seam/tail checks and disconnected "
    "reset controls are performed offline by the coordinator/QA and are kept "
    "separate from timing and resource metrics")
CANDIDATE_POLICY = {
    "per_pair_full_process_reduction_min": 0.05,
    "noise_judged_separately": True,
    "measured_here": False,
    "proves_candidate": False,
    "owner": "coordinator_qa",
    "note": (
        "per-pair full-process reduction of at least 5% is required before a "
        "candidate is recorded; measurement noise is judged separately; this "
        "module only models and never claims the candidate"),
}
MEMORY_TYPE_CANDIDATES_AUTHORITATIVE = "allocs[].memory_type_index"
MEMORY_TYPE_CANDIDATES_NOTE = (
    "top-level indices are only first memory types matching required property "
    "flags; actual per-buffer memory_type_index is in allocs and authoritative")
MODEL_VS_MEASURED = {
    "device_allocations": "measured",
    "transfer_bytes": "measured_from_recorded_copy_payload_bytes",
    "sync_counts": "measured_from_recorded_vk_commands",
    "map_unmap_counts": "measured_from_recorded_host_calls",
    "pack_unpack_counts": "measured_from_recorded_host_calls",
    "map_unmap_ms": "measured_host_map_unmap_elapsed",
    "pack_unpack_ms": "measured_host_pack_unpack_elapsed",
    "elapsed_ms": "measured_host_submit_to_wait_elapsed",
    "fence_wait_ms_total": "measured_pure_host_vkWaitForFences",
    "stream_wall_ms": "measured_host_stream_wall",
    "drain_ms": "measured_host_queue_idle_drain",
    "phase_a_wall_ms": "measured_host_phase_a_wall_including_transfer_and_"
    "wait",
    "phase_b_wall_ms": "measured_host_phase_b_wall_including_transfer_and_"
    "wait",
    "repeat_verification": "measured_host_same_process_repeat_identity",
    "external_arrays_bytes": "host_allocation_not_vram",
    "logical_traffic": "model_only_in_iir24_py",
    "cost_model": "model_only_in_iir24_py",
    "correctness": "offline_coordinator_qa_not_host",
}
MEASUREMENT_SURFACE = (
    "device allocations, copy payload bytes, sync counts, map/unmap and "
    "pack/unpack counts and actual ms, submit-to-wait elapsed, stream wall, "
    "pure fence-wait time and queue-idle drain, Phase A/Phase B wall "
    "(including transfer and wait) and same-process fixed-workload repeat "
    "determinism are host-measured; "
    "logical traffic and cost estimates are model-only in iir24.py; "
    "correctness is verified offline and kept separate")
BALANCED_REPEAT_SEQUENCE = (
    "exact", "reset-x", "reset-y", "reset-y", "reset-x", "exact")
_HEAP_USAGE_NOTE = (
    "VK_EXT_memory_budget heapUsage is sampled after queue drain/readback and "
    "before resource destruction; it is a snapshot, not a heap peak")


def _ceil_div(a: int, b: int) -> int:
    return (a + b - 1) // b


def _align16(value: int) -> int:
    return (value + 15) // 16 * 16


def _validate_variant(variant) -> str:
    if type(variant) is not str or variant not in VARIANTS:
        raise ValueError("variant must be auto, device or host")
    return variant


def _validate_geometry(width, height, strip_rows=None):
    for name, value in (("width", width), ("height", height)):
        if type(value) is not int or value <= 0:
            raise ValueError("invalid %s" % name)
    if width > ORIGINAL_MAX_DIM or height > ORIGINAL_MAX_DIM:
        raise ValueError("dimension exceeds original max_dim")
    if width > MAX_DIM or height > MAX_DIM:
        raise ValueError("DIR-24 supports dimensions up to 2048")
    if width * height > MAX_PIXELS:
        raise ValueError("DIR-24 supports up to 2048x2048 pixels")
    if strip_rows is None:
        strip_rows = STRIP_ROWS
    if type(strip_rows) is not int or strip_rows != STRIP_ROWS:
        raise ValueError("DIR-24 requires strip_rows == 85")
    return width, height, strip_rows


def _tile_choice(width, height):
    if (width, height) == (37, 341):
        return (PRIMARY_TILE_X, PRIMARY_TILE_Y,
                "dir24_qualification_anchor", False)
    if (width, height) == (512, 512):
        return (V20_COMPARISON_TILE_X, V20_COMPARISON_TILE_Y,
                "v20_comparison_anchor", False)
    t_hi = min(width, height)
    if width > 1 and height > 1:
        t_hi = min(width - 1, height - 1)
    t_hi = max(1, t_hi)
    carry = max(width, height) * 72
    for t in range(t_hi, 0, -1):
        max_tile = max(t * height * 12, t * width * 12)
        slot = _align16(max_tile)
        upload = 2 * slot + 96
        readback = 2 * slot
        total = 96 + 2 * max_tile + carry + upload + readback
        if total + BUDGET_SAFETY_MARGIN_BYTES <= BUDGET_BYTES:
            return t, t, "v20_budget_maximized_dynamic", True
    raise ValueError("cannot fit dynamic tile plan under 4 MiB budget")


def _chunk_total(store, width, height, rows):
    vc = width * 72
    w12 = width * 12
    k = _ceil_div(height, rows)
    c = rows * w12
    if store == "device":
        ck_alloc = max(16, (k - 1) * vc)
        return 4 * c + ck_alloc + vc + 192
    return 4 * c + 3 * vc + 192


def _common_chunk_rows(width, height):
    budget = REQUESTED_BUDGET_LIMIT_BYTES
    for rows in range(height, 0, -1):
        if _ceil_div(height, rows) > MAX_CHUNKS:
            continue
        if (_chunk_total("device", width, height, rows) <= budget and
                _chunk_total("host", width, height, rows) <= budget):
            return rows
    return None


def _host_only_chunk_rows(width, height):
    budget = REQUESTED_BUDGET_LIMIT_BYTES
    for rows in range(height, 0, -1):
        if _ceil_div(height, rows) > MAX_CHUNKS:
            continue
        if _chunk_total("host", width, height, rows) <= budget:
            return rows
    return None


def _chunk_plan(width, height, store):
    if store not in CHECKPOINT_STORES:
        raise ValueError("invalid checkpoint store")
    common_rows = _common_chunk_rows(width, height)
    if common_rows is not None:
        chunk_rows = common_rows
    else:
        if store == "device":
            raise ValueError(
                "cannot fit device-resident checkpoints under common "
                "cumulative 4 MiB budget")
        chunk_rows = _host_only_chunk_rows(width, height)
        if chunk_rows is None:
            raise ValueError(
                "cannot fit host-checkpoint plan under cumulative 4 MiB "
                "budget")
    k = _ceil_div(height, chunk_rows)
    if k > MAX_CHUNKS:
        raise ValueError("chunk count exceeds MAX_CHUNKS")
    w12 = width * 12
    chunks = []
    for index in range(k):
        y0 = index * chunk_rows
        y1 = min(height, y0 + chunk_rows)
        rows = y1 - y0
        chunks.append({
            "index": index,
            "y0": y0,
            "y1": y1,
            "rows": rows,
            "bytes": rows * w12,
        })
    return chunk_rows, chunks, _chunk_total(store, width, height, chunk_rows)


def _resolve_store(width, height, variant):
    variant = _validate_variant(variant)
    if variant == "device":
        return "device"
    if variant == "host":
        return "host"
    try:
        _chunk_plan(width, height, "device")
        return "device"
    except ValueError:
        return "host"


def tile_plan(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
              variant="auto") -> dict:
    width, height, strip_rows = _validate_geometry(
        width, height, strip_rows)
    variant = _validate_variant(variant)
    store = _resolve_store(width, height, variant)
    tile_x, tile_y, mode, dynamic = _tile_choice(width, height)
    x_ranges = []
    x = 0
    while x < width:
        x1 = min(width, x + tile_x)
        x_ranges.append([x, x1])
        x = x1
    y_ranges = []
    y = 0
    while y < height:
        y1 = min(height, y + tile_y)
        y_ranges.append([y, y1])
        y = y1
    x_tiles = len(x_ranges)
    y_tiles = len(y_ranges)
    x_seams = [r[0] for r in x_ranges[1:]]
    y_seams = [r[0] for r in y_ranges[1:]]
    x_tail = x_ranges[-1][1] - x_ranges[-1][0]
    y_tail = y_ranges[-1][1] - y_ranges[-1][0]
    chunk_rows, chunks, _ = _chunk_plan(width, height, store)
    chunk_count = len(chunks)
    max_chunk_bytes = max(c["bytes"] for c in chunks)
    vc = width * 72
    checkpoint_total = max(0, chunk_count - 1) * vc
    if store == "device":
        checkpoint_device_bytes = max(16, checkpoint_total)
        checkpoint_host_bytes = 0
        fwd_state_bytes = 0
        staging_ckpt_bytes = 0
    else:
        checkpoint_device_bytes = 0
        checkpoint_host_bytes = checkpoint_total
        fwd_state_bytes = vc
        staging_ckpt_bytes = vc
    n_values = width * height * 3
    n_bytes = n_values * 4
    if store == "device":
        entries = [
            {"purpose": "coeffs", "requested_bytes": 96,
             "kind": "device", "device_local": True},
            {"purpose": "band_acc", "requested_bytes": 2 * max_chunk_bytes,
             "kind": "device", "device_local": True},
            {"purpose": "checkpoints",
             "requested_bytes": checkpoint_device_bytes,
             "kind": "device", "device_local": True},
            {"purpose": "vcarry_backward", "requested_bytes": vc,
             "kind": "device", "device_local": True},
            {"purpose": "staging_upload",
             "requested_bytes": 2 * max_chunk_bytes,
             "kind": "staging", "device_local": False},
            {"purpose": "staging_coeffs", "requested_bytes": 96,
             "kind": "staging", "device_local": False},
        ]
        external_breakdown = {
            "frame": n_bytes, "old_acc": n_bytes, "checkpoints": 0}
        staging_blocks = 2
        map_calls = 2
        external_arrays = ["frame", "old_acc"]
    else:
        entries = [
            {"purpose": "coeffs", "requested_bytes": 96,
             "kind": "device", "device_local": True},
            {"purpose": "band_acc", "requested_bytes": 2 * max_chunk_bytes,
             "kind": "device", "device_local": True},
            {"purpose": "fwd_state", "requested_bytes": fwd_state_bytes,
             "kind": "device", "device_local": True},
            {"purpose": "vcarry_backward", "requested_bytes": vc,
             "kind": "device", "device_local": True},
            {"purpose": "staging_upload",
             "requested_bytes": 2 * max_chunk_bytes,
             "kind": "staging", "device_local": False},
            {"purpose": "staging_ckpt",
             "requested_bytes": staging_ckpt_bytes,
             "kind": "staging", "device_local": False},
            {"purpose": "staging_coeffs", "requested_bytes": 96,
             "kind": "staging", "device_local": False},
        ]
        external_breakdown = {
            "frame": n_bytes, "old_acc": n_bytes,
            "checkpoints": checkpoint_host_bytes}
        staging_blocks = 3
        map_calls = 3
        external_arrays = ["frame", "old_acc", "checkpoints"]
    device_requested = sum(
        e["requested_bytes"] for e in entries if e["kind"] == "device")
    staging_requested = sum(
        e["requested_bytes"] for e in entries if e["kind"] == "staging")
    requested_total = device_requested + staging_requested
    if requested_total > REQUESTED_BUDGET_LIMIT_BYTES:
        raise ValueError("requested plan exceeds cumulative 4 MiB budget")
    max_requested_block = max(e["requested_bytes"] for e in entries)
    external_arrays_bytes = sum(external_breakdown.values())
    commands = 4 * chunk_count
    submissions = 2 * chunk_count
    if store == "device":
        c2t = chunk_count
        t2h = chunk_count
    else:
        c2t = 2 * chunk_count - 1
        t2h = 2 * chunk_count - 1
    barrier_breakdown = {
        "upload_transfer_to_compute": 2 * chunk_count,
        "compute_global": 4 * chunk_count,
        "compute_to_transfer": c2t,
        "transfer_to_host": t2h,
    }
    barriers = sum(barrier_breakdown.values())
    ckpt_rb = (chunk_count - 1) if store == "host" else 0
    ckpt_up = (chunk_count - 1) if store == "host" else 0
    copy_breakdown = {
        "coeffs": 1,
        "phase_a_frame_upload": chunk_count,
        "phase_b_frame_old_upload": chunk_count,
        "phase_b_readback": chunk_count,
        "checkpoint_readback": ckpt_rb,
        "checkpoint_upload": ckpt_up,
    }
    copies = sum(copy_breakdown.values())
    upload_bytes = 96 + 3 * n_bytes + (
        checkpoint_host_bytes if store == "host" else 0)
    readback_bytes = n_bytes + (
        checkpoint_host_bytes if store == "host" else 0)
    host_pack_calls = 3 * chunk_count + ckpt_up
    host_pack_bytes = 3 * n_bytes + (
        checkpoint_host_bytes if store == "host" else 0)
    host_unpack_calls = chunk_count + ckpt_rb
    host_unpack_bytes = n_bytes + (
        checkpoint_host_bytes if store == "host" else 0)
    hgroups_max = max(
        _ceil_div(c["rows"] * 3, WORKGROUP_SIZE) for c in chunks)
    vgroups_max = _ceil_div(width * 3, WORKGROUP_SIZE)
    total_groups = (
        2 * sum(_ceil_div(c["rows"] * 3, WORKGROUP_SIZE) for c in chunks)
        + 2 * chunk_count * vgroups_max)
    if store == "device":
        barriers_formula = "8*chunk_count"
        staging_blocks_formula = 2
    else:
        barriers_formula = "10*chunk_count - 2"
        staging_blocks_formula = 3
    return {
        "schema": "iir24-plan-v1",
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "variant": variant,
        "checkpoint_store": store,
        "tile_x": tile_x,
        "tile_y": tile_y,
        "dynamic": dynamic,
        "mode": mode,
        "x_tiles": x_tiles,
        "y_tiles": y_tiles,
        "x_tail": x_tail,
        "y_tail": y_tail,
        "x_seams": x_seams,
        "y_seams": y_seams,
        "x_ranges": x_ranges,
        "y_ranges": y_ranges,
        "chunk_rows": chunk_rows,
        "chunk_count": chunk_count,
        "chunks": chunks,
        "max_chunk_bytes": max_chunk_bytes,
        "checkpoint_state_bytes": vc,
        "checkpoints_total_bytes": checkpoint_total,
        "checkpoints_device_bytes": checkpoint_device_bytes,
        "checkpoints_host_bytes": checkpoint_host_bytes,
        "fwd_state_bytes": fwd_state_bytes,
        "staging_ckpt_bytes": staging_ckpt_bytes,
        "fixed_vram_budget": True,
        "budget_bytes": BUDGET_BYTES,
        "budget_safety_margin_bytes": BUDGET_SAFETY_MARGIN_BYTES,
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
        "cumulative_budget_scope": CUMULATIVE_BUDGET_SCOPE,
        "n_values": n_values,
        "n_bytes": n_bytes,
        "lines": width * 3,
        "row_lines": height * 3,
        "workgroup_size": WORKGROUP_SIZE,
        "hgroups_max": hgroups_max,
        "vgroups_max": vgroups_max,
        "total_groups": total_groups,
        "commands": commands,
        "submissions": submissions,
        "fence_waits": submissions,
        "barriers": barriers,
        "barrier_breakdown": barrier_breakdown,
        "barriers_formula": barriers_formula,
        "copies": copies,
        "copy_breakdown": copy_breakdown,
        "coeffs_copy_count": 1,
        "coeffs_upload_bytes": 96,
        "coeffs_upload_count": 1,
        "coeffs_first_upload": True,
        "upload_bytes": upload_bytes,
        "readback_bytes": readback_bytes,
        "total_transfer_bytes": upload_bytes + readback_bytes,
        "tile_upload_bytes": upload_bytes - 96,
        "tile_readback_bytes": readback_bytes,
        "host_pack_calls": host_pack_calls,
        "host_pack_bytes": host_pack_bytes,
        "host_unpack_calls": host_unpack_calls,
        "host_unpack_bytes": host_unpack_bytes,
        "map_calls": map_calls,
        "unmap_calls": map_calls,
        "staging_blocks": staging_blocks_formula,
        "entries": entries,
        "allocation_count": len(entries),
        "buffer_count": len(entries),
        "max_buffers": MAX_BUFFERS,
        "device_requested_bytes": device_requested,
        "staging_requested_bytes": staging_requested,
        "requested_total_bytes": requested_total,
        "max_requested_block_bytes": max_requested_block,
        "requested_headroom_bytes": (
            REQUESTED_BUDGET_LIMIT_BYTES - requested_total),
        "budget_ok": True,
        "external_arrays": list(external_arrays),
        "external_arrays_bytes": external_arrays_bytes,
        "external_arrays_breakdown": dict(external_breakdown),
        "external_full_frame_bytes": external_arrays_bytes,
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes": n_bytes,
        "write_final_output_serialization_excluded": True,
        "frame_and_old_acc_alive_during_write_final_output": True,
        "external_excludes": list(EXTERNAL_EXCLUDES),
        "external_scope_note": EXTERNAL_SCOPE_NOTE,
        "total_device_plus_external_requested_bytes": (
            requested_total + external_arrays_bytes),
        "total_device_plus_external_is_process_peak": False,
        "total_device_plus_external_scope_note": (
            TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE),
        "model_only": True,
        "measured": False,
    }


def allocations(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
                variant="auto") -> dict:
    plan = tile_plan(width, height, strip_rows, variant)
    return {
        "schema": "iir24-allocations-v1",
        "width": plan["width"],
        "height": plan["height"],
        "strip_rows": plan["strip_rows"],
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "entries": copy.deepcopy(plan["entries"]),
        "allocation_count": plan["allocation_count"],
        "buffer_count": plan["buffer_count"],
        "max_buffers": plan["max_buffers"],
        "device_requested_bytes": plan["device_requested_bytes"],
        "staging_requested_bytes": plan["staging_requested_bytes"],
        "total_requested_bytes": plan["requested_total_bytes"],
        "max_requested_block_bytes": plan["max_requested_block_bytes"],
        "budget_bytes": BUDGET_BYTES,
        "budget_safety_margin_bytes": BUDGET_SAFETY_MARGIN_BYTES,
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
        "cumulative_budget_scope": CUMULATIVE_BUDGET_SCOPE,
        "budget_ok": plan["budget_ok"],
        "requested_headroom_bytes": plan["requested_headroom_bytes"],
        "external_arrays": list(plan["external_arrays"]),
        "external_arrays_bytes": plan["external_arrays_bytes"],
        "external_arrays_breakdown": dict(
            plan["external_arrays_breakdown"]),
        "total_device_plus_external_requested_bytes": plan[
            "total_device_plus_external_requested_bytes"],
        "model_only": True,
        "measured": False,
    }


def transfer_model(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
                   variant="auto") -> dict:
    plan = tile_plan(width, height, strip_rows, variant)
    return {
        "schema": "iir24-transfer-v1",
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "upload_bytes": plan["upload_bytes"],
        "readback_bytes": plan["readback_bytes"],
        "total_transfer_bytes": plan["total_transfer_bytes"],
        "tile_upload_bytes": plan["tile_upload_bytes"],
        "tile_readback_bytes": plan["tile_readback_bytes"],
        "coeffs_upload_bytes": 96,
        "coeffs_copy_count": plan["coeffs_copy_count"],
        "copies": plan["copies"],
        "copy_breakdown": dict(plan["copy_breakdown"]),
        "host_device_round_trip_scope": (
            "recorded vkCmdCopyBuffer payload bytes: upload copies "
            "(coeffs + phase A frame chunks + phase B frame/old combined "
            "chunks + host-checkpoint uploads) and final readback copies "
            "(phase B final chunks + host-checkpoint readbacks)"),
        "model_only": True,
        "measured": False,
    }


def unpack_model(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
                 variant="auto") -> dict:
    plan = tile_plan(width, height, strip_rows, variant)
    return {
        "schema": "iir24-unpack-v1",
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "map_calls": plan["map_calls"],
        "unmap_calls": plan["unmap_calls"],
        "host_map_calls": plan["map_calls"],
        "host_unmap_calls": plan["unmap_calls"],
        "host_pack_calls": plan["host_pack_calls"],
        "host_pack_bytes": plan["host_pack_bytes"],
        "host_unpack_calls": plan["host_unpack_calls"],
        "host_unpack_bytes": plan["host_unpack_bytes"],
        "host_pack_includes_first_coeff_load": True,
        "persistent_mapping": True,
        "staging_blocks": plan["staging_blocks"],
        "pack_bytes_per_call": (
            plan["host_pack_bytes"] / plan["host_pack_calls"]),
        "unpack_bytes_per_call": (
            plan["host_unpack_bytes"] / plan["host_unpack_calls"]),
        "unpack_bytes_mib": plan["host_unpack_bytes"] / MIB_BYTES,
        "mib_bytes": MIB_BYTES,
        "rate_unit": RATE_UNIT,
        "model_only": True,
        "measured": False,
    }


def sync_model(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
               variant="auto") -> dict:
    plan = tile_plan(width, height, strip_rows, variant)
    return {
        "schema": "iir24-sync-v1",
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "commands": plan["commands"],
        "submissions": plan["submissions"],
        "fence_waits": plan["fence_waits"],
        "barriers": plan["barriers"],
        "barrier_breakdown": dict(plan["barrier_breakdown"]),
        "chunk_count": plan["chunk_count"],
        "chunk_rows": plan["chunk_rows"],
        "commands_formula": "4*chunk_count",
        "submissions_formula": "2*chunk_count",
        "barriers_formula": plan["barriers_formula"],
        "chunk_count_formula": (
            "ceil(height / chunk_rows) with largest chunk_rows that fits the "
            "cumulative 4 MiB budget for the selected checkpoint store"),
        "protected_handshake": list(HANDSHAKE),
        "single_submission": False,
        "multi_submission": True,
        "tile_streaming": True,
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
            "host_pack_calls": plan["host_pack_calls"],
            "host_pack_bytes": plan["host_pack_bytes"],
            "host_unpack_calls": plan["host_unpack_calls"],
            "host_unpack_bytes": plan["host_unpack_bytes"],
        },
        "timing_boundary": BOUNDARY,
        "timing_is_pure_wait": False,
        "fence_wait_reported_separately": True,
        "stream_wall_reported": True,
        "timing_components": list(TIMING_COMPONENTS),
        "timing_components_note": TIMING_COMPONENTS_NOTE,
        "timing_components_precision_ms": TIMING_COMPONENTS_PRECISION_MS,
        "host_pack_includes_first_coeff_load": True,
        "timeouts": dict(TIMEOUTS),
        "model_only": True,
        "measured": False,
    }


def logical_traffic(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
                    variant="auto", mode="exact") -> dict:
    if mode not in MODES:
        raise ValueError("invalid mode")
    plan = tile_plan(width, height, strip_rows, variant)
    p = plan["n_bytes"]
    k = plan["chunk_count"]
    state = plan["checkpoint_state_bytes"]
    ckpt_used = max(0, k - 1) * state
    vcarry_used = max(0, k - 1) * state
    phases = {
        "A_horizontal_fused": {
            "band_read_bytes": 2 * p,
            "band_write_bytes": 2 * p,
        },
        "A_vertical_checkpoint": {
            "band_read_bytes": p,
            "checkpoint_write_bytes": ckpt_used,
        },
        "B_horizontal_fused": {
            "band_read_bytes": 2 * p,
            "band_write_bytes": 2 * p,
        },
        "B_vertical_fused": {
            "band_read_bytes": 2 * p,
            "acc_read_bytes": p,
            "band_write_bytes": 2 * p,
            "checkpoint_read_bytes": ckpt_used,
            "vcarry_read_bytes": vcarry_used,
            "vcarry_write_bytes": vcarry_used,
        },
    }
    reads = 2 * p + p + 2 * p + 2 * p + p
    writes = 2 * p + 2 * p + 2 * p
    total_state = ckpt_used + ckpt_used + vcarry_used + vcarry_used
    return {
        "schema": "iir24-logical-traffic-v1",
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "mode": mode,
        "width": plan["width"],
        "height": plan["height"],
        "strip_rows": plan["strip_rows"],
        "phases": phases,
        "full_plane_read_bytes": reads,
        "full_plane_write_bytes": writes,
        "total_full_plane_bytes": reads + writes,
        "checkpoint_write_bytes": ckpt_used,
        "checkpoint_read_bytes": ckpt_used,
        "vcarry_read_bytes": vcarry_used,
        "vcarry_write_bytes": vcarry_used,
        "total_state_bytes": total_state,
        "total_logical_bytes": reads + writes + total_state,
        "model_only": True,
        "measured": False,
        "not_dram_measurement": True,
    }


def peak_model(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
               variant="auto") -> dict:
    plan = tile_plan(width, height, strip_rows, variant)
    return {
        "schema": "iir24-peak-v1",
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "width": plan["width"],
        "height": plan["height"],
        "strip_rows": plan["strip_rows"],
        "allocations": allocations(width, height, strip_rows, variant),
        "device_requested_bytes": plan["device_requested_bytes"],
        "staging_requested_bytes": plan["staging_requested_bytes"],
        "total_requested_bytes": plan["requested_total_bytes"],
        "max_requested_block_bytes": plan["max_requested_block_bytes"],
        "budget_bytes": BUDGET_BYTES,
        "budget_safety_margin_bytes": BUDGET_SAFETY_MARGIN_BYTES,
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
        "cumulative_budget_scope": CUMULATIVE_BUDGET_SCOPE,
        "budget_ok": plan["budget_ok"],
        "requested_headroom_bytes": plan["requested_headroom_bytes"],
        "device_peak_is_separate_from_external": True,
        "external_arrays": list(plan["external_arrays"]),
        "external_arrays_bytes": plan["external_arrays_bytes"],
        "external_arrays_breakdown": dict(
            plan["external_arrays_breakdown"]),
        "external_full_frame_bytes": plan["external_arrays_bytes"],
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes": plan["n_bytes"],
        "write_final_output_serialization_excluded": True,
        "frame_and_old_acc_alive_during_write_final_output": True,
        "external_excludes": list(EXTERNAL_EXCLUDES),
        "external_scope_note": EXTERNAL_SCOPE_NOTE,
        "total_device_plus_external_requested_bytes": plan[
            "total_device_plus_external_requested_bytes"],
        "total_device_plus_external_is_process_peak": False,
        "total_device_plus_external_scope_note": (
            TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE),
        "sampled_process_peak_reported_separately": True,
        "model_only": True,
        "measured": False,
    }


def cost_model(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS,
               variant="auto",
               mode="exact") -> dict:
    plan = tile_plan(width, height, strip_rows, variant)
    traffic = logical_traffic(width, height, strip_rows, variant, mode)
    transfer = transfer_model(width, height, strip_rows, variant)
    sync = sync_model(width, height, strip_rows, variant)
    peak = peak_model(width, height, strip_rows, variant)
    return {
        "schema": "iir24-cost-v1",
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "mode": mode,
        "logical_main_loop_bytes": traffic["total_logical_bytes"],
        "host_device_transfer_bytes": transfer["total_transfer_bytes"],
        "total_data_movement_model_bytes": (
            traffic["total_logical_bytes"] +
            transfer["total_transfer_bytes"]),
        "commands": sync["commands"],
        "submissions": sync["submissions"],
        "fence_waits": sync["fence_waits"],
        "barriers": sync["barriers"],
        "copies": transfer["copies"],
        "host_pack_bytes": plan["host_pack_bytes"],
        "host_unpack_bytes": plan["host_unpack_bytes"],
        "device_requested_bytes": peak["total_requested_bytes"],
        "external_arrays_bytes": plan["external_arrays_bytes"],
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
        "max_requested_block_bytes": plan["max_requested_block_bytes"],
        "model_only": True,
        "measured": False,
        "not_measured_timing": True,
    }


def report_sections_model(plan_or_model) -> dict:
    if "plan" in plan_or_model:
        plan = plan_or_model["plan"]
    else:
        plan = plan_or_model
    return {
        "transfer": {
            "upload_bytes": plan["upload_bytes"],
            "readback_bytes": plan["readback_bytes"],
            "total_transfer_bytes": plan["total_transfer_bytes"],
            "copies": plan["copies"],
            "copy_breakdown": dict(plan["copy_breakdown"]),
        },
        "unpack": {
            "map_calls": plan["map_calls"],
            "unmap_calls": plan["unmap_calls"],
            "host_pack_calls": plan["host_pack_calls"],
            "host_pack_bytes": plan["host_pack_bytes"],
            "host_unpack_calls": plan["host_unpack_calls"],
            "host_unpack_bytes": plan["host_unpack_bytes"],
        },
        "sync": {
            "commands": plan["commands"],
            "submissions": plan["submissions"],
            "fence_waits": plan["fence_waits"],
            "barriers": plan["barriers"],
            "barrier_breakdown": dict(plan["barrier_breakdown"]),
        },
        "drain": {
            "drain_ms": None,
            "modeled": False,
            "note": "measured in host stats; unknown in static model",
        },
        "full_process": {
            "stream_wall_ms": None,
            "modeled": False,
            "owner": "coordinator_external_measurement",
            "note": FULL_PROCESS_NOTE,
        },
        "correctness": {
            "verification_surface": "none",
            "reference_comparison_owner": "offline_coordinator_qa",
            "separate_from_timing": True,
            "note": CORRECTNESS_NOTE,
        },
        "candidate_policy": dict(CANDIDATE_POLICY),
        "timing_breakdown": {
            "phase_a_wall_ms": None,
            "phase_b_wall_ms": None,
            "transfer_unpack": {
                "upload_bytes": plan["upload_bytes"],
                "readback_bytes": plan["readback_bytes"],
                "total_transfer_bytes": plan["total_transfer_bytes"],
                "copies": plan["copies"],
                "map_ms_total": None,
                "unmap_ms_total": None,
                "pack_ms_total": None,
                "unpack_ms_total": None,
            },
            "sync": {
                "elapsed_ms": None,
                "fence_wait_ms_total": None,
                "submissions": plan["submissions"],
                "fence_waits": plan["fence_waits"],
                "barriers": plan["barriers"],
            },
            "drain": {"drain_ms": None},
            "guard_windows_ms": dict(GUARD_WINDOWS_MS),
            "process_whole": {
                "full_process_ms": None,
                "owner": "coordinator_external_measurement",
                "includes_guard_windows": True,
            },
            "original_screening_5pct": {
                "policy": (
                    "per-pair full-process reduction >= 5% reported "
                    "separately"),
                "reported_separately": True,
                "measured_here": False,
                "owner": "coordinator_qa",
            },
            "modeled": False,
            "note": TIMING_BREAKDOWN_NOTE,
        },
        "repeat_verification": {
            "repeat_count": None,
            "same_process": True,
            "fixed_workload": True,
            "modeled": False,
            "note": REPEAT_VERIFICATION_NOTE,
        },
        "separate_sections": True,
    }


def timing_breakdown_model(plan) -> dict:
    return {
        "schema": "iir24-timing-breakdown-model-v1",
        "phase_a_wall_ms": None,
        "phase_b_wall_ms": None,
        "phase_a_scope": PHASE_A_SCOPE,
        "phase_b_scope": PHASE_B_SCOPE,
        "transfer_unpack": {
            "upload_bytes": plan["upload_bytes"],
            "readback_bytes": plan["readback_bytes"],
            "total_transfer_bytes": plan["total_transfer_bytes"],
            "copies": plan["copies"],
            "map_ms_total": None,
            "unmap_ms_total": None,
            "pack_ms_total": None,
            "unpack_ms_total": None,
            "note": (
                "copy payload bytes are measured; GPU copy time is inside "
                "elapsed_ms and is not separable from compute on this queue; "
                "host pack/unpack/map/unmap milliseconds are separate"),
        },
        "sync": {
            "elapsed_ms": None,
            "fence_wait_ms_total": None,
            "submissions": plan["submissions"],
            "fence_waits": plan["fence_waits"],
            "barriers": plan["barriers"],
            "note": (
                "submit-to-wait elapsed includes submitted copies, barriers, "
                "dispatches and fence wait; pure fence wait is separate"),
        },
        "drain": {"drain_ms": None},
        "guard_windows_ms": dict(GUARD_WINDOWS_MS),
        "process_whole": {
            "full_process_ms": None,
            "measured_in_host": False,
            "owner": "coordinator_external_measurement",
            "includes_guard_windows": True,
        },
        "original_screening_5pct": {
            "policy": (
                "per-pair full-process reduction >= 5% reported separately"),
            "reported_separately": True,
            "measured_here": False,
            "owner": "coordinator_qa",
        },
        "note": TIMING_BREAKDOWN_NOTE,
        "model_only": True,
        "measured": False,
    }


def repeat_verification_plan(tier_index=None) -> dict:
    """Static plan for same-process fixed-workload repeats, order balance and
    A/A.  This module never runs it; the coordinator gate executes it."""
    tiers = []
    for index, tier in enumerate(TIERS):
        w, h = tier["width"], tier["height"]
        arms = ["20", "host"] if (w, h) == (2048, 2048) else [
            "18", "20", "host", "device"]
        v24_arms = ["host"] if (w, h) == (2048, 2048) else [
            "host", "device"]
        balanced = arms + list(reversed(arms))
        repeat_balanced = v24_arms + list(reversed(v24_arms))
        tiers.append({
            "index": index,
            "width": w,
            "height": h,
            "arms": arms,
            "v24_arms": v24_arms,
            "qualification_order": [
                {"arm": arm, "mode": mode, "phase": "qualification"}
                for arm in arms
                for mode in MODES
            ],
            "normal_balanced_order": [
                {"arm": arm, "mode": "exact", "phase": "normal",
                 "order": position, "direction": (
                     "forward" if position < len(arms) else "reverse")}
                for position, arm in enumerate(balanced)
            ],
            "repeat_balanced_order": [
                {"arm": arm, "mode": "exact", "phase": "repeat",
                 "order": position, "direction": (
                     "forward" if position < len(v24_arms) else "reverse"),
                 "repeat_count": 3}
                for position, arm in enumerate(repeat_balanced)
            ],
            "aa_pairs": [
                {"arm": arm, "positions": [
                    repeat_balanced.index(arm),
                    len(repeat_balanced) - 1 - repeat_balanced.index(arm)],
                 "kind": "forward_reverse_same_arm"}
                for arm in v24_arms
            ],
            "same_process_repeat": True,
            "order_balanced": balanced == list(reversed(balanced)) or
                len(balanced) == 2 * len(arms),
            "multi_chunk": tile_plan(w, h, STRIP_ROWS, "auto")[
                "chunk_count"] > 1,
            "original_screening_5pct_reported_separately": True,
        })
    return {
        "schema": "iir24-repeat-verification-plan-v1",
        "repeat_count": 3,
        "max_repeats": MAX_REPEATS,
        "same_process": True,
        "fixed_workload": True,
        "input_restored_each_repeat": True,
        "coeffs_uploaded_each_repeat": True,
        "order_balanced": True,
        "aa_pairs": True,
        "timing_components": [
            "phase_a_wall_ms", "transfer_unpack", "sync",
            "phase_b_wall_ms", "drain_ms", "guard_windows_ms",
            "process_whole"],
        "guard_windows_ms": dict(GUARD_WINDOWS_MS),
        "original_screening_5pct": {
            "policy": (
                "per-pair full-process reduction >= 5% reported separately"),
            "reported_separately": True,
            "measured_here": False,
            "owner": "coordinator_qa",
        },
        "tiers": tiers,
        "model_only": True,
        "measured": False,
        "static_synthetic_only": True,
    }


def batch_plan() -> dict:
    """DIR-25 new whole-batch plan: all five tiers, qualification separate
    from balanced normal runs and same-process fixed-workload repeats."""
    plan = repeat_verification_plan()
    for tier in plan["tiers"]:
        w, h = tier["width"], tier["height"]
        auto = tile_plan(w, h, STRIP_ROWS, "auto")
        tier["checkpoint_store"] = auto["checkpoint_store"]
        tier["chunk_rows"] = auto["chunk_rows"]
        tier["chunk_count"] = auto["chunk_count"]
        tier["tile_x"] = auto["tile_x"]
        tier["tile_y"] = auto["tile_y"]
        tier["requested_total_bytes"] = auto["requested_total_bytes"]
        tier["external_arrays_bytes"] = auto["external_arrays_bytes"]
        tier["device_feasible"] = (
            (w, h) != (2048, 2048))
        tier["v18_eligible"] = (w, h) != (2048, 2048)
    return {
        "schema": "iir25-batch-plan-v1",
        "tiers": plan["tiers"],
        "qualification_separate_from_performance": True,
        "normal_and_disconnected_separate": True,
        "same_process_fixed_workload_repeats": True,
        "order_balanced_and_aa": True,
        "original_screening_5pct_reported_separately": True,
        "cumulative_actual_allocation_cap_bytes": BUDGET_BYTES,
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
        "fp32_verbatim": True,
        "seam_tail_disconnected_counterexample": True,
        "synthetic_only": True,
        "model_only": True,
        "measured": False,
    }


def model(width=COMPARISON_TIER["width"], height=COMPARISON_TIER["height"],
          strip_rows=STRIP_ROWS, variant="auto", mode="exact") -> dict:
    if mode not in MODES:
        raise ValueError("invalid mode")
    plan = tile_plan(width, height, strip_rows, variant)
    alloc = allocations(width, height, strip_rows, variant)
    transfer = transfer_model(width, height, strip_rows, variant)
    unpack = unpack_model(width, height, strip_rows, variant)
    sync = sync_model(width, height, strip_rows, variant)
    traffic = logical_traffic(width, height, strip_rows, variant, mode)
    peak = peak_model(width, height, strip_rows, variant)
    cost = cost_model(width, height, strip_rows, variant, mode)
    return {
        "schema": "iir24-model-v1",
        "module": MODULE_NAME,
        "variant": plan["variant"],
        "checkpoint_store": plan["checkpoint_store"],
        "mode": mode,
        "tier": {
            "width": plan["width"],
            "height": plan["height"],
            "strip_rows": plan["strip_rows"],
        },
        "plan": plan,
        "allocations": alloc,
        "transfer": transfer,
        "unpack": unpack,
        "sync": sync,
        "logical_traffic": traffic,
        "peak": peak,
        "cost": cost,
        "report_sections": report_sections_model(plan),
        "cumulative_budget_scope": CUMULATIVE_BUDGET_SCOPE,
        "model_only": True,
        "measured": False,
    }


def capability_tiers() -> list:
    return [dict(t) for t in TIERS]


def common_chunking_counterexample(width=COMPARISON_TIER["width"],
                                   height=COMPARISON_TIER["height"],
                                   strip_rows=STRIP_ROWS) -> dict:
    width, height, strip_rows = _validate_geometry(
        width, height, strip_rows)
    common_rows = _common_chunk_rows(width, height)
    host_only_rows = _host_only_chunk_rows(width, height)
    try:
        device_rows, _, _ = _chunk_plan(width, height, "device")
        device_feasible = True
    except ValueError:
        device_rows = None
        device_feasible = False
    host_rows, _, _ = _chunk_plan(width, height, "host")
    host_plan = tile_plan(width, height, strip_rows, "host")
    host_only_fits_host = (
        host_only_rows is not None and
        _chunk_total("host", width, height, host_only_rows) <=
        REQUESTED_BUDGET_LIMIT_BYTES)
    host_only_fits_device = bool(
        device_feasible and host_only_rows is not None and
        _chunk_total("device", width, height, host_only_rows) <=
        REQUESTED_BUDGET_LIMIT_BYTES)
    return {
        "schema": "iir24-common-chunking-counterexample-v1",
        "tier": {"width": width, "height": height,
                 "strip_rows": strip_rows},
        "device_feasible": device_feasible,
        "common_rows": common_rows,
        "device_rows": device_rows,
        "host_rows": host_rows,
        "host_only_max_rows": host_only_rows,
        "host_only_differs_from_common": (
            (host_only_rows != common_rows)
            if common_rows is not None else None),
        "host_only_fits_host_budget": host_only_fits_host,
        "host_only_fits_device_budget": host_only_fits_device,
        "host_plan_chunk_rows": host_plan["chunk_rows"],
        "host_plan_matches_common": (
            host_plan["chunk_rows"] == common_rows
            if common_rows is not None else True),
        "host_plan_matches_device": (
            host_plan["chunk_rows"] == device_rows
            if device_rows is not None else None),
        "note": (
            "counterexample shows why host must not independently maximize "
            "rows when device checkpoints fit: host-only rows exceed the "
            "common device+host cumulative budget; only at 2048x2048 where "
            "device checkpoints are infeasible does host use its own max"),
        "model_only": True,
        "measured": False,
    }


# ---------------------------------------------------------------------------
# CPU references (reuse iir11 double-float primitives, no 1M-pixel cap)
# ---------------------------------------------------------------------------

def _ref_coeffs():
    return iir11._prepare_coefficients(SIGMAS, ACTIVE)


def _ref_weight():
    return iir11._validate_weight(WEIGHT)


def input_arrays(width=WIDTH, height=HEIGHT, strip_rows=STRIP_ROWS, *,
                 sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
                 pattern="mixed", seed=SEED, fused_fma=True,
                 frame=None, accumulator=None) -> dict:
    width, height, strip_rows = _validate_geometry(width, height, strip_rows)
    sigmas_v = iir11._validate_sigmas(sigmas)
    active_v = iir11._validate_active(active)
    weight_v = iir11._validate_weight(weight)
    iir11._validate_bool(fused_fma, "fused_fma")
    if frame is not None and accumulator is not None and frame is accumulator:
        raise ValueError("frame and accumulator must not be the same object")
    n = width * height * 3
    frame_v = (iir11._make_pattern(n, pattern, seed, 0) if frame is None
               else iir11._validate_buffer(frame, width, height, "frame"))
    acc_v = (iir11._make_pattern(n, pattern, seed, 1)
             if accumulator is None
             else iir11._validate_buffer(accumulator, width, height,
                                         "accumulator"))
    eff = iir11.effective_coefficients(sigmas_v, active_v)
    return {
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "strip_count": _ceil_div(height, strip_rows),
        "fused_fma": bool(fused_fma),
        "sigmas": sigmas_v,
        "active": active_v,
        "active_effective": eff["active_effective"],
        "weight": weight_v,
        "coefficients": eff["coefficients"],
        "frames": {"input": frame_v, "old_acc": acc_v},
    }


def primary_inputs() -> dict:
    return input_arrays(WIDTH, HEIGHT, STRIP_ROWS)


def encode_input(case: dict) -> bytes:
    w = int(case["width"])
    h = int(case["height"])
    b = int(case["strip_rows"])
    _validate_geometry(w, h, b)
    flags = 1 if case.get("fused_fma", True) else 0
    for c, enabled in enumerate(case["active_effective"]):
        if enabled:
            flags |= 1 << (1 + c)
    weights = case["weight"]
    coeffs = [v for row in case["coefficients"] for v in row]
    if len(coeffs) != 24:
        raise ValueError("coefficients must be 24 words")
    frame = case["frames"]["input"]
    old_acc = case["frames"]["old_acc"]
    n = w * h * 3
    if len(frame) != n or len(old_acc) != n or len(weights) != 3:
        raise ValueError("input shape mismatch")
    blob = (struct.pack("<8s5I", b"IIR10IN1", 1, w, h, b, flags)
            + iir11.pack_f32(weights) + iir11.pack_f32(coeffs)
            + iir11.pack_f32(frame) + iir11.pack_f32(old_acc))
    if len(blob) != 136 + 24 * w * h:
        raise ValueError("input wire size mismatch")
    return blob


def _ref_frames(width, height):
    case = input_arrays(width, height, STRIP_ROWS)
    return case["frames"]["input"], case["frames"]["old_acc"]


def _full_output(frame, old, width, height):
    coeffs, active_eff = _ref_coeffs()
    weight_v = _ref_weight()
    horiz = iir11._horizontal_plane(
        frame, width, height, coeffs, active_eff, weight_v, True,
        accumulator=None)
    vres = iir11._vertical_plane(
        horiz, width, height, coeffs, active_eff, weight_v, True,
        accumulator=old)
    return vres["output"]


def _transpose_plane(values, width, height):
    if len(values) != width * height * 3:
        raise ValueError("plane shape mismatch")
    return [values[3 * (y * width + x) + c]
            for x in range(width) for y in range(height) for c in range(3)]


def reference_full(width=WIDTH, height=HEIGHT) -> list:
    width, height, _ = _validate_geometry(width, height, STRIP_ROWS)
    frame, old = _ref_frames(width, height)
    return _full_output(frame, old, width, height)


def reference_reset_x(width=WIDTH, height=HEIGHT) -> list:
    width, height, _ = _validate_geometry(width, height, STRIP_ROWS)
    plan = tile_plan(width, height, STRIP_ROWS)
    frame, old = _ref_frames(width, height)
    coeffs, active_eff = _ref_coeffs()
    weight_v = _ref_weight()
    transposed = _transpose_plane(frame, width, height)
    chunks = []
    for start in range(0, width, plan["tile_x"]):
        rows = min(plan["tile_x"], width - start)
        base = 3 * height * start
        segment = transposed[base:base + 3 * height * rows]
        vres = iir11._vertical_plane(
            segment, height, rows, coeffs, active_eff, weight_v, True,
            accumulator=None)
        chunks.extend(vres["output"])
    horizontal = _transpose_plane(chunks, height, width)
    vres = iir11._vertical_plane(
        horizontal, width, height, coeffs, active_eff, weight_v, True,
        accumulator=old)
    return vres["output"]


def reference_reset_y(width=WIDTH, height=HEIGHT) -> list:
    width, height, _ = _validate_geometry(width, height, STRIP_ROWS)
    plan = tile_plan(width, height, STRIP_ROWS)
    frame, old = _ref_frames(width, height)
    coeffs, active_eff = _ref_coeffs()
    weight_v = _ref_weight()
    horiz = iir11._horizontal_plane(
        frame, width, height, coeffs, active_eff, weight_v, True,
        accumulator=None)
    data = []
    for start in range(0, height, plan["tile_y"]):
        rows = min(plan["tile_y"], height - start)
        base = 3 * width * start
        segment = horiz[base:base + 3 * width * rows]
        acc = old[base:base + 3 * width * rows]
        vres = iir11._vertical_plane(
            segment, width, rows, coeffs, active_eff, weight_v, True,
            accumulator=acc)
        data.extend(vres["output"])
    return data


_REF_CACHE = {}


def _clear_reference_cache():
    _REF_CACHE.clear()


def reference_mode(mode, width=WIDTH, height=HEIGHT) -> list:
    if mode not in MODES:
        raise ValueError("invalid mode")
    key = (mode, width, height)
    if key not in _REF_CACHE:
        if mode == "exact":
            _REF_CACHE[key] = reference_full(width, height)
        elif mode == "reset-x":
            _REF_CACHE[key] = reference_reset_x(width, height)
        else:
            _REF_CACHE[key] = reference_reset_y(width, height)
    return list(_REF_CACHE[key])


def pack_output(values) -> bytes:
    return iir11.pack_f32(values)


def unpack_output(blob, count=None) -> list:
    return iir11.unpack_output(blob, count)


def compare_output(actual_blob, expected, width=WIDTH,
                   height=HEIGHT) -> dict:
    width, height, _ = _validate_geometry(width, height, STRIP_ROWS)
    n = width * height * 3
    if type(actual_blob) not in (bytes, bytearray):
        raise ValueError("output must be bytes")
    if len(actual_blob) != n * 4:
        raise ValueError("output size mismatch")
    if type(expected) not in (list, tuple) or len(expected) != n:
        raise ValueError("expected count mismatch")
    return iir11.compare_output(actual_blob, expected, width, height)


# ---------------------------------------------------------------------------
# Seam/tail checks, disconnected counterexamples, balanced repeat
# ---------------------------------------------------------------------------

def _seam_tail_coordinates(width, height, plan):
    x_seams = set(plan["x_seams"])
    y_seams = set(plan["y_seams"])
    x_side = set()
    for seam in x_seams:
        x_side.add(seam)
        if seam > 0:
            x_side.add(seam - 1)
    y_side = set()
    for seam in y_seams:
        y_side.add(seam)
        if seam > 0:
            y_side.add(seam - 1)
    x_tail = set(range(max(0, width - plan["x_tail"]), width))
    y_tail = set(range(max(0, height - plan["y_tail"]), height))
    coords = []
    selected_x = set()
    selected_y = set()
    for y in range(height):
        for x in range(width):
            if x in x_side or y in y_side or x in x_tail or y in y_tail:
                coords.append((x, y))
                selected_x.add(x)
                selected_y.add(y)
    both_sides = all(
        seam in x_side and (seam - 1) in x_side for seam in x_seams
        if seam > 0) and all(
        seam in y_side and (seam - 1) in y_side for seam in y_seams
        if seam > 0)
    tail_covered = bool(selected_x & x_tail) and bool(selected_y & y_tail)
    return coords, {
        "both_sides": both_sides,
        "tail": tail_covered,
        "count": len(coords),
        "x_seams": sorted(x_seams),
        "y_seams": sorted(y_seams),
        "x_tail": sorted(x_tail),
        "y_tail": sorted(y_tail),
    }


def seam_tail_words(values, width, height, plan=None):
    if plan is None:
        plan = tile_plan(width, height, STRIP_ROWS)
    coords, info = _seam_tail_coordinates(width, height, plan)
    words = []
    for x, y in coords:
        base = (y * width + x) * 3
        words.extend(values[base:base + 3])
    return words, info


def _band_words(values, axis, coord, width, height):
    words = []
    if axis == "x":
        for y in range(height):
            base = (y * width + coord) * 3
            words.extend(values[base:base + 3])
    else:
        for x in range(width):
            base = (coord * width + x) * 3
            words.extend(values[base:base + 3])
    return words


def _fp32_word_diff_count(a, b):
    if len(a) != len(b):
        raise ValueError("FP32 word band length mismatch")
    diff = 0
    for left, right in zip(a, b):
        if struct.pack("<f", left) != struct.pack("<f", right):
            diff += 1
    return diff


def packed_bytes_equal(values_a, values_b) -> bool:
    return pack_output(values_a) == pack_output(values_b)


def reference_seam_checks(exact, reset_x, reset_y,
                          width=WIDTH, height=HEIGHT) -> dict:
    plan = tile_plan(width, height, STRIP_ROWS)
    expected_len = width * height * 3
    for name, values in (("exact", exact), ("reset-x", reset_x),
                         ("reset-y", reset_y)):
        if type(values) is not list or len(values) != expected_len:
            raise ValueError("invalid reference length for %s" % name)
    ok = True
    details = {}
    for mode, values, axis in (("reset-x", reset_x, "x"),
                               ("reset-y", reset_y, "y")):
        seams = plan["x_seams"] if axis == "x" else plan["y_seams"]
        mode_details = []
        for seam in seams:
            limit = width if axis == "x" else height
            if seam <= 0 or seam >= limit:
                raise ValueError("invalid target seam")
            before = _band_words(values, axis, seam - 1, width, height)
            after = _band_words(values, axis, seam, width, height)
            exact_before = _band_words(exact, axis, seam - 1, width, height)
            exact_after = _band_words(exact, axis, seam, width, height)
            before_diff = _fp32_word_diff_count(before, exact_before)
            after_diff = _fp32_word_diff_count(after, exact_after)
            diff_count = before_diff + after_diff
            seam_ok = diff_count > 0
            mode_details.append({
                "axis": axis,
                "seam": seam,
                "before_sum": sum(before),
                "after_sum": sum(after),
                "before_exact_diff_words": before_diff,
                "after_exact_diff_words": after_diff,
                "diff_word_count": diff_count,
                "ok": seam_ok,
            })
            ok = ok and seam_ok
        details[mode] = mode_details
    return {
        "ok": ok,
        "tier": {"width": width, "height": height, "strip_rows": STRIP_ROWS},
        "plan_tile_x": plan["tile_x"],
        "plan_tile_y": plan["tile_y"],
        "target_seams": {
            "reset-x": list(plan["x_seams"]),
            "reset-y": list(plan["y_seams"]),
        },
        "checks": details,
    }


def classify_run(mode: str) -> str:
    if mode == "exact":
        return "normal"
    if mode in ("reset-x", "reset-y"):
        return "disconnected_negative_control"
    raise ValueError("invalid mode")


def balanced_repeat_plan() -> dict:
    sequence = list(BALANCED_REPEAT_SEQUENCE)
    normal_arms = [i for i, m in enumerate(sequence) if m == "exact"]
    disconnected_arms = [
        i for i, m in enumerate(sequence) if m in ("reset-x", "reset-y")]
    return {
        "schema": "iir24-balanced-repeat-v1",
        "sequence": sequence,
        "normal_arms": normal_arms,
        "disconnected_arms": disconnected_arms,
        "normal_modes": ["exact"],
        "disconnected_modes": ["reset-x", "reset-y"],
        "balanced_palindrome": sequence == list(reversed(sequence)),
        "normal_paired_forward_reverse_orders": [
            "20->24", "24->20", "18->24", "24->18"],
        "normal_paired_forward_reverse_repeat": True,
        "normal_is_not_counterexample": True,
        "normal_counterexamples_separate": True,
        "disconnected_negative_controls_separate": True,
        "classification": [classify_run(m) for m in sequence],
    }


def balanced_repeat_checks(width=WIDTH, height=HEIGHT) -> dict:
    plan = balanced_repeat_plan()
    refs = {
        mode: pack_output(reference_mode(mode, width, height))
        for mode in MODES
    }
    arm_checks = []
    ok = True
    for index, mode in enumerate(plan["sequence"]):
        classification = classify_run(mode)
        arm_bytes = pack_output(reference_mode(mode, width, height))
        matches_own = arm_bytes == refs[mode]
        if classification == "normal":
            matches_exact = refs[mode] == refs["exact"]
            ok = ok and matches_exact
            arm_checks.append({
                "index": index,
                "mode": mode,
                "classification": classification,
                "matches_own_reference": matches_own,
                "matches_exact_reference": matches_exact,
                "counterexample": False,
            })
        else:
            differs_exact = refs[mode] != refs["exact"]
            ok = ok and matches_own and differs_exact
            arm_checks.append({
                "index": index,
                "mode": mode,
                "classification": classification,
                "matches_own_reference": matches_own,
                "matches_exact_reference": not differs_exact,
                "differs_from_exact": differs_exact,
                "counterexample": True,
            })
    disconnected_differ = (
        refs["exact"] != refs["reset-x"] and
        refs["exact"] != refs["reset-y"] and
        refs["reset-x"] != refs["reset-y"])
    ok = ok and disconnected_differ and plan["balanced_palindrome"]
    return {
        "schema": "iir24-balanced-repeat-checks-v1",
        "tier": {"width": width, "height": height, "strip_rows": STRIP_ROWS},
        "plan": plan,
        "arm_checks": arm_checks,
        "normal_arms_all_exact": all(
            a["matches_exact_reference"] for a in arm_checks
            if a["classification"] == "normal"),
        "disconnected_arms_match_own_reference": all(
            a["matches_own_reference"] for a in arm_checks
            if a["classification"] != "normal"),
        "disconnected_differ_from_exact_and_each_other": disconnected_differ,
        "normal_and_disconnected_separated": True,
        "normal_counterexamples_separate": True,
        "disconnected_negative_controls_separate": True,
        "ok": ok,
        "static_synthetic_only": True,
    }


def non_divisible_reference_checks(width=53, height=71) -> dict:
    width, height, _ = _validate_geometry(width, height, STRIP_ROWS)
    plan = tile_plan(width, height, STRIP_ROWS)
    exact = reference_mode("exact", width, height)
    reset_x = reference_mode("reset-x", width, height)
    reset_y = reference_mode("reset-y", width, height)
    frames = input_arrays(width, height, STRIP_ROWS)["frames"]
    independent = iir11.run_full_output(
        frames["input"], width, height, SIGMAS, ACTIVE, WEIGHT,
        frames["old_acc"], fused_fma=True)
    packed_equal = pack_output(exact) == pack_output(independent)
    seam_checks = reference_seam_checks(
        exact, reset_x, reset_y, width, height)
    words_exact, info_exact = seam_tail_words(exact, width, height, plan)
    bytes_equal = packed_bytes_equal(exact, reset_x)
    disconnected = (
        not packed_bytes_equal(exact, reset_x) and
        not packed_bytes_equal(exact, reset_y) and
        not packed_bytes_equal(reset_x, reset_y))
    return {
        "schema": "iir24-non-divisible-reference-v1",
        "tier": {"width": width, "height": height, "strip_rows": STRIP_ROWS},
        "plan": {
            "tile_x": plan["tile_x"],
            "tile_y": plan["tile_y"],
            "x_tiles": plan["x_tiles"],
            "y_tiles": plan["y_tiles"],
            "x_tail": plan["x_tail"],
            "y_tail": plan["y_tail"],
            "x_seams": list(plan["x_seams"]),
            "y_seams": list(plan["y_seams"]),
        },
        "exact_matches_iir11_full": packed_equal,
        "seam_tail_both_sides": info_exact["both_sides"],
        "seam_tail_band_covered": info_exact["tail"],
        "seam_tail_word_count": len(words_exact),
        "seam_checks": seam_checks,
        "disconnected_negative_controls": disconnected,
        "exact_vs_reset_x_equal": bytes_equal,
        "ok": (
            packed_equal and seam_checks["ok"] and disconnected and
            info_exact["both_sides"] and info_exact["tail"]),
        "static_synthetic_only": True,
    }


def reference_equivalence() -> dict:
    width, height = WIDTH, HEIGHT
    plan = tile_plan(width, height, STRIP_ROWS)
    modes = {}
    mode_outputs = {}
    mode_bytes = {}
    base18 = _baseline("18")
    base20 = _baseline("20")
    for mode in MODES:
        v24 = reference_mode(mode, width, height)
        packed24 = pack_output(v24)
        words24, info24 = seam_tail_words(v24, width, height, plan)
        out18 = base18.reference_mode(mode, width, height)
        out20 = base20.reference_mode(mode, width, height)
        packed18 = base18.pack_output(out18)
        packed20 = base20.pack_output(out20)
        words18, _ = seam_tail_words(out18, width, height, plan)
        equal18 = v24 == out18
        equal20 = v24 == out20
        packed_equal = packed24 == packed18 and packed24 == packed20
        seam_equal = words24 == words18
        if not (equal18 and equal20 and packed_equal and seam_equal):
            raise ValueError("V24 reference differs from baseline for " + mode)
        if not info24["both_sides"] or not info24["tail"]:
            raise ValueError("V24 seam/tail coverage missing")
        modes[mode] = {
            "equal_to_baselines": True,
            "packed_byte_equal_to_baselines": True,
            "seam_tail_byte_equal_to_baselines": True,
            "seam_tail_word_count": len(words24),
            "seam_tail_both_sides": info24["both_sides"],
            "seam_tail_band_covered": info24["tail"],
        }
        mode_outputs[mode] = v24
        mode_bytes[mode] = packed24
    seam_checks = reference_seam_checks(
        mode_outputs["exact"], mode_outputs["reset-x"],
        mode_outputs["reset-y"], width, height)
    if not seam_checks["ok"]:
        raise ValueError("V24 target seam FP32 word differences missing")
    disconnected = (
        mode_bytes["exact"] != mode_bytes["reset-x"] and
        mode_bytes["exact"] != mode_bytes["reset-y"] and
        mode_bytes["reset-x"] != mode_bytes["reset-y"])
    if not disconnected:
        raise ValueError("V24 disconnected reset controls did not differ")
    balanced = balanced_repeat_checks(width, height)
    if not balanced["ok"]:
        raise ValueError("V24 balanced repeat normal checks failed")
    non_div = non_divisible_reference_checks()
    if not non_div["ok"]:
        raise ValueError("V24 non-divisible reference checks failed")
    return {
        "schema": "iir24-reference-v1",
        "module": MODULE_NAME,
        "tier": {"width": width, "height": height, "strip_rows": STRIP_ROWS},
        "plan": {
            "tile_x": plan["tile_x"],
            "tile_y": plan["tile_y"],
            "x_tiles": plan["x_tiles"],
            "y_tiles": plan["y_tiles"],
            "x_tail": plan["x_tail"],
            "y_tail": plan["y_tail"],
            "x_seams": list(plan["x_seams"]),
            "y_seams": list(plan["y_seams"]),
        },
        "modes": modes,
        "full_byte_equal_to_baselines": True,
        "packed_bytes_equal_to_baselines": True,
        "seam_tail_byte_equal_to_baselines": True,
        "seam_tail_both_sides_and_tail": True,
        "seam_reset_checks": seam_checks,
        "negative_controls_disconnected": disconnected,
        "negative_control_modes": ["reset-x", "reset-y"],
        "normal_counterexamples_separate": True,
        "disconnected_negative_controls_separate": True,
        "balanced_repeat": balanced,
        "non_divisible": non_div,
        "fp32_seam_tail_byte_equality": True,
        "fp32_verbatim": True,
        "static_synthetic_only": True,
    }


# ---------------------------------------------------------------------------
# Measured stats validation (host stats schema)
# ---------------------------------------------------------------------------

def _req_int(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("invalid %s" % name)
    return value


def _req_ms(value, name, positive=True):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("invalid %s" % name)
    if positive and value <= 0:
        raise ValueError("invalid %s" % name)
    if not positive and value < 0:
        raise ValueError("invalid %s" % name)
    return float(value)


def _expect_scalar(got, want, name):
    if type(want) is bool:
        if type(got) is not bool or got != want:
            raise ValueError("stats mismatch for %s" % name)
    elif type(want) is int:
        if type(got) is not int or got != want:
            raise ValueError("stats mismatch for %s" % name)
    elif type(want) is float:
        if type(got) not in (int, float) or got != want:
            raise ValueError("stats mismatch for %s" % name)
    elif type(want) is str:
        if type(got) is not str or got != want:
            raise ValueError("stats mismatch for %s" % name)
    elif type(want) is list:
        if type(got) is not list or got != want:
            raise ValueError("stats mismatch for %s" % name)
    else:
        raise ValueError("unsupported expected type for %s" % name)


def _expect_dict(got, want, name):
    if type(got) is not dict or set(got) != set(want):
        raise ValueError("%s key mismatch" % name)
    for key, value in want.items():
        if type(value) is dict:
            _expect_dict(got.get(key), value, name + "." + key)
        else:
            _expect_scalar(got.get(key), value, name + "." + key)


def _expected_dynamic_tiling(plan):
    return {
        "mode": plan["mode"],
        "dynamic": plan["dynamic"],
        "budget_bytes": BUDGET_BYTES,
        "budget_safety_margin_bytes": BUDGET_SAFETY_MARGIN_BYTES,
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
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
    }


def _expected_unpack(plan, repeat_count=1):
    scale = repeat_count
    return {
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
    }


def _expected_transfer(plan, repeat_count=1):
    scale = repeat_count
    return {
        "upload_bytes": plan["upload_bytes"] * scale,
        "readback_bytes": plan["readback_bytes"] * scale,
        "total_transfer_bytes": plan["total_transfer_bytes"] * scale,
        "copies": plan["copies"] * scale,
        "copy_breakdown": {
            key: value * scale
            for key, value in plan["copy_breakdown"].items()},
        "coeffs_copy_count": plan["coeffs_copy_count"] * scale,
        "tile_upload_bytes": plan["tile_upload_bytes"] * scale,
        "tile_readback_bytes": plan["tile_readback_bytes"] * scale,
    }


def _expected_sync(plan, repeat_count=1):
    scale = repeat_count
    return {
        "commands": plan["commands"] * scale,
        "submissions": plan["submissions"] * scale,
        "fence_waits": plan["fence_waits"] * scale,
        "barriers": plan["barriers"] * scale,
        "barrier_breakdown": {
            key: value * scale
            for key, value in plan["barrier_breakdown"].items()},
        "chunk_count": plan["chunk_count"],
        "chunk_rows": plan["chunk_rows"],
        "submissions_formula": "2*chunk_count",
        "commands_formula": "4*chunk_count",
        "barriers_formula": plan["barriers_formula"],
        "protected_handshake": list(HANDSHAKE),
    }


def _expected_batching(plan, repeat_count=1):
    scale = repeat_count
    return {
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
    }


def _expected_buffer_reuse(plan):
    return {
        "band_acc_reused_across_chunks_and_phases": True,
        "checkpoints_gpu_resident": plan["checkpoint_store"] == "device",
        "backward_carry_gpu_resident": True,
        "staging_reused_across_chunks": True,
        "external_old_acc_in_place": True,
    }


def _expected_correctness():
    return {
        "verification_surface": "none",
        "host_output_finite_checked": True,
        "reference_comparison_owner": "offline_coordinator_qa",
        "correctness_separate_from_timing": True,
        "correctness_note": CORRECTNESS_NOTE,
    }


def _check_ms(value, name, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("invalid %s" % name)
    if positive and value <= 0:
        raise ValueError("invalid %s" % name)
    if not positive and value < 0:
        raise ValueError("invalid %s" % name)
    return float(value)


def _close(a, b, scale=1.0):
    return abs(a - b) <= TIMING_COMPONENTS_PRECISION_MS * max(
        1.0, abs(scale), abs(a), abs(b))


_REPEAT_KEYS = {
    "repeat_count", "same_process", "fixed_workload",
    "input_restored_each_repeat", "coeffs_uploaded_each_repeat",
    "repeat_identical", "repeat_mismatch_words_total", "restore_ms_total",
    "phase_a_b_include_transfer_and_wait", "phase_a_b_scope_note",
    "compare_ms_total", "restore_array_bytes", "reference_array_bytes",
    "verification_only_host_arrays_note", "repeats",
}
_REPEAT_ENTRY_KEYS = {
    "index", "phase_a_ms", "phase_b_ms", "repeat_wall_ms", "restore_ms",
    "pack_ms", "unpack_ms", "elapsed_ms", "fence_wait_ms", "commands",
    "submissions", "fence_waits", "barriers", "copies", "upload_bytes",
    "readback_bytes", "host_pack_calls", "host_pack_bytes",
    "host_unpack_calls", "host_unpack_bytes", "mismatch_words",
    "identical_to_first",
}
_TIMING_BREAKDOWN_KEYS = {
    "phase_a_wall_ms", "phase_b_wall_ms", "phase_a_scope",
    "phase_b_scope", "transfer_unpack", "sync", "drain", "stream_wall_ms",
    "stream_plus_drain_ms", "guard_windows_ms", "process_whole",
    "original_screening_5pct", "note",
}


def _validate_repeat_verification(section, plan, repeat_count):
    if set(section) != _REPEAT_KEYS:
        raise ValueError("repeat_verification key mismatch")
    if (section.get("same_process") is not True or
            section.get("fixed_workload") is not True or
            section.get("coeffs_uploaded_each_repeat") is not True):
        raise ValueError("repeat verification flags mismatch")
    if section.get("input_restored_each_repeat") is not (repeat_count > 1):
        raise ValueError("input_restored_each_repeat mismatch")
    if section.get("verification_only_host_arrays_note") != (
            REPEAT_VERIFICATION_NOTE):
        raise ValueError("repeat verification note mismatch")
    if section.get("phase_a_b_include_transfer_and_wait") is not True:
        raise ValueError("phase scope flag mismatch")
    if section.get("phase_a_b_scope_note") != PHASE_AB_SCOPE_NOTE:
        raise ValueError("phase scope note mismatch")
    if section.get("repeat_identical") is not True:
        raise ValueError("repeat determinism failed")
    mismatch_total = section.get("repeat_mismatch_words_total")
    if type(mismatch_total) is not int or mismatch_total != 0:
        raise ValueError("repeat mismatch words")
    restore_ms = _check_ms(section.get("restore_ms_total"),
                           "restore_ms_total")
    compare_ms = _check_ms(section.get("compare_ms_total"),
                           "compare_ms_total")
    expected_array = plan["n_bytes"] if repeat_count > 1 else 0
    if (section.get("restore_array_bytes") != expected_array or
            section.get("reference_array_bytes") != expected_array):
        raise ValueError("repeat verification array bytes mismatch")
    repeats = section.get("repeats")
    if type(repeats) is not list or len(repeats) != repeat_count:
        raise ValueError("repeat list length mismatch")
    totals = {key: 0.0 for key in (
        "phase_a_ms", "phase_b_ms", "restore_ms", "pack_ms", "unpack_ms",
        "elapsed_ms", "fence_wait_ms")}
    for i, rec in enumerate(repeats):
        if type(rec) is not dict or set(rec) != _REPEAT_ENTRY_KEYS:
            raise ValueError("repeat entry key mismatch")
        if rec.get("index") != i:
            raise ValueError("repeat index mismatch")
        values = {key: _check_ms(rec.get(key), "repeat." + key)
                  for key in totals}
        wall = _check_ms(rec.get("repeat_wall_ms"),
                         "repeat.repeat_wall_ms")
        if values["elapsed_ms"] <= 0:
            raise ValueError("repeat elapsed_ms must be positive")
        if values["phase_a_ms"] + values["phase_b_ms"] > (
                wall + 1e-6 * max(1.0, wall)):
            raise ValueError("repeat phase timing exceeds repeat wall")
        if values["pack_ms"] + values["unpack_ms"] + values["elapsed_ms"] > (
                values["phase_a_ms"] + values["phase_b_ms"] +
                TIMING_COMPONENTS_PRECISION_MS * max(
                    1.0, values["phase_a_ms"] + values["phase_b_ms"])):
            raise ValueError("repeat timing components exceed phases")
        expected_counts = {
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
        }
        for key, want in expected_counts.items():
            got = rec.get(key)
            if type(got) is not int or got != want:
                raise ValueError("repeat %s mismatch" % key)
        if rec.get("mismatch_words") != 0:
            raise ValueError("repeat entry mismatch words")
        if rec.get("identical_to_first") is not True:
            raise ValueError("repeat entry determinism mismatch")
        if values["phase_a_ms"] + values["phase_b_ms"] > wall + 1e-6 * max(
                1.0, wall):
            raise ValueError("repeat phase wall mismatch")
        for key in totals:
            totals[key] += values[key]
    if not _close(restore_ms, totals["restore_ms"]):
        raise ValueError("repeat restore_ms_total mismatch")
    return {
        "repeat_count": repeat_count,
        "repeat_identical": True,
        "repeat_mismatch_words_total": 0,
        "restore_ms_total": restore_ms,
        "compare_ms_total": compare_ms,
        "totals": totals,
    }


def _validate_timing_breakdown(section, plan, stats, repeat_checks):
    if type(section) is not dict or set(section) != _TIMING_BREAKDOWN_KEYS:
        raise ValueError("timing_breakdown key mismatch")
    if section.get("phase_a_scope") != PHASE_A_SCOPE:
        raise ValueError("phase_a_scope mismatch")
    if section.get("phase_b_scope") != PHASE_B_SCOPE:
        raise ValueError("phase_b_scope mismatch")
    if section.get("note") != TIMING_BREAKDOWN_NOTE:
        raise ValueError("timing_breakdown note mismatch")
    phase_a = _check_ms(section.get("phase_a_wall_ms"), "phase_a_wall_ms")
    phase_b = _check_ms(section.get("phase_b_wall_ms"), "phase_b_wall_ms")
    totals = repeat_checks["totals"]
    if not _close(phase_a, totals["phase_a_ms"]):
        raise ValueError("phase_a_wall_ms mismatch")
    if not _close(phase_b, totals["phase_b_ms"]):
        raise ValueError("phase_b_wall_ms mismatch")
    stream_wall = stats["timing"]["stream_wall_ms"]
    drain_ms = stats["drain"]["drain_ms"]
    if phase_a + phase_b > stream_wall + (
            TIMING_COMPONENTS_PRECISION_MS * max(1.0, stream_wall)):
        raise ValueError("phase timing exceeds stream wall")
    transfer = section.get("transfer_unpack")
    if type(transfer) is not dict or set(transfer) != {
            "upload_bytes", "readback_bytes", "total_transfer_bytes",
            "copies", "map_ms_total", "unmap_ms_total", "pack_ms_total",
            "unpack_ms_total", "note"}:
        raise ValueError("transfer_unpack key mismatch")
    expected_transfer = {
        "upload_bytes": stats["transfer"]["upload_bytes"],
        "readback_bytes": stats["transfer"]["readback_bytes"],
        "total_transfer_bytes": stats["transfer"]["total_transfer_bytes"],
        "copies": stats["transfer"]["copies"],
        "map_ms_total": stats["timing"]["map_ms_total"],
        "unmap_ms_total": stats["timing"]["unmap_ms_total"],
        "pack_ms_total": stats["timing"]["host_pack_ms_total"],
        "unpack_ms_total": stats["timing"]["host_unpack_ms_total"],
    }
    for key, want in expected_transfer.items():
        if transfer.get(key) != want:
            raise ValueError("transfer_unpack %s mismatch" % key)
    if transfer.get("note") != (
            "copy payload bytes are measured; GPU copy time is inside "
            "elapsed_ms and is not separable from compute on this queue; "
            "host pack/unpack/map/unmap milliseconds are separate"):
        raise ValueError("transfer_unpack note mismatch")
    sync = section.get("sync")
    if type(sync) is not dict or set(sync) != {
            "elapsed_ms", "fence_wait_ms_total", "submissions",
            "fence_waits", "barriers", "note"}:
        raise ValueError("sync key mismatch")
    expected_sync = {
        "elapsed_ms": stats["timing"]["elapsed_ms"],
        "fence_wait_ms_total": stats["timing"]["fence_wait_ms_total"],
        "submissions": stats["sync"]["submissions"],
        "fence_waits": stats["sync"]["fence_waits"],
        "barriers": stats["sync"]["barriers"],
    }
    for key, want in expected_sync.items():
        if sync.get(key) != want:
            raise ValueError("timing_breakdown sync %s mismatch" % key)
    if sync.get("note") != (
            "submit-to-wait elapsed includes submitted copies, barriers, "
            "dispatches and fence wait; pure fence wait is separate"):
        raise ValueError("timing_breakdown sync note mismatch")
    if section.get("drain") != {"drain_ms": drain_ms}:
        raise ValueError("timing_breakdown drain mismatch")
    if section.get("stream_wall_ms") != stream_wall:
        raise ValueError("timing_breakdown stream_wall_ms mismatch")
    plus = section.get("stream_plus_drain_ms")
    if type(plus) not in (int, float) or not _close(
            plus, stream_wall + drain_ms):
        raise ValueError("timing_breakdown stream_plus_drain_ms mismatch")
    if section.get("guard_windows_ms") != {
            "ready_after_ms": 6000, "drained_after_ms": 1450,
            "total_ms": 7450, "measured_in_host": False,
            "owner": "coordinator_external_measurement"}:
        raise ValueError("guard_windows_ms mismatch")
    if section.get("process_whole") != {
            "full_process_ms": None, "measured_in_host": False,
            "owner": "coordinator_external_measurement",
            "includes_guard_windows": True}:
        raise ValueError("process_whole mismatch")
    if section.get("original_screening_5pct") != {
            "policy": (
                "per-pair full-process reduction >= 5% reported separately"),
            "reported_separately": True, "measured_here": False,
            "owner": "coordinator_qa"}:
        raise ValueError("original_screening_5pct mismatch")
    return {
        "phase_a_wall_ms": phase_a,
        "phase_b_wall_ms": phase_b,
        "transfer_unpack": dict(transfer),
        "sync": dict(sync),
        "drain_ms": drain_ms,
        "stream_wall_ms": stream_wall,
        "guard_windows_ms": dict(section["guard_windows_ms"]),
        "original_screening_5pct": dict(section["original_screening_5pct"]),
    }


_TOP_LEVEL_KEYS = {
    "result", "prototype", "module", "variant", "checkpoint_store", "mode",
    "width", "height", "strip_rows", "strip_count", "lines", "row_lines",
    "flags", "active_mask", "fused_fma", "input_format", "output_format",
    "output_count", "output_bytes", "tile_x", "tile_y", "dynamic_tiling",
    "x_tiles", "y_tiles", "x_tail", "y_tail", "x_seams", "y_seams",
    "reset_x", "reset_y", "negative_control", "protected_entry",
    "bare_execution_entry", "transfer", "unpack", "sync", "batching",
    "buffer_reuse", "drain", "full_process", "correctness", "timing",
    "fixed_vram_budget", "budget_bytes", "budget_safety_margin_bytes",
    "requested_budget_limit_bytes", "budget_ok", "budget_headroom_bytes",
    "requested_headroom_bytes", "cumulative_budget_scope",
    "buffer_count", "max_buffers", "allocation_count", "requested_bytes_total",
    "device_memory_peak_bytes", "device_local_peak_bytes", "allocs",
    "external_arrays", "external_arrays_bytes", "external_arrays_breakdown",
    "external_full_frame_is_process_peak",
    "write_final_output_serialization_bytes",
    "write_final_output_serialization_excluded",
    "frame_and_old_acc_alive_during_write_final_output",
    "external_excludes", "external_scope_note",
    "total_device_plus_external_peak_bytes",
    "total_device_plus_external_is_process_peak",
    "total_device_plus_external_scope_note", "heap_usage_supported",
    "heap_usage_is_peak", "heap_usage_snapshot_note",
    "memory_budget_extension_enabled", "heaps", "caps", "timeouts",
    "verification_surface", "vendor_id", "api_version", "queue_family_index",
    "memory_type_candidates", "model_vs_measured", "measurement_surface",
    "repeat_verification", "timing_breakdown",
    "model_only", "measured",
}


def validate_measured_stats(stats: dict, width=None, height=None,
                            strip_rows=None) -> dict:
    if type(stats) is not dict:
        raise ValueError("stats must be a dict")
    if set(stats) != _TOP_LEVEL_KEYS:
        raise ValueError("stats top-level key set mismatch")
    mode = stats.get("mode")
    if type(mode) is not str or mode not in MODES:
        raise ValueError("invalid mode")
    variant = stats.get("variant")
    if type(variant) is not str or variant not in VARIANTS:
        raise ValueError("invalid variant")
    w = stats.get("width") if width is None else width
    h = stats.get("height") if height is None else height
    s = stats.get("strip_rows") if strip_rows is None else strip_rows
    plan = tile_plan(w, h, s, variant)
    w, h, s = plan["width"], plan["height"], plan["strip_rows"]
    repeat_section = stats.get("repeat_verification")
    if type(repeat_section) is not dict:
        raise ValueError("repeat_verification missing")
    repeat_count = repeat_section.get("repeat_count")
    if (type(repeat_count) is not int or
            not 1 <= repeat_count <= MAX_REPEATS):
        raise ValueError("invalid repeat_count")
    repeat_checks = _validate_repeat_verification(
        repeat_section, plan, repeat_count)
    deterministic = {
        "result": "ok",
        "prototype": PROTOTYPE,
        "module": MODULE_NAME,
        "variant": variant,
        "checkpoint_store": plan["checkpoint_store"],
        "mode": mode,
        "width": w,
        "height": h,
        "strip_rows": s,
        "strip_count": plan["y_tiles"],
        "lines": plan["lines"],
        "row_lines": plan["row_lines"],
        "flags": FLAGS_REQUIRED,
        "active_mask": ACTIVE_MASK_REQUIRED,
        "fused_fma": True,
        "input_format": INPUT_FORMAT,
        "output_format": OUTPUT_FORMAT,
        "output_count": plan["n_values"],
        "output_bytes": plan["n_bytes"],
        "tile_x": plan["tile_x"],
        "tile_y": plan["tile_y"],
        "dynamic_tiling": _expected_dynamic_tiling(plan),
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
        "transfer": _expected_transfer(plan, repeat_count),
        "unpack": _expected_unpack(plan, repeat_count),
        "sync": _expected_sync(plan, repeat_count),
        "batching": _expected_batching(plan, repeat_count),
        "buffer_reuse": _expected_buffer_reuse(plan),
        "correctness": _expected_correctness(),
        "fixed_vram_budget": True,
        "budget_bytes": BUDGET_BYTES,
        "budget_safety_margin_bytes": BUDGET_SAFETY_MARGIN_BYTES,
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
        "budget_ok": True,
        "requested_headroom_bytes": plan["requested_headroom_bytes"],
        "cumulative_budget_scope": CUMULATIVE_BUDGET_SCOPE,
        "max_buffers": MAX_BUFFERS,
        "external_arrays": list(plan["external_arrays"]),
        "external_arrays_bytes": plan["external_arrays_bytes"],
        "external_arrays_breakdown": dict(
            plan["external_arrays_breakdown"]),
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes": plan["n_bytes"],
        "write_final_output_serialization_excluded": True,
        "frame_and_old_acc_alive_during_write_final_output": True,
        "external_excludes": list(EXTERNAL_EXCLUDES),
        "external_scope_note": EXTERNAL_SCOPE_NOTE,
        "total_device_plus_external_is_process_peak": False,
        "total_device_plus_external_scope_note": (
            TOTAL_DEVICE_EXTERNAL_SCOPE_NOTE),
        "heap_usage_is_peak": False,
        "heap_usage_snapshot_note": _HEAP_USAGE_NOTE,
        "timeouts": dict(TIMEOUTS),
        "verification_surface": "none",
        "model_vs_measured": dict(MODEL_VS_MEASURED),
        "measurement_surface": MEASUREMENT_SURFACE,
        "model_only": False,
        "measured": True,
    }
    for key, value in deterministic.items():
        if type(value) is dict:
            _expect_dict(stats.get(key), value, key)
        else:
            _expect_scalar(stats.get(key), value, key)
    allocs = stats.get("allocs")
    entries = plan["entries"]
    if type(allocs) is not list or len(allocs) != len(entries):
        raise ValueError("allocs length mismatch")
    total_allocated = 0
    total_local = 0
    requested_total = 0
    max_allocated_block = 0
    for got, want in zip(allocs, entries):
        if type(got) is not dict:
            raise ValueError("allocation entry must be a dict")
        if set(got) != {
                "purpose", "requested_bytes", "allocation_bytes",
                "memory_type_index", "heap_index", "device_local",
                "active_bytes_after", "peak_bytes_after",
                "active_local_after", "peak_local_after"}:
            raise ValueError("allocation entry key mismatch")
        if got.get("purpose") != want["purpose"]:
            raise ValueError("allocation purpose mismatch")
        req = got.get("requested_bytes")
        if type(req) is not int or req != want["requested_bytes"]:
            raise ValueError("allocation requested mismatch")
        if req > REQUESTED_BUDGET_LIMIT_BYTES:
            raise ValueError("allocation requested exceeds budget limit")
        requested_total += req
        mti = got.get("memory_type_index")
        hpi = got.get("heap_index")
        if type(mti) is not int or mti < 0:
            raise ValueError("allocation memory_type_index invalid")
        if type(hpi) is not int or hpi < 0:
            raise ValueError("allocation heap_index invalid")
        local = got.get("device_local")
        if type(local) is not bool:
            raise ValueError("allocation device_local must be bool")
        if want["device_local"] and local is not True:
            raise ValueError("device allocation not device-local")
        count = got.get("allocation_bytes")
        if type(count) is not int or count < req:
            raise ValueError("allocation_bytes below requested")
        if count > BUDGET_BYTES:
            raise ValueError("single actual allocation exceeds 4 MiB")
        max_allocated_block = max(max_allocated_block, count)
        total_allocated += count
        if local:
            total_local += count
        for prefix in ("active", "peak"):
            vb = got.get(prefix + "_bytes_after")
            vl = got.get(prefix + "_local_after")
            if type(vb) is not int or vb != total_allocated:
                raise ValueError("allocation cumulative bytes mismatch")
            if type(vl) is not int or vl != total_local:
                raise ValueError("allocation cumulative local mismatch")
    if stats.get("buffer_count") != len(allocs) or (
            stats.get("allocation_count") != len(allocs)):
        raise ValueError("buffer/allocation count mismatch")
    if len(allocs) > MAX_BUFFERS:
        raise ValueError("buffer count exceeds max_buffers")
    if stats.get("requested_bytes_total") != requested_total:
        raise ValueError("requested_bytes_total mismatch")
    if requested_total > REQUESTED_BUDGET_LIMIT_BYTES:
        raise ValueError("requested total exceeds 4 MiB budget limit")
    peak = stats.get("device_memory_peak_bytes")
    local_peak = stats.get("device_local_peak_bytes")
    if type(peak) is not int or peak < 0 or peak != total_allocated:
        raise ValueError("device peak does not match cumulative allocations")
    if type(local_peak) is not int or local_peak < 0 or local_peak != total_local:
        raise ValueError("device local peak does not match cumulative local")
    if peak > BUDGET_BYTES:
        raise ValueError("cumulative actual allocations exceed 4 MiB budget")
    expected_budget_headroom = BUDGET_BYTES - peak
    if stats.get("budget_headroom_bytes") != expected_budget_headroom:
        raise ValueError("budget_headroom_bytes mismatch")
    if stats.get("total_device_plus_external_peak_bytes") != (
            peak + plan["external_arrays_bytes"]):
        raise ValueError("device+external peak mismatch")
    caps = stats.get("caps")
    if type(caps) is not dict or set(caps) != {
            "max_storage_buffer_range", "max_compute_work_group_count_x",
            "max_compute_work_group_size_x",
            "max_compute_shared_memory_size", "max_memory_allocation_size"}:
        raise ValueError("caps key mismatch")
    for key in caps:
        _req_int(caps.get(key), "caps." + key)
    max_requested = plan["max_requested_block_bytes"]
    if caps["max_storage_buffer_range"] < max_requested:
        raise ValueError("max_storage_buffer_range below max requested block")
    if caps["max_compute_work_group_count_x"] < max(
            plan["hgroups_max"], plan["vgroups_max"]):
        raise ValueError("max_compute_work_group_count_x too small")
    if caps["max_compute_work_group_size_x"] < WORKGROUP_SIZE:
        raise ValueError("max_compute_work_group_size_x too small")
    if caps["max_compute_shared_memory_size"] < 1:
        raise ValueError("max_compute_shared_memory_size invalid")
    if caps["max_memory_allocation_size"] < max_allocated_block:
        raise ValueError("max_memory_allocation_size below actual block")
    heaps = stats.get("heaps")
    if type(heaps) is not list or len(heaps) == 0:
        raise ValueError("heaps missing")
    for heap in heaps:
        if type(heap) is not dict or set(heap) != {
                "heap_index", "size_bytes", "device_local",
                "heap_usage_bytes", "heap_budget_bytes"}:
            raise ValueError("heap entry key mismatch")
        _req_int(heap.get("heap_index"), "heap_index")
        _req_int(heap.get("size_bytes"), "heap size_bytes")
        if type(heap.get("device_local")) is not bool:
            raise ValueError("heap device_local must be bool")
        for key in ("heap_usage_bytes", "heap_budget_bytes"):
            val = heap.get(key)
            if val is not None and (type(val) is not int or val < 0):
                raise ValueError("invalid heap %s" % key)
    if type(stats.get("heap_usage_supported")) is not bool:
        raise ValueError("heap_usage_supported must be bool")
    if type(stats.get("memory_budget_extension_enabled")) is not bool:
        raise ValueError("memory_budget_extension_enabled must be bool")
    mtc = stats.get("memory_type_candidates")
    if type(mtc) is not dict or set(mtc) != {
            "device_local_first_flags_match", "staging_first_flags_match",
            "authoritative_source", "note"}:
        raise ValueError("memory_type_candidates key mismatch")
    _req_int(mtc.get("device_local_first_flags_match"),
             "device_local_first_flags_match")
    _req_int(mtc.get("staging_first_flags_match"),
             "staging_first_flags_match")
    if mtc.get("authoritative_source") != MEMORY_TYPE_CANDIDATES_AUTHORITATIVE:
        raise ValueError("memory_type_candidates authoritative_source mismatch")
    if mtc.get("note") != MEMORY_TYPE_CANDIDATES_NOTE:
        raise ValueError("memory_type_candidates note mismatch")
    _req_int(stats.get("api_version"), "api_version", minimum=1)
    _req_int(stats.get("vendor_id"), "vendor_id")
    _req_int(stats.get("queue_family_index"), "queue_family_index")
    drain = stats.get("drain")
    if type(drain) is not dict or set(drain) != {"drain_ms", "drain_scope"}:
        raise ValueError("drain key mismatch")
    drain_ms = _req_ms(drain.get("drain_ms"), "drain_ms", positive=False)
    if drain.get("drain_scope") != DRAIN_SCOPE:
        raise ValueError("drain_scope mismatch")
    timing = stats.get("timing")
    timing_keys = {
        "boundary", "stream_wall_boundary", "timing_is_pure_wait",
        "elapsed_scope", "fence_wait_scope", "stream_wall_scope",
        "elapsed_ms", "fence_wait_ms_total", "submit_count",
        "fence_wait_count", "map_ms_total", "unmap_ms_total",
        "host_pack_ms_total", "host_unpack_ms_total",
        "host_pack_includes_first_coeff_load", "timing_components_note",
        "stream_wall_ms", "timing_components_precision_ms",
    }
    if type(timing) is not dict or set(timing) != timing_keys:
        raise ValueError("timing key mismatch")
    fixed_timing = {
        "boundary": BOUNDARY,
        "stream_wall_boundary": STREAM_WALL_BOUNDARY,
        "timing_is_pure_wait": False,
        "elapsed_scope": ELAPSED_SCOPE,
        "fence_wait_scope": FENCE_WAIT_SCOPE,
        "stream_wall_scope": STREAM_WALL_SCOPE,
        "host_pack_includes_first_coeff_load": True,
        "timing_components_note": TIMING_COMPONENTS_NOTE,
        "timing_components_precision_ms": TIMING_COMPONENTS_PRECISION_MS,
    }
    for key, value in fixed_timing.items():
        _expect_scalar(timing.get(key), value, "timing." + key)
    elapsed = _req_ms(timing.get("elapsed_ms"), "elapsed_ms", positive=True)
    fence_ms = _req_ms(timing.get("fence_wait_ms_total"),
                       "fence_wait_ms_total", positive=False)
    if fence_ms > elapsed:
        raise ValueError("fence_wait_ms_total exceeds elapsed_ms")
    if timing.get("submit_count") != plan["submissions"] * repeat_count:
        raise ValueError("submit_count mismatch")
    if timing.get("fence_wait_count") != plan["fence_waits"] * repeat_count:
        raise ValueError("fence_wait_count mismatch")
    components = {}
    for key in TIMING_COMPONENTS:
        components[key] = _req_ms(timing.get(key), "timing." + key,
                                  positive=False)
    stream_wall = _req_ms(timing.get("stream_wall_ms"), "stream_wall_ms",
                          positive=True)
    if stream_wall < elapsed:
        raise ValueError("stream_wall_ms below elapsed_ms")
    if stream_wall > TIMEOUTS["total_stream_seconds"] * 1000.0:
        raise ValueError("stream_wall_ms exceeds total stream timeout")
    if (elapsed + sum(components.values()) >
            stream_wall + TIMING_COMPONENTS_PRECISION_MS):
        raise ValueError(
            "timing components plus elapsed_ms exceed stream_wall_ms")
    full_process = stats.get("full_process")
    if type(full_process) is not dict or set(full_process) != {
            "stream_wall_ms", "stream_wall_boundary", "stream_plus_drain_ms",
            "full_process_measured_in_host", "full_process_owner",
            "full_process_note"}:
        raise ValueError("full_process key mismatch")
    if full_process.get("stream_wall_ms") != stream_wall:
        raise ValueError("full_process stream_wall_ms mismatch")
    if full_process.get("stream_wall_boundary") != STREAM_WALL_BOUNDARY:
        raise ValueError("full_process stream_wall_boundary mismatch")
    plus_drain = _req_ms(full_process.get("stream_plus_drain_ms"),
                         "stream_plus_drain_ms", positive=True)
    if abs(plus_drain - (stream_wall + drain_ms)) > (
            TIMING_COMPONENTS_PRECISION_MS * max(1.0, stream_wall + drain_ms)):
        raise ValueError("stream_plus_drain_ms mismatch")
    if full_process.get("full_process_measured_in_host") is not False:
        raise ValueError("full_process_measured_in_host must be false")
    if full_process.get("full_process_owner") != (
            "coordinator_external_measurement"):
        raise ValueError("full_process_owner mismatch")
    if full_process.get("full_process_note") != FULL_PROCESS_NOTE:
        raise ValueError("full_process_note mismatch")
    repeat_totals = repeat_checks["totals"]
    if not _close(elapsed, repeat_totals["elapsed_ms"]):
        raise ValueError("repeat elapsed totals mismatch")
    if not _close(fence_ms, repeat_totals["fence_wait_ms"]):
        raise ValueError("repeat fence wait totals mismatch")
    if not _close(components["host_pack_ms_total"],
                  repeat_totals["pack_ms"]):
        raise ValueError("repeat pack totals mismatch")
    if not _close(components["host_unpack_ms_total"],
                  repeat_totals["unpack_ms"]):
        raise ValueError("repeat unpack totals mismatch")
    if stats["sync"]["submissions"] != sum(
            rec["submissions"] for rec in repeat_section["repeats"]):
        raise ValueError("repeat submissions totals mismatch")
    if stats["sync"]["barriers"] != sum(
            rec["barriers"] for rec in repeat_section["repeats"]):
        raise ValueError("repeat barriers totals mismatch")
    if stats["transfer"]["copies"] != sum(
            rec["copies"] for rec in repeat_section["repeats"]):
        raise ValueError("repeat copies totals mismatch")
    breakdown = _validate_timing_breakdown(
        stats.get("timing_breakdown"), plan, stats, repeat_checks)
    sections = {
        "transfer": dict(stats["transfer"]),
        "unpack": dict(stats["unpack"]),
        "sync": dict(stats["sync"]),
        "drain": dict(drain),
        "full_process": dict(full_process),
        "correctness": dict(stats["correctness"]),
        "candidate_policy": dict(CANDIDATE_POLICY),
        "timing_breakdown": breakdown,
        "repeat_verification": {
            "repeat_count": repeat_checks["repeat_count"],
            "repeat_identical": repeat_checks["repeat_identical"],
            "repeat_mismatch_words_total": (
                repeat_checks["repeat_mismatch_words_total"]),
            "restore_ms_total": repeat_checks["restore_ms_total"],
            "compare_ms_total": repeat_checks["compare_ms_total"],
        },
        "separate_sections": True,
    }
    measured = {
        "variant": variant,
        "checkpoint_store": plan["checkpoint_store"],
        "mode": mode,
        "device_memory_peak_bytes": peak,
        "device_local_peak_bytes": local_peak,
        "max_allocated_block_bytes": max_allocated_block,
        "allocation_count": len(allocs),
        "buffer_count": len(allocs),
        "requested_bytes_total": requested_total,
        "commands": stats["sync"]["commands"],
        "submissions": stats["sync"]["submissions"],
        "fence_waits": stats["sync"]["fence_waits"],
        "barriers": stats["sync"]["barriers"],
        "copies": stats["transfer"]["copies"],
        "upload_bytes": stats["transfer"]["upload_bytes"],
        "readback_bytes": stats["transfer"]["readback_bytes"],
        "host_pack_calls": stats["unpack"]["host_pack_calls"],
        "host_pack_bytes": stats["unpack"]["host_pack_bytes"],
        "host_unpack_calls": stats["unpack"]["host_unpack_calls"],
        "host_unpack_bytes": stats["unpack"]["host_unpack_bytes"],
        "elapsed_ms": elapsed,
        "fence_wait_ms_total": fence_ms,
        "stream_wall_ms": stream_wall,
        "drain_ms": drain_ms,
        "map_ms_total": components["map_ms_total"],
        "unmap_ms_total": components["unmap_ms_total"],
        "host_pack_ms_total": components["host_pack_ms_total"],
        "host_unpack_ms_total": components["host_unpack_ms_total"],
        "phase_a_wall_ms_total": breakdown["phase_a_wall_ms"],
        "phase_b_wall_ms_total": breakdown["phase_b_wall_ms"],
        "repeat_count": repeat_checks["repeat_count"],
        "repeat_identical": repeat_checks["repeat_identical"],
        "repeat_mismatch_words_total": (
            repeat_checks["repeat_mismatch_words_total"]),
    }
    return {
        "model": {
            "plan": plan,
            "allocations": allocations(w, h, s, variant),
            "transfer": transfer_model(w, h, s, variant),
            "unpack": unpack_model(w, h, s, variant),
            "sync": sync_model(w, h, s, variant),
            "logical_traffic": logical_traffic(w, h, s, variant, mode),
            "peak": peak_model(w, h, s, variant),
            "cost": cost_model(w, h, s, variant, mode),
        },
        "measured": measured,
        "sections": sections,
        "separate_sections": True,
    }


# ---------------------------------------------------------------------------
# Full-frame / V20 / V24 comparison and single-variable isolation
# ---------------------------------------------------------------------------

def _baseline_entry(version, width, height, strip_rows=STRIP_ROWS):
    if version == "18":
        mod = _baseline("18")
        plan = mod.tile_plan(width, height, strip_rows)
        alloc = mod.allocations(width, height, strip_rows)
        transfer = mod.transfer_model(width, height, strip_rows)
        sync = mod.sync_model(width, height, strip_rows)
        p = plan["n_bytes"]
        return {
            "version": "18",
            "tile_x": plan["tile_x"],
            "tile_y": plan["tile_y"],
            "x_tiles": plan["x_tiles"],
            "y_tiles": plan["y_tiles"],
            "x_tail": plan["x_tail"],
            "y_tail": plan["y_tail"],
            "submissions": 1,
            "fence_waits": 1,
            "commands": sync["commands"],
            "barriers": sync["barriers"],
            "copies": 4,
            "copies_reported": False,
            "copies_model": 4,
            "upload_bytes": transfer["upload_bytes"],
            "readback_bytes": transfer["readback_bytes"],
            "total_transfer_bytes": transfer["total_transfer_bytes"],
            "host_pack_calls": 1,
            "host_pack_bytes": transfer["upload_bytes"],
            "host_unpack_calls": 1,
            "host_unpack_bytes": transfer["readback_bytes"],
            "device_requested_bytes": alloc["device_requested_bytes"],
            "staging_requested_bytes": alloc["staging_requested_bytes"],
            "external_arrays": [],
            "external_arrays_bytes": 0,
            "external_full_frame_measured": False,
            "external_full_frame_is_process_peak": False,
            "total_device_plus_external_requested_bytes": (
                alloc["total_requested_bytes"]),
            "budget_scope": "iir18 full-frame 256 MiB allocation cap",
            "output_bytes": p,
        }
    if version == "20":
        mod = _baseline("20")
        plan = mod.tile_plan(width, height, strip_rows)
        alloc = mod.allocations(width, height, strip_rows)
        transfer = mod.transfer_model(width, height, strip_rows)
        sync = mod.sync_model(width, height, strip_rows)
        p = plan["n_bytes"]
        return {
            "version": "20",
            "tile_x": plan["tile_x"],
            "tile_y": plan["tile_y"],
            "x_tiles": plan["x_tiles"],
            "y_tiles": plan["y_tiles"],
            "x_tail": plan["x_tail"],
            "y_tail": plan["y_tail"],
            "submissions": sync["submissions"],
            "fence_waits": sync["fence_waits"],
            "commands": sync["commands"],
            "barriers": sync["barriers"],
            "copies": sync["copies"],
            "copies_reported": True,
            "copies_model": sync["copies"],
            "upload_bytes": transfer["upload_bytes"],
            "readback_bytes": transfer["readback_bytes"],
            "total_transfer_bytes": transfer["total_transfer_bytes"],
            "host_pack_calls": plan["host_pack_calls"],
            "host_pack_bytes": plan["host_pack_bytes"],
            "host_unpack_calls": plan["host_unpack_calls"],
            "host_unpack_bytes": plan["host_unpack_bytes"],
            "device_requested_bytes": alloc["device_requested_bytes"],
            "staging_requested_bytes": alloc["staging_requested_bytes"],
            "external_arrays": list(mod.EXTERNAL_ARRAYS),
            "external_arrays_bytes": plan["external_full_frame_bytes"],
            "external_full_frame_measured": True,
            "external_full_frame_is_process_peak": False,
            "total_device_plus_external_requested_bytes": (
                alloc["total_requested_bytes"] +
                plan["external_full_frame_bytes"]),
            "budget_scope": "iir20 4 MiB cumulative actual allocation cap",
            "output_bytes": p,
        }
    if version == "24":
        plan = tile_plan(width, height, strip_rows, "auto")
        alloc = allocations(width, height, strip_rows, "auto")
        transfer = transfer_model(width, height, strip_rows, "auto")
        sync = sync_model(width, height, strip_rows, "auto")
        return {
            "version": "24",
            "checkpoint_store": plan["checkpoint_store"],
            "tile_x": plan["tile_x"],
            "tile_y": plan["tile_y"],
            "x_tiles": plan["x_tiles"],
            "y_tiles": plan["y_tiles"],
            "x_tail": plan["x_tail"],
            "y_tail": plan["y_tail"],
            "submissions": sync["submissions"],
            "fence_waits": sync["fence_waits"],
            "commands": sync["commands"],
            "barriers": sync["barriers"],
            "copies": plan["copies"],
            "copies_reported": True,
            "copies_model": plan["copies"],
            "upload_bytes": transfer["upload_bytes"],
            "readback_bytes": transfer["readback_bytes"],
            "total_transfer_bytes": transfer["total_transfer_bytes"],
            "host_pack_calls": plan["host_pack_calls"],
            "host_pack_bytes": plan["host_pack_bytes"],
            "host_unpack_calls": plan["host_unpack_calls"],
            "host_unpack_bytes": plan["host_unpack_bytes"],
            "device_requested_bytes": alloc["device_requested_bytes"],
            "staging_requested_bytes": alloc["staging_requested_bytes"],
            "external_arrays": list(plan["external_arrays"]),
            "external_arrays_bytes": plan["external_arrays_bytes"],
            "external_full_frame_measured": True,
            "external_full_frame_is_process_peak": False,
            "total_device_plus_external_requested_bytes": (
                alloc["total_requested_bytes"] +
                plan["external_arrays_bytes"]),
            "budget_scope": CUMULATIVE_BUDGET_SCOPE,
            "output_bytes": plan["n_bytes"],
        }
    raise ValueError("unsupported baseline version")


def _isolation_summary(plan):
    return {
        "checkpoint_store": plan["checkpoint_store"],
        "chunk_rows": plan["chunk_rows"],
        "chunk_count": plan["chunk_count"],
        "device_requested_bytes": plan["requested_total_bytes"],
        "external_arrays_bytes": plan["external_arrays_bytes"],
        "upload_bytes": plan["upload_bytes"],
        "readback_bytes": plan["readback_bytes"],
        "total_transfer_bytes": plan["total_transfer_bytes"],
        "copies": plan["copies"],
        "submissions": plan["submissions"],
        "commands": plan["commands"],
        "barriers": plan["barriers"],
        "host_pack_calls": plan["host_pack_calls"],
        "host_pack_bytes": plan["host_pack_bytes"],
        "host_unpack_calls": plan["host_unpack_calls"],
        "host_unpack_bytes": plan["host_unpack_bytes"],
        "map_calls": plan["map_calls"],
    }


def single_variable_isolations(width=COMPARISON_TIER["width"],
                               height=COMPARISON_TIER["height"],
                               strip_rows=STRIP_ROWS) -> dict:
    try:
        device_plan = tile_plan(width, height, strip_rows, "device")
        device_feasible = True
    except ValueError:
        device_plan = None
        device_feasible = False
    if not device_feasible:
        host_plan = tile_plan(width, height, strip_rows, "host")
        return {
            "schema": "iir24-single-variable-isolation-v1",
            "tier": {"width": width, "height": height,
                     "strip_rows": strip_rows},
            "variable": "checkpoint_store",
            "control": "host",
            "treatment": "device",
            "single_variable": False,
            "device_feasible": False,
            "reason": (
                "device-resident checkpoints do not fit the cumulative 4 MiB "
                "budget at this tier; auto resolves to host checkpoints"),
            "control_summary": _isolation_summary(host_plan),
            "treatment_summary": None,
            "held_fixed": [],
            "chunk_plan_fixed": False,
            "deltas": None,
            "model_only": True,
            "measured": False,
        }
    rows = device_plan["chunk_rows"]
    host_plan = tile_plan(width, height, strip_rows, "host")
    dp = device_plan
    hp = host_plan
    if (dp["width"] != hp["width"] or dp["height"] != hp["height"] or
            dp["tile_x"] != hp["tile_x"] or dp["tile_y"] != hp["tile_y"] or
            dp["chunk_rows"] != hp["chunk_rows"] or
            dp["chunk_count"] != hp["chunk_count"]):
        raise ValueError("single-variable isolation geometry/chunk mismatch")
    deltas = {
        "device_requested_bytes_delta": (
            dp["requested_total_bytes"] - hp["requested_total_bytes"]),
        "external_arrays_bytes_delta": (
            dp["external_arrays_bytes"] - hp["external_arrays_bytes"]),
        "upload_bytes_delta": dp["upload_bytes"] - hp["upload_bytes"],
        "readback_bytes_delta": (
            dp["readback_bytes"] - hp["readback_bytes"]),
        "total_transfer_bytes_delta": (
            dp["total_transfer_bytes"] - hp["total_transfer_bytes"]),
        "copies_delta": dp["copies"] - hp["copies"],
        "host_pack_calls_delta": (
            dp["host_pack_calls"] - hp["host_pack_calls"]),
        "host_pack_bytes_delta": (
            dp["host_pack_bytes"] - hp["host_pack_bytes"]),
        "host_unpack_calls_delta": (
            dp["host_unpack_calls"] - hp["host_unpack_calls"]),
        "host_unpack_bytes_delta": (
            dp["host_unpack_bytes"] - hp["host_unpack_bytes"]),
        "map_calls_delta": dp["map_calls"] - hp["map_calls"],
        "barriers_delta": dp["barriers"] - hp["barriers"],
    }
    return {
        "schema": "iir24-single-variable-isolation-v1",
        "tier": {"width": width, "height": height,
                 "strip_rows": strip_rows},
        "variable": "checkpoint_store",
        "control": "host",
        "treatment": "device",
        "single_variable": True,
        "device_feasible": True,
        "held_fixed": [
            "geometry", "tile_plan", "chunk_rows", "chunk_count",
            "shader_algorithms", "modes", "cumulative_budget",
            "copy_payload_schedule",
        ],
        "chunk_plan_fixed": True,
        "chunk_rows_used": rows,
        "control_summary": _isolation_summary(hp),
        "treatment_summary": _isolation_summary(dp),
        "deltas": deltas,
        "expected_deltas": {
            "copies_delta": -2 * (dp["chunk_count"] - 1),
            "host_pack_calls_delta": -(dp["chunk_count"] - 1),
            "host_unpack_calls_delta": -(dp["chunk_count"] - 1),
            "map_calls_delta": -1,
            "device_requested_bytes_delta": (
                dp["checkpoints_device_bytes"] -
                2 * dp["checkpoint_state_bytes"]),
        },
        "model_only": True,
        "measured": False,
    }


def compare_full_v20_v24(width=COMPARISON_TIER["width"],
                         height=COMPARISON_TIER["height"],
                         strip_rows=STRIP_ROWS) -> dict:
    if (width, height) not in ((37, 341), (512, 512)):
        raise ValueError(
            "full-frame/V20 comparison is defined for 37x341 and 512x512")
    entries = {
        "18": _baseline_entry("18", width, height, strip_rows),
        "20": _baseline_entry("20", width, height, strip_rows),
        "24": _baseline_entry("24", width, height, strip_rows),
    }
    p = width * height * 12
    deltas = {}
    for left, right in (("24", "20"), ("24", "18"), ("20", "18")):
        a = entries[left]
        b = entries[right]
        deltas[left + "_vs_" + right] = {
            "submissions_delta": a["submissions"] - b["submissions"],
            "fence_waits_delta": a["fence_waits"] - b["fence_waits"],
            "commands_delta": a["commands"] - b["commands"],
            "barriers_delta": a["barriers"] - b["barriers"],
            "copies_delta": a["copies"] - b["copies"],
            "upload_bytes_delta": (
                a["upload_bytes"] - b["upload_bytes"]),
            "readback_bytes_delta": (
                a["readback_bytes"] - b["readback_bytes"]),
            "total_transfer_bytes_delta": (
                a["total_transfer_bytes"] - b["total_transfer_bytes"]),
            "host_pack_calls_delta": (
                a["host_pack_calls"] - b["host_pack_calls"]),
            "host_pack_bytes_delta": (
                a["host_pack_bytes"] - b["host_pack_bytes"]),
            "host_unpack_calls_delta": (
                a["host_unpack_calls"] - b["host_unpack_calls"]),
            "host_unpack_bytes_delta": (
                a["host_unpack_bytes"] - b["host_unpack_bytes"]),
            "device_requested_bytes_delta": (
                a["device_requested_bytes"] - b["device_requested_bytes"]),
            "external_arrays_bytes_delta": (
                a["external_arrays_bytes"] - b["external_arrays_bytes"]),
            "total_device_plus_external_requested_bytes_delta": (
                a["total_device_plus_external_requested_bytes"] -
                b["total_device_plus_external_requested_bytes"]),
        }
    ratios = {
        "24_vs_20_total_transfer_ratio": (
            entries["20"]["total_transfer_bytes"] /
            entries["24"]["total_transfer_bytes"]),
        "24_vs_20_host_unpack_bytes_ratio": (
            entries["20"]["host_unpack_bytes"] /
            entries["24"]["host_unpack_bytes"]),
        "24_vs_20_host_unpack_calls_ratio": (
            entries["20"]["host_unpack_calls"] /
            entries["24"]["host_unpack_calls"]),
        "24_vs_20_submissions_ratio": (
            entries["20"]["submissions"] /
            entries["24"]["submissions"]),
        "24_vs_20_copies_ratio": (
            entries["20"]["copies"] / entries["24"]["copies"]),
        "24_vs_20_barriers_ratio": (
            entries["20"]["barriers"] / entries["24"]["barriers"]),
        "24_vs_20_host_unpack_bytes_ratio_vs_p": (
            entries["20"]["host_unpack_bytes"] /
            entries["24"]["host_unpack_bytes"]),
    }
    return {
        "schema": "iir24-compare-full-v20-v24-v1",
        "tier": {"width": width, "height": height,
                 "strip_rows": strip_rows},
        "mode": "exact",
        "versions": ["18", "20", "24"],
        "same_condition": True,
        "fairness_fields": {
            "width": width, "height": height, "strip_rows": strip_rows,
            "mode": "exact", "flags": FLAGS_REQUIRED,
            "active_mask": ACTIVE_MASK_REQUIRED, "fused_fma": True,
            "input_format": INPUT_FORMAT, "output_format": OUTPUT_FORMAT,
            "output_bytes": p,
        },
        "entries": entries,
        "deltas": deltas,
        "ratios": ratios,
        "separate_metrics": {
            "transfer": ["upload_bytes", "readback_bytes",
                         "total_transfer_bytes", "copies"],
            "unpack": ["host_pack_calls", "host_pack_bytes",
                       "host_unpack_calls", "host_unpack_bytes"],
            "sync": ["submissions", "fence_waits", "commands", "barriers"],
            "peak": ["device_requested_bytes", "external_arrays_bytes",
                     "total_device_plus_external_requested_bytes"],
            "correctness": "offline_coordinator_qa",
        },
        "single_variable": single_variable_isolations(
            width, height, strip_rows),
        "design_variables_changed_vs_v20": [
            "band_fused_horizontal_forward_backward_single_dispatch",
            "chunk_boundary_checkpoint_recompute_vertical_forward_backward",
            "combined_band_acc_and_staging_upload_blocks",
            "external_plane_removed_two_or_three_external_arrays",
        ],
        "candidate_policy": dict(CANDIDATE_POLICY),
        "model_only": True,
        "measured": False,
        "note": (
            "static requested-size model comparison; measured peaks, timings, "
            "full-process wall and correctness are separate coordinator/QA "
            "measurements"),
    }


def interface_list() -> dict:
    return {
        "schema": "iir24-interface-v1",
        "module": "iir24",
        "host": "iir24_vulkan.cpp",
        "shaders": ["iir24_horizontal.comp", "iir24_vertical.comp"],
        "spv": ["iir24_horizontal.spv", "iir24_vertical.spv"],
        "cli": (
            "iir24_vulkan <exact|reset-x|reset-y> --input <in.bin> "
            "--output <out.bin> [--spv-dir <dir>] --stats <stats.json> "
            "[--variant auto|device|host] [--repeat 1..8]"),
        "build": {
            "shader_compile": (
                "glslangValidator -V --target-env vulkan1.1 -o "
                "<spv-dir>/iir24_horizontal.spv iir24_horizontal.comp && "
                "glslangValidator -V --target-env vulkan1.1 -o "
                "<spv-dir>/iir24_vertical.spv iir24_vertical.comp"),
            "host_compile": (
                "g++ -std=c++20 -O2 -I <Vulkan-Headers/include> "
                "iir24_vulkan.cpp -o iir24_vulkan.exe"),
            "no_vulkan_import_library": True,
        },
        "modes": list(MODES),
        "variants": list(VARIANTS),
        "checkpoint_stores": list(CHECKPOINT_STORES),
        "default_variant": "auto",
        "stats_required": True,
        "stats_optional": False,
        "stats_nonempty": True,
        "stats_independent": True,
        "handshake": list(HANDSHAKE),
        "input_format": INPUT_FORMAT,
        "output_format": OUTPUT_FORMAT,
        "flags_required": FLAGS_REQUIRED,
        "capability_tiers": [dict(t) for t in TIERS],
        "primary": dict(PRIMARY),
        "comparison_tier": dict(COMPARISON_TIER),
        "budget_bytes": BUDGET_BYTES,
        "budget_safety_margin_bytes": BUDGET_SAFETY_MARGIN_BYTES,
        "requested_budget_limit_bytes": REQUESTED_BUDGET_LIMIT_BYTES,
        "cumulative_budget_scope": CUMULATIVE_BUDGET_SCOPE,
        "max_buffers": MAX_BUFFERS,
        "max_chunks": MAX_CHUNKS,
        "max_repeats": MAX_REPEATS,
        "external_arrays_formula": "2P (device store) or 2P + checkpoints (host store)",
        "external_full_frame_is_process_peak": False,
        "write_final_output_serialization_bytes_formula": "P",
        "write_final_output_serialization_excluded": True,
        "external_excludes": list(EXTERNAL_EXCLUDES),
        "external_scope_note": EXTERNAL_SCOPE_NOTE,
        "peak_reporting": (
            "cumulative device peak and external host arrays reported "
            "separately; sampled process peak is a separate coordinator "
            "measurement; cumulative actual allocations stay within the 4 MiB "
            "budget"),
        "mib_bytes": MIB_BYTES,
        "mb_bytes": MB_BYTES,
        "rate_unit": RATE_UNIT,
        "primary_plan": {
            "tile_x": 12, "tile_y": 85, "x_tiles": 4, "y_tiles": 5,
            "x_tail": 1, "y_tail": 1,
            "x_seams": [12, 24, 36],
            "y_seams": [85, 170, 255, 340],
        },
        "comparison_plan": {
            "tile_x": 105, "tile_y": 105, "x_tiles": 5, "y_tiles": 5,
            "x_tail": 92, "y_tail": 92,
            "x_seams": [105, 210, 315, 420],
            "y_seams": [105, 210, 315, 420],
        },
        "report_sections": [
            "transfer", "unpack", "sync", "drain", "full_process",
            "correctness", "candidate_policy", "timing_breakdown",
            "repeat_verification",
        ],
        "report_sections_separate": True,
        "correctness_verification_surface": "none",
        "correctness_reference_owner": "offline_coordinator_qa",
        "balanced_repeat_sequence": list(BALANCED_REPEAT_SEQUENCE),
        "normal_counterexamples_separate": True,
        "disconnected_negative_controls_separate": True,
        "single_variable_isolation": (
            "checkpoint_store device vs host with fixed chunk rows when "
            "device checkpoints fit (auto prefers device when it fits the "
            "cumulative 4 MiB budget)"),
        "full_frame_v20_v24_comparison": True,
        "same_process_fixed_workload_repeats": True,
        "timing_breakdown_separate": True,
        "guard_windows_ms": dict(GUARD_WINDOWS_MS),
        "original_screening_5pct_reported_separately": True,
        "candidate_policy": dict(CANDIDATE_POLICY),
        "api": [
            "tile_plan(width, height, strip_rows, variant)",
            "allocations(width, height, strip_rows, variant)",
            "transfer_model(width, height, strip_rows, variant)",
            "unpack_model(width, height, strip_rows, variant)",
            "sync_model(width, height, strip_rows, variant)",
            "logical_traffic(width, height, strip_rows, variant, mode)",
            "peak_model(width, height, strip_rows, variant)",
            "cost_model(width, height, strip_rows, variant, mode)",
            "model(width, height, strip_rows, variant, mode)",
            "reference_mode(mode, width, height)",
            "reference_seam_checks(exact, reset_x, reset_y, width, height)",
            "balanced_repeat_plan()",
            "balanced_repeat_checks(width, height)",
            "non_divisible_reference_checks(width, height)",
            "reference_equivalence()",
            "validate_measured_stats(stats, width, height, strip_rows)",
            "single_variable_isolations(width, height, strip_rows)",
            "common_chunking_counterexample(width, height, strip_rows)",
            "compare_full_v20_v24(width, height, strip_rows)",
            "timing_breakdown_model(plan)",
            "repeat_verification_plan()",
            "batch_plan()",
            "interface_list()",
        ],
        "coordinator_gate": "experiment_gate.py double-lock owns all dynamic runs",
        "static_synthetic_only": True,
        "dynamic_execution": False,
        "network": False,
        "device": False,
        "model_only": True,
        "measured": False,
    }


if __name__ == "__main__":
    print(json.dumps(model(), indent=2, sort_keys=True))
