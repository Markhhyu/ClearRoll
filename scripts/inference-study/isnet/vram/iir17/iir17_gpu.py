#!/usr/bin/env python3
"""DIR-17 offline preparation and analysis helpers (original tree dd3fbab).

Scope: synthetic FP32 single-axis width or height variation around 1024 in
{1023, 1024, 1025, 1031} (7 pre-registered tiers), arms S128/H128/P128/P167
forward/reverse, full-frame endpoints/tail/seams.  Reuses iir16 helpers,
iir16/iir15 strict host derivation and iir15/iir15_ref.cpp gen/ref without
copying big files.  Offline only: no subprocess, no bare GPU run/build/verify
CLI, no device or network entry.  The coordinator compiles/runs under
experiment_gate.py with the original double locks and per-tier D17-* release,
outputs adjacent dir-17.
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
_I16 = _VRAM / "iir16"
_I15 = _VRAM / "iir15"
for _path in (_VRAM, _I16, _I15):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import iir11  # noqa: E402
import iir12  # noqa: E402
import iir13  # noqa: E402
import iir15_gpu as g15  # noqa: E402
import iir16_gpu as g16  # noqa: E402


TREE = "dd3fbab"
INTERFACE_SCHEMA = "iir17-interface-v1"
COMPATIBLE_SCHEMA = "iir16-interface-v1"
TOOL_NAME = "iir17/iir17_gpu.py"
DOCS = "iir17/README.md"
TEST_FILE = "iir17/test_iir17.py"
REF_SOURCE = "iir15/iir15_ref.cpp"
REF_ORIGIN = "iir15/iir15_ref.cpp"
REF_REUSE = (
    "compile reused iir15/iir15_ref.cpp as <OUT>/bin/iir17_ref.exe; "
    "gen/ref support arbitrary width/height within original kMaxWords/"
    "strip guards (static read verified); no iir17_ref copy; no C++ compare "
    "(strict Python streaming_compare compatible)")
HOST_SOURCE = "host/iir17_vulkan.cpp"
HOST_ORIGIN = "iir12/iir12_vulkan.cpp"
CAPS_SOURCE = "iir14/iir14_caps.cpp"

AXIS_VALUES = (1023, 1024, 1025, 1031)
PREREGISTERED_TIERS = (
    (1024, 1024),
    (1023, 1024), (1025, 1024), (1031, 1024),
    (1024, 1023), (1024, 1025), (1024, 1031),
)
TIER_IDS = tuple("%dx%d" % (w, h) for w, h in PREREGISTERED_TIERS)
WIDTH_VARIATION_TIERS = (
    (1024, 1024), (1023, 1024), (1025, 1024), (1031, 1024))
HEIGHT_VARIATION_TIERS = (
    (1024, 1024), (1024, 1023), (1024, 1025), (1024, 1031))
SQUARE_TIERS = ((1024, 1024),)

SEED = g15.SEED
PATTERN = g15.PATTERN
CHANNELS = g15.CHANNELS
WIRE_HEADER_BYTES = g15.WIRE_HEADER_BYTES
WIRE_FORMAT = g15.WIRE_FORMAT
OUTPUT_FORMAT = g15.OUTPUT_FORMAT
RECORD_ORDERS = g15.RECORD_ORDERS
FENCE_FIELD_MEANINGS = g15.FENCE_FIELD_MEANINGS
REUSED_SHADERS = g15.REUSED_SHADERS
SPV_NAMES = g15.SPV_NAMES

ARM_SPECS = (
    ("S128", "stream", 128, "none"),
    ("H128", "fused", 128, "shared"),
    ("P128", "fused", 128, "private"),
    ("P167", "fused", 167, "private"),
)
ORDER_FORWARD = tuple(name for name, _, _, _ in ARM_SPECS)
ORDER_REVERSE = tuple(reversed(ORDER_FORWARD))
PROCESS_ORDER = ORDER_FORWARD + ORDER_REVERSE
RECORDS_PER_TIER = len(ORDER_FORWARD) * len(RECORD_ORDERS)
RECORDS_PER_SIZE = RECORDS_PER_TIER

PAIRS = (
    {"label": "B128_S128_to_P128", "a": "P128", "b": "S128",
     "strip_rows": 128, "same_strip_height": True},
    {"label": "B128_P128_to_H128", "a": "H128", "b": "P128",
     "strip_rows": 128, "same_strip_height": True},
    {"label": "B128_S128_to_H128", "a": "H128", "b": "S128",
     "strip_rows": 128, "same_strip_height": True},
    {"label": "P167_to_P128", "a": "P167", "b": "P128",
     "strip_rows": 167, "same_strip_height": False},
    {"label": "P167_to_S128", "a": "P167", "b": "S128",
     "strip_rows": 167, "same_strip_height": False},
)

# Original host protections: kMaxDim=4096, kMaxPixels=4194304, input 128 MiB,
# per-allocation/total requested 256 MiB, fused rows 167, shared 49152 B.
HOST_LIMITS = {
    "max_dim": 4096,
    "max_pixels": 4194304,
    "max_input_file_bytes": 128 * 1024 * 1024,
    "max_allocation_bytes": 256 * 1024 * 1024,
    "max_total_requested_bytes": 256 * 1024 * 1024,
    "max_fused_rows": 167,
    "max_compute_shared_memory_bytes": 49152,
}
HIGHRES_LIMITS = {
    **HOST_LIMITS,
    "workgroup_size": 64,
    "alignment_bytes": 16,
}
HIGHRES_CANDIDATES = (
    (2048, 2048), (2048, 1024), (1024, 2048),
    (4096, 1024), (1024, 4096),
    (2047, 2048), (2048, 2047),
    (3072, 1024), (1024, 3072),
    (4096, 4096), (8192, 512),
)

HOST_ONLY_LIMIT_CHANGE = (
    "kMaxPixels=4194304ULL and single-axis 1023/1024/1025/1031 width or "
    "height variation around 1024 (7 tiers); IIR10IN1 wire, "
    "DIR10_READY/G/DIR10_DRAINED/X handshake, shader loading, barriers and "
    "stats unchanged")
HOST_DERIVATION = (
    "prepare reuses iir16_gpu.derive_host_source (which reuses iir15/iir12 "
    "strict anchors) then strict-anchors the square guard to allow "
    "single-axis 1023/1024/1025/1031 width or height variation around 1024; "
    "no full old-host copy is kept in iir17/")
_I16_GUARD = (
    "    if (in.width != in.height ||\n"
    "        (in.width != 512u && in.width != 1024u && in.width != 2048u && "
    "in.width != 1031u)) {\n"
    "        throw std::runtime_error(\"DIR-16 only supports "
    "512/1024/2048/1031 squares\");\n"
    "    }\n")
_I17_GUARD = (
    "    if (!((in.width == 1024u &&\n"
    "           (in.height == 1023u || in.height == 1024u ||\n"
    "            in.height == 1025u || in.height == 1031u)) ||\n"
    "          (in.height == 1024u &&\n"
    "           (in.width == 1023u || in.width == 1024u ||\n"
    "            in.width == 1025u || in.width == 1031u)))) {\n"
    "        throw std::runtime_error(\"DIR-17 only supports single-axis "
    "1023/1024/1025/1031 width or height variation around 1024\");\n"
    "    }\n")

wire_header_bytes = g16.wire_header_bytes
wire_header_metadata = g16.wire_header_metadata
streaming_compare = g16.streaming_compare
compare_files = g16.streaming_compare
compare = g16.streaming_compare
endpoint_tail_seam_report_files = g16.endpoint_tail_seam_report_files
file_sha256 = g16.file_sha256
sha256_bytes = g16.sha256_bytes
_is_finite_number = g15._is_finite_number
_validate_arm_caps = g16._validate_arm_caps
explicit_allocations = g16.explicit_allocations
shared_memory_headroom = g16.shared_memory_headroom
recompute_shared_headroom = g16.recompute_shared_headroom
full_card_headroom_from_stats = g16.full_card_headroom_from_stats
heap_budget_snapshot_from_stats = g16.heap_budget_snapshot_from_stats
_sample_value = g16._sample_value

CARD_HEADROOM_FIELD_MEANINGS = dict(g16.CARD_HEADROOM_FIELD_MEANINGS)
CARD_HEADROOM_FIELD_MEANINGS.pop("shared_plus_dedicated_mib", None)
CARD_HEADROOM_FIELD_MEANINGS["shared_plus_dedicated_upper_bound_mib"] = (
    "sample.shared + sample.peak; sampled at different times so this is "
    "only an upper bound, not a simultaneous peak")
MEMORY_SAMPLE_FIELD_MEANINGS = dict(g16.MEMORY_SAMPLE_FIELD_MEANINGS)
MEMORY_SAMPLE_FIELD_MEANINGS.pop("shared_plus_dedicated_mib", None)
MEMORY_SAMPLE_FIELD_MEANINGS["shared_plus_dedicated_upper_bound_mib"] = (
    "sample.shared + sample.peak; sampled at different times so this is "
    "only an upper bound, not a simultaneous peak")


def _close(a, b):
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def _strict_group(specs, name, *, positive=False, nonnegative=False):
    values = []
    errors = []
    for label, raw, scale in specs:
        if raw is None:
            continue
        if type(raw) not in (int, float) or not _is_finite_number(
                raw, positive=positive, nonnegative=nonnegative):
            errors.append("%s_invalid_%s" % (name, label))
            continue
        value = float(raw) * scale
        if positive and value <= 0:
            errors.append("%s_invalid_%s" % (name, label))
            continue
        if nonnegative and value < 0:
            errors.append("%s_invalid_%s" % (name, label))
            continue
        values.append((label, value))
    if not values and not errors:
        errors.append("%s_missing" % name)
        return None, errors
    if errors:
        return None, errors
    first_label, first = values[0]
    for label, value in values[1:]:
        if not _close(first, value):
            errors.append("%s_conflict_%s_vs_%s"
                          % (name, first_label, label))
    if errors:
        return None, errors
    return first, []


def _timing_groups(record):
    stats = record.get("stats") if isinstance(record.get("stats"), dict) else {}
    row = record.get("row") if isinstance(record.get("row"), dict) else {}
    sample = record.get("sample") if isinstance(record.get("sample"), dict) else {}
    timing = record.get("timing") if isinstance(record.get("timing"), dict) else {}
    stats_timing = (stats.get("timing")
                    if isinstance(stats.get("timing"), dict) else {})
    return {
        "submit": [
            ("submit_to_fence_ms", record.get("submit_to_fence_ms"), 1.0),
            ("submitMs", record.get("submitMs"), 1.0),
            ("stats.timing.elapsed_ms", stats_timing.get("elapsed_ms"), 1.0),
            ("row.submitMs", row.get("submitMs"), 1.0),
            ("timing.elapsed_ms", timing.get("elapsed_ms"), 1.0),
        ],
        "g_to_drained": [
            ("g_to_drained_ms", record.get("g_to_drained_ms"), 1.0),
            ("wallMs", record.get("wallMs"), 1.0),
            ("timing.g_to_drained_ms", timing.get("g_to_drained_ms"), 1.0),
            ("stats.timing.g_to_drained_ms",
             stats_timing.get("g_to_drained_ms"), 1.0),
        ],
        "total": [
            ("total_elapsed_ms", record.get("total_elapsed_ms"), 1.0),
            ("totalMs", record.get("totalMs"), 1.0),
            ("elapsed_sec", record.get("elapsed_sec"), 1000.0),
            ("sample.elapsedSec", sample.get("elapsedSec"), 1000.0),
            ("timing.total_elapsed_ms",
             timing.get("total_elapsed_ms"), 1.0),
            ("stats.timing.total_elapsed_ms",
             stats_timing.get("total_elapsed_ms"), 1.0),
        ],
        "drained_to_exit": [
            ("drained_to_exit_ms", record.get("drained_to_exit_ms"), 1.0),
            ("exit_after_drained_ms",
             record.get("exit_after_drained_ms"), 1.0),
        ],
    }


def _record_timing_checked(record):
    if not isinstance(record, dict):
        return None, None, None, None, ["record_not_object"]
    groups = _timing_groups(record)
    submit, se = _strict_group(groups["submit"], "submit", positive=True)
    g_to_drained, ge = _strict_group(
        groups["g_to_drained"], "g_to_drained", positive=True)
    total, te = _strict_group(groups["total"], "total", positive=True)
    drained_specs = [s for s in groups["drained_to_exit"]
                     if s[1] is not None]
    if drained_specs:
        drained, de = _strict_group(
            drained_specs, "drained_to_exit", nonnegative=True)
    else:
        drained, de = None, []
    errors = se + ge + te + de
    return submit, g_to_drained, total, drained, errors


def _record_timing(record):
    submit, g_to_drained, total, drained, errors = (
        _record_timing_checked(record))
    if errors:
        raise ValueError(";".join(errors))
    return submit, g_to_drained, total, drained


def _record_peak_checked(record):
    if not isinstance(record, dict):
        return None, ["record_not_object"]
    sample = record.get("sample") if isinstance(record.get("sample"), dict) else {}
    specs = [
        ("dedicated_peak_mib", record.get("dedicated_peak_mib"), 1.0),
        ("process_peak_mib", record.get("process_peak_mib"), 1.0),
        ("peak", record.get("peak"), 1.0),
        ("sample.peak", sample.get("peak"), 1.0),
    ]
    present = [s for s in specs if s[1] is not None]
    if not present:
        return None, []
    return _strict_group(present, "peak", positive=True)


def _get_record_peak(record):
    peak, errors = _record_peak_checked(record)
    if errors:
        raise ValueError(";".join(errors))
    return peak


def _host_peaks_checked(record):
    if not isinstance(record, dict):
        return None, None, ["record_not_object"]
    stats = record.get("stats") if isinstance(record.get("stats"), dict) else {}
    row = record.get("row") if isinstance(record.get("row"), dict) else {}
    local_specs = [
        ("record.device_local_peak_bytes",
         record.get("device_local_peak_bytes"), 1.0),
        ("stats.device_local_peak_bytes",
         stats.get("device_local_peak_bytes"), 1.0),
        ("row.local", row.get("local"), 1.0),
        ("record.local", record.get("local"), 1.0),
        ("stats.local", stats.get("local"), 1.0),
    ]
    total_specs = [
        ("record.device_memory_peak_bytes",
         record.get("device_memory_peak_bytes"), 1.0),
        ("stats.device_memory_peak_bytes",
         stats.get("device_memory_peak_bytes"), 1.0),
        ("row.total", row.get("total"), 1.0),
        ("record.total", record.get("total"), 1.0),
        ("stats.total", stats.get("total"), 1.0),
    ]
    local_present = [s for s in local_specs if s[1] is not None]
    total_present = [s for s in total_specs if s[1] is not None]
    local, le = _strict_group(
        local_present, "local_peak", positive=True) if local_present else (
            None, ["local_peak_missing"])
    total, te = _strict_group(
        total_present, "total_peak", positive=True) if total_present else (
            None, ["total_peak_missing"])
    errors = le + te
    if local is not None and total is not None and local > total:
        errors.append("local_exceeds_total")
    return local, total, errors


def _get_record_host_peaks(record):
    local, total, errors = _host_peaks_checked(record)
    if errors:
        raise ValueError(";".join(errors))
    return local, total


def tier_id(width, height) -> str:
    return "%dx%d" % (width, height)


def _parse_tier(width_or_tier, height=None):
    if height is None:
        if isinstance(width_or_tier, (tuple, list)) and len(width_or_tier) == 2:
            width, height = width_or_tier
        elif isinstance(width_or_tier, str):
            parts = width_or_tier.lower().replace("_", "x").split("x")
            if len(parts) != 2:
                raise ValueError("bad tier label")
            width, height = int(parts[0]), int(parts[1])
        else:
            raise ValueError("bad tier specification")
    else:
        width, height = width_or_tier, height
    if (type(width) is not int or type(height) is not int
            or (width, height) not in PREREGISTERED_TIERS):
        raise ValueError(
            "DIR-17 only supports single-axis 1023/1024/1025/1031 width or "
            "height variation around 1024")
    return width, height


def derive_host_source(source_text: str) -> str:
    """Reuse iir16 strict derivation, then strict-anchor rectangular guard."""
    derived = g16.derive_host_source(source_text)
    if derived.count(_I16_GUARD) != 1:
        raise ValueError("strict iir16 square guard not found exactly once")
    derived = derived.replace(_I16_GUARD, _I17_GUARD, 1)
    if derived.count(_I17_GUARD) != 1:
        raise ValueError("derived iir17 rectangular guard count mismatch")
    if derived.count("constexpr uint64_t kMaxPixels = 4194304ULL;") != 1:
        raise ValueError("derived kMaxPixels anchor count mismatch")
    if "1000000ULL" in derived:
        raise ValueError("old kMaxPixels anchor still present")
    if "DIR-16 only supports 512/1024/2048/1031 squares" in derived:
        raise ValueError("old DIR-16 square guard still present")
    if "in.width != in.height" in derived:
        raise ValueError("old square-equality guard still present")
    return derived


def arm_definition(name, width, height) -> dict:
    width, height = _parse_tier(width, height)
    spec = next((s for s in ARM_SPECS if s[0] == name), None)
    if spec is None:
        raise ValueError("unknown arm: %s" % name)
    _, mode, strip_rows, storage = spec
    if mode not in ("stream", "fused"):
        raise ValueError("bad mode")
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
    horizontal_tail_rows = geom["last_strip_rows"]
    horizontal_tail_lanes = 3 * horizontal_tail_rows
    horizontal_tail_groups = (horizontal_tail_lanes + 63) // 64
    horizontal_tail_idle = horizontal_tail_groups * 64 - horizontal_tail_lanes
    vertical_groups = (3 * width + 63) // 64
    vertical_idle = vertical_groups * 64 - 3 * width
    max_dispatch_groups_x = max(
        horizontal_strip_groups, horizontal_full_groups,
        horizontal_tail_groups, vertical_groups)
    shared_limit = HOST_LIMITS["max_compute_shared_memory_bytes"]
    shared_bytes = 64 * 4 * strip_rows if storage == "shared" else 0
    shared_headroom = shared_limit - shared_bytes
    strips = geom["strip_count"]
    tail_start_y = (strips - 1) * strip_rows
    tail_rows = height - tail_start_y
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
    tid = tier_id(width, height)
    return {
        "name": name,
        "tier_id": tid,
        "width": width,
        "height": height,
        "mode": mode,
        "strip_rows": strip_rows,
        "storage": storage,
        "required": True,
        "strip_count": strips,
        "tail": tail_rows,
        "last_strip_rows": tail_rows,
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
        "vertical_groups": vertical_groups,
        "vertical_idle_invocations": vertical_idle,
        "horizontal_full_groups": horizontal_full_groups,
        "horizontal_full_idle_invocations": (
            horizontal_full_groups * 64 - 3 * height),
        "p_bytes": geom["p_bytes"],
        "words": geom["n_values"],
        "input_bytes": input_bytes,
        "input_file": "input_b%d.bin" % strip_rows,
        "expected_file": "expected.bin",
        "spv_dir": "tiers/%s/arms/%s/spv" % (tid, name),
        "shader_source": (
            "tiers/%s/arms/%s/shader.comp" % (tid, name)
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
    width, height = _parse_tier(width, height)
    return [arm_definition(name, width, height) for name in ORDER_FORWARD]


def size_definition(width, height) -> dict:
    width, height = _parse_tier(width, height)
    arms = arm_definitions(width, height)
    tid = tier_id(width, height)
    return {
        "tier_id": tid,
        "size": tid,
        "width": width,
        "height": height,
        "pixels": width * height,
        "tier_index": PREREGISTERED_TIERS.index((width, height)) + 1,
        "axis_values": list(AXIS_VALUES),
        "width_axis": width in AXIS_VALUES,
        "height_axis": height in AXIS_VALUES,
        "width_variation": (width, height) in WIDTH_VARIATION_TIERS,
        "height_variation": (width, height) in HEIGHT_VARIATION_TIERS,
        "width_only_variation": (
            (width, height) in WIDTH_VARIATION_TIERS and width != 1024),
        "height_only_variation": (
            (width, height) in HEIGHT_VARIATION_TIERS and height != 1024),
        "square": width == height,
        "rectangular": width != height,
        "arms": arms,
        "arm_names": [a["name"] for a in arms],
        "orders": list(RECORD_ORDERS),
        "roles": list(ORDER_FORWARD),
        "process_order": list(PROCESS_ORDER),
        "order": list(PROCESS_ORDER),
        "records_per_tier": RECORDS_PER_TIER,
        "input_files": ["input_b128.bin", "input_b167.bin"],
        "expected_file": "expected.bin",
        "wire_header_file": "wire_header.bin",
        "no_spill_or_bandwidth_claim": True,
    }


def tier_definition(width_or_tier, height=None) -> dict:
    width, height = _parse_tier(width_or_tier, height)
    return size_definition(width, height)


def preregistration_payload() -> dict:
    return {
        "schema": "iir17-preregistration-v1",
        "tree": TREE,
        "synthetic_only": True,
        "axis_values": list(AXIS_VALUES),
        "tier_count": len(PREREGISTERED_TIERS),
        "tier_ids": list(TIER_IDS),
        "width_variation_tier_ids": [
            tier_id(w, h) for w, h in WIDTH_VARIATION_TIERS],
        "height_variation_tier_ids": [
            tier_id(w, h) for w, h in HEIGHT_VARIATION_TIERS],
        "square_tier_ids": [
            tier_id(w, h) for w, h in SQUARE_TIERS],
        "arms": list(ORDER_FORWARD),
        "orders": list(RECORD_ORDERS),
        "records_per_tier": RECORDS_PER_TIER,
        "expected_total_records": (
            len(PREREGISTERED_TIERS) * RECORDS_PER_TIER),
        "process_order": list(PROCESS_ORDER),
        "single_axis_only": True,
        "width_height_independent": False,
        "fp32_full_frame_endpoint_tail_seam": True,
        "promotion_rule": (
            "coordinator drives per-tier GPU order and independent review "
            "enforces promotion after each complete 8-process tier; this tool "
            "records preregistration metadata and recomputes by key only, "
            "does not perform or enforce promotion; no skip/mix/backfill/"
            "partial promotion"),
        "order_enforcement": (
            "coordinator driver and independent review; tool recomputes by "
            "key only"),
        "tool_promotion_role": "none",
        "stop_on_first_error": True,
        "no_mixing_or_backfill": True,
        "independent_review_required": True,
        "execution_owner": (
            "coordinator experiment_gate original double locks; D17-* "
            "per-tier independent release; tool static only"),
        "static_only_tool": True,
        "reused_reference": REF_REUSE,
        "reused_host_derivation": HOST_DERIVATION,
        "no_spill_or_bandwidth_claim": True,
    }


def analysis_contract_payload() -> dict:
    return {
        "schema": "iir17-analysis-contract-v1",
        "compatible_with": "iir16 analysis_contract",
        "axis_values": list(AXIS_VALUES),
        "single_axis_only": True,
        "width_height_independent": False,
        "process_order": list(PROCESS_ORDER),
        "tier_count": len(PREREGISTERED_TIERS),
        "arms": list(ORDER_FORWARD),
        "orders": list(RECORD_ORDERS),
        "records_per_tier": RECORDS_PER_TIER,
        "record_batch": (
            "per tier exactly 8 unique records: 4 arms x forward/reverse in "
            "process order S128,H128,P128,P167,P167,P128,H128,S128, each "
            "record carries width and height; empty/incomplete/duplicate/"
            "wrong-label/missing-height/non-finite rejected"),
        "streaming_compare": (
            "same strict iir15/iir16 streaming_compare: rejects empty, "
            "non-word-multiple, size mismatch, short or incomplete reads, "
            "mismatch and non-finite words in either file; requires all "
            "words read"),
        "endpoint_tail_seam": (
            "full-frame FP32 first/last row, first/last column, tail strip "
            "and every strip seam exact report for single-axis rectangular "
            "width/height tiers around 1024"),
        "caps_checks_when_provided": [
            "max_compute_shared_memory_size >= required_shared_bytes "
            "(real device limit)",
            "max_compute_work_group_invocations >= 64 and "
            "max_workgroup_size_x >= 64",
            "max_workgroup_count_x >= horizontal strip/tail/full and "
            "vertical dispatch group bounds",
        ],
        "caps_storage_range_note": (
            "max_storage_buffer_range is checked by the coordinator, not "
            "this tool"),
        "shared_headroom": (
            "caps max_compute_shared_memory_size - required_shared_bytes "
            "per arm; no spill/occupancy inference"),
        "full_card_headroom": (
            "minimum sample.free MiB/bytes only; dedicated/shared peaks and "
            "heap budget snapshot are separate; never heap budget/size minus "
            "PID peak; no spill/occupancy/bandwidth inference"),
        "heap_budget_snapshot": (
            "device-local heap size/budget/usage snapshot separately "
            "reported; snapshot occupancy only, not full-card headroom, no "
            "qualification/promotion use"),
        "memory_samples": (
            "sample.peak dedicated peak, sample.shared process shared peak "
            "and sample.free full-card headroom minimum; sample.peak + "
            "sample.shared is only an upper bound because sampling times "
            "differ; no spill/occupancy/bandwidth inference"),
        "full_run_peak_headroom": (
            "recompute_tier_summary reports full_run (total elapsed/submit/"
            "G->D/outside and optional wallMs/elapsedSec sums), peak "
            "(dedicated/shared/host peaks and shared+dedicated upper bound) "
            "and headroom (sample.free minimum) separately per tier and "
            "overall; no promotion role"),
        "dedicated_peak": (
            "sample.peak MiB per arm/order; recompute_peak_deltas by tier/"
            "order/pair"),
        "explicit_allocations": (
            "allocation_model entries and totals per arm; measured allocs "
            "via validate_arm_stats"),
        "fence_renamed_field": (
            "g_to_drained_minus_submit_ms includes pre-submit overhead plus "
            "post-fence drain/ack; not pure post-fence drain"),
        "fence_time_guard": (
            "rejects g_to_drained + drained_to_exit > total_elapsed_ms"),
        "synonym_consistency": (
            "all synonymous timing and peak fields must be finite positive, "
            "unit-consistent and equal; host peaks require local <= total; "
            "conflicts are rejected instead of priority-selected; "
            "shared+dedicated is only an upper bound because sampling times "
            "differ"),
        "order_enforcement": (
            "coordinator driver and independent review; tool recomputes by "
            "key only and does not perform promotion"),
        "promotion_role": "none",
        "highres_prototype": (
            "iir17/iir17_budget.py executable offline explicit-buffer budget "
            "+ tile/chunk planner within original limits/protections; "
            "rejects empty/duplicate/invalid arms, invalid targets and "
            "non-integer tile inputs; separates compiled vs hypothetical "
            "tiled shared bytes; all tile plans are offline_planning_only; "
            "no GPU/subprocess/network; no spill/occupancy/bandwidth "
            "inference"),
        "no_spill_or_bandwidth_claim": True,
        "cpp_ref_subcommands": ["gen", "ref"],
        "cpp_ref_source": (
            "iir15/iir15_ref.cpp reused; no copy; no C++ compare (strict "
            "Python streaming_compare compatible)"),
    }


def highres_prototype_payload() -> dict:
    return {
        "module": "iir17/iir17_budget.py",
        "schema": "iir17-highres-budget-prototype-v1",
        "cli": [
            "python -B iir17/iir17_budget.py limits",
            "python -B iir17/iir17_budget.py full --width W --height H",
            "python -B iir17/iir17_budget.py plan --width W --height H "
            "[--arm P167] [--target-mib 64] [--tile-width TW "
            "--tile-height TH]",
            "python -B iir17/iir17_budget.py optimize --width W --height H "
            "[--arm P167] [--target-mib 64]",
            "python -B iir17/iir17_budget.py matrix [--target-mib 64]",
        ],
        "original_limits": dict(HIGHRES_LIMITS),
        "candidates": [list(t) for t in HIGHRES_CANDIDATES],
        "scope": (
            "offline explicit-buffer high-resolution budget and chunk/tile "
            "memory optimization prototype within original kMaxDim=4096/"
            "kMaxPixels=4194304/input 128MiB/allocation 256MiB/total 256MiB/"
            "fused rows 167/shared 49152/alignment 16; no GPU/subprocess/"
            "network; no spill/occupancy/bandwidth inference"),
        "host_guard_note": (
            "DIR-17 GPU host guard allows only single-axis 1023/1024/1025/"
            "1031 width or height variation around 1024 (7 tiers); "
            "high-resolution dims outside that set are offline planning only "
            "and require a future explicit host guard/release; this "
            "prototype does not bypass guards"),
        "no_spill_or_bandwidth_claim": True,
    }


def _validate_record_batch(records):
    errors = []
    index = {}
    per_tier_counts = {}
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
        height = rec.get("height")
        arm = rec.get("arm")
        order = rec.get("order")
        if (type(width) is not int or type(height) is not int
                or (width, height) not in PREREGISTERED_TIERS):
            errors.append("record_%d_bad_size_label" % pos)
            continue
        tid = tier_id(width, height)
        if type(arm) is not str or arm not in ORDER_FORWARD:
            errors.append("record_%d_bad_arm_label" % pos)
            continue
        if type(order) is not str or order not in RECORD_ORDERS:
            errors.append("record_%d_bad_order_label" % pos)
            continue
        if "tier_id" in rec and rec.get("tier_id") not in (None, tid):
            errors.append("record_%d_bad_tier_label" % pos)
            continue
        if "size" in rec:
            label = rec.get("size")
            if label not in (None, tid, [width, height], (width, height)):
                errors.append("record_%d_bad_size_string" % pos)
                continue
        key = (width, height, arm, order)
        if key in index:
            errors.append("duplicate_record_%s_%s_%s_%s" % key)
        else:
            index[key] = rec
        per_tier_counts[tid] = per_tier_counts.get(tid, 0) + 1
    if not index:
        if not errors:
            errors.append("empty_records")
        return index, errors
    for tid in TIER_IDS:
        if tid not in per_tier_counts:
            continue
        keys = {(k[2], k[3]) for k in index
                if tier_id(k[0], k[1]) == tid}
        missing = expected_keys - keys
        if missing:
            errors.append("incomplete_tier_%s_missing_%d"
                          % (tid, len(missing)))
        if len(keys) != len(expected_keys):
            errors.append("incomplete_tier_%s_unique_%d_not_8"
                          % (tid, len(keys)))
        if per_tier_counts[tid] != len(expected_keys):
            errors.append("tier_%s_record_count_%d_not_8"
                          % (tid, per_tier_counts[tid]))
    return index, errors


def _ordered_tiers(index):
    present = {(k[0], k[1]) for k in index}
    return [t for t in PREREGISTERED_TIERS if t in present]


def recompute_peak_deltas(records, pairs=None) -> dict:
    """Dedicated/shared sample peak deltas and host allocation peak deltas."""
    pair_list, pair_errors = g15._validate_pairs(
        PAIRS if pairs is None else pairs)
    index, batch_errors = _validate_record_batch(records)
    errors = list(pair_errors) + list(batch_errors)
    dedicated = {}
    host_local = {}
    host_total = {}
    for (width, height, arm, order), rec in sorted(index.items()):
        tid = tier_id(width, height)
        key = "%s:%s:%s" % (tid, arm, order)
        peak, peak_errors = _record_peak_checked(rec)
        if peak_errors:
            errors.extend("peak_%s_%s_%s_%s" % (e, tid, arm, order)
                          for e in peak_errors)
        elif peak is None:
            errors.append("missing_or_nonfinite_dedicated_peak_%s_%s_%s"
                          % (tid, arm, order))
        else:
            dedicated[key] = peak
        local, total, host_errors = _host_peaks_checked(rec)
        if host_errors:
            errors.extend("host_%s_%s_%s_%s" % (e, tid, arm, order)
                          for e in host_errors)
        if local is not None:
            host_local[key] = local
        if total is not None:
            host_total[key] = total
    tiers = _ordered_tiers(index)
    results = []
    for width, height in tiers:
        tid = tier_id(width, height)
        for pair in pair_list:
            entry = {
                "tier_id": tid,
                "width": width,
                "height": height,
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
                ra = index.get((width, height, pair["a"], order))
                rb = index.get((width, height, pair["b"], order))
                if ra is None or rb is None:
                    errors.append("missing_record_%s_%s_%s"
                                  % (tid, pair["label"], order))
                    continue
                ka = "%s:%s:%s" % (tid, pair["a"], order)
                kb = "%s:%s:%s" % (tid, pair["b"], order)
                pa, pb = dedicated.get(ka), dedicated.get(kb)
                if pa is not None and pb is not None:
                    entry["dedicated_peak_delta_mib_by_order"][order] = (
                        round(pa - pb, 6))
                la, lb = host_local.get(ka), host_local.get(kb)
                if la is not None and lb is not None:
                    entry["device_local_peak_delta_bytes_by_order"][order] = (
                        la - lb)
                ta, tb = host_total.get(ka), host_total.get(kb)
                if ta is not None and tb is not None:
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
        "tiers": [{"width": w, "height": h, "tier_id": tier_id(w, h)}
                  for w, h in tiers],
        "tier_ids": [tier_id(w, h) for w, h in tiers],
        "sizes": [[w, h] for w, h in tiers],
        "pairs": results,
        "records_per_tier": RECORDS_PER_TIER,
        "dedicated_peak_mib_by_key": dedicated,
        "host_device_local_peak_bytes_by_key": host_local,
        "host_device_memory_peak_bytes_by_key": host_total,
        "no_spill_or_bandwidth_claim": True,
    }


def recompute_fence_drain_cost(records) -> dict:
    """Recompute G-to-drained/fence/process cost for 8 records per tier."""
    index, batch_errors = _validate_record_batch(records)
    errors = list(batch_errors)
    derived = []
    for (width, height, arm, order), rec in sorted(index.items()):
        tid = tier_id(width, height)
        (submit, g_to_drained, total, drained_to_exit,
         timing_errors) = _record_timing_checked(rec)
        item = {
            "tier_id": tid, "width": width, "height": height,
            "arm": arm, "order": order,
            "submit_to_fence_ms": submit,
            "g_to_drained_ms": g_to_drained,
            "total_elapsed_ms": total,
        }
        if timing_errors:
            errors.extend("timing_%s_%s_%s_%s" % (e, tid, arm, order)
                          for e in timing_errors)
            item["valid"] = False
            derived.append(item)
            continue
        values = [submit, g_to_drained, total]
        if any(not _is_finite_number(v, positive=True) for v in values):
            errors.append("missing_or_nonfinite_timing_%s_%s_%s"
                          % (tid, arm, order))
            item["valid"] = False
            derived.append(item)
            continue
        if (drained_to_exit is not None
                and not _is_finite_number(drained_to_exit,
                                          nonnegative=True)):
            errors.append("nonfinite_drained_to_exit_%s_%s_%s"
                          % (tid, arm, order))
            item["valid"] = False
            derived.append(item)
            continue
        exit_exceeds_total = False
        if (drained_to_exit is not None
                and g_to_drained + drained_to_exit > total):
            errors.append("drained_to_exit_exceeds_total_%s_%s_%s"
                          % (tid, arm, order))
            exit_exceeds_total = True
        if not (0 < submit <= g_to_drained <= total):
            errors.append("timing_order_inequality_%s_%s_%s"
                          % (tid, arm, order))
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
        tid = item["tier_id"]
        key = "%s:%s:%s" % (tid, item["arm"], item["order"])
        by_key[key] = item
        if item.get("valid"):
            bucket = tier_totals.setdefault(tid, {
                "count": 0,
                "submit_to_fence_ms": 0.0,
                "g_to_drained_ms": 0.0,
                "g_to_drained_minus_submit_ms": 0.0,
                "outside_g_to_drained_ms": 0.0,
                "total_elapsed_ms": 0.0,
                "fence_drain_total_ms": 0.0,
            })
            bucket["count"] += 1
            bucket["submit_to_fence_ms"] += item["submit_to_fence_ms"]
            bucket["g_to_drained_ms"] += item["g_to_drained_ms"]
            bucket["g_to_drained_minus_submit_ms"] += (
                item["g_to_drained_minus_submit_ms"])
            bucket["outside_g_to_drained_ms"] += (
                item["outside_g_to_drained_ms"])
            bucket["total_elapsed_ms"] += item["total_elapsed_ms"]
            bucket["fence_drain_total_ms"] += item["fence_drain_total_ms"]
    return {
        "ok": not errors,
        "errors": errors,
        "records": derived,
        "by_key": by_key,
        "tier_totals_ms": tier_totals,
        "records_per_tier": RECORDS_PER_TIER,
        "field_meanings": dict(FENCE_FIELD_MEANINGS),
        "no_spill_or_bandwidth_claim": True,
    }


def recompute_card_headroom(records) -> dict:
    """Full-card headroom = minimum sample.free only; peaks/snapshot separate."""
    index, batch_errors = _validate_record_batch(records)
    errors = list(batch_errors)
    heap_snapshot_errors = []
    derived = []
    for (width, height, arm, order), rec in sorted(index.items()):
        tid = tier_id(width, height)
        peak, peak_errors = _record_peak_checked(rec)
        if peak_errors:
            errors.extend("peak_%s_%s_%s_%s" % (e, tid, arm, order)
                          for e in peak_errors)
            derived.append({"tier_id": tid, "width": width, "height": height,
                            "arm": arm, "order": order, "valid": False})
            continue
        if peak is None:
            errors.append("missing_or_nonfinite_dedicated_peak_%s_%s_%s"
                          % (tid, arm, order))
            derived.append({"tier_id": tid, "width": width, "height": height,
                            "arm": arm, "order": order, "valid": False})
            continue
        shared = _sample_value(rec, "shared")
        free = _sample_value(rec, "free")
        if shared is None:
            errors.append("missing_or_nonfinite_sample_shared_%s_%s_%s"
                          % (tid, arm, order))
        if free is None:
            errors.append("missing_or_nonfinite_sample_free_%s_%s_%s"
                          % (tid, arm, order))
        if shared is None or free is None:
            derived.append({"tier_id": tid, "width": width, "height": height,
                            "arm": arm, "order": order,
                            "dedicated_peak_mib": peak, "valid": False})
            continue
        working = _sample_value(rec, "working")
        preflight_free = _sample_value(rec, "preflightFree")
        sample_obj = rec.get("sample") if isinstance(rec, dict) else None
        for opt_key, opt_value in (("working", working),
                                   ("preflightFree", preflight_free)):
            if (isinstance(sample_obj, dict) and opt_key in sample_obj
                    and opt_value is None):
                errors.append("nonfinite_sample_%s_%s_%s_%s"
                              % (opt_key, tid, arm, order))
        snapshot = heap_budget_snapshot_from_stats(rec.get("stats"))
        peak_bytes = peak * 1024.0 * 1024.0
        item = {
            "tier_id": tid, "width": width, "height": height,
            "arm": arm, "order": order,
            "dedicated_peak_mib": peak,
            "dedicated_peak_bytes": peak_bytes,
            "shared_mib": shared,
            "shared_bytes": shared * 1024.0 * 1024.0,
            "shared_plus_dedicated_upper_bound_mib": shared + peak,
            "shared_plus_dedicated_upper_bound_note": (
                "sample.shared and sample.peak are sampled at different "
                "times; their sum is only an upper bound"),
            "full_card_headroom_mib": free,
            "full_card_headroom_bytes": free * 1024.0 * 1024.0,
            "full_card_free_mib": free,
            "full_card_free_bytes": free * 1024.0 * 1024.0,
            "full_card_headroom_definition": (
                "minimum sample.free MiB/bytes only; never heap budget/size "
                "minus PID peak"),
            "heap_snapshot_available": bool(snapshot.get("available")),
            "spill_or_occupancy_inference": "none",
            "valid": True,
        }
        if snapshot.get("available"):
            item.update({k: snapshot[k] for k in (
                "device_local_heap_count", "heap_size_bytes",
                "heap_budget_bytes", "heap_usage_snapshot_bytes",
                "heap_usage_is_peak", "snapshot_budget_minus_usage_bytes",
                "snapshot_size_minus_usage_bytes", "snapshot_note")})
        else:
            snap_errors = ["heap_snapshot_%s_%s_%s_%s"
                           % (e, tid, arm, order)
                           for e in snapshot.get("errors", ["unavailable"])]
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
        tid = item["tier_id"]
        key = "%s:%s:%s" % (tid, item["arm"], item["order"])
        by_key[key] = item
        if not item.get("valid"):
            continue
        bucket = tier_summary.setdefault(tid, {
            "count": 0,
            "max_dedicated_peak_mib": 0.0,
            "max_shared_mib": 0.0,
            "max_shared_plus_dedicated_upper_bound_mib": 0.0,
            "min_full_card_headroom_mib": None,
            "min_full_card_free_mib": None,
        })
        bucket["count"] += 1
        bucket["max_dedicated_peak_mib"] = max(
            bucket["max_dedicated_peak_mib"], item["dedicated_peak_mib"])
        bucket["max_shared_mib"] = max(
            bucket["max_shared_mib"], item["shared_mib"])
        bucket["max_shared_plus_dedicated_upper_bound_mib"] = max(
            bucket["max_shared_plus_dedicated_upper_bound_mib"],
            item["shared_plus_dedicated_upper_bound_mib"])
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
        "full_card_headroom_definition": (
            "minimum sample.free MiB/bytes only; never heap budget/size "
            "minus PID peak"),
        "heap_snapshot_ok": not heap_snapshot_errors,
        "heap_snapshot_errors": heap_snapshot_errors,
        "records_per_tier": RECORDS_PER_TIER,
        "field_meanings": dict(CARD_HEADROOM_FIELD_MEANINGS),
        "no_spill_or_bandwidth_claim": True,
        "qualification_role": "recompute_by_key_only_no_promotion",
    }


def recompute_memory_samples(records) -> dict:
    """Recompute dedicated/shared peaks and sample.free full-card headroom."""
    index, batch_errors = _validate_record_batch(records)
    errors = list(batch_errors)
    derived = []
    for (width, height, arm, order), rec in sorted(index.items()):
        tid = tier_id(width, height)
        peak = _sample_value(rec, "peak", positive=True)
        peak_checked, peak_errors = _record_peak_checked(rec)
        shared = _sample_value(rec, "shared")
        free = _sample_value(rec, "free")
        working = _sample_value(rec, "working")
        preflight_free = _sample_value(rec, "preflightFree")
        sample_obj = rec.get("sample") if isinstance(rec, dict) else None
        for opt_key, opt_value in (("working", working),
                                   ("preflightFree", preflight_free)):
            if (isinstance(sample_obj, dict) and opt_key in sample_obj
                    and opt_value is None):
                errors.append("nonfinite_sample_%s_%s_%s_%s"
                              % (opt_key, tid, arm, order))
        missing = []
        if peak is None:
            missing.append("peak")
        if shared is None:
            missing.append("shared")
        if free is None:
            missing.append("free")
        if missing:
            for name in missing:
                errors.append("missing_or_nonfinite_sample_%s_%s_%s_%s"
                              % (name, tid, arm, order))
            derived.append({"tier_id": tid, "width": width, "height": height,
                            "arm": arm, "order": order, "valid": False})
            continue
        if peak_errors:
            errors.extend("peak_%s_%s_%s_%s" % (e, tid, arm, order)
                          for e in peak_errors)
            derived.append({"tier_id": tid, "width": width, "height": height,
                            "arm": arm, "order": order, "valid": False})
            continue
        item = {
            "tier_id": tid, "width": width, "height": height,
            "arm": arm, "order": order,
            "dedicated_peak_mib": peak,
            "dedicated_peak_bytes": peak * 1024.0 * 1024.0,
            "shared_mib": shared,
            "shared_bytes": shared * 1024.0 * 1024.0,
            "full_card_headroom_mib": free,
            "full_card_headroom_bytes": free * 1024.0 * 1024.0,
            "full_card_headroom_definition": (
                "sample.free minimum only; never heap budget/size minus PID "
                "peak"),
            "full_card_free_mib": free,
            "full_card_free_bytes": free * 1024.0 * 1024.0,
            "shared_plus_dedicated_upper_bound_mib": shared + peak,
            "shared_plus_dedicated_upper_bound_note": (
                "sample.shared and sample.peak are sampled at different "
                "times; their sum is only an upper bound"),
            "sample_note": (
                "sample.peak is process dedicated peak; sample.shared is "
                "process shared peak; sample.free is full-card free memory "
                "snapshot; distinct from per-workgroup shared memory and heap "
                "budget"),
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
        tid = item["tier_id"]
        key = "%s:%s:%s" % (tid, item["arm"], item["order"])
        by_key[key] = item
        if not item.get("valid"):
            continue
        bucket = tier_summary.setdefault(tid, {
            "count": 0,
            "max_dedicated_peak_mib": 0.0,
            "max_shared_mib": 0.0,
            "max_shared_plus_dedicated_upper_bound_mib": 0.0,
            "min_full_card_free_mib": None,
            "min_full_card_headroom_mib": None,
        })
        bucket["count"] += 1
        bucket["max_dedicated_peak_mib"] = max(
            bucket["max_dedicated_peak_mib"], item["dedicated_peak_mib"])
        bucket["max_shared_mib"] = max(
            bucket["max_shared_mib"], item["shared_mib"])
        bucket["max_shared_plus_dedicated_upper_bound_mib"] = max(
            bucket["max_shared_plus_dedicated_upper_bound_mib"],
            item["shared_plus_dedicated_upper_bound_mib"])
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
        "full_card_headroom_definition": (
            "minimum sample.free MiB/bytes only; never heap budget/size "
            "minus PID peak"),
        "records_per_tier": RECORDS_PER_TIER,
        "field_meanings": dict(MEMORY_SAMPLE_FIELD_MEANINGS),
        "no_spill_or_bandwidth_claim": True,
        "qualification_role": "recompute_by_key_only_no_promotion",
    }


def recompute_tier_summary(records) -> dict:
    """Separate full-run totals, peak metrics and sample.free headroom."""
    peak_res = recompute_peak_deltas(records)
    fence_res = recompute_fence_drain_cost(records)
    mem_res = recompute_memory_samples(records)
    card_res = recompute_card_headroom(records)
    errors = []
    for label, res in (("peak", peak_res), ("fence", fence_res),
                       ("memory", mem_res), ("headroom", card_res)):
        for err in res.get("errors", []):
            errors.append("%s:%s" % (label, err))
    index, batch_errors = _validate_record_batch(records)
    if batch_errors:
        errors.extend("batch:%s" % e for e in batch_errors)
    tiers = _ordered_tiers(index)
    by_tier = {}
    for width, height in tiers:
        tid = tier_id(width, height)
        tier_records = [rec for key, rec in index.items()
                        if tier_id(key[0], key[1]) == tid]
        fence_items = [item for key, item in fence_res["by_key"].items()
                       if item.get("tier_id") == tid and item.get("valid")]
        mem_items = [item for key, item in mem_res["by_key"].items()
                     if item.get("tier_id") == tid and item.get("valid")]
        card_items = [item for key, item in card_res["by_key"].items()
                      if item.get("tier_id") == tid and item.get("valid")]
        full_run = {
            "record_count": len(fence_items),
            "total_elapsed_ms_sum": sum(
                item["total_elapsed_ms"] for item in fence_items),
            "submit_to_fence_ms_sum": sum(
                item["submit_to_fence_ms"] for item in fence_items),
            "g_to_drained_ms_sum": sum(
                item["g_to_drained_ms"] for item in fence_items),
            "g_to_drained_minus_submit_ms_sum": sum(
                item["g_to_drained_minus_submit_ms"]
                for item in fence_items),
            "outside_g_to_drained_ms_sum": sum(
                item["outside_g_to_drained_ms"] for item in fence_items),
            "wall_ms_sum": (
                sum(float(rec.get("wallMs"))
                    for rec in tier_records
                    if _is_finite_number(rec.get("wallMs"),
                                         nonnegative=True))
                if tier_records and all(
                    _is_finite_number(rec.get("wallMs"), nonnegative=True)
                    for rec in tier_records) else None),
            "sample_elapsed_sec_sum": (
                sum(float(rec["sample"]["elapsedSec"])
                    for rec in tier_records
                    if isinstance(rec.get("sample"), dict)
                    and _is_finite_number(
                        rec["sample"].get("elapsedSec"),
                        nonnegative=True))
                if tier_records and all(
                    isinstance(rec.get("sample"), dict)
                    and _is_finite_number(
                        rec["sample"].get("elapsedSec"), nonnegative=True)
                    for rec in tier_records) else None),
            "definition": (
                "full-run timing windows summed per tier; total_elapsed "
                "includes outside G->DRAINED, g_to_drained includes pre-submit "
                "and drain/ack; not pure compute"),
        }
        peak = {
            "max_dedicated_peak_mib": (
                max(item["dedicated_peak_mib"] for item in mem_items)
                if mem_items else None),
            "max_shared_mib": (
                max(item["shared_mib"] for item in mem_items)
                if mem_items else None),
            "max_shared_plus_dedicated_upper_bound_mib": (
                max(item["shared_plus_dedicated_upper_bound_mib"]
                    for item in mem_items)
                if mem_items else None),
            "shared_plus_dedicated_upper_bound_note": (
                "sample.shared and sample.peak are sampled at different "
                "times; their sum is only an upper bound"),
            "max_device_local_peak_bytes": (
                max((peak_res["host_device_local_peak_bytes_by_key"].get(
                    "%s:%s:%s" % (tid, arm, order), 0.0)
                    for arm in ORDER_FORWARD for order in RECORD_ORDERS
                    if "%s:%s:%s" % (tid, arm, order)
                    in peak_res["host_device_local_peak_bytes_by_key"]),
                    default=None)),
            "max_device_memory_peak_bytes": (
                max((peak_res["host_device_memory_peak_bytes_by_key"].get(
                    "%s:%s:%s" % (tid, arm, order), 0.0)
                    for arm in ORDER_FORWARD for order in RECORD_ORDERS
                    if "%s:%s:%s" % (tid, arm, order)
                    in peak_res["host_device_memory_peak_bytes_by_key"]),
                    default=None)),
            "definition": (
                "sample.peak dedicated process peak and sample.shared process "
                "shared peak separately; shared+dedicated is only an upper "
                "bound; host allocation peaks separate; no spill/occupancy "
                "inference"),
        }
        headroom = {
            "min_full_card_headroom_mib": (
                min(item["full_card_headroom_mib"] for item in card_items)
                if card_items else None),
            "min_full_card_headroom_bytes": (
                min(item["full_card_headroom_bytes"] for item in card_items)
                if card_items else None),
            "definition": (
                "minimum sample.free MiB/bytes only; never heap budget/size "
                "minus PID peak"),
        }
        heap_snapshot = {
            "heap_snapshot_ok": (
                all(item.get("heap_snapshot_available")
                    for item in card_items) if card_items else False),
            "snapshot_only": True,
            "not_full_card_headroom": True,
            "note": (
                "heap budget/usage snapshot occupancy is separate from "
                "full-card headroom and runtime protection; never used for "
                "promotion"),
        }
        by_tier[tid] = {
            "tier_id": tid,
            "width": width,
            "height": height,
            "record_count": len(tier_records),
            "full_run": full_run,
            "peak": peak,
            "headroom": headroom,
            "heap_snapshot": heap_snapshot,
        }
    overall = {
        "tier_count": len(tiers),
        "record_count": sum(v["record_count"] for v in by_tier.values()),
        "full_run": {
            "total_elapsed_ms_sum": sum(
                v["full_run"]["total_elapsed_ms_sum"]
                for v in by_tier.values()),
            "submit_to_fence_ms_sum": sum(
                v["full_run"]["submit_to_fence_ms_sum"]
                for v in by_tier.values()),
            "g_to_drained_ms_sum": sum(
                v["full_run"]["g_to_drained_ms_sum"]
                for v in by_tier.values()),
            "g_to_drained_minus_submit_ms_sum": sum(
                v["full_run"]["g_to_drained_minus_submit_ms_sum"]
                for v in by_tier.values()),
            "outside_g_to_drained_ms_sum": sum(
                v["full_run"]["outside_g_to_drained_ms_sum"]
                for v in by_tier.values()),
            "wall_ms_sum": (
                sum(v["full_run"]["wall_ms_sum"]
                    for v in by_tier.values())
                if by_tier and all(
                    v["full_run"]["wall_ms_sum"] is not None
                    for v in by_tier.values()) else None),
            "sample_elapsed_sec_sum": (
                sum(v["full_run"]["sample_elapsed_sec_sum"]
                    for v in by_tier.values())
                if by_tier and all(
                    v["full_run"]["sample_elapsed_sec_sum"] is not None
                    for v in by_tier.values()) else None),
            "definition": (
                "sum of per-tier full-run timing windows including optional "
                "wallMs and sample elapsedSec sums; not pure compute"),
        },
        "peak": {
            "max_dedicated_peak_mib": max(
                (v["peak"]["max_dedicated_peak_mib"]
                 for v in by_tier.values()
                 if v["peak"]["max_dedicated_peak_mib"] is not None),
                default=None),
            "max_shared_mib": max(
                (v["peak"]["max_shared_mib"] for v in by_tier.values()
                 if v["peak"]["max_shared_mib"] is not None),
                default=None),
            "max_shared_plus_dedicated_upper_bound_mib": max(
                (v["peak"]["max_shared_plus_dedicated_upper_bound_mib"]
                 for v in by_tier.values()
                 if v["peak"]["max_shared_plus_dedicated_upper_bound_mib"]
                 is not None),
                default=None),
            "max_device_local_peak_bytes": max(
                (v["peak"]["max_device_local_peak_bytes"]
                 for v in by_tier.values()
                 if v["peak"]["max_device_local_peak_bytes"] is not None),
                default=None),
            "max_device_memory_peak_bytes": max(
                (v["peak"]["max_device_memory_peak_bytes"]
                 for v in by_tier.values()
                 if v["peak"]["max_device_memory_peak_bytes"] is not None),
                default=None),
            "shared_plus_dedicated_upper_bound_note": (
                "sample.shared and sample.peak are sampled at different "
                "times; their sum is only an upper bound"),
            "definition": (
                "maximum per-tier sample dedicated/shared peaks, host "
                "allocation peaks and shared+dedicated upper bound; separate "
                "from heap snapshot"),
        },
        "headroom": {
            "min_full_card_headroom_mib": min(
                (v["headroom"]["min_full_card_headroom_mib"]
                 for v in by_tier.values()
                 if v["headroom"]["min_full_card_headroom_mib"] is not None),
                default=None),
            "min_full_card_headroom_bytes": min(
                (v["headroom"]["min_full_card_headroom_bytes"]
                 for v in by_tier.values()
                 if v["headroom"]["min_full_card_headroom_bytes"]
                 is not None),
                default=None),
            "definition": (
                "minimum sample.free across tiers only; never heap budget/"
                "size minus PID peak"),
        },
    }
    return {
        "ok": not errors,
        "errors": errors,
        "by_tier": by_tier,
        "tier_ids": [tier_id(w, h) for w, h in tiers],
        "overall": overall,
        "records_per_tier": RECORDS_PER_TIER,
        "qualification_role": "recompute_by_key_only_no_promotion",
        "order_enforcement": (
            "coordinator driver and independent review; tool recomputes by "
            "key only"),
        "promotion_role": "none",
        "no_spill_or_bandwidth_claim": True,
    }


def validate_arm_stats(arm: dict, stats: dict, caps=None) -> dict:
    result = g16.validate_arm_stats(arm, stats, caps)
    result["tier_id"] = tier_id(arm["width"], arm["height"])
    result["rectangular"] = arm["width"] != arm["height"]
    result["no_spill_or_bandwidth_claim"] = True
    return result


def tier_gpu_interface(width_or_tier, height=None, out_dir=None,
                       caps=None) -> dict:
    width, height = _parse_tier(width_or_tier, height)
    sd = size_definition(width, height)
    tid = sd["tier_id"]
    out = str(Path(out_dir)) if out_dir is not None else "<OUT>"
    processes = []
    for order, arm_names in (
            ("forward", ORDER_FORWARD), ("reverse", ORDER_REVERSE)):
        for arm_name in arm_names:
            arm = next(a for a in sd["arms"] if a["name"] == arm_name)
            input_file = "%s/tiers/%s/%s" % (out, tid, arm["input_file"])
            output_file = "%s/tiers/%s/arms/%s/%s.output.bin" % (
                out, tid, arm["name"], order)
            spv_dir = "%s/%s" % (out, arm["spv_dir"])
            stats_file = "%s/tiers/%s/arms/%s/%s.stats.json" % (
                out, tid, arm["name"], order)
            argv = [
                "<HOST>", arm["mode"],
                "--input", input_file,
                "--output", output_file,
                "--spv-dir", spv_dir,
                "--stats", stats_file,
            ]
            processes.append({
                "tier_id": tid,
                "width": width,
                "height": height,
                "order": order,
                "arm": arm["name"],
                "mode": arm["mode"],
                "strip_rows": arm["strip_rows"],
                "storage": arm["storage"],
                "required_shared_bytes": arm["required_shared_bytes"],
                "shared_headroom_bytes": arm["shared_headroom_bytes"],
                "input_file": input_file,
                "expected_file": "%s/tiers/%s/%s" % (
                    out, tid, arm["expected_file"]),
                "output_file": output_file,
                "stats_file": stats_file,
                "spv_dir": spv_dir,
                "argv": argv,
            })
    gen_template = [
        "<REF>", "gen",
        "--width", str(width), "--height", str(height),
        "--out-dir", "%s/tiers/%s" % (out, tid),
        "--wire-header", "%s/wire_header.bin" % out,
        "--strip-rows-list", "128,167",
        "--seed", str(SEED),
        "--stats", "%s/tiers/%s/gen_stats.json" % (out, tid),
    ]
    return {
        "schema": "iir17-tier-gpu-interface-v1",
        "tree": TREE,
        "tier_id": tid,
        "width": width,
        "height": height,
        "pixels": width * height,
        "tier_index": sd["tier_index"],
        "width_variation": sd["width_variation"],
        "height_variation": sd["height_variation"],
        "square": sd["square"],
        "rectangular": sd["rectangular"],
        "arms": sd["arm_names"],
        "roles": list(ORDER_FORWARD),
        "order": list(PROCESS_ORDER),
        "process_order": list(PROCESS_ORDER),
        "single_axis_only": True,
        "width_height_independent": False,
        "arm_specs": [
            {
                "name": arm["name"], "mode": arm["mode"],
                "strip_rows": arm["strip_rows"],
                "storage": arm["storage"],
                "required_shared_bytes": arm["required_shared_bytes"],
                "shared_headroom_bytes": arm["shared_headroom_bytes"],
            }
            for arm in sd["arms"]
        ],
        "orders": list(RECORD_ORDERS),
        "records_per_tier": RECORDS_PER_TIER,
        "host_exe": "bin/iir17_vulkan.exe",
        "handshake": {
            "ready_stdout": "DIR10_READY\n",
            "go_stdin": "G",
            "drained_stdout": "DIR10_DRAINED\n",
            "release_stdin": "X",
        },
        "processes": processes,
        "input_files": ["%s/tiers/%s/%s" % (out, tid, name)
                        for name in sd["input_files"]],
        "expected_file": "%s/tiers/%s/%s" % (
            out, tid, sd["expected_file"]),
        "wire_header_file": "%s/wire_header.bin" % out,
        "generation_command_template": gen_template,
        "build_commands_hint": (
            "iir17_gpu.build_commands(manifest_path, vulkan_include, "
            "tiers=['%s'], include_static=False)" % tid),
        "generation_commands_hint": (
            "iir17_gpu.generation_commands(manifest_path, tiers=['%s'])"
            % tid),
        "endpoint_tail_seam_spec": {
            "by_arm": {
                arm["name"]: arm["endpoints_tail_seams"]
                for arm in sd["arms"]
            },
            "report_function": "endpoint_tail_seam_report_files",
            "full_frame_fp32": True,
            "note": "first/last row, first/last column, tail strip and every "
                    "strip seam exact report for rectangular width/height",
        },
        "validation": {
            "record_schema": {
                "required": ["width", "height", "arm", "order", "stats",
                             "sample"],
                "arms": sd["arm_names"],
                "process_order": list(PROCESS_ORDER),
                "orders": list(RECORD_ORDERS),
                "records_per_tier": RECORDS_PER_TIER,
            },
            "record_batch": "per tier exactly 8 unique records: 4 arms x "
                            "forward/reverse; width and height required",
            "functions": [
                "arm_definition", "validate_arm_stats",
                "streaming_compare", "endpoint_tail_seam_report_files",
                "recompute_peak_deltas", "recompute_fence_drain_cost",
                "recompute_memory_samples", "recompute_card_headroom",
                "recompute_tier_summary",
            ],
            "full_run_peak_headroom": (
                "recompute_tier_summary separates full_run, peak and "
                "sample.free headroom per tier/overall"),
            "no_spill_or_bandwidth_claim": True,
        },
        "caps_checks": [
            "max_compute_shared_memory_size >= required_shared_bytes",
            "max_compute_work_group_invocations >= 64 and "
            "max_workgroup_size_x >= 64",
            "max_workgroup_count_x >= horizontal strip/tail/full and "
            "vertical dispatch group bounds",
            "max_storage_buffer_range checked by coordinator",
        ],
        "protections": {
            "host_limits": dict(HOST_LIMITS),
            "host_guard": {
                "axis_values": list(AXIS_VALUES),
                "single_axis_only": True,
                "width_height_independent": False,
                "message": "DIR-17 only supports single-axis "
                           "1023/1024/1025/1031 width or height variation "
                           "around 1024",
            },
            "no_subprocess_or_device_entry": True,
            "no_spill_or_bandwidth_claim": True,
        },
        "no_spill_or_bandwidth_claim": True,
    }


def tier_gpu_interfaces() -> list:
    return [tier_gpu_interface(w, h) for w, h in PREREGISTERED_TIERS]


def prepare(out_dir, tree=TREE) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "bin").mkdir(parents=True, exist_ok=True)
    (out / "host").mkdir(parents=True, exist_ok=True)
    origin_text = (_VRAM / HOST_ORIGIN).read_text(encoding="utf-8")
    host_text = derive_host_source(origin_text)
    (out / "host" / "iir17_vulkan.cpp").write_text(
        host_text, encoding="utf-8", newline="\n")
    header = wire_header_bytes()
    (out / "wire_header.bin").write_bytes(header)
    tiers_manifest = []
    for width, height in PREREGISTERED_TIERS:
        sd = size_definition(width, height)
        tid = sd["tier_id"]
        tier_dir = out / "tiers" / tid
        tier_dir.mkdir(parents=True, exist_ok=True)
        for arm in sd["arms"]:
            arm_dir = out / "tiers" / tid / "arms" / arm["name"]
            (arm_dir / "spv").mkdir(parents=True, exist_ok=True)
            if arm["mode"] == "fused":
                src = iir13.shader_source(arm["strip_rows"], arm["storage"])
                (arm_dir / "shader.comp").write_text(
                    src, encoding="utf-8", newline="\n")
        sd["wire_header_file"] = "wire_header.bin"
        sd["wire_header_sha256"] = sha256_bytes(header)
        sd["generation_plan"] = {
            "command_template": [
                "<REF>", "gen",
                "--width", str(width), "--height", str(height),
                "--out-dir", "<OUT>/tiers/%s" % tid,
                "--wire-header", "<OUT>/wire_header.bin",
                "--strip-rows-list", "128,167",
                "--seed", str(SEED),
                "--stats", "<OUT>/tiers/%s/gen_stats.json" % tid,
            ],
            "input_files": sd["input_files"],
            "expected_file": sd["expected_file"],
            "note": "coordinator runs reused iir15_ref gen under gate per "
                    "D17-* tier; reused reference supports arbitrary "
                    "width/height within original limits; no Python "
                    "large-array generation",
        }
        sd["run_plan"] = {
            "execution_owner": (
                "coordinator capture_vk10 (DIR-10 guard, double locks, "
                "forward/reverse independent processes, per-tier D17-* "
                "release, stop on first error); this tool has no "
                "subprocess/bare run/device entry"),
            "handshake": {
                "ready_stdout": "DIR10_READY\n",
                "go_stdin": "G",
                "drained_stdout": "DIR10_DRAINED\n",
                "release_stdin": "X",
            },
            "host_exe": "bin/iir17_vulkan.exe",
            "orders": list(RECORD_ORDERS),
            "process_order": list(PROCESS_ORDER),
            "order": list(PROCESS_ORDER),
            "records_per_tier": RECORDS_PER_TIER,
            "arm_processes": [
                {
                    "arm": a["name"],
                    "mode": a["mode"],
                    "strip_rows": a["strip_rows"],
                    "storage": a["storage"],
                    "required_shared_bytes": a["required_shared_bytes"],
                    "shared_headroom_bytes": a["shared_headroom_bytes"],
                    "input_file": "tiers/%s/%s" % (tid, a["input_file"]),
                    "spv_dir": a["spv_dir"],
                    "argv_template": [
                        "<HOST>", a["mode"],
                        "--input", "<OUT>/tiers/%s/%s"
                                   % (tid, a["input_file"]),
                        "--output", "<OUT>/tiers/%s/arms/%s/<ORDER>.output.bin"
                                    % (tid, a["name"]),
                        "--spv-dir", "<OUT>/" + a["spv_dir"],
                        "--stats", "<OUT>/tiers/%s/arms/%s/"
                                   "<ORDER>.stats.json" % (tid, a["name"]),
                    ],
                    "endpoints_tail_seams": a["endpoints_tail_seams"],
                }
                for a in sd["arms"]
            ],
            "tier_gpu_interface_hint": (
                "iir17_gpu.tier_gpu_interface(%d, %d)" % (width, height)),
        }
        tiers_manifest.append(sd)
    manifest = {
        "schema": INTERFACE_SCHEMA,
        "compatible_schema": COMPATIBLE_SCHEMA,
        "tree": tree,
        "tool": TOOL_NAME,
        "version": 1,
        "preregistration": preregistration_payload(),
        "axis_values": list(AXIS_VALUES),
        "tier_order": [list(t) for t in PREREGISTERED_TIERS],
        "tier_ids": list(TIER_IDS),
        "width_variation_tiers": [list(t) for t in WIDTH_VARIATION_TIERS],
        "height_variation_tiers": [list(t) for t in HEIGHT_VARIATION_TIERS],
        "square_tiers": [list(t) for t in SQUARE_TIERS],
        "tiers": tiers_manifest,
        "sizes": tiers_manifest,
        "input_spec": {
            "pattern": PATTERN,
            "seed": SEED,
            "channels": CHANNELS,
            "wire_format": WIRE_FORMAT,
            "output_format": OUTPUT_FORMAT,
            "wire_header_file": "wire_header.bin",
            "wire_header_sha256": sha256_bytes(header),
            "wire_header": wire_header_metadata(),
            "axis_values": list(AXIS_VALUES),
            "tier_ids": list(TIER_IDS),
            "note": "synthetic mixed FP32 seed 2026; single-axis width or "
                    "height variation around 1024 over 1023/1024/1025/1031; "
                    "same frame/"
                    "old_acc/coeffs/weights per tier, only header width/height/"
                    "strip_rows change",
        },
        "reused_host": {
            "source": HOST_SOURCE,
            "origin": HOST_ORIGIN,
            "derived_by": "strict anchor replacement reusing "
                          "iir16_gpu.derive_host_source",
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
            "host_exe": "bin/iir17_vulkan.exe",
            "ref_exe": "bin/iir17_ref.exe",
            "caps_exe": "bin/iir14_caps.exe",
            "host_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "<OUT>/host/iir17_vulkan.cpp -o "
                            "<OUT>/bin/iir17_vulkan.exe",
            "ref_compile": "g++ -std=c++20 -O2 -ffp-contract=off "
                           "-fno-fast-math -static -static-libgcc "
                           "-static-libstdc++ iir15/iir15_ref.cpp -o "
                           "<OUT>/bin/iir17_ref.exe",
            "caps_compile": "g++ -std=c++20 -O2 -static -static-libgcc "
                            "-static-libstdc++ -I <VULKAN_INCLUDE> "
                            "iir14/iir14_caps.cpp -o <OUT>/bin/iir14_caps.exe",
        },
        "analysis_contract": analysis_contract_payload(),
        "highres_prototype": highres_prototype_payload(),
        "limits": [
            "synthetic FP32 single-axis rectangular/square widths/heights "
            "variation around 1024 in 1023/1024/1025/1031 only; no "
            "product/private evidence",
            "reuses iir16 helpers/host derivation and iir15/iir15_ref.cpp "
            "gen/ref without copying big files; no iir17_ref.cpp or full "
            "old-host copy in iir17/",
            "pre-registered 7-tier single-axis order metadata; coordinator "
            "drives per-tier GPU order and independent review enforces "
            "promotion; tool recomputes by key only, no promotion role; stop "
            "on first error, no mixing/backfill",
            "full-frame FP32 endpoints/tail/seams for S128/H128/P128/P167 "
            "forward/reverse; 8 independent processes per tier",
            "no subprocess/bare GPU run/build/verify CLI/device/network in "
            "tools; coordinator experiment_gate/capture_vk10 owns all "
            "dynamic work",
            "full-card headroom uses sample.free minimum only; dedicated/"
            "shared peaks and heap budget snapshot are separate; never heap "
            "budget/size minus PID peak; no speculative register spill/"
            "occupancy/DRAM bandwidth/overflow claims",
            "highres prototype is offline explicit-buffer budget/tiling "
            "planner within original limits/protections; host guard only "
            "single-axis 1023/1024/1025/1031 around 1024; outside dims are "
            "offline planning only and need future explicit host guard/"
            "release",
            "max_storage_buffer_range checked by coordinator, not this tool",
        ],
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    return manifest


def _selected_tiers(manifest, tiers):
    if tiers is None:
        return None
    selected = set()
    for item in tiers:
        w, h = _parse_tier(item)
        selected.add(tier_id(w, h))
    return selected


def build_commands(manifest_path, vulkan_include, vram_root=None,
                   glslang="glslangValidator", gxx="g++", tiers=None,
                   include_static=True) -> list:
    manifest_path = Path(manifest_path).resolve()
    out = manifest_path.parent
    vram = Path(vram_root).resolve() if vram_root else _VRAM
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected = _selected_tiers(manifest, tiers)
    bin_dir = out / "bin"
    static_flags = ["-static", "-static-libgcc", "-static-libstdc++"]
    commands = []
    if include_static:
        commands.extend([
            [gxx, "-std=c++20", "-O2"] + static_flags
            + ["-I", str(vulkan_include), str(out / HOST_SOURCE),
               "-o", str(bin_dir / "iir17_vulkan.exe")],
            [gxx, "-std=c++20", "-O2", "-ffp-contract=off", "-fno-fast-math"]
            + static_flags
            + [str(vram / REF_SOURCE),
               "-o", str(bin_dir / "iir17_ref.exe")],
            [gxx, "-std=c++20", "-O2"] + static_flags
            + ["-I", str(vulkan_include), str(vram / CAPS_SOURCE),
               "-o", str(bin_dir / "iir14_caps.exe")],
        ])
    for tier in manifest["tiers"]:
        if selected is not None and tier["tier_id"] not in selected:
            continue
        for arm in tier["arms"]:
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


def generation_commands(manifest_path, ref_exe=None, tiers=None) -> list:
    manifest_path = Path(manifest_path).resolve()
    out = manifest_path.parent
    ref = str(Path(ref_exe).resolve()) if ref_exe else str(
        out / "bin" / "iir17_ref.exe")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected = _selected_tiers(manifest, tiers)
    commands = []
    for tier in manifest["tiers"]:
        if selected is not None and tier["tier_id"] not in selected:
            continue
        cmd = list(tier["generation_plan"]["command_template"])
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
        "docs": DOCS,
        "test": TEST_FILE,
        "ref_source": REF_SOURCE,
        "ref_origin": REF_ORIGIN,
        "ref_reuse": REF_REUSE,
        "host_source": HOST_SOURCE,
        "host_origin": HOST_ORIGIN,
        "host_derivation": HOST_DERIVATION,
        "caps_source": CAPS_SOURCE,
        "cli": {
            "prepare": "python -B iir17/iir17_gpu.py prepare --out <OUT>",
            "interface": "python -B iir17/iir17_gpu.py interface",
            "tier": "python -B iir17/iir17_gpu.py tier --width W --height H "
                    "[--out <OUT>]",
            "tiers": "python -B iir17/iir17_gpu.py tiers",
        },
        "build_commands": (
            "iir17_gpu.build_commands(manifest_path, vulkan_include, "
            "vram_root=None, glslang='glslangValidator', gxx='g++', "
            "tiers=None, include_static=True) -> list[list[str]]; per-tier "
            "filter via tiers=['1023x1024'] and include_static=False"),
        "generation_commands": (
            "iir17_gpu.generation_commands(manifest_path, ref_exe=None, "
            "tiers=None) -> list[list[str]] for reused iir15_ref gen per "
            "tier"),
        "tier_gpu_interface": (
            "iir17_gpu.tier_gpu_interface(width_or_tier, height=None, "
            "out_dir=None, caps=None) -> per-tier GPU interface with "
            "processes/argv/expected/endpoint specs/validation; "
            "tier_gpu_interfaces() returns all 7"),
        "offline_functions": [
            "tier_id", "derive_host_source", "arm_definition",
            "arm_definitions", "size_definition", "tier_definition",
            "preregistration_payload", "analysis_contract_payload",
            "highres_prototype_payload", "explicit_allocations",
            "shared_memory_headroom", "recompute_shared_headroom",
            "full_card_headroom_from_stats", "heap_budget_snapshot_from_stats",
            "recompute_card_headroom", "recompute_memory_samples",
            "recompute_peak_deltas", "recompute_fence_drain_cost",
            "recompute_tier_summary", "validate_arm_stats",
            "tier_gpu_interface", "tier_gpu_interfaces",
            "streaming_compare", "compare_files", "compare",
            "endpoint_tail_seam_report_files", "prepare", "build_commands",
            "generation_commands", "file_sha256", "interface_payload",
        ],
        "review_helper": "iir17/test_iir17._fake_stats",
        "preregistration": preregistration_payload(),
        "axis_values": list(AXIS_VALUES),
        "tier_order": [list(t) for t in PREREGISTERED_TIERS],
        "tier_ids": list(TIER_IDS),
        "width_variation_tiers": [list(t) for t in WIDTH_VARIATION_TIERS],
        "height_variation_tiers": [list(t) for t in HEIGHT_VARIATION_TIERS],
        "square_tiers": [list(t) for t in SQUARE_TIERS],
        "arms": list(ORDER_FORWARD),
        "single_axis_only": True,
        "width_height_independent": False,
        "process_order": list(PROCESS_ORDER),
        "arm_specs": [
            {"name": name, "mode": mode, "strip_rows": strip_rows,
             "storage": storage,
             "required_shared_bytes": 64 * 4 * strip_rows
             if storage == "shared" else 0}
            for name, mode, strip_rows, storage in ARM_SPECS
        ],
        "orders": list(RECORD_ORDERS),
        "records_per_tier": RECORDS_PER_TIER,
        "tiers": [
            {
                "tier_id": tier_id(w, h),
                "width": w,
                "height": h,
                "pixels": w * h,
                "tier_index": PREREGISTERED_TIERS.index((w, h)) + 1,
                "width_variation": (w, h) in WIDTH_VARIATION_TIERS,
                "height_variation": (w, h) in HEIGHT_VARIATION_TIERS,
                "square": w == h,
                "rectangular": w != h,
            }
            for w, h in PREREGISTERED_TIERS
        ],
        "host_limits": dict(HOST_LIMITS),
        "reused_host": {
            "source": HOST_SOURCE,
            "origin": HOST_ORIGIN,
            "derived_by": "strict anchor replacement reusing "
                          "iir16_gpu.derive_host_source",
            "derivation": HOST_DERIVATION,
            "only_limit_change": HOST_ONLY_LIMIT_CHANGE,
            "host_limits": dict(HOST_LIMITS),
        },
        "analysis_contract": analysis_contract_payload(),
        "highres_prototype": highres_prototype_payload(),
        "limits": [
            "synthetic FP32 single-axis rectangular/square widths/heights "
            "variation around 1024 in 1023/1024/1025/1031 only; no "
            "product/private evidence",
            "reuses iir16 helpers/host derivation and iir15/iir15_ref.cpp "
            "gen/ref without copying big files; no iir17_ref.cpp or full "
            "old-host copy in iir17/",
            "pre-registered 7-tier single-axis order metadata; coordinator "
            "drives per-tier GPU order and independent review enforces "
            "promotion; tool recomputes by key only, no promotion role; stop "
            "on first error, no mixing/backfill",
            "full-frame FP32 endpoints/tail/seams for S128/H128/P128/P167 "
            "forward/reverse; 8 independent processes per tier",
            "no subprocess/bare GPU run/build/verify CLI/device/network in "
            "tools; coordinator experiment_gate/capture_vk10 owns all "
            "dynamic work",
            "full-card headroom uses sample.free minimum only; dedicated/"
            "shared peaks and heap budget snapshot are separate; never heap "
            "budget/size minus PID peak; no speculative register spill/"
            "occupancy/DRAM bandwidth/overflow claims",
            "highres prototype is offline explicit-buffer budget/tiling "
            "planner within original limits/protections; host guard only "
            "single-axis 1023/1024/1025/1031 around 1024; outside dims are "
            "offline planning only and need future explicit host guard/"
            "release",
            "max_storage_buffer_range checked by coordinator, not this tool",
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
    p_tier = sub.add_parser("tier")
    p_tier.add_argument("--width", type=int, required=True)
    p_tier.add_argument("--height", type=int, required=True)
    p_tier.add_argument("--out", default=None)
    sub.add_parser("tiers")
    args = parser.parse_args(argv)
    if args.command == "interface":
        print(json.dumps(interface_payload(), indent=2, sort_keys=True))
        return 0
    if args.command == "prepare":
        manifest = prepare(args.out, tree=args.tree)
        print(json.dumps({
            "ok": True, "out": str(Path(args.out).resolve()),
            "tier_ids": [t["tier_id"] for t in manifest["tiers"]],
            "manifest": str((Path(args.out) / "manifest.json").resolve()),
        }, indent=2, sort_keys=True))
        return 0
    if args.command == "tier":
        print(json.dumps(tier_gpu_interface(args.width, args.height,
                                            out_dir=args.out),
                         indent=2, sort_keys=True))
        return 0
    if args.command == "tiers":
        print(json.dumps({
            "axis_values": list(AXIS_VALUES),
            "tier_ids": list(TIER_IDS),
            "width_variation_tier_ids": [
                tier_id(w, h) for w, h in WIDTH_VARIATION_TIERS],
            "height_variation_tier_ids": [
                tier_id(w, h) for w, h in HEIGHT_VARIATION_TIERS],
            "square_tier_ids": [
                tier_id(w, h) for w, h in SQUARE_TIERS],
        }, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
