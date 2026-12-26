#!/usr/bin/env python3
"""DIR-16 offline preparation and analysis helpers (tree 9facbd7).

Scope: pre-registered tiers 1024x1024 -> 2048x2048 -> 1031x1031
(supplementary non-divisible tier), reusing the DIR-15 qualified 512x512.
Reuses the iir15 minimal host derivation and iir15/iir15_ref.cpp gen/ref
without copying big files.  Offline only: no subprocess, no bare GPU
run/build/verify CLI and no device entry.  The coordinator compiles/runs
everything under experiment_gate.py with the original double locks and
per-tier D16-* release, outputs adjacent dir-16.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median
import sys


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
_I15 = _VRAM / "iir15"
for _path in (_VRAM, _I15):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import iir11  # noqa: E402
import iir12  # noqa: E402
import iir13  # noqa: E402
import iir15_gpu as g15  # noqa: E402


TREE = "9facbd7"
INTERFACE_SCHEMA = "iir16-interface-v1"
COMPATIBLE_SCHEMA = "iir15-interface-v1"
TOOL_NAME = "iir16/iir16_gpu.py"
REF_SOURCE = "iir15/iir15_ref.cpp"
REF_ORIGIN = "iir15/iir15_ref.cpp"
REF_REUSE = (
    "compile reused iir15/iir15_ref.cpp as <OUT>/bin/iir16_ref.exe; "
    "gen/ref compatible; no iir16_ref copy; no C++ compare (strict Python "
    "streaming_compare compatible)")
HOST_SOURCE = "host/iir16_vulkan.cpp"
HOST_ORIGIN = "iir12/iir12_vulkan.cpp"
CAPS_SOURCE = "iir14/iir14_caps.cpp"
DOCS = "iir16/README.md"
TEST_FILE = "iir16/test_iir16.py"

QUALIFIED_REUSE_SIZE = 512
PREREGISTERED_TIER_ORDER = (1024, 2048, 1031)
RUN_SIZES = PREREGISTERED_TIER_ORDER
ALL_SIZES = (512, 1024, 2048, 1031)
SIZES = ALL_SIZES
SEED = g15.SEED
PATTERN = g15.PATTERN
CHANNELS = g15.CHANNELS
WIRE_HEADER_BYTES = g15.WIRE_HEADER_BYTES
WIRE_FORMAT = g15.WIRE_FORMAT
OUTPUT_FORMAT = g15.OUTPUT_FORMAT
ORDER_FORWARD = g15.ORDER_FORWARD
ORDER_REVERSE = g15.ORDER_REVERSE
PAIRS = g15.PAIRS
REUSED_SHADERS = g15.REUSED_SHADERS
SPV_NAMES = g15.SPV_NAMES
HOST_LIMITS = dict(g15.HOST_LIMITS)
RECORD_ORDERS = g15.RECORD_ORDERS
RECORDS_PER_SIZE = g15.RECORDS_PER_SIZE
FENCE_FIELD_MEANINGS = g15.FENCE_FIELD_MEANINGS

wire_header_bytes = g15.wire_header_bytes
wire_header_metadata = g15.wire_header_metadata
streaming_compare = g15.streaming_compare
compare_files = g15.streaming_compare
compare = g15.streaming_compare
endpoint_tail_seam_report_files = g15.endpoint_tail_seam_report_files
file_sha256 = g15.file_sha256
sha256_bytes = g15.sha256_bytes
_is_finite_number = g15._is_finite_number
_get_record_peak = g15._get_record_peak
_get_record_host_peaks = g15._get_record_host_peaks
_record_timing = g15._record_timing
_validate_arm_caps = g15._validate_arm_caps

HOST_ONLY_LIMIT_CHANGE = (
    "kMaxPixels=4194304ULL and width==height in {512,1024,2048,1031}; "
    "IIR10IN1 wire, DIR10_READY/G/DIR10_DRAINED/X handshake, shader "
    "loading, barriers and stats unchanged")
HOST_DERIVATION = (
    "prepare reuses iir15_gpu.derive_host_source (strict anchors on "
    "iir12/iir12_vulkan.cpp) then strict-anchors the square guard to allow "
    "512/1024/2048/1031; no full old-host copy is kept in iir16/")

_I15_GUARD = (
    "    if (in.width != in.height ||\n"
    "        (in.width != 512u && in.width != 1024u && in.width != 2048u)) {\n"
    "        throw std::runtime_error(\"DIR-15 only supports 512/1024/2048 "
    "squares\");\n"
    "    }\n")
_I16_GUARD = (
    "    if (in.width != in.height ||\n"
    "        (in.width != 512u && in.width != 1024u && in.width != 2048u && "
    "in.width != 1031u)) {\n"
    "        throw std::runtime_error(\"DIR-16 only supports "
    "512/1024/2048/1031 squares\");\n"
    "    }\n")

REUSED_QUALIFIED_512 = {
    "width": 512,
    "height": 512,
    "size": "512x512",
    "qualified": True,
    "reuse_only": True,
    "rerun": False,
    "source": "DIR-15 qualified vk512-2",
    "evidence": "dir15.json",
    "batch": "vk512-2",
    "state": "passed",
    "done": 12,
    "hosts": 12,
    "arms": list(ORDER_FORWARD),
    "orders": ["forward", "reverse"],
    "note": "512x512 qualified in DIR-15 (12/12 exact); reused as "
            "prerequisite; not rerun in DIR-16",
}

REUSED_QUALIFICATION = {
    "tree": "98a1dab",
    "evidence": "dir14.json",
    "readme": "iir14/README.md",
    "small_width": 37,
    "small_height": 341,
    "small_arms": ["S128", "P128", "H128", "P167", "H64", "H96"],
    "note": "DIR-14 37x341 small-image qualification is prerequisite; "
            "DIR-15 qualified 512x512 (vk512-2 in dir15.json, 12/12 exact) "
            "is reused without rerun; DIR-16 executes 1024x1024 -> "
            "2048x2048 -> 1031x1031 in order",
    "qualified_512": dict(REUSED_QUALIFIED_512),
}

CARD_HEADROOM_FIELD_MEANINGS = {
    "dedicated_peak_mib": (
        "process dedicated sample peak MiB from capture sample.peak"),
    "dedicated_peak_bytes": "dedicated_peak_mib * 1024 * 1024",
    "shared_mib": (
        "process shared GPU memory sample peak MiB from capture "
        "sample.shared; distinct from per-workgroup shared memory"),
    "shared_bytes": "shared_mib * 1024 * 1024",
    "shared_plus_dedicated_mib": "shared_mib + dedicated_peak_mib",
    "full_card_headroom_mib": (
        "full-card headroom = capture sample.free MiB only; the minimum "
        "across records is the full-card headroom value"),
    "full_card_headroom_bytes": "full_card_headroom_mib * 1024 * 1024",
    "full_card_free_mib": "alias of full_card_headroom_mib (sample.free)",
    "full_card_free_bytes": "full_card_free_mib * 1024 * 1024",
    "heap_size_bytes": (
        "sum of device-local heap size_bytes (full-card heap capacity "
        "reported by Vulkan); heap snapshot only, not full-card headroom"),
    "heap_budget_bytes": (
        "sum of device-local heap_budget_bytes (VK_EXT_memory_budget); "
        "heap snapshot only, not full-card headroom"),
    "heap_usage_snapshot_bytes": (
        "sum of device-local heap_usage_bytes snapshot after queue "
        "drain/readback; not a peak; heap snapshot only"),
    "heap_usage_is_peak": (
        "capture stats heap_usage_is_peak flag (expected false: snapshot)"),
    "snapshot_budget_minus_usage_bytes": (
        "heap_budget_bytes - heap_usage_snapshot_bytes; heap snapshot "
        "occupancy only, never full-card headroom or promotion"),
    "snapshot_size_minus_usage_bytes": (
        "heap_size_bytes - heap_usage_snapshot_bytes; heap snapshot "
        "occupancy only, never full-card headroom or promotion"),
    "working_mib": "optional sample.working process working set snapshot MiB",
    "preflight_free_mib": (
        "optional sample.preflightFree preflight full-card free MiB"),
    "no_spill_or_bandwidth_claim": (
        "no register spill, occupancy, overflow or DRAM bandwidth inference"),
}

MEMORY_SAMPLE_FIELD_MEANINGS = {
    "dedicated_peak_mib": (
        "sample.peak: process dedicated GPU memory sample peak (MiB)"),
    "dedicated_peak_bytes": "dedicated_peak_mib * 1024 * 1024",
    "shared_mib": (
        "sample.shared: process shared GPU memory sample peak (MiB); "
        "distinct from per-workgroup shared memory"),
    "shared_bytes": "shared_mib * 1024 * 1024",
    "full_card_free_mib": (
        "sample.free: full-card free GPU memory snapshot (MiB) at sample "
        "time"),
    "full_card_free_bytes": "full_card_free_mib * 1024 * 1024",
    "full_card_headroom_mib": (
        "full-card headroom = sample.free MiB only; minimum across records"),
    "full_card_headroom_bytes": "full_card_headroom_mib * 1024 * 1024",
    "shared_plus_dedicated_mib": "shared_mib + dedicated_peak_mib",
    "working_mib": "optional sample.working process working set snapshot MiB",
    "preflight_free_mib": (
        "optional sample.preflightFree preflight full-card free MiB"),
    "no_spill_or_bandwidth_claim": (
        "no register spill, occupancy, overflow or DRAM bandwidth inference"),
}


def derive_host_source(source_text: str) -> str:
    """Reuse iir15 strict derivation, then strict-anchor the 1031 guard."""
    derived = g15.derive_host_source(source_text)
    if derived.count(_I15_GUARD) != 1:
        raise ValueError("strict iir15 square guard not found exactly once")
    derived = derived.replace(_I15_GUARD, _I16_GUARD, 1)
    if derived.count(_I16_GUARD) != 1:
        raise ValueError("derived iir16 square guard count mismatch")
    if derived.count("constexpr uint64_t kMaxPixels = 4194304ULL;") != 1:
        raise ValueError("derived kMaxPixels anchor count mismatch")
    if "1000000ULL" in derived:
        raise ValueError("old kMaxPixels anchor still present")
    if "DIR-15 only supports 512/1024/2048 squares" in derived:
        raise ValueError("old DIR-15 square guard still present")
    return derived


def _supplement_1031() -> dict:
    out = {}
    for strip_rows in (96, 128, 167):
        geom = iir11._geometry(1031, 1031, strip_rows)
        out[str(strip_rows)] = {
            "strip_rows": strip_rows,
            "strip_count": geom["strip_count"],
            "tail_rows": geom["last_strip_rows"],
            "tail_nonempty": geom["last_strip_rows"] < strip_rows,
        }
    lines = 3 * 1031
    workgroups = (lines + 63) // 64
    launched = workgroups * 64
    return {
        "size": "1031x1031",
        "width": 1031,
        "height": 1031,
        "strip_rows": [96, 128, 167],
        "strips_and_tails": out,
        "lines": lines,
        "lines_mod_64": lines % 64,
        "workgroups_b23": workgroups,
        "launched_invocations": launched,
        "idle_launched_invocations": launched - lines,
        "note": "1031x1031 supplementary tier: 1031 is not divisible by "
                "96/128/167 and 3*1031=3093 is not divisible by 64; "
                "non-empty tails and idle launched lanes are checked",
    }


def preregistration_payload() -> dict:
    return {
        "schema": "iir16-preregistration-v1",
        "tree": TREE,
        "tier_order": list(PREREGISTERED_TIER_ORDER),
        "tier_labels": {str(w): "%dx%d" % (w, w)
                        for w in PREREGISTERED_TIER_ORDER},
        "per_tier_processes": 12,
        "per_tier_arms": list(ORDER_FORWARD),
        "per_tier_orders": ["forward", "reverse"],
        "qualified_reuse_512": dict(REUSED_QUALIFIED_512),
        "tier_prerequisites": {
            "1024": "qualified 512x512 reuse (no 512 rerun)",
            "2048": "1024x1024 complete 12-process pass + independent "
                    "review promotion",
            "1031": "2048x2048 complete 12-process pass + independent "
                    "review promotion",
        },
        "promotion_rule": "coordinator drives tier order 1024x1024 -> "
                          "2048x2048 -> 1031x1031 and independent review "
                          "enforces promotion after each complete 12-process "
                          "tier; this tool records preregistration metadata "
                          "and recomputes by key only, does not perform or "
                          "enforce promotion; no skip/mix/backfill/partial "
                          "promotion",
        "order_enforcement": "coordinator driver and independent review; "
                             "tool recomputes by key only",
        "tool_promotion_role": "none",
        "stop_on_first_error": True,
        "no_mixing_or_backfill": True,
        "independent_review_required": True,
        "supplementary_non_divisible": {"1031": _supplement_1031()},
        "execution_owner": "coordinator experiment_gate/capture_vk10 "
                           "original double locks; D16-* per-tier "
                           "independent release; tool static only",
        "static_only_tool": True,
    }


def arm_definition(name, width, height) -> dict:
    if (type(width) is not int or type(height) is not int
            or width != height or width not in ALL_SIZES):
        raise ValueError(
            "arm_definition only supports 512/1024/2048/1031 squares")
    spec = next((s for s in g15._ARM_SPECS if s[0] == name), None)
    if spec is None:
        raise ValueError("unknown arm: %s" % name)
    _, mode, strip_rows, storage = spec
    if mode == "fused":
        iir12._validate_fused_strip_rows(strip_rows, height)
    geom = iir11._geometry(width, height, strip_rows)
    sched = iir12.schedule_model(mode, width, height, strip_rows)
    alloc = iir12.allocations(mode, width, height, strip_rows)
    lines = geom["lines"]
    workgroups_b23 = (lines + 63) // 64
    launched = workgroups_b23 * 64
    idle = launched - lines
    horizontal_strip_groups = (3 * strip_rows + 63) // 64
    horizontal_full_groups = (3 * height + 63) // 64
    vertical_groups = (3 * width + 63) // 64
    max_dispatch_groups_x = max(
        horizontal_strip_groups, horizontal_full_groups, vertical_groups)
    shared_bytes = 64 * 4 * strip_rows if storage == "shared" else 0
    shared_limit = HOST_LIMITS["max_compute_shared_memory_bytes"]
    shared_headroom = shared_limit - shared_bytes
    strips = geom["strip_count"]
    tail_start_y = (strips - 1) * strip_rows
    tail_rows = height - tail_start_y
    horizontal_tail_lanes = 3 * tail_rows
    horizontal_tail_groups = (horizontal_tail_lanes + 63) // 64
    horizontal_tail_idle = (
        horizontal_tail_groups * 64 - horizontal_tail_lanes)
    row_words = width * CHANNELS
    col_words = height * CHANNELS
    seam_boundaries = [i * strip_rows for i in range(1, strips)]
    input_bytes = WIRE_HEADER_BYTES + 24 * width * height
    output_bytes = geom["p_bytes"]
    limits_ok = (
        width <= HOST_LIMITS["max_dim"]
        and height <= HOST_LIMITS["max_dim"]
        and width * height <= HOST_LIMITS["max_pixels"]
        and input_bytes <= HOST_LIMITS["max_input_file_bytes"]
        and alloc["total_requested_bytes"]
            <= HOST_LIMITS["max_total_requested_bytes"]
        and all(e["requested_bytes"] <= HOST_LIMITS["max_allocation_bytes"]
                for e in alloc["entries"])
        and (mode != "fused"
             or strip_rows <= HOST_LIMITS["max_fused_rows"])
        and shared_bytes <= shared_limit
        and shared_headroom >= 0)
    return {
        "name": name,
        "width": width,
        "height": height,
        "mode": mode,
        "strip_rows": strip_rows,
        "storage": storage,
        "required": True,
        "qualified_reuse": width == QUALIFIED_REUSE_SIZE,
        "tier_index": (
            PREREGISTERED_TIER_ORDER.index(width) + 1
            if width in PREREGISTERED_TIER_ORDER else None),
        "execution_required": width in RUN_SIZES,
        "strip_count": strips,
        "tail": tail_rows,
        "lines": lines,
        "commands": sched["commands"],
        "barriers": sched["barriers"],
        "submissions": sched["submissions"],
        "output_count": geom["n_values"],
        "output_bytes": output_bytes,
        "shared_bytes": shared_bytes,
        "requested": {
            entry["purpose"]: entry["requested_bytes"]
            for entry in alloc["entries"]},
        "required_shared_bytes": shared_bytes,
        "shared_bytes_per_workgroup": shared_bytes,
        "shared_limit_bytes": shared_limit,
        "shared_headroom_bytes": shared_headroom,
        "shared_headroom_ok": shared_headroom >= 0,
        "dispatches_per_strip": 5 if mode == "stream" else 4,
        "workgroup_size": 64,
        "dispatch_groups": {
            "horizontal_strip_max": horizontal_strip_groups,
            "horizontal_tail": horizontal_tail_groups,
            "horizontal_full": horizontal_full_groups,
            "vertical": vertical_groups,
            "max_x": max_dispatch_groups_x,
        },
        "max_dispatch_groups_x": max_dispatch_groups_x,
        "horizontal_tail_lanes": horizontal_tail_lanes,
        "horizontal_tail_groups": horizontal_tail_groups,
        "horizontal_tail_idle_invocations": horizontal_tail_idle,
        "idle_launched_invocations_horizontal_tail": horizontal_tail_idle,
        "workgroups_per_b23": workgroups_b23,
        "launched_invocations_per_b23": launched,
        "effective_column_channels": lines,
        "idle_launched_invocations_per_b23": idle,
        "p_bytes": geom["p_bytes"],
        "words": geom["n_values"],
        "input_bytes": input_bytes,
        "input_file": "input_b%d.bin" % strip_rows,
        "expected_file": "expected.bin",
        "spv_dir": "sizes/%d/arms/%s/spv" % (width, name),
        "shader_source": (
            "sizes/%d/arms/%s/shader.comp" % (width, name)
            if mode == "fused" else None),
        "spv_name": SPV_NAMES["fused"] if mode == "fused" else None,
        "geometry": {
            "width": width, "height": height, "strip_rows": strip_rows,
            "strip_count": strips, "last_strip_rows": tail_rows,
            "lines": lines, "n_values": geom["n_values"],
            "p_bytes": geom["p_bytes"],
            "align16_p_bytes": iir11._align16(geom["p_bytes"]),
            "row_bytes": geom["row_bytes"],
            "state_bytes": geom["state_bytes"],
            "state_count": geom["state_count"],
            "strip_bytes": geom["strip_bytes"],
            "bottom_bytes": geom["bottom_bytes"],
            "carry_slot_bytes": geom["carry_slot_bytes"],
            "scratch_bytes": geom["scratch_bytes"],
            "upload_staging_bytes": geom["upload_staging_bytes"],
            "readback_staging_bytes": geom["readback_staging_bytes"],
        },
        "schedule": {
            "commands": sched["commands"],
            "barriers": sched["barriers"],
            "submissions": sched["submissions"],
            "barrier_breakdown": dict(sched["barrier_breakdown"]),
            "timing_boundary": sched["timing_boundary"],
            "in_shader_barriers": 0,
            "cross_workgroup_sync": False,
            "strip_count": sched["strip_count"],
            "last_strip_rows": sched["last_strip_rows"],
        },
        "allocation_model": {
            "mode": alloc["mode"],
            "entries": alloc["entries"],
            "total_requested_bytes": alloc["total_requested_bytes"],
            "device_requested_bytes": alloc["device_requested_bytes"],
            "staging_requested_bytes": alloc["staging_requested_bytes"],
            "scratch_requested_bytes": alloc["scratch_requested_bytes"],
            "upload_staging_bytes": alloc["upload_staging_bytes"],
            "readback_staging_bytes": alloc["readback_staging_bytes"],
        },
        "endpoints_tail_seams": {
            "width": width, "height": height, "channels": CHANNELS,
            "strip_rows": strip_rows, "strip_count": strips,
            "tail_start_y": tail_start_y, "tail_rows": tail_rows,
            "tail_word_count": tail_rows * row_words,
            "first_row_word_count": row_words,
            "last_row_word_count": row_words,
            "first_column_word_count": col_words,
            "last_column_word_count": col_words,
            "seam_boundaries_y": seam_boundaries,
            "seam_count": len(seam_boundaries),
            "seam_word_count": 2 * row_words,
        },
        "limits": {
            "host_limits": dict(HOST_LIMITS),
            "limits_ok": limits_ok,
            "input_bytes": input_bytes,
            "output_bytes": output_bytes,
            "shared_bytes_per_workgroup": shared_bytes,
            "shared_limit_bytes": shared_limit,
            "shared_headroom_bytes": shared_headroom,
            "shared_headroom_ok": shared_headroom >= 0,
        },
        "no_spill_or_bandwidth_claim": True,
    }


def arm_definitions(width, height) -> list:
    return [arm_definition(name, width, height) for name in ORDER_FORWARD]


def _prerequisite(width) -> str:
    if width == 1024:
        return "qualified 512x512 reuse (no 512 rerun)"
    if width == 2048:
        return "1024x1024 complete 12-process pass + independent review"
    if width == 1031:
        return "2048x2048 complete 12-process pass + independent review"
    return "DIR-15 qualified 512x512 reuse"


def size_definition(width, height) -> dict:
    if (type(width) is not int or type(height) is not int
            or width != height or width not in ALL_SIZES):
        raise ValueError(
            "size_definition only supports 512/1024/2048/1031 squares")
    arms = arm_definitions(width, height)
    return {
        "width": width,
        "height": height,
        "size": "%dx%d" % (width, height),
        "out_subdir": str(width),
        "qualified_reuse": width == QUALIFIED_REUSE_SIZE,
        "execution_required": width in RUN_SIZES,
        "tier_index": (
            PREREGISTERED_TIER_ORDER.index(width) + 1
            if width in PREREGISTERED_TIER_ORDER else None),
        "prerequisite": _prerequisite(width),
        "promotion_requires_complete_12_arm_order": width in RUN_SIZES,
        "promotion_requires_independent_review": width in RUN_SIZES,
        "words": width * height * CHANNELS,
        "p_bytes": 12 * width * height,
        "input_bytes": WIRE_HEADER_BYTES + 24 * width * height,
        "output_bytes": 12 * width * height,
        "strip_rows_list": [96, 128, 167],
        "input_files": {
            "96": "input_b96.bin",
            "128": "input_b128.bin",
            "167": "input_b167.bin",
        },
        "expected_file": "expected.bin",
        "order_forward": list(ORDER_FORWARD),
        "order_reverse": list(ORDER_REVERSE),
        "same_strip_height_pairs": [
            p for p in PAIRS if p["same_strip_height"]],
        "strip_height_controls": [
            p for p in PAIRS if not p["same_strip_height"]],
        "supplementary_non_divisible": (
            _supplement_1031() if width == 1031 else None),
        "arms": arms,
        "arm_schedule_summary": {
            a["name"]: {
                "mode": a["mode"],
                "strip_rows": a["strip_rows"],
                "storage": a["storage"],
                "commands": a["schedule"]["commands"],
                "barriers": a["schedule"]["barriers"],
                "submissions": 1,
                "strip_count": a["geometry"]["strip_count"],
                "last_strip_rows": a["geometry"]["last_strip_rows"],
                "workgroups_per_b23": a["workgroups_per_b23"],
                "workgroup_size": a["workgroup_size"],
                "max_dispatch_groups_x": a["max_dispatch_groups_x"],
                "launched_invocations_per_b23":
                    a["launched_invocations_per_b23"],
                "effective_column_channels": a["effective_column_channels"],
                "required_shared_bytes": a["required_shared_bytes"],
                "shared_headroom_bytes": a["shared_headroom_bytes"],
                "allocation_total_requested_bytes":
                    a["allocation_model"]["total_requested_bytes"],
                "allocation_device_requested_bytes":
                    a["allocation_model"]["device_requested_bytes"],
                "allocation_staging_requested_bytes":
                    a["allocation_model"]["staging_requested_bytes"],
            }
            for a in arms
        },
        "no_spill_or_bandwidth_claim": True,
    }


def analysis_contract_payload() -> dict:
    return {
        "schema": "iir16-analysis-contract-v1",
        "compatible_with": "iir15 analysis_contract",
        "arm_definition_sizes": list(ALL_SIZES),
        "run_tier_order": list(PREREGISTERED_TIER_ORDER),
        "reused_qualified_size": QUALIFIED_REUSE_SIZE,
        "order_enforcement": "coordinator driver and independent review; "
                             "tool recomputes by key only and does not "
                             "perform promotion",
        "promotion_role": "none",
        "workgroup_size": 64,
        "records_per_size": RECORDS_PER_SIZE,
        "record_batch": "per size exactly 12 unique records: 6 arms x "
                        "forward/reverse; empty/incomplete/duplicate/"
                        "wrong-label/non-finite rejected",
        "streaming_compare": "same strict iir15 streaming_compare: rejects "
                             "empty, non-word-multiple, size mismatch, short "
                             "or incomplete reads, mismatch and non-finite "
                             "words in either file; requires all words read",
        "caps_checks_when_provided": [
            "max_compute_shared_memory_size >= required_shared_bytes "
            "(real device limit)",
            "max_compute_work_group_invocations >= 64 and "
            "max_workgroup_size_x >= 64",
            "max_workgroup_count_x >= horizontal strip/full and vertical "
            "dispatch group bounds",
        ],
        "caps_storage_range_note": "max_storage_buffer_range is checked by "
                                   "the coordinator, not this tool",
        "shared_headroom": "caps max_compute_shared_memory_size - "
                           "required_shared_bytes per arm; no spill/occupancy "
                           "inference",
        "full_card_headroom": "minimum sample.free MiB/bytes only; "
                              "dedicated/shared peaks and heap budget "
                              "snapshot are separate; never heap budget/size "
                              "minus PID peak; no spill/occupancy/bandwidth "
                              "inference",
        "heap_budget_snapshot": "device-local heap size/budget/usage snapshot "
                                "separately reported; snapshot occupancy "
                                "only, not full-card headroom, no "
                                "qualification/promotion use",
        "memory_samples": "sample.peak dedicated peak, sample.shared process "
                          "shared peak and sample.free full-card headroom "
                          "minimum; no spill/occupancy/bandwidth inference",
        "dedicated_peak": "sample.peak MiB per arm/order; "
                          "recompute_peak_deltas by size/order/pair",
        "explicit_allocations": "allocation_model entries and totals per arm; "
                                "measured allocs via validate_arm_stats",
        "fence_renamed_field": "g_to_drained_minus_submit_ms includes "
                               "pre-submit overhead plus post-fence drain/ack; "
                               "not pure post-fence drain",
        "fence_time_guard": "rejects g_to_drained + drained_to_exit > "
                            "total_elapsed_ms",
        "no_spill_or_bandwidth_claim": True,
        "cpp_ref_subcommands": ["gen", "ref"],
        "cpp_ref_source": "iir15/iir15_ref.cpp reused; no copy; no C++ "
                          "compare (strict Python streaming_compare "
                          "compatible)",
    }


def explicit_allocations(arm, stats=None) -> dict:
    if not isinstance(arm, dict) or "allocation_model" not in arm:
        raise ValueError("arm allocation_model missing")
    model = arm["allocation_model"]
    result = {
        "mode": model["mode"],
        "entries": list(model["entries"]),
        "total_requested_bytes": model["total_requested_bytes"],
        "device_requested_bytes": model["device_requested_bytes"],
        "staging_requested_bytes": model["staging_requested_bytes"],
        "scratch_requested_bytes": model["scratch_requested_bytes"],
        "upload_staging_bytes": model["upload_staging_bytes"],
        "readback_staging_bytes": model["readback_staging_bytes"],
        "allocation_count": len(model["entries"]),
        "explicit": True,
        "no_spill_or_bandwidth_claim": True,
    }
    if stats is not None:
        allocs = stats.get("allocs") if isinstance(stats, dict) else None
        if not isinstance(allocs, list):
            result["measured_error"] = "stats_allocs_missing"
        else:
            measured = []
            total = 0
            for item in allocs:
                if not isinstance(item, dict):
                    continue
                allocated = item.get("allocation_bytes")
                if _is_finite_number(allocated, nonnegative=True):
                    total += int(allocated)
                measured.append({
                    "purpose": item.get("purpose"),
                    "requested_bytes": item.get("requested_bytes"),
                    "allocation_bytes": allocated,
                    "device_local": item.get("device_local"),
                })
            result["measured_entries"] = measured
            result["measured_total_allocation_bytes"] = total
            result["allocation_count"] = len(allocs)
    return result


def shared_memory_headroom(arm, caps=None) -> dict:
    if not isinstance(arm, dict) or "required_shared_bytes" not in arm:
        raise ValueError("arm shared fields missing")
    required = arm["required_shared_bytes"]
    if isinstance(caps, dict):
        limit = caps.get("max_compute_shared_memory_size")
        source = "caps"
    else:
        limit = arm.get("shared_limit_bytes",
                        HOST_LIMITS["max_compute_shared_memory_bytes"])
        source = "host_model"
    valid = type(limit) is int and limit > 0
    headroom = (limit - required) if valid else None
    return {
        "arm": arm.get("name"),
        "width": arm.get("width"),
        "height": arm.get("height"),
        "strip_rows": arm.get("strip_rows"),
        "required_shared_bytes": required,
        "shared_limit_bytes": limit,
        "limit_source": source,
        "shared_headroom_bytes": headroom,
        "fits": bool(valid and required <= limit),
        "workgroup_size": arm.get("workgroup_size", 64),
        "spill_or_occupancy_inference": "none",
        "no_spill_or_bandwidth_claim": True,
    }


def recompute_shared_headroom(arms, caps=None) -> dict:
    errors = []
    if not isinstance(arms, (list, tuple)) or not arms:
        return {"ok": False, "errors": ["empty_arms"], "arms": [],
                "no_spill_or_bandwidth_claim": True}
    results = []
    for arm in arms:
        if not isinstance(arm, dict):
            errors.append("arm_not_object")
            continue
        item = shared_memory_headroom(arm, caps)
        if not item["fits"]:
            errors.append("shared_headroom_not_fit_%s_%s_%s"
                          % (item["width"], item["arm"], item["strip_rows"]))
        results.append(item)
    return {"ok": not errors, "errors": errors, "arms": results,
            "no_spill_or_bandwidth_claim": True}


def _heap_metrics(stats):
    errors = []
    if not isinstance(stats, dict):
        return None, ["stats_not_object"]
    heaps = stats.get("heaps")
    if not isinstance(heaps, list) or not heaps:
        return None, ["stats_heaps_missing"]
    device_heaps = [h for h in heaps
                    if isinstance(h, dict) and h.get("device_local") is True]
    if not device_heaps:
        return None, ["no_device_local_heap"]
    total_size = 0.0
    total_budget = 0.0
    total_usage = 0.0
    for heap in device_heaps:
        for key, field in (
                ("size_bytes", "size"),
                ("heap_budget_bytes", "budget"),
                ("heap_usage_bytes", "usage")):
            value = heap.get(key)
            if not _is_finite_number(value, nonnegative=True):
                errors.append("invalid_heap_%s_%s"
                              % (key, heap.get("heap_index")))
                continue
            if field == "size":
                total_size += float(value)
            elif field == "budget":
                total_budget += float(value)
            else:
                total_usage += float(value)
    if errors:
        return None, errors
    return {
        "device_local_heap_count": len(device_heaps),
        "heap_size_bytes": total_size,
        "heap_budget_bytes": total_budget,
        "heap_usage_snapshot_bytes": total_usage,
        "heap_usage_is_peak": bool(stats.get("heap_usage_is_peak", False)),
    }, []


def full_card_headroom_from_stats(stats) -> dict:
    metrics, errors = _heap_metrics(stats)
    if errors:
        return {
            "available": False,
            "errors": errors,
            "scope": "heap_budget_snapshot_only",
            "snapshot_only": True,
            "not_full_card_headroom": True,
            "used_for_qualification": False,
            "spill_or_occupancy_inference": "none",
            "no_spill_or_bandwidth_claim": True,
        }
    budget_usage = (metrics["heap_budget_bytes"]
                    - metrics["heap_usage_snapshot_bytes"])
    size_usage = (metrics["heap_size_bytes"]
                  - metrics["heap_usage_snapshot_bytes"])
    if budget_usage < 0:
        errors.append("negative_budget_usage_headroom")
    if size_usage < 0:
        errors.append("negative_size_usage_headroom")
    return {
        "available": not errors,
        "errors": errors,
        "scope": "heap_budget_snapshot_only",
        "snapshot_only": True,
        "not_full_card_headroom": True,
        "used_for_qualification": False,
        **metrics,
        "snapshot_budget_minus_usage_bytes": budget_usage,
        "snapshot_size_minus_usage_bytes": size_usage,
        "snapshot_note": "heap_usage_bytes is a post-drain/readback "
                         "VK_EXT_memory_budget snapshot, not a peak; "
                         "heap snapshot occupancy only, not full-card "
                         "headroom; never heap budget/size minus PID peak; "
                         "no qualification/promotion use",
        "spill_or_occupancy_inference": "none",
        "no_spill_or_bandwidth_claim": True,
    }


heap_budget_snapshot_from_stats = full_card_headroom_from_stats


def _validate_record_batch(records):
    errors = []
    index = {}
    per_size_counts = {}
    if not isinstance(records, (list, tuple)):
        return {}, ["records_not_list"]
    if len(records) == 0:
        return {}, ["empty_records"]
    expected_keys = {(arm, order) for arm in ORDER_FORWARD
                     for order in RECORD_ORDERS}
    for pos, rec in enumerate(records):
        if not isinstance(rec, dict):
            errors.append("record_%d_not_object" % pos)
            continue
        width = rec.get("width")
        arm = rec.get("arm")
        order = rec.get("order")
        if type(width) is not int or width not in ALL_SIZES:
            errors.append("record_%d_bad_size_label" % pos)
            continue
        if type(arm) is not str or arm not in ORDER_FORWARD:
            errors.append("record_%d_bad_arm_label" % pos)
            continue
        if type(order) is not str or order not in RECORD_ORDERS:
            errors.append("record_%d_bad_order_label" % pos)
            continue
        if "size" in rec:
            size_label = rec.get("size")
            if size_label not in (None, width, str(width),
                                  "%dx%d" % (width, width)):
                errors.append("record_%d_bad_size_string" % pos)
                continue
        if "height" in rec and rec.get("height") not in (None, width):
            errors.append("record_%d_bad_height_label" % pos)
            continue
        key = (width, arm, order)
        if key in index:
            errors.append("duplicate_record_%s_%s_%s" % key)
        else:
            index[key] = rec
        per_size_counts[width] = per_size_counts.get(width, 0) + 1
    if not index:
        if not errors:
            errors.append("empty_records")
        return index, errors
    for width in sorted(per_size_counts):
        keys = {(k[1], k[2]) for k in index if k[0] == width}
        missing = expected_keys - keys
        if missing:
            errors.append("incomplete_size_%d_missing_%d"
                          % (width, len(missing)))
        if len(keys) != len(expected_keys):
            errors.append("incomplete_size_%d_unique_%d_not_12"
                          % (width, len(keys)))
        if per_size_counts[width] != len(expected_keys):
            errors.append("size_%d_record_count_%d_not_12"
                          % (width, per_size_counts[width]))
    return index, errors


def _sample_value(record, key, *, positive=False):
    sample = record.get("sample") if isinstance(record, dict) else None
    if not isinstance(sample, dict):
        return None
    value = sample.get(key)
    if positive:
        return float(value) if _is_finite_number(
            value, positive=True) else None
    return float(value) if _is_finite_number(
        value, nonnegative=True) else None


def recompute_peak_deltas(records, pairs=None) -> dict:
    """Dedicated process peak deltas (MiB) and host allocation peak deltas."""
    pair_list, pair_errors = g15._validate_pairs(
        PAIRS if pairs is None else pairs)
    index, batch_errors = _validate_record_batch(records)
    errors = list(pair_errors) + list(batch_errors)
    dedicated = {}
    host_local = {}
    host_total = {}
    for (width, arm, order), rec in sorted(index.items()):
        peak = _get_record_peak(rec)
        if peak is None:
            errors.append("missing_or_nonfinite_dedicated_peak_%d_%s_%s"
                          % (width, arm, order))
        else:
            dedicated["%d:%s:%s" % (width, arm, order)] = peak
        local, total = _get_record_host_peaks(rec)
        if not _is_finite_number(local, nonnegative=True):
            errors.append("missing_or_nonfinite_device_local_peak_%d_%s_%s"
                          % (width, arm, order))
        else:
            host_local["%d:%s:%s" % (width, arm, order)] = local
        if not _is_finite_number(total, nonnegative=True):
            errors.append("missing_or_nonfinite_device_memory_peak_%d_%s_%s"
                          % (width, arm, order))
        else:
            host_total["%d:%s:%s" % (width, arm, order)] = total
    present_sizes = {k[0] for k in index}
    sizes = [width for width in ALL_SIZES if width in present_sizes]
    results = []
    for width in sizes:
        for pair in pair_list:
            entry = {
                "width": width,
                "label": pair["label"],
                "a": pair["a"],
                "b": pair["b"],
                "strip_rows": pair["strip_rows"],
                "same_strip_height": pair["same_strip_height"],
                "dedicated_peak_delta_mib_by_order": {},
                "device_local_peak_delta_bytes_by_order": {},
                "device_total_peak_delta_bytes_by_order": {},
            }
            for order in RECORD_ORDERS:
                ra = index.get((width, pair["a"], order))
                rb = index.get((width, pair["b"], order))
                if ra is None or rb is None:
                    errors.append("missing_record_%d_%s_%s"
                                  % (width, pair["label"], order))
                    continue
                pa, pb = _get_record_peak(ra), _get_record_peak(rb)
                if pa is not None and pb is not None:
                    entry["dedicated_peak_delta_mib_by_order"][order] = (
                        round(pa - pb, 6))
                la, ta = _get_record_host_peaks(ra)
                lb, tb = _get_record_host_peaks(rb)
                if (_is_finite_number(la, nonnegative=True)
                        and _is_finite_number(lb, nonnegative=True)):
                    entry["device_local_peak_delta_bytes_by_order"][order] = (
                        la - lb)
                if (_is_finite_number(ta, nonnegative=True)
                        and _is_finite_number(tb, nonnegative=True)):
                    entry["device_total_peak_delta_bytes_by_order"][order] = (
                        ta - tb)
            ded = list(entry["dedicated_peak_delta_mib_by_order"].values())
            if len(ded) == 2:
                entry["dedicated_peak_delta_mib_median"] = round(
                    float(median(ded)), 6)
            results.append(entry)
    return {
        "ok": not errors,
        "errors": errors,
        "sizes": sizes,
        "pairs": results,
        "records_per_size": RECORDS_PER_SIZE,
        "dedicated_peak_mib_by_key": dedicated,
        "host_device_local_peak_bytes_by_key": host_local,
        "host_device_memory_peak_bytes_by_key": host_total,
        "no_spill_or_bandwidth_claim": True,
    }


def recompute_fence_drain_cost(records) -> dict:
    """Recompute G-to-drained/fence/process cost for 12 records per size."""
    index, batch_errors = _validate_record_batch(records)
    errors = list(batch_errors)
    derived = []
    for (width, arm, order), rec in sorted(index.items()):
        submit, g_to_drained, total, drained_to_exit = _record_timing(rec)
        item = {
            "width": width, "arm": arm, "order": order,
            "submit_to_fence_ms": submit,
            "g_to_drained_ms": g_to_drained,
            "total_elapsed_ms": total,
        }
        values = [submit, g_to_drained, total]
        if any(not _is_finite_number(v, positive=True) for v in values):
            errors.append("missing_or_nonfinite_timing_%s_%s_%s"
                          % (width, arm, order))
            item["valid"] = False
            derived.append(item)
            continue
        if (drained_to_exit is not None
                and not _is_finite_number(drained_to_exit,
                                          nonnegative=True)):
            errors.append("nonfinite_drained_to_exit_%s_%s_%s"
                          % (width, arm, order))
            item["valid"] = False
            derived.append(item)
            continue
        exit_exceeds_total = False
        if (drained_to_exit is not None
                and g_to_drained + drained_to_exit > total):
            errors.append("drained_to_exit_exceeds_total_%s_%s_%s"
                          % (width, arm, order))
            exit_exceeds_total = True
        if not (0 < submit <= g_to_drained <= total):
            errors.append("timing_order_inequality_%s_%s_%s"
                          % (width, arm, order))
        remainder = g_to_drained - submit
        outside = total - g_to_drained
        item.update({
            "g_to_drained_minus_submit_ms": remainder,
            "g_to_drained_minus_submit_meaning":
                FENCE_FIELD_MEANINGS["g_to_drained_minus_submit_ms"],
            "fence_drain_total_ms": g_to_drained,
            "fence_drain_total_meaning":
                FENCE_FIELD_MEANINGS["fence_drain_total_ms"],
            "g_to_drained_total_ms": g_to_drained,
            "g_to_drained_total_meaning":
                FENCE_FIELD_MEANINGS["g_to_drained_total_ms"],
            "outside_g_to_drained_ms": outside,
            "outside_g_to_drained_meaning":
                FENCE_FIELD_MEANINGS["outside_g_to_drained_ms"],
            "identity_submit_plus_g_minus_submit_equals_g_to_drained": (
                abs(submit + remainder - g_to_drained) < 1e-9),
            "fence_drain_share_of_total": round(g_to_drained / total, 6),
            "drained_to_exit_exceeds_total": exit_exceeds_total,
            "valid": (0 < submit <= g_to_drained <= total
                      and not exit_exceeds_total),
        })
        if drained_to_exit is not None:
            item["drained_to_exit_ms"] = drained_to_exit
            item["fence_drain_exit_total_ms"] = (
                g_to_drained + drained_to_exit)
            item["fence_drain_exit_total_meaning"] = (
                FENCE_FIELD_MEANINGS["fence_drain_exit_total_ms"])
        derived.append(item)
    by_key = {}
    tier_totals = {}
    for item in derived:
        key = "%s:%s:%s" % (item["width"], item["arm"], item["order"])
        by_key[key] = item
        if item.get("valid"):
            bucket = tier_totals.setdefault(str(item["width"]), {
                "count": 0,
                "fence_drain_total_ms": 0.0,
                "g_to_drained_minus_submit_ms": 0.0,
                "outside_g_to_drained_ms": 0.0,
                "total_elapsed_ms": 0.0,
            })
            bucket["count"] += 1
            bucket["fence_drain_total_ms"] += item["fence_drain_total_ms"]
            bucket["g_to_drained_minus_submit_ms"] += (
                item["g_to_drained_minus_submit_ms"])
            bucket["outside_g_to_drained_ms"] += (
                item["outside_g_to_drained_ms"])
            bucket["total_elapsed_ms"] += item["total_elapsed_ms"]
    return {
        "ok": not errors,
        "errors": errors,
        "records": derived,
        "by_key": by_key,
        "tier_totals_ms": tier_totals,
        "records_per_size": RECORDS_PER_SIZE,
        "field_meanings": dict(FENCE_FIELD_MEANINGS),
        "no_spill_or_bandwidth_claim": True,
    }


def recompute_card_headroom(records) -> dict:
    """Recompute full-card headroom = minimum sample.free only.

    Dedicated/shared sample peaks and the heap-budget snapshot are reported
    separately.  No heap budget/size minus PID peak arithmetic is computed,
    no heap-derived qualification flags are produced, and this tool only
    recomputes by key (promotion is driven/enforced outside this tool).
    """
    index, batch_errors = _validate_record_batch(records)
    errors = list(batch_errors)
    heap_snapshot_errors = []
    derived = []
    for (width, arm, order), rec in sorted(index.items()):
        peak = _get_record_peak(rec)
        if peak is None:
            errors.append("missing_or_nonfinite_dedicated_peak_%d_%s_%s"
                          % (width, arm, order))
            derived.append({"width": width, "arm": arm, "order": order,
                            "valid": False})
            continue
        shared = _sample_value(rec, "shared")
        free = _sample_value(rec, "free")
        if shared is None:
            errors.append("missing_or_nonfinite_sample_shared_%d_%s_%s"
                          % (width, arm, order))
        if free is None:
            errors.append("missing_or_nonfinite_sample_free_%d_%s_%s"
                          % (width, arm, order))
        if shared is None or free is None:
            derived.append({"width": width, "arm": arm, "order": order,
                            "dedicated_peak_mib": peak,
                            "valid": False})
            continue
        working = _sample_value(rec, "working")
        preflight_free = _sample_value(rec, "preflightFree")
        sample_obj = rec.get("sample") if isinstance(rec, dict) else None
        for opt_key, opt_value in (("working", working),
                                   ("preflightFree", preflight_free)):
            if (isinstance(sample_obj, dict) and opt_key in sample_obj
                    and opt_value is None):
                errors.append("nonfinite_sample_%s_%d_%s_%s"
                              % (opt_key, width, arm, order))
        card = heap_budget_snapshot_from_stats(rec.get("stats"))
        peak_bytes = peak * 1024.0 * 1024.0
        item = {
            "width": width,
            "arm": arm,
            "order": order,
            "dedicated_peak_mib": peak,
            "dedicated_peak_bytes": peak_bytes,
            "shared_mib": shared,
            "shared_bytes": shared * 1024.0 * 1024.0,
            "shared_plus_dedicated_mib": shared + peak,
            "full_card_headroom_mib": free,
            "full_card_headroom_bytes": free * 1024.0 * 1024.0,
            "full_card_free_mib": free,
            "full_card_free_bytes": free * 1024.0 * 1024.0,
            "full_card_headroom_definition": "minimum sample.free MiB/bytes "
                                             "only; never heap budget/size "
                                             "minus PID peak",
            "heap_snapshot_available": bool(card.get("available")),
            "spill_or_occupancy_inference": "none",
            "valid": True,
        }
        if card.get("available"):
            item.update({k: card[k] for k in (
                "device_local_heap_count", "heap_size_bytes",
                "heap_budget_bytes", "heap_usage_snapshot_bytes",
                "heap_usage_is_peak", "snapshot_budget_minus_usage_bytes",
                "snapshot_size_minus_usage_bytes", "snapshot_note")})
        else:
            snap_errors = ["heap_snapshot_%s_%d_%s_%s"
                           % (e, width, arm, order)
                           for e in card.get("errors", ["unavailable"])]
            item["heap_snapshot_errors"] = snap_errors
            heap_snapshot_errors.extend(snap_errors)
        if working is not None:
            item["working_mib"] = working
        if preflight_free is not None:
            item["preflight_free_mib"] = preflight_free
        derived.append(item)
    by_key = {}
    tier_summary = {}
    for item in derived:
        by_key["%s:%s:%s" % (item["width"], item["arm"], item["order"])] = item
        if not item.get("valid"):
            continue
        bucket = tier_summary.setdefault(str(item["width"]), {
            "count": 0,
            "max_dedicated_peak_mib": 0.0,
            "max_shared_mib": 0.0,
            "max_shared_plus_dedicated_mib": 0.0,
            "min_full_card_headroom_mib": None,
            "min_full_card_free_mib": None,
        })
        bucket["count"] += 1
        bucket["max_dedicated_peak_mib"] = max(
            bucket["max_dedicated_peak_mib"], item["dedicated_peak_mib"])
        bucket["max_shared_mib"] = max(
            bucket["max_shared_mib"], item["shared_mib"])
        bucket["max_shared_plus_dedicated_mib"] = max(
            bucket["max_shared_plus_dedicated_mib"],
            item["shared_plus_dedicated_mib"])
        if bucket["min_full_card_headroom_mib"] is None:
            bucket["min_full_card_headroom_mib"] = (
                item["full_card_headroom_mib"])
            bucket["min_full_card_free_mib"] = item["full_card_free_mib"]
        else:
            bucket["min_full_card_headroom_mib"] = min(
                bucket["min_full_card_headroom_mib"],
                item["full_card_headroom_mib"])
            bucket["min_full_card_free_mib"] = min(
                bucket["min_full_card_free_mib"], item["full_card_free_mib"])
    for bucket in tier_summary.values():
        if bucket["min_full_card_headroom_mib"] is not None:
            bucket["min_full_card_headroom_bytes"] = (
                bucket["min_full_card_headroom_mib"] * 1024.0 * 1024.0)
            bucket["min_full_card_free_bytes"] = (
                bucket["min_full_card_free_mib"] * 1024.0 * 1024.0)
    valid_free = [item["full_card_headroom_mib"]
                  for item in derived if item.get("valid")]
    min_free = min(valid_free) if valid_free else None
    return {
        "ok": not errors,
        "errors": errors,
        "records": derived,
        "by_key": by_key,
        "tier_summary": tier_summary,
        "minimum_full_card_headroom_mib": min_free,
        "minimum_full_card_headroom_bytes": (
            min_free * 1024.0 * 1024.0 if min_free is not None else None),
        "minimum_full_card_free_mib": min_free,
        "minimum_full_card_free_bytes": (
            min_free * 1024.0 * 1024.0 if min_free is not None else None),
        "full_card_headroom_definition": "minimum sample.free MiB/bytes only; "
                                         "never heap budget/size minus PID "
                                         "peak",
        "heap_snapshot_ok": not heap_snapshot_errors,
        "heap_snapshot_errors": heap_snapshot_errors,
        "records_per_size": RECORDS_PER_SIZE,
        "field_meanings": dict(CARD_HEADROOM_FIELD_MEANINGS),
        "no_spill_or_bandwidth_claim": True,
        "qualification_role": "recompute_by_key_only_no_promotion",
    }


def recompute_memory_samples(records) -> dict:
    """Recompute dedicated peak, shared and sample.free full-card headroom."""
    index, batch_errors = _validate_record_batch(records)
    errors = list(batch_errors)
    derived = []
    for (width, arm, order), rec in sorted(index.items()):
        peak = _sample_value(rec, "peak", positive=True)
        shared = _sample_value(rec, "shared")
        free = _sample_value(rec, "free")
        working = _sample_value(rec, "working")
        preflight_free = _sample_value(rec, "preflightFree")
        sample_obj = rec.get("sample") if isinstance(rec, dict) else None
        for opt_key, opt_value in (("working", working),
                                   ("preflightFree", preflight_free)):
            if (isinstance(sample_obj, dict) and opt_key in sample_obj
                    and opt_value is None):
                errors.append("nonfinite_sample_%s_%d_%s_%s"
                              % (opt_key, width, arm, order))
        missing = []
        if peak is None:
            missing.append("peak")
        if shared is None:
            missing.append("shared")
        if free is None:
            missing.append("free")
        if missing:
            for name in missing:
                errors.append("missing_or_nonfinite_sample_%s_%d_%s_%s"
                              % (name, width, arm, order))
            derived.append({"width": width, "arm": arm, "order": order,
                            "valid": False})
            continue
        item = {
            "width": width,
            "arm": arm,
            "order": order,
            "dedicated_peak_mib": peak,
            "dedicated_peak_bytes": peak * 1024.0 * 1024.0,
            "shared_mib": shared,
            "shared_bytes": shared * 1024.0 * 1024.0,
            "full_card_headroom_mib": free,
            "full_card_headroom_bytes": free * 1024.0 * 1024.0,
            "full_card_headroom_definition": "sample.free minimum only; never "
                                             "heap budget/size minus PID peak",
            "full_card_free_mib": free,
            "full_card_free_bytes": free * 1024.0 * 1024.0,
            "shared_plus_dedicated_mib": shared + peak,
            "sample_note": "sample.peak is process dedicated peak; "
                           "sample.shared is process shared peak; sample.free "
                           "is full-card free memory snapshot; distinct from "
                           "per-workgroup shared memory and heap budget",
            "spill_or_occupancy_inference": "none",
            "no_spill_or_bandwidth_claim": True,
            "valid": True,
        }
        if working is not None:
            item["working_mib"] = working
        if preflight_free is not None:
            item["preflight_free_mib"] = preflight_free
        derived.append(item)
    by_key = {}
    tier_summary = {}
    for item in derived:
        by_key["%s:%s:%s" % (item["width"], item["arm"], item["order"])] = item
        if not item.get("valid"):
            continue
        bucket = tier_summary.setdefault(str(item["width"]), {
            "count": 0,
            "max_dedicated_peak_mib": 0.0,
            "max_shared_mib": 0.0,
            "max_shared_plus_dedicated_mib": 0.0,
            "min_full_card_free_mib": None,
            "min_full_card_headroom_mib": None,
        })
        bucket["count"] += 1
        bucket["max_dedicated_peak_mib"] = max(
            bucket["max_dedicated_peak_mib"], item["dedicated_peak_mib"])
        bucket["max_shared_mib"] = max(
            bucket["max_shared_mib"], item["shared_mib"])
        bucket["max_shared_plus_dedicated_mib"] = max(
            bucket["max_shared_plus_dedicated_mib"],
            item["shared_plus_dedicated_mib"])
        if bucket["min_full_card_free_mib"] is None:
            bucket["min_full_card_free_mib"] = item["full_card_free_mib"]
            bucket["min_full_card_headroom_mib"] = (
                item["full_card_headroom_mib"])
        else:
            bucket["min_full_card_free_mib"] = min(
                bucket["min_full_card_free_mib"], item["full_card_free_mib"])
            bucket["min_full_card_headroom_mib"] = min(
                bucket["min_full_card_headroom_mib"],
                item["full_card_headroom_mib"])
    for bucket in tier_summary.values():
        if bucket["min_full_card_free_mib"] is not None:
            bucket["min_full_card_free_bytes"] = (
                bucket["min_full_card_free_mib"] * 1024.0 * 1024.0)
            bucket["min_full_card_headroom_bytes"] = (
                bucket["min_full_card_headroom_mib"] * 1024.0 * 1024.0)
    valid_free = [item["full_card_free_mib"]
                  for item in derived if item.get("valid")]
    min_free = min(valid_free) if valid_free else None
    return {
        "ok": not errors,
        "errors": errors,
        "records": derived,
        "by_key": by_key,
        "tier_summary": tier_summary,
        "minimum_full_card_headroom_mib": min_free,
        "minimum_full_card_headroom_bytes": (
            min_free * 1024.0 * 1024.0 if min_free is not None else None),
        "minimum_full_card_free_mib": min_free,
        "minimum_full_card_free_bytes": (
            min_free * 1024.0 * 1024.0 if min_free is not None else None),
        "full_card_headroom_definition": "minimum sample.free MiB/bytes only; "
                                         "never heap budget/size minus PID "
                                         "peak",
        "records_per_size": RECORDS_PER_SIZE,
        "field_meanings": dict(MEMORY_SAMPLE_FIELD_MEANINGS),
        "no_spill_or_bandwidth_claim": True,
        "qualification_role": "recompute_by_key_only_no_promotion",
    }


def validate_arm_stats(arm: dict, stats: dict, caps=None) -> dict:
    result = g15.validate_arm_stats(arm, stats, caps)
    shared = shared_memory_headroom(arm, caps)
    snapshot = heap_budget_snapshot_from_stats(stats)
    result["shared_headroom"] = shared
    result["heap_snapshot"] = snapshot
    result["heap_snapshot_ok"] = bool(snapshot.get("available"))
    result["full_card_headroom_note"] = (
        "full-card headroom uses capture sample.free minimum only; heap "
        "snapshot occupancy is separate and never used for promotion")
    result["explicit_allocations"] = explicit_allocations(arm, stats)
    result["no_spill_or_bandwidth_claim"] = True
    if not shared["fits"]:
        result["errors"].append("shared_headroom_not_fit")
    result["ok"] = not result["errors"]
    return result


def prepare(out_dir, tree=TREE) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "bin").mkdir(parents=True, exist_ok=True)
    (out / "host").mkdir(parents=True, exist_ok=True)
    origin_text = (_VRAM / HOST_ORIGIN).read_text(encoding="utf-8")
    host_text = derive_host_source(origin_text)
    (out / "host" / "iir16_vulkan.cpp").write_text(
        host_text, encoding="utf-8", newline="\n")
    header = wire_header_bytes()
    (out / "wire_header.bin").write_bytes(header)
    sizes_manifest = []
    for width in PREREGISTERED_TIER_ORDER:
        height = width
        size_def = size_definition(width, height)
        size_dir = out / "sizes" / str(width)
        size_dir.mkdir(parents=True, exist_ok=True)
        for arm in size_def["arms"]:
            arm_dir = out / "sizes" / str(width) / "arms" / arm["name"]
            (arm_dir / "spv").mkdir(parents=True, exist_ok=True)
            if arm["mode"] == "fused":
                src = iir13.shader_source(arm["strip_rows"], arm["storage"])
                (arm_dir / "shader.comp").write_text(
                    src, encoding="utf-8", newline="\n")
        size_def["wire_header_file"] = "wire_header.bin"
        size_def["wire_header_sha256"] = sha256_bytes(header)
        size_def["generation_plan"] = {
            "command_template": [
                "<REF>", "gen",
                "--width", str(width), "--height", str(height),
                "--out-dir", "<OUT>/sizes/%d" % width,
                "--wire-header", "<OUT>/wire_header.bin",
                "--strip-rows-list", "96,128,167",
                "--seed", str(SEED),
                "--stats", "<OUT>/sizes/%d/gen_stats.json" % width,
            ],
            "input_files": size_def["input_files"],
            "expected_file": size_def["expected_file"],
            "note": "coordinator runs reused iir15_ref gen under gate per "
                    "D16-* tier; no Python large-array generation",
        }
        size_def["run_plan"] = {
            "execution_owner": "coordinator capture_vk10 (DIR-10 guard, "
                               "double locks, forward/reverse independent "
                               "processes, per-tier D16-* release, stop on "
                               "first error); this tool has no subprocess/"
                               "bare run/device entry",
            "handshake": {
                "ready_stdout": "DIR10_READY\n",
                "go_stdin": "G",
                "drained_stdout": "DIR10_DRAINED\n",
                "release_stdin": "X",
            },
            "host_exe": "bin/iir16_vulkan.exe",
            "orders": ["forward", "reverse"],
            "arm_processes": [
                {
                    "arm": a["name"],
                    "mode": a["mode"],
                    "strip_rows": a["strip_rows"],
                    "storage": a["storage"],
                    "required_shared_bytes": a["required_shared_bytes"],
                    "shared_headroom_bytes": a["shared_headroom_bytes"],
                    "input_file": "sizes/%d/%s" % (width, a["input_file"]),
                    "spv_dir": a["spv_dir"],
                    "argv": [
                        "<HOST>", a["mode"],
                        "--input", "<OUT>/sizes/%d/%s"
                                   % (width, a["input_file"]),
                        "--output", "<OUT>/sizes/%d/arms/%s/output.bin"
                                    % (width, a["name"]),
                        "--spv-dir", "<OUT>/" + a["spv_dir"],
                        "--stats", "<OUT>/sizes/%d/arms/%s/stats.json"
                                   % (width, a["name"]),
                    ],
                }
                for a in size_def["arms"]
            ],
        }
        sizes_manifest.append(size_def)
    manifest = {
        "schema": INTERFACE_SCHEMA,
        "compatible_schema": COMPATIBLE_SCHEMA,
        "tree": tree,
        "tool": TOOL_NAME,
        "version": 1,
        "preregistration": preregistration_payload(),
        "all_sizes": list(ALL_SIZES),
        "tier_order": list(PREREGISTERED_TIER_ORDER),
        "reused_qualified_512": dict(REUSED_QUALIFIED_512),
        "input_spec": {
            "pattern": PATTERN,
            "seed": SEED,
            "channels": CHANNELS,
            "wire_format": WIRE_FORMAT,
            "output_format": OUTPUT_FORMAT,
            "wire_header_file": "wire_header.bin",
            "wire_header_sha256": sha256_bytes(header),
            "wire_header": wire_header_metadata(),
            "sizes": list(PREREGISTERED_TIER_ORDER),
            "all_sizes": list(ALL_SIZES),
            "note": "synthetic mixed FP32 seed 2026; same frame/old_acc/"
                    "coeffs/weights per size, only header strip_rows changes",
        },
        "sizes": sizes_manifest,
        "reused_qualification": dict(REUSED_QUALIFICATION),
        "reused_host": {
            "source": HOST_SOURCE,
            "origin": HOST_ORIGIN,
            "derived_by": "strict anchor replacement reusing "
                          "iir15_gpu.derive_host_source",
            "derivation": HOST_DERIVATION,
            "only_limit_change": HOST_ONLY_LIMIT_CHANGE,
            "host_limits": dict(HOST_LIMITS),
        },
        "host_source": HOST_SOURCE,
        "host_origin": HOST_ORIGIN,
        "host_derivation": HOST_DERIVATION,
        "ref_source": REF_SOURCE,
        "ref_origin": REF_ORIGIN,
        "ref_reuse": REF_REUSE,
        "caps_source": CAPS_SOURCE,
        "reused_shader_sources": dict(REUSED_SHADERS),
        "spv_names": dict(SPV_NAMES),
        "build_plan": {
            "host_exe": "bin/iir16_vulkan.exe",
            "ref_exe": "bin/iir16_ref.exe",
            "caps_exe": "bin/iir14_caps.exe",
            "host_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "<OUT>/host/iir16_vulkan.cpp -o "
                            "<OUT>/bin/iir16_vulkan.exe",
            "ref_compile": "g++ -std=c++20 -O2 -ffp-contract=off "
                           "-fno-fast-math -static -static-libgcc "
                           "-static-libstdc++ iir15/iir15_ref.cpp -o "
                           "<OUT>/bin/iir16_ref.exe",
            "caps_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "iir14/iir14_caps.cpp -o <OUT>/bin/iir14_caps.exe",
        },
        "analysis_contract": analysis_contract_payload(),
        "limits": [
            "synthetic FP32 squares 512(reused qualified)/1024/2048/1031 "
            "only; no product/private evidence",
            "reuses DIR-14 37x341 small qualification and DIR-15 qualified "
            "512x512 (vk512-2, 12/12 exact); no 512 rerun",
            "reuses iir15 minimal host derivation and iir15/iir15_ref.cpp "
            "gen/ref without copying big files; no full old-host or ref "
            "copy in iir16/",
            "pre-registered tier order 1024x1024 -> 2048x2048 -> 1031x1031 "
            "metadata; coordinator drives order and independent review "
            "enforces promotion; tool recomputes by key only, no promotion "
            "role; stop on first error, no mixing/backfill",
            "no subprocess or bare GPU run/build/verify CLI in tool; "
            "coordinator experiment_gate/capture_vk10 owns compilation, "
            "generation and GPU execution",
            "no speculative register spill, occupancy, DRAM bandwidth or "
            "overflow claims; full-card headroom uses sample.free minimum "
            "only, heap snapshot occupancy and dedicated/shared peaks are "
            "separate; never heap budget/size minus PID peak",
        ],
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    return manifest


def build_commands(manifest_path, vulkan_include, vram_root=None,
                   glslang="glslangValidator", gxx="g++") -> list:
    manifest_path = Path(manifest_path).resolve()
    out = manifest_path.parent
    vram = Path(vram_root).resolve() if vram_root else _VRAM
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    bin_dir = out / "bin"
    static_flags = ["-static", "-static-libgcc", "-static-libstdc++"]
    commands = [
        [gxx, "-std=c++20", "-O2"] + static_flags
        + ["-I", str(vulkan_include), str(out / HOST_SOURCE),
           "-o", str(bin_dir / "iir16_vulkan.exe")],
        [gxx, "-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math"]
        + static_flags
        + [str(vram / REF_SOURCE),
           "-o", str(bin_dir / "iir16_ref.exe")],
        [gxx, "-std=c++20", "-O2"] + static_flags
        + ["-I", str(vulkan_include), str(vram / CAPS_SOURCE),
           "-o", str(bin_dir / "iir14_caps.exe")],
    ]
    for size in manifest["sizes"]:
        for arm in size["arms"]:
            spv_dir = out / arm["spv_dir"]
            reused = [
                ("horizontal", SPV_NAMES["horizontal"]),
                ("vertical_stream", SPV_NAMES["vertical_stream"]),
            ]
            if arm["mode"] == "fused":
                reused += [("vertical_full", SPV_NAMES["vertical_full"])]
            for key, name in reused:
                commands.append([
                    glslang, "-V", "--target-env", "vulkan1.1",
                    "-o", str(spv_dir / name),
                    str(vram / REUSED_SHADERS[key]),
                ])
            if arm["mode"] == "fused":
                commands.append([
                    glslang, "-V", "--target-env", "vulkan1.1",
                    "-o", str(spv_dir / SPV_NAMES["fused"]),
                    str(out / arm["shader_source"]),
                ])
    return commands


def generation_commands(manifest_path, ref_exe=None) -> list:
    manifest_path = Path(manifest_path).resolve()
    out = manifest_path.parent
    ref = str(Path(ref_exe).resolve()) if ref_exe else str(
        out / "bin" / "iir16_ref.exe")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    commands = []
    for size in manifest["sizes"]:
        cmd = list(size["generation_plan"]["command_template"])
        cmd = [ref if c == "<REF>" else
               c.replace("<OUT>", str(out)) for c in cmd]
        commands.append(cmd)
    return commands


def interface_payload() -> dict:
    return {
        "schema": INTERFACE_SCHEMA,
        "compatible_schema": COMPATIBLE_SCHEMA,
        "tree": TREE,
        "tool": TOOL_NAME,
        "ref_source": REF_SOURCE,
        "ref_origin": REF_ORIGIN,
        "ref_reuse": REF_REUSE,
        "host_source": HOST_SOURCE,
        "host_origin": HOST_ORIGIN,
        "host_derivation": HOST_DERIVATION,
        "caps_source": CAPS_SOURCE,
        "docs": DOCS,
        "test": TEST_FILE,
        "cli": {
            "prepare": "python -B iir16/iir16_gpu.py prepare --out <OUT>",
            "interface": "python -B iir16/iir16_gpu.py interface",
        },
        "build_commands": "iir16_gpu.build_commands(manifest_path, "
                          "vulkan_include, vram_root=None, "
                          "glslang='glslangValidator', gxx='g++') -> "
                          "list[list[str]]; g++ flags include -static "
                          "-static-libgcc -static-libstdc++ for WinLibs "
                          "static runtime; reused iir15_ref additionally uses "
                          "-ffp-contract=off -fno-fast-math",
        "generation_commands": "iir16_gpu.generation_commands("
                               "manifest_path, ref_exe=None) -> "
                               "list[list[str]] for reused iir15_ref gen per "
                               "new tier",
        "offline_functions": [
            "wire_header_bytes", "wire_header_metadata", "arm_definition",
            "arm_definitions", "size_definition", "derive_host_source",
            "preregistration_payload", "explicit_allocations",
            "shared_memory_headroom", "recompute_shared_headroom",
            "full_card_headroom_from_stats", "heap_budget_snapshot_from_stats",
            "recompute_card_headroom",
            "recompute_memory_samples",
            "prepare", "build_commands", "generation_commands",
            "streaming_compare", "compare_files",
            "endpoint_tail_seam_report_files", "validate_arm_stats",
            "recompute_peak_deltas", "recompute_fence_drain_cost",
            "file_sha256", "interface_payload",
        ],
        "review_helper": "iir16/test_iir16._fake_stats",
        "reused_qualification": dict(REUSED_QUALIFICATION),
        "reused_qualified_512": dict(REUSED_QUALIFIED_512),
        "reused_host": {
            "source": HOST_SOURCE,
            "origin": HOST_ORIGIN,
            "derived_by": "strict anchor replacement reusing "
                          "iir15_gpu.derive_host_source",
            "derivation": HOST_DERIVATION,
            "only_limit_change": HOST_ONLY_LIMIT_CHANGE,
            "host_limits": dict(HOST_LIMITS),
        },
        "preregistration": preregistration_payload(),
        "sizes": list(RUN_SIZES),
        "all_sizes": list(ALL_SIZES),
        "tier_order": list(PREREGISTERED_TIER_ORDER),
        "arms": [
            {"name": name, "mode": mode, "strip_rows": strip_rows,
             "storage": storage}
            for name, mode, strip_rows, storage in g15._ARM_SPECS],
        "order_forward": list(ORDER_FORWARD),
        "order_reverse": list(ORDER_REVERSE),
        "pairs": [dict(p) for p in PAIRS],
        "host_limits": dict(HOST_LIMITS),
        "analysis_contract": analysis_contract_payload(),
        "execution_owner": "coordinator experiment_gate/capture_vk10 "
                           "(DIR-10 guard, double locks, forward/reverse "
                           "independent processes, per-tier D16-* "
                           "independent release, stop on first error, outputs "
                           "adjacent dir-16); this tool has no subprocess, no "
                           "bare GPU run/build/verify CLI and no device entry",
        "commands_note": "All dynamic build/test/GPU commands are executed "
                         "by the coordinator under experiment_gate.py with "
                         "the original double locks; this authoring task runs "
                         "no dynamic command.",
        "limits": [
            "synthetic FP32 squares 512(reused qualified)/1024/2048/1031 "
            "only; no product/private evidence",
            "reuses DIR-14 37x341 small qualification and DIR-15 qualified "
            "512x512 (vk512-2, 12/12 exact); no 512 rerun",
            "reuses iir15 minimal host derivation and iir15/iir15_ref.cpp "
            "gen/ref without copying big files; no full old-host or ref "
            "copy in iir16/",
            "pre-registered tier order 1024x1024 -> 2048x2048 -> 1031x1031 "
            "metadata; coordinator drives order and independent review "
            "enforces promotion; tool recomputes by key only, no promotion "
            "role; stop on first error, no mixing/backfill",
            "no subprocess or bare GPU run/build/verify CLI in tool; "
            "coordinator experiment_gate/capture_vk10 owns compilation, "
            "generation and GPU execution",
            "no speculative register spill, occupancy, DRAM bandwidth or "
            "overflow claims; full-card headroom uses sample.free minimum "
            "only, heap snapshot occupancy and dedicated/shared peaks are "
            "separate; never heap budget/size minus PID peak",
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_interface = sub.add_parser("interface")
    p_interface.add_argument("--json", action="store_true")
    p_prepare = sub.add_parser("prepare")
    p_prepare.add_argument("--out", required=True)
    p_prepare.add_argument("--tree", default=TREE)
    args = parser.parse_args(argv)
    if args.command == "interface":
        print(json.dumps(interface_payload(), indent=2, sort_keys=True))
        return 0
    if args.command == "prepare":
        manifest = prepare(args.out, tree=args.tree)
        print(json.dumps({
            "ok": True, "out": str(Path(args.out).resolve()),
            "sizes": [s["width"] for s in manifest["sizes"]],
            "manifest": str((Path(args.out) / "manifest.json").resolve()),
        }, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
