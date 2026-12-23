#!/usr/bin/env python3
"""DIR-17 executable offline high-resolution budget and tiling prototype.

This is a pure offline explicit-buffer planning prototype: it never launches
subprocesses, Vulkan, GPU or network operations.  It computes full-frame
requested-allocation budgets and chunk/tile memory optimization plans while
honoring the original host protections (kMaxDim=4096, kMaxPixels=4194304,
input file 128 MiB, per-allocation and total requested 256 MiB, fused rows
167, shared 49152 B, 16-byte alignment).  It makes no spill, occupancy,
bandwidth or numerical GPU execution claim.  The DIR-17 GPU host guard only
allows single-axis width or height variation around 1024 in
{1023,1024,1025,1031} (7 tiers); high-resolution
dims outside that set are offline planning only and need a future explicit
host guard/release.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
for _path in (_VRAM, _HERE):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import iir11  # noqa: E402
import iir12  # noqa: E402
import iir17_gpu as g17  # noqa: E402


ORIGINAL_LIMITS = dict(g17.HIGHRES_LIMITS)
AXIS_VALUES = tuple(g17.AXIS_VALUES)
PREREGISTERED_TIERS = tuple(g17.PREREGISTERED_TIERS)
CANDIDATES = tuple(g17.HIGHRES_CANDIDATES)
DEFAULT_TARGET_BYTES = 64 * 1024 * 1024


def _align16(value: int) -> int:
    return (value + 15) // 16 * 16


def original_limits_payload() -> dict:
    return {
        "schema": "iir17-highres-budget-limits-v1",
        "original_limits": dict(ORIGINAL_LIMITS),
        "axis_values": list(AXIS_VALUES),
        "preregistered_tiers": [list(t) for t in PREREGISTERED_TIERS],
        "candidates": [list(t) for t in CANDIDATES],
        "host_guard": {
            "axis_values": list(AXIS_VALUES),
            "single_axis_only": True,
            "width_height_independent": False,
            "note": (
                "DIR-17 GPU host guard allows only single-axis 1023/1024/"
                "1025/1031 width or height variation around 1024 (7 tiers); "
                "high-resolution dims outside that set are offline planning "
                "only and require a future explicit host guard/release; "
                "guards are never bypassed"),
        },
        "protections": [
            "dimensions <= kMaxDim=4096",
            "pixels <= kMaxPixels=4194304",
            "wire input file <= 128 MiB",
            "each explicit allocation <= 256 MiB",
            "total explicit requested bytes <= 256 MiB",
            "fused strip_rows <= 167",
            "shared memory <= 49152 B",
            "staging/geometry offsets and chunk/tile plan buffers 16-byte "
            "aligned; original device requested sizes follow raw iir11/iir12 "
            "requested_bytes with host max(requested,16)",
            "all chunk/tile plans are offline_planning_only",
            "explicit errors on guard violation; no silent overflow",
        ],
        "no_spill_or_bandwidth_claim": True,
    }


def _limits_errors(width, height, limits=ORIGINAL_LIMITS):
    errors = []
    if (type(width) is not int or type(height) is not int
            or width <= 0 or height <= 0):
        return ["invalid_dimensions"], None
    pixels = width * height
    input_bytes = 136 + 24 * pixels
    if width > limits["max_dim"] or height > limits["max_dim"]:
        errors.append("dimension_exceeds_max_dim_%d" % limits["max_dim"])
    if pixels > limits["max_pixels"]:
        errors.append("pixels_exceed_max_pixels_%d" % limits["max_pixels"])
    if input_bytes > limits["max_input_file_bytes"]:
        errors.append("input_exceeds_%d_bytes"
                      % limits["max_input_file_bytes"])
    if pixels // width != height:
        errors.append("pixel_multiplication_overflow")
    return errors, {
        "width": width, "height": height, "pixels": pixels,
        "input_bytes": input_bytes,
        "overflow_check": "python_int_exact",
    }


def _host_guard_allowed(width, height) -> bool:
    return (width, height) in PREREGISTERED_TIERS


def _arm_spec(name):
    spec = next((s for s in g17.ARM_SPECS if s[0] == name), None)
    if spec is None:
        raise ValueError("unknown arm: %s" % name)
    return spec


def _validate_arms(arms):
    if arms is None:
        return list(g17.ORDER_FORWARD), []
    if not isinstance(arms, (list, tuple)) or len(arms) == 0:
        return [], ["invalid_or_empty_arms"]
    known = {spec[0] for spec in g17.ARM_SPECS}
    errors = []
    out = []
    seen = set()
    for pos, name in enumerate(arms):
        if type(name) is not str or name not in known:
            errors.append("invalid_arm_%d" % pos)
            continue
        if name in seen:
            errors.append("duplicate_arm_%s" % name)
            continue
        seen.add(name)
        out.append(name)
    return out, errors


def _validate_target(target_bytes, limits):
    if type(target_bytes) is not int or target_bytes <= 0:
        return "invalid_target_bytes"
    if target_bytes > limits["max_total_requested_bytes"]:
        return ("target_exceeds_original_max_total_%d"
                % limits["max_total_requested_bytes"])
    return None


def _arm_budget(width, height, name, limits=ORIGINAL_LIMITS):
    _, mode, strip_rows, storage = _arm_spec(name)
    errors = []
    if mode == "fused" and strip_rows > limits["max_fused_rows"]:
        errors.append("fused_rows_exceed_%d" % limits["max_fused_rows"])
    if strip_rows > height:
        errors.append("strip_rows_exceed_height")
    if errors:
        return {
            "arm": name, "mode": mode, "strip_rows": strip_rows,
            "storage": storage, "ok": False, "errors": errors,
            "no_spill_or_bandwidth_claim": True,
        }
    alloc = iir12.allocations(mode, width, height, strip_rows)
    shared_bytes = 64 * 4 * strip_rows if storage == "shared" else 0
    if shared_bytes > limits["max_compute_shared_memory_bytes"]:
        errors.append("shared_exceeds_%d"
                      % limits["max_compute_shared_memory_bytes"])
    entries = list(alloc["entries"])
    total = alloc["total_requested_bytes"]
    max_single = max((e["requested_bytes"] for e in entries), default=0)
    if any(e["requested_bytes"] > limits["max_allocation_bytes"]
           for e in entries):
        errors.append("allocation_exceeds_%d"
                      % limits["max_allocation_bytes"])
    if total > limits["max_total_requested_bytes"]:
        errors.append("total_exceeds_%d"
                      % limits["max_total_requested_bytes"])
    return {
        "arm": name,
        "mode": mode,
        "strip_rows": strip_rows,
        "storage": storage,
        "shared_bytes": shared_bytes,
        "entries": entries,
        "total_requested_bytes": total,
        "device_requested_bytes": alloc["device_requested_bytes"],
        "staging_requested_bytes": alloc["staging_requested_bytes"],
        "max_single_allocation_bytes": max_single,
        "within_original_limits": not errors,
        "errors": errors,
        "ok": not errors,
        "alignment_note": (
            "original requested device sizes follow iir11/iir12 raw "
            "requested_bytes; host create_buffer uses max(requested,16) and "
            "staging/geometry offsets use 16-byte alignment; chunk/tile "
            "plans explicitly align every buffer to 16 bytes"),
        "no_spill_or_bandwidth_claim": True,
    }


def full_frame_budget(width, height, arms=None,
                      limits=ORIGINAL_LIMITS) -> dict:
    errors, geometry = _limits_errors(width, height, limits)
    allowed = (_host_guard_allowed(width, height)
               if type(width) is int and type(height) is int else False)
    if errors:
        return {
            "ok": False,
            "errors": errors,
            "width": width,
            "height": height,
            "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "host_guard_note": (
                "DIR-17 GPU host guard allows only single-axis 1023/1024/"
                "1025/1031 width or height variation around 1024; guards are "
                "never bypassed"),
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    arm_names, arms_errors = _validate_arms(arms)
    if arms_errors:
        return {
            "ok": False,
            "errors": arms_errors,
            "width": width,
            "height": height,
            "pixels": geometry["pixels"],
            "input_bytes": geometry["input_bytes"],
            "host_guard_allowed": allowed,
            "offline_planning_only": not allowed,
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    arm_results = []
    for name in arm_names:
        try:
            arm_results.append(_arm_budget(width, height, name, limits))
        except ValueError as exc:
            arm_results.append({
                "arm": name, "ok": False, "errors": [str(exc)],
                "no_spill_or_bandwidth_claim": True,
            })
    arm_errors = []
    for item in arm_results:
        for err in item.get("errors", []):
            arm_errors.append("%s:%s" % (item.get("arm"), err))
    max_total = max((a.get("total_requested_bytes", 0)
                     for a in arm_results), default=0)
    max_single = max((a.get("max_single_allocation_bytes", 0)
                      for a in arm_results), default=0)
    return {
        "ok": not arm_errors,
        "errors": arm_errors,
        "width": width,
        "height": height,
        "pixels": geometry["pixels"],
        "input_bytes": geometry["input_bytes"],
        "host_guard_allowed": allowed,
        "offline_planning_only": not allowed,
        "host_guard_note": (
            "DIR-17 GPU host guard allows only single-axis 1023/1024/1025/"
            "1031 width or height variation around 1024; high-resolution "
            "dims outside that set are offline planning only and require "
            "future explicit host guard/release"),
        "arms": arm_results,
        "max_total_requested_bytes": max_total,
        "max_single_allocation_bytes": max_single,
        "original_limits": dict(limits),
        "protections": {
            "dimensions_ok": geometry["width"] <= limits["max_dim"]
            and geometry["height"] <= limits["max_dim"],
            "pixels_ok": geometry["pixels"] <= limits["max_pixels"],
            "input_ok": geometry["input_bytes"]
            <= limits["max_input_file_bytes"],
            "allocation_ok": max_single <= limits["max_allocation_bytes"],
            "total_ok": max_total <= limits["max_total_requested_bytes"],
            "alignment_bytes": limits["alignment_bytes"],
            "overflow_check": geometry["overflow_check"],
        },
        "no_spill_or_bandwidth_claim": True,
    }


def chunked_budget(width, height, arm="P167", tile_width=None,
                   tile_height=None, strip_rows=None, target_bytes=None,
                   limits=ORIGINAL_LIMITS) -> dict:
    errors, geometry = _limits_errors(width, height, limits)
    allowed = (_host_guard_allowed(width, height)
               if type(width) is int and type(height) is int else False)
    if errors:
        return {
            "ok": False,
            "errors": errors,
            "width": width,
            "height": height,
            "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "host_guard_note": (
                "DIR-17 GPU host guard allows only single-axis 1023/1024/"
                "1025/1031 width or height variation around 1024; guards are "
                "never bypassed"),
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    try:
        _, mode, arm_strip_rows, storage = _arm_spec(arm)
    except ValueError as exc:
        return {
            "ok": False, "errors": [str(exc)], "width": width,
            "height": height, "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "no_spill_or_bandwidth_claim": True,
        }
    if tile_width is None:
        tile_width = width
    if tile_height is None:
        tile_height = height
    if (type(tile_width) is not int or type(tile_height) is not int
            or tile_width <= 0 or tile_height <= 0
            or tile_width > width or tile_height > height):
        return {
            "ok": False, "errors": ["invalid_tile_dimensions"],
            "width": width, "height": height,
            "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    if strip_rows is None:
        strip_rows = min(tile_height, arm_strip_rows)
    if (type(strip_rows) is not int or strip_rows <= 0
            or strip_rows > tile_height
            or strip_rows > limits["max_fused_rows"]):
        return {
            "ok": False, "errors": ["invalid_strip_rows"],
            "width": width, "height": height,
            "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    if target_bytes is not None:
        target_error = _validate_target(target_bytes, limits)
        if target_error:
            return {
                "ok": False, "errors": [target_error], "width": width,
                "height": height, "target_bytes": target_bytes,
                "host_guard_allowed": allowed,
                "offline_planning_only": True,
                "original_limits": dict(limits),
                "no_spill_or_bandwidth_claim": True,
            }
    cols = (width + tile_width - 1) // tile_width
    rows = (height + tile_height - 1) // tile_height
    tile_count = cols * rows
    edge_w = width - (cols - 1) * tile_width
    edge_h = height - (rows - 1) * tile_height
    tile_pixels = tile_width * tile_height
    tile_input = _align16(tile_pixels * 3 * 4)
    tile_acc = tile_input
    tile_strip = _align16(strip_rows * tile_width * 3 * 4)
    tile_strips = (tile_height + strip_rows - 1) // strip_rows
    tile_state_count = (tile_strips - 1) * (tile_width * 3 * 6 * 4)
    tile_checkpoint = _align16(tile_state_count) if tile_state_count else 0
    tile_bottom = _align16(tile_width * 3 * 4)
    tile_carry_slot = _align16(tile_width * 3 * 6 * 4)
    carry_state = 0
    if tile_height < height:
        carry_state += _align16(width * 3 * 6 * 4)
    if tile_width < width:
        carry_state += _align16(height * 3 * 6 * 4)
    entries = [
        {"purpose": "coeffs", "requested_bytes": 96, "kind": "device"},
        {"purpose": "tile_input", "requested_bytes": tile_input,
         "kind": "device"},
        {"purpose": "tile_accumulator", "requested_bytes": tile_acc,
         "kind": "device"},
        {"purpose": "tile_strip", "requested_bytes": tile_strip,
         "kind": "device"},
    ]
    if tile_checkpoint:
        entries.append({
            "purpose": "tile_checkpoints",
            "requested_bytes": tile_checkpoint, "kind": "device"})
    entries += [
        {"purpose": "tile_bottom", "requested_bytes": tile_bottom,
         "kind": "device"},
        {"purpose": "tile_carry_slot",
         "requested_bytes": tile_carry_slot, "kind": "device"},
    ]
    if carry_state:
        entries.append({
            "purpose": "carry_state", "requested_bytes": carry_state,
            "kind": "device"})
    entries += [
        {"purpose": "staging_upload",
         "requested_bytes": _align16(96 + 2 * tile_input),
         "kind": "staging"},
        {"purpose": "staging_readback", "requested_bytes": tile_input,
         "kind": "staging"},
    ]
    total = sum(e["requested_bytes"] for e in entries)
    device = sum(e["requested_bytes"] for e in entries
                 if e["kind"] == "device")
    staging = sum(e["requested_bytes"] for e in entries
                  if e["kind"] == "staging")
    max_single = max(e["requested_bytes"] for e in entries)
    compiled_shared_bytes = (
        64 * 4 * arm_strip_rows if storage == "shared" else 0)
    hypothetical_tiled_shared_bytes = (
        64 * 4 * strip_rows if storage == "shared" else 0)
    alignment_ok = all(e["requested_bytes"] % limits["alignment_bytes"] == 0
                       for e in entries)
    original_errors = []
    if not alignment_ok:
        original_errors.append("allocation_not_16_aligned")
    if any(e["requested_bytes"] > limits["max_allocation_bytes"]
           for e in entries):
        original_errors.append("allocation_exceeds_%d"
                               % limits["max_allocation_bytes"])
    if total > limits["max_total_requested_bytes"]:
        original_errors.append("total_exceeds_%d"
                               % limits["max_total_requested_bytes"])
    shared_limit = limits["max_compute_shared_memory_bytes"]
    if compiled_shared_bytes > shared_limit:
        original_errors.append("compiled_shared_exceeds_%d" % shared_limit)
    if hypothetical_tiled_shared_bytes > shared_limit:
        original_errors.append("tiled_shared_exceeds_%d" % shared_limit)
    if mode == "fused" and strip_rows > limits["max_fused_rows"]:
        original_errors.append("fused_rows_exceed_%d"
                               % limits["max_fused_rows"])
    errors.extend(original_errors)
    within_target = True
    target_errors = []
    if target_bytes is not None:
        within_target = (total <= target_bytes
                         and max_single <= target_bytes)
        if total > target_bytes:
            target_errors.append("tile_total_exceeds_target_%d"
                                 % target_bytes)
        if max_single > target_bytes:
            target_errors.append("tile_allocation_exceeds_target_%d"
                                 % target_bytes)
        errors.extend(target_errors)
    full = full_frame_budget(width, height, arms=[arm], limits=limits)
    full_arm = full.get("arms", [{}])[0] if full.get("arms") else {}
    full_total = full_arm.get("total_requested_bytes", 0)
    full_max = full_arm.get("max_single_allocation_bytes", 0)
    return {
        "ok": not errors,
        "errors": errors,
        "width": width,
        "height": height,
        "pixels": geometry["pixels"],
        "input_bytes": geometry["input_bytes"],
        "arm": arm,
        "mode": mode,
        "storage": storage,
        "strip_rows": strip_rows,
        "shared_bytes": compiled_shared_bytes,
        "compiled_shared_bytes": compiled_shared_bytes,
        "compiled_arm_strip_rows": arm_strip_rows,
        "hypothetical_tiled_shared_bytes": hypothetical_tiled_shared_bytes,
        "hypothetical_tiled_strip_rows": strip_rows,
        "shared_bytes_note": (
            "compiled arm shared bytes and hypothetical tiled shared bytes "
            "are separate; tile plan is offline only"),
        "tile_width": tile_width,
        "tile_height": tile_height,
        "grid_cols": cols,
        "grid_rows": rows,
        "tile_count": tile_count,
        "edge_tile_width": edge_w,
        "edge_tile_height": edge_h,
        "seam_columns": cols - 1,
        "seam_rows": rows - 1,
        "entries": entries,
        "total_requested_bytes": total,
        "device_requested_bytes": device,
        "staging_requested_bytes": staging,
        "max_single_allocation_bytes": max_single,
        "carry_state_bytes": carry_state,
        "target_bytes": target_bytes,
        "within_target": within_target,
        "within_original_limits": not original_errors,
        "full_frame_total_requested_bytes": full_total,
        "full_frame_max_single_allocation_bytes": full_max,
        "full_frame_comparison": {
            "arm": arm,
            "full_frame_total_requested_bytes": full_total,
            "full_frame_max_single_allocation_bytes": full_max,
            "savings_vs_full_frame_total_bytes": full_total - total,
            "max_single_reduction_bytes": full_max - max_single,
        },
        "protections": {
            "original_limits": dict(limits),
            "alignment_bytes": limits["alignment_bytes"],
            "alignment_ok": alignment_ok,
            "max_dim_ok": width <= limits["max_dim"]
            and height <= limits["max_dim"],
            "max_pixels_ok": geometry["pixels"] <= limits["max_pixels"],
            "input_ok": geometry["input_bytes"]
            <= limits["max_input_file_bytes"],
            "allocation_ok": max_single <= limits["max_allocation_bytes"],
            "total_ok": total <= limits["max_total_requested_bytes"],
            "fused_rows_ok": (mode != "fused"
                              or strip_rows <= limits["max_fused_rows"]),
            "shared_ok": (compiled_shared_bytes <= shared_limit
                          and hypothetical_tiled_shared_bytes <= shared_limit),
            "overflow_check": geometry["overflow_check"],
        },
        "host_guard_allowed": allowed,
        "offline_planning_only": True,
        "host_guard_note": (
            "DIR-17 GPU host guard allows only single-axis 1023/1024/1025/"
            "1031 width or height variation around 1024; high-resolution "
            "dims outside that set are offline planning only and require "
            "future explicit host guard/release"),
        "exactness_note": (
            "offline explicit-buffer budget/tile plan only; chunking requires "
            "state-carry/halo handling across tile boundaries; no numerical "
            "or GPU execution claim"),
        "spill_or_occupancy_inference": "none",
        "no_spill_or_bandwidth_claim": True,
    }


def _candidate_tile_sizes(width, height):
    ws = {width}
    hs = {height}
    for c in (2, 4, 8, 16, 32, 64):
        ws.add(max(1, (width + c - 1) // c))
        hs.add(max(1, (height + c - 1) // c))
    for v in (64, 128, 167, 256, 512, 1024):
        ws.add(min(width, v))
        hs.add(min(height, v))
    return sorted(ws), sorted(hs)


def optimize_chunked_budget(width, height, arm="P167",
                            target_bytes=DEFAULT_TARGET_BYTES,
                            limits=ORIGINAL_LIMITS) -> dict:
    errors, geometry = _limits_errors(width, height, limits)
    allowed = (_host_guard_allowed(width, height)
               if type(width) is int and type(height) is int else False)
    if errors:
        return {
            "ok": False, "errors": errors, "width": width,
            "height": height, "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    _, arm_errors = _validate_arms([arm])
    if arm_errors:
        return {
            "ok": False, "errors": arm_errors, "width": width,
            "height": height, "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    target_error = _validate_target(target_bytes, limits)
    if target_error:
        return {
            "ok": False, "errors": [target_error],
            "width": width, "height": height,
            "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    ws, hs = _candidate_tile_sizes(width, height)
    candidates = 0
    feasible = 0
    best = None
    best_key = None
    for tw in ws:
        for th in hs:
            candidates += 1
            plan = chunked_budget(
                width, height, arm=arm, tile_width=tw, tile_height=th,
                target_bytes=target_bytes, limits=limits)
            if not (plan.get("ok") and plan.get("within_target")
                    and plan.get("within_original_limits")):
                continue
            feasible += 1
            key = (
                plan["total_requested_bytes"] * plan["tile_count"],
                plan["total_requested_bytes"],
                plan["tile_count"],
                -(tw * th),
                tw,
                th,
            )
            if best_key is None or key < best_key:
                best_key = key
                best = plan
    if best is None:
        return {
            "ok": False,
            "errors": ["no_feasible_tile_plan_within_target"],
            "width": width,
            "height": height,
            "arm": arm,
            "target_bytes": target_bytes,
            "candidates_evaluated": candidates,
            "feasible_candidates": 0,
            "host_guard_allowed": allowed,
            "offline_planning_only": True,
            "original_limits": dict(limits),
            "no_spill_or_bandwidth_claim": True,
        }
    full = full_frame_budget(width, height, arms=[arm], limits=limits)
    full_arm = full.get("arms", [{}])[0] if full.get("arms") else {}
    full_total = full_arm.get("total_requested_bytes", 0)
    full_max = full_arm.get("max_single_allocation_bytes", 0)
    result = dict(best)
    result["full_frame_total_requested_bytes"] = full_total
    result["full_frame_max_single_allocation_bytes"] = full_max
    result["total_all_tiles_requested_bytes"] = (
        best["total_requested_bytes"] * best["tile_count"])
    result["optimization"] = {
        "target_bytes": target_bytes,
        "candidates_evaluated": candidates,
        "feasible_candidates": feasible,
        "objective": "minimize per-tile total * tile_count, then per-tile "
                     "total, tile count, maximize tile area",
        "chosen_tile_width": best["tile_width"],
        "chosen_tile_height": best["tile_height"],
        "chosen_tile_count": best["tile_count"],
        "per_tile_total_requested_bytes": best["total_requested_bytes"],
        "per_tile_max_single_allocation_bytes": (
            best["max_single_allocation_bytes"]),
        "total_all_tiles_requested_bytes": (
            best["total_requested_bytes"] * best["tile_count"]),
        "full_frame_total_requested_bytes": full_total,
        "full_frame_max_single_allocation_bytes": full_max,
        "savings_vs_full_frame_total_bytes": full_total
        - best["total_requested_bytes"],
        "max_single_reduction_bytes": full_max
        - best["max_single_allocation_bytes"],
        "host_guard_allowed": allowed,
        "offline_planning_only": True,
        "no_spill_or_bandwidth_claim": True,
    }
    return result


def highres_matrix(target_bytes=DEFAULT_TARGET_BYTES,
                   limits=ORIGINAL_LIMITS) -> dict:
    target_error = _validate_target(target_bytes, limits)
    if target_error:
        return {
            "ok": False,
            "errors": [target_error],
            "schema": "iir17-highres-budget-matrix-v1",
            "target_bytes": target_bytes,
            "original_limits": dict(limits),
            "entries": [],
            "spill_or_occupancy_inference": "none",
            "no_spill_or_bandwidth_claim": True,
        }
    entries = []
    for width, height in CANDIDATES:
        full = full_frame_budget(width, height, limits=limits)
        if not full.get("ok"):
            entries.append({
                "width": width,
                "height": height,
                "status": "rejected_by_original_guards",
                "errors": full.get("errors", []),
                "host_guard_allowed": full.get("host_guard_allowed"),
                "offline_planning_only": True,
                "no_spill_or_bandwidth_claim": True,
            })
            continue
        opt = optimize_chunked_budget(
            width, height, arm="P167", target_bytes=target_bytes,
            limits=limits)
        entries.append({
            "width": width,
            "height": height,
            "status": "planned" if opt.get("ok") else "no_feasible_tile_plan",
            "host_guard_allowed": full.get("host_guard_allowed"),
            "offline_planning_only": True,
            "full_frame": {
                "ok": full.get("ok"),
                "max_total_requested_bytes": full.get(
                    "max_total_requested_bytes"),
                "max_single_allocation_bytes": full.get(
                    "max_single_allocation_bytes"),
                "arms": [
                    {
                        "arm": a.get("arm"),
                        "total_requested_bytes": a.get(
                            "total_requested_bytes"),
                        "max_single_allocation_bytes": a.get(
                            "max_single_allocation_bytes"),
                        "within_original_limits": a.get(
                            "within_original_limits"),
                    }
                    for a in full.get("arms", [])
                ],
            },
            "tile_optimization": {
                "ok": opt.get("ok"),
                "errors": opt.get("errors", []),
                "target_bytes": target_bytes,
                "tile_width": opt.get("tile_width"),
                "tile_height": opt.get("tile_height"),
                "strip_rows": opt.get("strip_rows"),
                "tile_count": opt.get("tile_count"),
                "per_tile_total_requested_bytes": opt.get(
                    "total_requested_bytes"),
                "per_tile_max_single_allocation_bytes": opt.get(
                    "max_single_allocation_bytes"),
                "total_all_tiles_requested_bytes": (
                    opt.get("optimization", {}).get(
                        "total_all_tiles_requested_bytes")),
                "candidates_evaluated": opt.get(
                    "optimization", {}).get("candidates_evaluated"),
                "feasible_candidates": opt.get(
                    "optimization", {}).get("feasible_candidates"),
                "full_frame_total_requested_bytes": opt.get(
                    "optimization", {}).get(
                        "full_frame_total_requested_bytes"),
                "savings_vs_full_frame_total_bytes": opt.get(
                    "optimization", {}).get(
                        "savings_vs_full_frame_total_bytes"),
                "host_guard_allowed": opt.get("host_guard_allowed"),
                "offline_planning_only": True,
                "no_spill_or_bandwidth_claim": True,
            },
            "no_spill_or_bandwidth_claim": True,
        })
    return {
        "ok": True,
        "schema": "iir17-highres-budget-matrix-v1",
        "target_bytes": target_bytes,
        "original_limits": dict(limits),
        "entries": entries,
        "offline_planning_only": True,
        "host_guard_note": (
            "DIR-17 GPU host guard allows only single-axis 1023/1024/1025/"
            "1031 width or height variation around 1024; entries with "
            "host_guard_allowed=false are offline planning only and require "
            "future explicit host guard/release; guards are never bypassed"),
        "spill_or_occupancy_inference": "none",
        "no_spill_or_bandwidth_claim": True,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("limits")
    p_full = sub.add_parser("full")
    p_full.add_argument("--width", type=int, required=True)
    p_full.add_argument("--height", type=int, required=True)
    p_full.add_argument("--arms", default=None)
    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--width", type=int, required=True)
    p_plan.add_argument("--height", type=int, required=True)
    p_plan.add_argument("--arm", default="P167")
    p_plan.add_argument("--tile-width", type=int, default=None)
    p_plan.add_argument("--tile-height", type=int, default=None)
    p_plan.add_argument("--strip-rows", type=int, default=None)
    p_plan.add_argument("--target-mib", type=int, default=64)
    p_opt = sub.add_parser("optimize")
    p_opt.add_argument("--width", type=int, required=True)
    p_opt.add_argument("--height", type=int, required=True)
    p_opt.add_argument("--arm", default="P167")
    p_opt.add_argument("--target-mib", type=int, default=64)
    p_matrix = sub.add_parser("matrix")
    p_matrix.add_argument("--target-mib", type=int, default=64)
    args = parser.parse_args(argv)
    if args.command == "limits":
        print(json.dumps(original_limits_payload(), indent=2,
                         sort_keys=True))
        return 0
    if args.command == "full":
        arms = (None if args.arms is None
                else [a.strip() for a in args.arms.split(",") if a.strip()])
        result = full_frame_budget(args.width, args.height, arms=arms)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result.get("ok") else 1
    if args.command == "plan":
        target = (args.target_mib * 1024 * 1024
                  if args.target_mib is not None else None)
        result = chunked_budget(
            args.width, args.height, arm=args.arm,
            tile_width=args.tile_width, tile_height=args.tile_height,
            strip_rows=args.strip_rows, target_bytes=target)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result.get("ok") else 1
    if args.command == "optimize":
        result = optimize_chunked_budget(
            args.width, args.height, arm=args.arm,
            target_bytes=args.target_mib * 1024 * 1024)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result.get("ok") else 1
    if args.command == "matrix":
        result = highres_matrix(
            target_bytes=args.target_mib * 1024 * 1024)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
