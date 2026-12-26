#!/usr/bin/env python3
"""DIR-23 anonymous device-record validation and recomputation.

Static synthetic checks only.  Consumes anonymous records in the schema
emitted by diag23.device_diag; never touches a device, process, connection,
private material, raw log or file outside the module, and never writes files.
"""
from __future__ import annotations

from fractions import Fraction
import json
import math
import re
import statistics

SCHEMA = "diag23-device-run-v1"
DIAGNOSTIC_SCHEMA = "diag23-device-diagnostic-v1"
SENSITIVITY_SCHEMA = "diag23-device-sensitivity-v1"
FIXED_WIDTH = 512
FIXED_HEIGHT = 512
FIXED_STRIP_ROWS = 85
FIXED_OUTPUT_BYTES = 3 * 512 * 512 * 4
FIXED_OUTPUT_WORDS = 3 * 512 * 512
CONTENTION_BYTES = 1024 * 1024
OVERLAP_ERROR_NS = 100000
CAP_BYTES = 256 * 1024 * 1024
FENCE_TIMEOUT_NS = 30 * 1000 * 1000 * 1000
HANDSHAKE = ("DIR10_READY", "G", "DIR10_DRAINED", "X")
BLOCK_ORDERS = ("INC", "ICN", "NIC", "NCI", "CIN", "CNI")
SENSITIVITY_ORDERS = ("IC", "CI", "CI", "IC", "IC", "CI")
VERIFICATION_OWNER = "coordinator separate in-place proof"
OVERLAP_SCOPE = "command_window_top_bottom_timestamp_intersection"
TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
PREREQUISITE_ENFORCER = "coordinator_block_runner"
SAMPLING_ENFORCER = "coordinator_block_runner"
VALIDATION_ENFORCER = "existing iir18/iir21 validators"
RECORD_KEYS = (
    "schema", "fixed_workload", "queue", "contention", "timestamps",
    "metrics", "fences", "drain", "reclaim", "resource_caps",
    "prerequisite_policy", "sampling_policy", "validation_policy",
    "expected_handshake", "handshake_verification_in_stats",
    "output_verification_in_stats", "verification_owner",
)
PREREQUISITE_POLICY_KEYS = (
    "required_consecutive_same_type_points", "same_type_required",
    "aligned_required", "enforced_by", "measured_here", "proves_passed",
)
SAMPLING_POLICY_KEYS = (
    "design_required", "independent_on_off_required",
    "legacy_5ms_required", "legacy_25ms_required",
    "legacy_warning_parity_required", "pair_open_interval_5pct_required",
    "balanced_required", "enforced_by", "measured_here", "proves_passed",
)
VALIDATION_POLICY_KEYS = (
    "fixed_512_exact_required", "original_caps_preserved_required",
    "original_stats_fields_preserved_required",
    "iir21_breakdown_preserved_required", "enforced_by",
    "measured_here", "proves_passed",
)
FIXED_KEYS = (
    "tier", "mode", "version", "single_run", "output_bytes", "output_words",
)
TIER_KEYS = ("width", "height", "strip_rows")
QUEUE_KEYS = (
    "same_family", "family_index", "family_queue_count",
    "foreground_queue_index", "contention_queue_index",
)
CONTENTION_KEYS = (
    "enabled", "kind", "bytes", "added_work_bytes", "fill_value",
    "independent_buffer", "single_submission", "submissions", "commands",
)
TIMESTAMP_KEYS = (
    "host_clock", "host", "gpu_available", "gpu_timestamp_domain",
    "gpu_timestamp_period_ns", "gpu_timestamp_valid_bits", "gpu", "overlap",
)
HOST_KEYS = (
    "fg_submit_start_ns", "fg_submit_end_ns", "fg_fence_end_ns",
    "contention_submit_start_ns", "contention_submit_end_ns",
    "contention_fence_end_ns",
)
GPU_KEYS = (
    "fg_start_ns", "fg_end_ns", "contention_start_ns", "contention_end_ns",
)
OVERLAP_KEYS = (
    "timestamp_source", "command_window_overlap_ns", "overlap_error_ns",
    "command_window_overlap_exceeds_error", "execution_unit_parallelism",
    "parallelism_proven", "queued_only",
)
METRIC_KEYS = (
    "foreground_work_bytes", "foreground_work_words",
    "foreground_launch_to_complete_ms", "gpu_time_ms", "throughput",
    "queue_latency_ns", "queue_latency_available", "queue_latency_note",
)
THROUGHPUT_KEYS = (
    "basis", "bytes_per_ms", "words_per_ms", "gpu_bytes_per_ms",
    "gpu_words_per_ms",
)
FENCE_KEYS = ("fg_wait_ms", "contention_wait_ms", "timeout_ns",
              "both_signaled")
DRAIN_KEYS = ("fg_idle_ms", "contention_idle_ms", "both_idle")
RECLAIM_KEYS = ("contention_reclaimed", "reclaim_ms",
                "foreground_release")
CAP_KEYS = (
    "cap_bytes", "foreground_peak_bytes", "contention_requested_bytes",
    "contention_allocated_bytes", "combined_peak_bytes",
    "combined_within_cap", "max_memory_allocation_size",
    "max_storage_buffer_range",
)
VALIDATION_POLICY_REQUIRED = (
    "fixed_512_exact_required", "original_caps_preserved_required",
    "original_stats_fields_preserved_required",
    "iir21_breakdown_preserved_required",
)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _num(value, low, high):
    _require(_is_number(value) and low <= value <= high, "number range")
    return value


def _int_range(value, low, high, reason="integer range"):
    _require(type(value) is int and low <= value <= high, reason)
    return value


def _eq_int(value, expected, reason):
    _require(type(value) is int and value == expected, reason)
    return value


def _exact_keys(obj, keys, reason, optional=()):
    _require(type(obj) is dict, reason + " dict")
    actual = set(obj.keys())
    allowed = set(keys) | set(optional)
    _require(actual <= allowed, reason + " unregistered key")
    _require(set(keys) <= actual, reason + " missing key")


def _close(a, b, tolerance=1e-6):
    return abs(a - b) <= tolerance * max(1.0, abs(a), abs(b))


def _relative(test, base):
    test = Fraction(str(_num(test, .000001, 10 ** 9)))
    base = Fraction(str(_num(base, .000001, 10 ** 9)))
    return 100 * (test / base - 1)


def _median(values):
    return float(statistics.median(values)) if values else None


def _nearest_rank_p95(values):
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, int(math.ceil(0.95 * len(ordered))))
    return float(ordered[min(rank, len(ordered)) - 1])


def _half_range_ok(delta, valid_bits):
    _require(type(valid_bits) is int and 1 <= valid_bits <= 64,
             "timestamp valid bits")
    half = (1 << 63) if valid_bits >= 64 else (1 << (valid_bits - 1))
    return -half < delta < half


def _ticks_within_half(delta_ns, period_ns, valid_bits):
    half = (1 << 63) if valid_bits >= 64 else (1 << (valid_bits - 1))
    ratio = Fraction(str(delta_ns)) / Fraction(str(period_ns))
    return -half < ratio < half


def _rel_ticks(tick, ref, valid_bits):
    _require(type(tick) is int and type(ref) is int, "tick ints")
    _require(type(valid_bits) is int and 1 <= valid_bits <= 64,
             "timestamp valid bits")
    if valid_bits >= 64:
        d = (tick - ref) & ((1 << 64) - 1)
        return d - (1 << 64) if d >= (1 << 63) else d
    mask = (1 << valid_bits) - 1
    modulus = 1 << valid_bits
    d = ((tick & mask) - (ref & mask)) & mask
    return -(modulus - d) if d > modulus // 2 else d


def normalize_gpu_timestamps(fg_ticks, contention_ticks=None,
                             valid_bits=64, period_ns=1.0):
    """Normalize raw device ticks with one shift and valid-bit wrap handling.

    Mirrors the generated C++ readback: relative to the foreground start,
    mask valid bits, interpret signed deltas modulo the valid-bit range, and
    shift both intervals once into nonnegative time.  TOP/BOTTOM overlap is
    command-window intersection only, never execution-unit parallelism.
    """
    _require(type(fg_ticks) in (list, tuple) and len(fg_ticks) == 2,
             "fg ticks")
    _require(type(fg_ticks[0]) is int and type(fg_ticks[1]) is int,
             "fg tick ints")
    _require(_is_number(period_ns) and period_ns > 0, "period")
    fg_span = _rel_ticks(fg_ticks[1], fg_ticks[0], valid_bits)
    _require(fg_span >= 0, "fg span order")
    _require(_half_range_ok(fg_span, valid_bits),
             "half-range wrap ambiguous")
    if contention_ticks is None:
        return {
            "fg_start_ns": 0,
            "fg_end_ns": int(math.floor(float(fg_span) * period_ns)),
            "contention_start_ns": None,
            "contention_end_ns": None,
            "command_window_overlap_ns": None,
            "command_window_overlap_exceeds_error": False,
            "execution_unit_parallelism": None,
            "parallelism_proven": False,
        }
    _require(type(contention_ticks) in (list, tuple)
             and len(contention_ticks) == 2, "contention ticks")
    _require(type(contention_ticks[0]) is int
             and type(contention_ticks[1]) is int,
             "contention tick ints")
    c_start_rel = _rel_ticks(contention_ticks[0], fg_ticks[0], valid_bits)
    c_end_rel = _rel_ticks(contention_ticks[1], fg_ticks[0], valid_bits)
    _require(c_start_rel <= c_end_rel, "contention tick order")
    _require(_half_range_ok(c_start_rel, valid_bits)
             and _half_range_ok(c_end_rel, valid_bits)
             and _half_range_ok(c_end_rel - c_start_rel, valid_bits),
             "half-range wrap ambiguous")
    min_rel = min(0, c_start_rel, c_end_rel)
    shift = -min_rel
    fg_start_ns = int(math.floor(float(shift) * period_ns))
    fg_end_ns = int(math.floor(float(shift + fg_span) * period_ns))
    c_start_ns = int(math.floor(
        float(c_start_rel - min_rel) * period_ns))
    c_end_ns = int(math.floor(float(c_end_rel - min_rel) * period_ns))
    if fg_end_ns < fg_start_ns:
        fg_end_ns = fg_start_ns
    if c_end_ns < c_start_ns:
        c_end_ns = c_start_ns
    overlap = max(
        0, min(fg_end_ns, c_end_ns) - max(fg_start_ns, c_start_ns))
    return {
        "fg_start_ns": fg_start_ns,
        "fg_end_ns": fg_end_ns,
        "contention_start_ns": c_start_ns,
        "contention_end_ns": c_end_ns,
        "command_window_overlap_ns": overlap,
        "command_window_overlap_exceeds_error": (
            overlap > OVERLAP_ERROR_NS),
        "execution_unit_parallelism": None,
        "parallelism_proven": False,
    }


def synthetic_run_record(launch_ms=100.0, contention=False,
                         gpu_available=True, overlap_ns=500000,
                         period_ns=1.0, tag=None):
    """Build one valid anonymous run record for static replay tests."""
    launch_ms = float(launch_ms)
    _require(launch_ms > 0, "launch_ms")
    launch_ns = int(round(launch_ms * 1e6))
    _require(launch_ns > 0, "launch_ns")
    launch_ms = launch_ns / 1e6
    gpu_available = bool(gpu_available)
    fg_start = 1000000
    fg_end = fg_start + 50000
    fg_fence = fg_start + launch_ns
    if contention:
        c_start = 900000
        c_end = c_start + 50000
        c_fence = c_start + int(max(1.0, launch_ms * 0.5) * 1e6)
    else:
        c_start = c_end = c_fence = 0
    if gpu_available:
        gpu_fg_start = 2000.0
        gpu_fg_end = gpu_fg_start + launch_ns
        if contention:
            gpu_c_start = gpu_fg_start + 1000.0
            gpu_c_end = gpu_c_start + max(
                1.0, float(overlap_ns) + 1000.0)
            recomputed = max(0.0, min(gpu_fg_end, gpu_c_end)
                             - max(gpu_fg_start, gpu_c_start))
            overlap_value = int(recomputed)
            exceeds = overlap_value > OVERLAP_ERROR_NS
            queued_only = not exceeds
        else:
            gpu_c_start = gpu_c_end = None
            overlap_value = None
            exceeds = False
            queued_only = False
    else:
        gpu_fg_start = gpu_fg_end = None
        gpu_c_start = gpu_c_end = None
        overlap_value = None
        exceeds = False
        queued_only = bool(contention)
    gpu_time_ms = launch_ms if gpu_available else None
    bytes_per_ms = FIXED_OUTPUT_BYTES / launch_ms
    words_per_ms = FIXED_OUTPUT_WORDS / launch_ms
    record = {
        "schema": SCHEMA,
        "fixed_workload": {
            "tier": {"width": FIXED_WIDTH, "height": FIXED_HEIGHT,
                     "strip_rows": FIXED_STRIP_ROWS},
            "mode": "exact", "version": "18", "single_run": True,
            "output_bytes": FIXED_OUTPUT_BYTES,
            "output_words": FIXED_OUTPUT_WORDS,
        },
        "queue": {
            "same_family": True, "family_index": 0,
            "family_queue_count": 2, "foreground_queue_index": 0,
            "contention_queue_index": 1,
        },
        "contention": {
            "enabled": bool(contention), "kind": "single_fill",
            "bytes": CONTENTION_BYTES,
            "added_work_bytes": CONTENTION_BYTES if contention else 0,
            "fill_value": 0, "independent_buffer": True,
            "single_submission": True,
            "submissions": 1 if contention else 0,
            "commands": 1 if contention else 0,
        },
        "timestamps": {
            "host_clock": "steady_clock_relative_ns",
            "host": {
                "fg_submit_start_ns": fg_start,
                "fg_submit_end_ns": fg_end,
                "fg_fence_end_ns": fg_fence,
                "contention_submit_start_ns": c_start,
                "contention_submit_end_ns": c_end,
                "contention_fence_end_ns": c_fence,
            },
            "gpu_available": bool(gpu_available),
            "gpu_timestamp_domain": (
                "two device timestamp query pools on the same device; "
                "selected queue-family timestampValidBits wrap handled; "
                "relative origin"),
            "gpu_timestamp_period_ns": period_ns if gpu_available else None,
            "gpu_timestamp_valid_bits": 64 if gpu_available else None,
            "gpu": {
                "fg_start_ns": gpu_fg_start,
                "fg_end_ns": gpu_fg_end,
                "contention_start_ns": gpu_c_start,
                "contention_end_ns": gpu_c_end,
            },
            "overlap": {
                "timestamp_source": (
                    "gpu" if gpu_available and contention else "none"),
                "command_window_overlap_ns": overlap_value,
                "overlap_error_ns": OVERLAP_ERROR_NS,
                "command_window_overlap_exceeds_error": exceeds,
                "execution_unit_parallelism": None,
                "parallelism_proven": False,
                "queued_only": queued_only,
            },
        },
        "metrics": {
            "foreground_work_bytes": FIXED_OUTPUT_BYTES,
            "foreground_work_words": FIXED_OUTPUT_WORDS,
            "foreground_launch_to_complete_ms": launch_ms,
            "gpu_time_ms": gpu_time_ms,
            "throughput": {
                "basis": "host_foreground_launch_to_complete",
                "bytes_per_ms": bytes_per_ms,
                "words_per_ms": words_per_ms,
                "gpu_bytes_per_ms": bytes_per_ms if gpu_available else None,
                "gpu_words_per_ms": words_per_ms if gpu_available else None,
            },
            "queue_latency_ns": None,
            "queue_latency_available": False,
            "queue_latency_note": (
                "host and device timestamp domains are not synchronized"),
        },
        "fences": {
            "fg_wait_ms": 1.0,
            "contention_wait_ms": 1.0 if contention else 0.0,
            "timeout_ns": FENCE_TIMEOUT_NS, "both_signaled": True,
        },
        "drain": {
            "fg_idle_ms": 0.5,
            "contention_idle_ms": 0.5 if contention else 0.0,
            "both_idle": True,
        },
        "reclaim": {
            "contention_reclaimed": True, "reclaim_ms": 0.1,
            "foreground_release": "existing destructor",
        },
        "resource_caps": {
            "cap_bytes": CAP_BYTES,
            "foreground_peak_bytes": 19000000,
            "contention_requested_bytes": CONTENTION_BYTES,
            "contention_allocated_bytes": 1048576,
            "combined_peak_bytes": 19000000 + 1048576,
            "combined_within_cap": True,
            "max_memory_allocation_size": 2147483648,
            "max_storage_buffer_range": 4294967295,
        },
        "prerequisite_policy": {
            "required_consecutive_same_type_points": 3,
            "same_type_required": True,
            "aligned_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "sampling_policy": {
            "design_required": "ABBABAAB",
            "independent_on_off_required": True,
            "legacy_5ms_required": True,
            "legacy_25ms_required": True,
            "legacy_warning_parity_required": True,
            "pair_open_interval_5pct_required": True,
            "balanced_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "validation_policy": {
            "fixed_512_exact_required": True,
            "original_caps_preserved_required": True,
            "original_stats_fields_preserved_required": True,
            "iir21_breakdown_preserved_required": True,
            "enforced_by": "existing iir18/iir21 validators",
            "measured_here": False,
            "proves_passed": False,
        },
        "expected_handshake": list(HANDSHAKE),
        "handshake_verification_in_stats": False,
        "output_verification_in_stats": False,
        "verification_owner": VERIFICATION_OWNER,
    }
    if tag is not None:
        record["tag"] = tag
    return record


def validate_run_record(record, expect_contention=None):
    """Validate one anonymous run record and recompute overlap/throughput."""
    _exact_keys(record, RECORD_KEYS, "record", optional=("tag",))
    _require(record.get("schema") == SCHEMA, "run schema")
    if "tag" in record:
        _require(type(record["tag"]) is str
                 and TAG_PATTERN.fullmatch(record["tag"]) is not None,
                 "tag")

    fixed = record["fixed_workload"]
    _exact_keys(fixed, FIXED_KEYS, "fixed_workload")
    _exact_keys(fixed["tier"], TIER_KEYS, "tier")
    _eq_int(fixed["tier"]["width"], FIXED_WIDTH, "fixed width")
    _eq_int(fixed["tier"]["height"], FIXED_HEIGHT, "fixed height")
    _eq_int(fixed["tier"]["strip_rows"], FIXED_STRIP_ROWS,
            "fixed strip_rows")
    _require(fixed["mode"] == "exact", "fixed mode")
    _require(fixed["version"] == "18", "fixed version")
    _require(fixed["single_run"] is True, "single run")
    _eq_int(fixed["output_bytes"], FIXED_OUTPUT_BYTES, "fixed output bytes")
    _eq_int(fixed["output_words"], FIXED_OUTPUT_WORDS, "fixed output words")

    queue = record["queue"]
    _exact_keys(queue, QUEUE_KEYS, "queue")
    _require(queue["same_family"] is True, "same queue family")
    _int_range(queue["family_index"], 0, 10 ** 6)
    _int_range(queue["family_queue_count"], 2, 10 ** 6,
               "family queue count")
    _eq_int(queue["foreground_queue_index"], 0, "fg queue index")
    _eq_int(queue["contention_queue_index"], 1, "contention queue index")

    contention = record["contention"]
    _exact_keys(contention, CONTENTION_KEYS, "contention")
    enabled = contention["enabled"]
    _require(type(enabled) is bool, "contention enabled")
    if expect_contention is not None:
        _require(enabled is expect_contention, "contention expectation")
    _require(contention["kind"] == "single_fill", "contention kind")
    _eq_int(contention["bytes"], CONTENTION_BYTES, "contention bytes")
    _eq_int(contention["fill_value"], 0, "fill value")
    _require(contention["independent_buffer"] is True,
             "independent contention buffer")
    _require(contention["single_submission"] is True,
             "contention single submission")
    _eq_int(contention["added_work_bytes"],
            CONTENTION_BYTES if enabled else 0, "added work")
    _eq_int(contention["submissions"], 1 if enabled else 0,
            "contention submissions")
    _eq_int(contention["commands"], 1 if enabled else 0,
            "contention commands")

    timestamps = record["timestamps"]
    _exact_keys(timestamps, TIMESTAMP_KEYS, "timestamps")
    _require(timestamps["host_clock"] == "steady_clock_relative_ns",
             "host clock domain")
    host = timestamps["host"]
    _exact_keys(host, HOST_KEYS, "host timestamps")
    for key in HOST_KEYS:
        _int_range(host[key], 0, 10 ** 18, "host timestamp")
    _require(host["fg_submit_start_ns"] <= host["fg_submit_end_ns"]
             <= host["fg_fence_end_ns"], "fg host order")
    if enabled:
        _require(host["contention_submit_start_ns"]
                 <= host["contention_submit_end_ns"]
                 <= host["contention_fence_end_ns"],
                 "contention host order")
        _require(host["contention_submit_start_ns"]
                 <= host["fg_fence_end_ns"]
                 and host["contention_submit_end_ns"]
                 <= host["fg_fence_end_ns"],
                 "contention submit after foreground fence")
    else:
        for key in ("contention_submit_start_ns",
                    "contention_submit_end_ns",
                    "contention_fence_end_ns"):
            _eq_int(host[key], 0, "disabled contention timestamp")

    gpu_available = timestamps["gpu_available"]
    _require(type(gpu_available) is bool, "gpu_available")
    _require(timestamps["gpu_timestamp_domain"] ==
             "two device timestamp query pools on the same device; "
             "selected queue-family timestampValidBits wrap handled; "
             "relative origin", "gpu timestamp domain")
    period = timestamps["gpu_timestamp_period_ns"]
    valid_bits = timestamps["gpu_timestamp_valid_bits"]
    if gpu_available:
        _num(period, 1e-9, 1e9)
        _int_range(valid_bits, 1, 64, "timestamp valid bits")
    else:
        _require(period is None or _is_number(period), "gpu period")
        _require(valid_bits is None or (
            type(valid_bits) is int and 1 <= valid_bits <= 64),
            "timestamp valid bits")
    gpu = timestamps["gpu"]
    _exact_keys(gpu, GPU_KEYS, "gpu timestamps")
    contention_present = False
    if gpu_available:
        for key in ("fg_start_ns", "fg_end_ns"):
            value = _num(gpu[key], 0, 1e18)
            _require(value == math.floor(value), "gpu integer ns")
        _require(gpu["fg_start_ns"] <= gpu["fg_end_ns"], "gpu fg order")
        _require(_ticks_within_half(
            gpu["fg_end_ns"] - gpu["fg_start_ns"], period, valid_bits),
            "half-range wrap ambiguous")
        c_start = gpu["contention_start_ns"]
        c_end = gpu["contention_end_ns"]
        if enabled:
            if c_start is None or c_end is None:
                _require(c_start is None and c_end is None,
                         "contention gpu null pair")
            else:
                for value in (c_start, c_end):
                    _num(value, 0, 1e18)
                    _require(value == math.floor(value),
                             "gpu contention integer ns")
                _require(c_start <= c_end, "gpu contention order")
                for delta_ns in (
                        c_start - gpu["fg_start_ns"],
                        c_end - gpu["fg_start_ns"],
                        c_end - c_start):
                    _require(_ticks_within_half(
                        delta_ns, period, valid_bits),
                        "half-range wrap ambiguous")
                contention_present = True
        else:
            _require(c_start is None and c_end is None,
                     "disabled contention gpu null")
    else:
        for key in GPU_KEYS:
            _require(gpu[key] is None, "gpu null when unavailable")

    overlap = timestamps["overlap"]
    _exact_keys(overlap, OVERLAP_KEYS, "overlap")
    _eq_int(overlap["overlap_error_ns"], OVERLAP_ERROR_NS, "overlap error")
    _require(type(overlap["command_window_overlap_exceeds_error"]) is bool,
             "command window exceeds bool")
    _require(type(overlap["queued_only"]) is bool, "queued only bool")
    _require(overlap["execution_unit_parallelism"] is None,
             "execution unit parallelism unmeasured")
    _require(overlap["parallelism_proven"] is False,
             "parallelism not proven")
    if not enabled:
        _require(overlap["timestamp_source"] == "none",
                 "disabled overlap source")
        _require(overlap["command_window_overlap_ns"] is None,
                 "disabled overlap null")
        _require(overlap["command_window_overlap_exceeds_error"] is False,
                 "disabled overlap false")
        _require(overlap["queued_only"] is False,
                 "disabled queued only false")
        recomputed_overlap = None
        exceeds = False
    elif gpu_available and contention_present:
        _require(overlap["timestamp_source"] == "gpu",
                 "gpu overlap source")
        recomputed = max(
            0,
            min(gpu["fg_end_ns"], gpu["contention_end_ns"])
            - max(gpu["fg_start_ns"], gpu["contention_start_ns"]))
        recomputed_overlap = recomputed
        claimed = overlap["command_window_overlap_ns"]
        _require(_is_number(claimed) and claimed >= 0
                 and claimed == math.floor(claimed),
                 "overlap integer ns")
        _require(claimed == recomputed, "overlap recompute")
        exceeds = recomputed > OVERLAP_ERROR_NS
        _require(overlap["command_window_overlap_exceeds_error"] is exceeds,
                 "command window exceeds mismatch")
        _require(overlap["queued_only"] is (not exceeds),
                 "queued only mismatch")
    else:
        _require(overlap["timestamp_source"] == "none",
                 "unavailable gpu overlap source")
        _require(overlap["command_window_overlap_ns"] is None,
                 "unavailable gpu overlap null")
        _require(overlap["command_window_overlap_exceeds_error"] is False,
                 "unavailable gpu overlap false")
        _require(overlap["queued_only"] is True,
                 "unavailable gpu queued only")
        recomputed_overlap = None
        exceeds = False

    metrics = record["metrics"]
    _exact_keys(metrics, METRIC_KEYS, "metrics")
    _eq_int(metrics["foreground_work_bytes"], FIXED_OUTPUT_BYTES,
            "foreground work bytes")
    _eq_int(metrics["foreground_work_words"], FIXED_OUTPUT_WORDS,
            "foreground work words")
    launch_ms = _num(metrics["foreground_launch_to_complete_ms"],
                     .000001, 240000)
    host_span_ns = (host["fg_fence_end_ns"]
                    - host["fg_submit_start_ns"])
    _require(host_span_ns > 0, "host span positive")
    host_span_ms = host_span_ns / 1e6
    _require(
        abs(launch_ms - host_span_ms)
        <= max(1e-9, 1e-12 * abs(launch_ms)),
        "host span mismatch")
    gpu_time_ms = metrics["gpu_time_ms"]
    if gpu_available:
        gpu_time_ms = _num(gpu_time_ms, .000001, 240000)
        expected_gpu = (gpu["fg_end_ns"] - gpu["fg_start_ns"]) / 1e6
        _require(_close(gpu_time_ms, expected_gpu, 1e-12), "gpu time")
    else:
        _require(gpu_time_ms is None, "gpu time null when unavailable")
    throughput = metrics["throughput"]
    _exact_keys(throughput, THROUGHPUT_KEYS, "throughput")
    _require(throughput["basis"] ==
             "host_foreground_launch_to_complete", "throughput basis")
    _require(_close(throughput["bytes_per_ms"],
                    FIXED_OUTPUT_BYTES / launch_ms, 1e-12),
             "bytes per ms")
    _require(_close(throughput["words_per_ms"],
                    FIXED_OUTPUT_WORDS / launch_ms, 1e-12),
             "words per ms")
    if gpu_available and gpu_time_ms > 0:
        _require(_close(throughput["gpu_bytes_per_ms"],
                        FIXED_OUTPUT_BYTES / gpu_time_ms, 1e-12),
                 "gpu bytes per ms")
        _require(_close(throughput["gpu_words_per_ms"],
                        FIXED_OUTPUT_WORDS / gpu_time_ms, 1e-12),
                 "gpu words per ms")
    else:
        _require(throughput["gpu_bytes_per_ms"] is None,
                 "gpu bytes per ms null")
        _require(throughput["gpu_words_per_ms"] is None,
                 "gpu words per ms null")
    _require(metrics["queue_latency_ns"] is None, "queue latency null")
    _require(metrics["queue_latency_available"] is False,
             "queue latency unavailable")
    _require(type(metrics["queue_latency_note"]) is str,
             "queue latency note")

    fences = record["fences"]
    _exact_keys(fences, FENCE_KEYS, "fences")
    fg_wait = _num(fences["fg_wait_ms"], 0, 240000)
    contention_wait = _num(fences["contention_wait_ms"], 0, 240000)
    _require(fg_wait <= launch_ms + 1e-6,
             "nested fg wait exceeds launch")
    _require(fg_wait <= host_span_ms + 1e-6,
             "nested fg wait exceeds host")
    if enabled:
        contention_span_ms = (
            host["contention_fence_end_ns"]
            - host["contention_submit_start_ns"]) / 1e6
        _require(contention_wait <= contention_span_ms + 1e-6,
                 "nested contention wait exceeds span")
    else:
        _require(contention_wait == 0.0,
                 "disabled contention wait must be zero")
    _eq_int(fences["timeout_ns"], FENCE_TIMEOUT_NS, "fence timeout")
    _require(fences["both_signaled"] is True, "fences signaled")

    drain = record["drain"]
    _exact_keys(drain, DRAIN_KEYS, "drain")
    _num(drain["fg_idle_ms"], 0, 240000)
    _num(drain["contention_idle_ms"], 0, 240000)
    if not enabled:
        _require(drain["contention_idle_ms"] == 0.0,
                 "disabled contention idle must be zero")
    _require(drain["both_idle"] is True, "drain idle")

    reclaim = record["reclaim"]
    _exact_keys(reclaim, RECLAIM_KEYS, "reclaim")
    _require(reclaim["contention_reclaimed"] is True,
             "contention reclaimed")
    _num(reclaim["reclaim_ms"], 0, 240000)
    _require(reclaim["foreground_release"] == "existing destructor",
             "foreground release")

    caps = record["resource_caps"]
    _exact_keys(caps, CAP_KEYS, "resource caps")
    _eq_int(caps["cap_bytes"], CAP_BYTES, "cap bytes")
    foreground_peak = _int_range(caps["foreground_peak_bytes"],
                                 1, CAP_BYTES)
    _eq_int(caps["contention_requested_bytes"], CONTENTION_BYTES,
            "contention requested")
    allocated = _int_range(caps["contention_allocated_bytes"],
                           CONTENTION_BYTES, CAP_BYTES)
    combined = _int_range(caps["combined_peak_bytes"], 1, CAP_BYTES)
    _eq_int(combined, foreground_peak + allocated, "combined peak")
    _require(caps["combined_within_cap"] is True,
             "combined within cap")
    _int_range(caps["max_memory_allocation_size"], allocated, 2 ** 64 - 1)
    _int_range(caps["max_storage_buffer_range"], CONTENTION_BYTES,
               2 ** 32 - 1)

    prerequisite = record["prerequisite_policy"]
    _exact_keys(prerequisite, PREREQUISITE_POLICY_KEYS,
                "prerequisite_policy")
    _eq_int(prerequisite["required_consecutive_same_type_points"], 3,
            "three consecutive same-type point requirement")
    _require(prerequisite["same_type_required"] is True,
             "same type requirement")
    _require(prerequisite["aligned_required"] is True,
             "aligned requirement")
    _require(prerequisite["enforced_by"] == PREREQUISITE_ENFORCER,
             "prerequisite enforcer")
    _require(prerequisite["measured_here"] is False,
             "prerequisite not measured here")
    _require(prerequisite["proves_passed"] is False,
             "prerequisite policy does not prove passed")
    sampling = record["sampling_policy"]
    _exact_keys(sampling, SAMPLING_POLICY_KEYS, "sampling_policy")
    _require(sampling["design_required"] == "ABBABAAB",
             "sampling design requirement")
    for key in ("independent_on_off_required", "legacy_5ms_required",
                "legacy_25ms_required", "legacy_warning_parity_required",
                "pair_open_interval_5pct_required", "balanced_required"):
        _require(sampling[key] is True, "sampling requirement " + key)
    _require(sampling["enforced_by"] == SAMPLING_ENFORCER,
             "sampling enforcer")
    _require(sampling["measured_here"] is False,
             "sampling not measured here")
    _require(sampling["proves_passed"] is False,
             "sampling policy does not prove passed")
    validation_policy = record["validation_policy"]
    _exact_keys(validation_policy, VALIDATION_POLICY_KEYS,
                "validation_policy")
    for key in VALIDATION_POLICY_REQUIRED:
        _require(validation_policy[key] is True,
                 "validation requirement " + key)
    _require(validation_policy["enforced_by"] == VALIDATION_ENFORCER,
             "validation enforcer")
    _require(validation_policy["measured_here"] is False,
             "validation not measured here")
    _require(validation_policy["proves_passed"] is False,
             "validation policy does not prove passed")
    _require(record["expected_handshake"] == list(HANDSHAKE),
             "expected handshake")
    _require(record["handshake_verification_in_stats"] is False,
             "handshake not verified in stats")
    _require(record["output_verification_in_stats"] is False,
             "output not verified in stats")
    _require(record["verification_owner"] == VERIFICATION_OWNER,
             "verification owner")
    return {
        "schema": "diag23-device-run-check-v1",
        "contention_enabled": enabled,
        "gpu_available": gpu_available,
        "overlap_ns": recomputed_overlap,
        "command_window_overlap_exceeds_error": exceeds,
        "execution_unit_parallelism": None,
        "parallelism_proven": False,
        "queued_only": bool(enabled and not exceeds),
        "launch_ms": launch_ms,
        "gpu_time_ms": gpu_time_ms,
        "bytes_per_ms": throughput["bytes_per_ms"],
        "words_per_ms": throughput["words_per_ms"],
        "foreground_peak_bytes": foreground_peak,
        "combined_peak_bytes": combined,
        "policies_checked_only": True,
        "policies_prove_passed": False,
        "actual_three_points_verified_here": False,
        "actual_sampling_verified_here": False,
        "policy_verification_owner": "coordinator block runner",
        "recomputed": True,
        "static_synthetic_only": True,
        "measured": False,
    }


def _record_identity(record):
    if type(record) is dict:
        clean = {key: value for key, value in record.items() if key != "tag"}
        return json.dumps(clean, sort_keys=True, allow_nan=False)
    return json.dumps(record, sort_keys=True, allow_nan=False)


def _block_changes(checks):
    i_ms = checks["I"]["launch_ms"]
    i_rate = checks["I"]["bytes_per_ms"]
    out = {}
    for arm in ("N", "C", "return"):
        if arm == "N" and checks.get("N") is None:
            continue
        test_ms = checks[arm]["launch_ms"]
        test_rate = checks[arm]["bytes_per_ms"]
        ms_change = _relative(test_ms, i_ms)
        rate_change = _relative(test_rate, i_rate)
        out[arm] = {
            "ms": test_ms,
            "changePct": float(ms_change),
            "throughputChangePct": float(rate_change),
            "direction": (
                "slower" if ms_change > 0 else
                "faster" if ms_change < 0 else "equal"),
        }
    return out


def recompute_diagnostic(sets, work_bytes=FIXED_OUTPUT_BYTES,
                         extra_bytes=CONTENTION_BYTES):
    """Recompute two independent six-block diagnostic sets anonymously."""
    _require(type(sets) is list and len(sets) == 2, "two sets")
    _eq_int(work_bytes, FIXED_OUTPUT_BYTES, "fixed work bytes")
    _eq_int(extra_bytes, CONTENTION_BYTES, "fixed extra bytes")
    seen_records = set()
    seen_tags = set()
    set_reports = []
    for set_index, blocks in enumerate(sets):
        _require(type(blocks) is list and len(blocks) == 6,
                 "six blocks")
        block_reports = []
        c_changes = []
        n_changes = []
        n_missing = []
        for block, order in zip(blocks, BLOCK_ORDERS, strict=True):
            _require(type(block) is dict, "block dict")
            n_record = block.get("N")
            n_is_missing = (
                "N" not in block or n_record is None
                or (type(n_record) is dict
                    and n_record.get("missing") is True))
            working = dict(block)
            if n_is_missing:
                working.pop("N", None)
                n_missing.append(True)
                order_for_check = tuple(k for k in order if k != "N")
            else:
                n_missing.append(False)
                order_for_check = order
            _require(
                list(working.keys()) == list(order_for_check) + ["return"],
                "block keys order")
            checks = {}
            for arm in order_for_check:
                checks[arm] = validate_run_record(
                    working[arm], expect_contention=(arm == "C"))
            checks["return"] = validate_run_record(
                working["return"], expect_contention=False)
            for arm, record in working.items():
                identity = _record_identity(record)
                _require(identity not in seen_records, "reused run record")
                seen_records.add(identity)
                tag = record.get("tag") if type(record) is dict else None
                if tag is not None:
                    _require(type(tag) is str and tag not in seen_tags,
                             "reused tag")
                    seen_tags.add(tag)
            changes = _block_changes(checks)
            c_change = changes["C"]
            c_overlap_ok = checks["C"][
                "command_window_overlap_exceeds_error"] is True
            recovery_change = changes["return"]["changePct"]
            recovery_ok = abs(recovery_change) < 5.0
            _require(recovery_ok, "return probe outside strict +/-5%")
            block_reports.append({
                "order": order,
                "changes": changes,
                "cOverlapOk": c_overlap_ok,
                "cQueuedOnly": checks["C"]["queued_only"],
                "recoveryOk": recovery_ok,
                "returnChangePct": recovery_change,
                "nMissing": n_is_missing,
            })
            c_changes.append(c_change["changePct"])
            if not n_is_missing:
                n_changes.append(changes["N"]["changePct"])
        if any(n_missing) and not all(n_missing):
            raise ValueError("mixed N missing and present")
        all_n_missing = all(n_missing)
        all_c_overlap = all(item["cOverlapOk"] for item in block_reports)
        c_all_gt_5 = all(value > 5.0 for value in c_changes)
        if not all_c_overlap:
            verdict = "queued_only"
        elif not c_all_gt_5:
            verdict = "insensitive"
        elif all_n_missing:
            verdict = "n_missing"
        elif all(-5.0 < value < 5.0 for value in n_changes):
            verdict = "equivalent"
        elif all(value > 5.0 for value in n_changes):
            verdict = "adverse"
        else:
            verdict = "inconclusive"
        set_reports.append({
            "setIndex": set_index,
            "verdict": verdict,
            "blocks": block_reports,
            "cChangesPct": c_changes,
            "nChangesPct": n_changes if not all_n_missing else None,
            "cAllOverlap": all_c_overlap,
            "cAllGt5Pct": c_all_gt_5,
            "positiveControlDetected": all_c_overlap and c_all_gt_5,
            "executionUnitParallelismProven": False,
            "cMedianPct": _median(c_changes),
            "cMinPct": min(c_changes),
            "cMaxPct": max(c_changes),
            "cNearestRankP95Pct": _nearest_rank_p95(c_changes),
            "nMedianPct": _median(n_changes) if not all_n_missing else None,
            "nMinPct": min(n_changes) if not all_n_missing else None,
            "nMaxPct": max(n_changes) if not all_n_missing else None,
            "nNearestRankP95Pct": (
                _nearest_rank_p95(n_changes) if not all_n_missing else None),
            "nMissing": all_n_missing,
            "thresholdEvents": {
                "cOver5": [i + 1 for i, v in enumerate(c_changes) if v > 5.0],
                "nOutsideOpen5": [
                    i + 1 for i, v in enumerate(n_changes)
                    if not (-5.0 < v < 5.0)] if not all_n_missing else [],
            },
            "recoveryAllOk": all(
                item["recoveryOk"] for item in block_reports),
        })
    if set_reports[0]["nMissing"] != set_reports[1]["nMissing"]:
        raise ValueError("mixed N missing across sets")
    verdicts = [report["verdict"] for report in set_reports]
    agreement = verdicts[0] == verdicts[1]
    overall = verdicts[0] if agreement else "discordant"
    dual_ok = agreement and verdicts[0] in (
        "equivalent", "adverse", "insensitive")
    return {
        "schema": DIAGNOSTIC_SCHEMA,
        "sets": set_reports,
        "verdicts": verdicts,
        "agreement": agreement,
        "dual_batch_ok": dual_ok,
        "verdict": overall,
        "no_pooling": True,
        "overlap_scope": OVERLAP_SCOPE,
        "execution_unit_parallelism_proven": False,
        "work_bytes": work_bytes,
        "extra_bytes": extra_bytes,
        "orders": list(BLOCK_ORDERS),
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
        "no_raw_identifiers": True,
    }


def recompute_sensitivity(pairs):
    """Balanced I/C-only sensitivity check with independent recovery probes."""
    _require(type(pairs) is list and len(pairs) == 6, "six pairs")
    seen = set()
    seen_tags = set()
    changes = []
    recovery_changes = []
    overlap_ok = []
    recovery_ok = []
    for pair, order in zip(pairs, SENSITIVITY_ORDERS, strict=True):
        _require(type(pair) is dict and
                 list(pair.keys()) == list(order) + ["return"],
                 "pair order and return")
        checks = {}
        for arm in order:
            record = pair[arm]
            checks[arm] = validate_run_record(
                record, expect_contention=(arm == "C"))
            identity = _record_identity(record)
            _require(identity not in seen, "reused sensitivity record")
            seen.add(identity)
            tag = record.get("tag") if type(record) is dict else None
            if tag is not None:
                _require(type(tag) is str and tag not in seen_tags,
                         "reused sensitivity tag")
                seen_tags.add(tag)
        recovery = pair["return"]
        checks["return"] = validate_run_record(
            recovery, expect_contention=False)
        identity = _record_identity(recovery)
        _require(identity not in seen, "reused sensitivity record")
        seen.add(identity)
        tag = recovery.get("tag") if type(recovery) is dict else None
        if tag is not None:
            _require(type(tag) is str and tag not in seen_tags,
                     "reused sensitivity tag")
            seen_tags.add(tag)
        i_ms = checks["I"]["launch_ms"]
        c_ms = checks["C"]["launch_ms"]
        ms_change = _relative(c_ms, i_ms)
        recovery_change = _relative(checks["return"]["launch_ms"], i_ms)
        recovery_ok.append(abs(recovery_change) < 5.0)
        recovery_changes.append(float(recovery_change))
        changes.append(float(ms_change))
        overlap_ok.append(checks["C"][
            "command_window_overlap_exceeds_error"] is True)
    if not all(overlap_ok):
        verdict = "queued_only"
    elif not all(recovery_ok):
        verdict = "unrecovered"
    elif all(value > 5.0 for value in changes):
        verdict = "sensitive"
    else:
        verdict = "insensitive"
    return {
        "schema": SENSITIVITY_SCHEMA,
        "orders": list(SENSITIVITY_ORDERS),
        "changesPct": changes,
        "recoveryChangesPct": recovery_changes,
        "cAllOverlap": all(overlap_ok),
        "recoveryAllOk": all(recovery_ok),
        "verdict": verdict,
        "overlap_scope": OVERLAP_SCOPE,
        "execution_unit_parallelism_proven": False,
        "admission_authority": False,
        "static_synthetic_only": True,
        "measured": False,
        "no_raw_identifiers": True,
    }


def device_replay_interface() -> dict:
    return {
        "schema": "diag23-device-replay-interface-v1",
        "module": "diag23.device_replay",
        "api": [
            "synthetic_run_record(launch_ms=100.0, contention=False, "
            "gpu_available=True, overlap_ns=500000, period_ns=1.0, "
            "tag=None)",
            "validate_run_record(record, expect_contention=None)",
            "normalize_gpu_timestamps(fg_ticks, contention_ticks=None, "
            "valid_bits=64, period_ns=1.0)",
            "recompute_diagnostic(sets, work_bytes=3145728, "
            "extra_bytes=1048576)",
            "recompute_sensitivity(pairs)",
            "device_replay_interface()",
        ],
        "run_schema": SCHEMA,
        "diagnostic_schema": DIAGNOSTIC_SCHEMA,
        "sensitivity_schema": SENSITIVITY_SCHEMA,
        "fixed_output_bytes": FIXED_OUTPUT_BYTES,
        "fixed_output_words": FIXED_OUTPUT_WORDS,
        "contention_bytes": CONTENTION_BYTES,
        "overlap_error_ns": OVERLAP_ERROR_NS,
        "overlap_scope": OVERLAP_SCOPE,
        "execution_unit_parallelism_proven": False,
        "host_clock": "steady_clock_relative_ns",
        "host_span_reconciliation": (
            "same integer timestamp pair, strict output-precision check"),
        "timestamp_valid_bits_source": (
            "selected VkQueueFamilyProperties.timestampValidBits"),
        "timestamp_wrap_handled": True,
        "half_range_protection": (
            "strict_less_than_half_valid_bit_range; ambiguous timestamps "
            "rejected, never conclude overlap"),
        "overlap_normalization": "single_shift_from_signed_valid_bit_ticks",
        "gpu_timestamp_quantization": "floor_integer_ns",
        "overlap_comparison": "integer_ns_strict_gt_100000",
        "foreground_gpu_readback_all_arms": True,
        "throughput_change": "test_rate / i_rate - 1",
        "prerequisite_policy": {
            "required_consecutive_same_type_points": 3,
            "same_type_required": True,
            "aligned_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "sampling_policy": {
            "design_required": "ABBABAAB",
            "independent_on_off_required": True,
            "legacy_5ms_required": True,
            "legacy_25ms_required": True,
            "legacy_warning_parity_required": True,
            "pair_open_interval_5pct_required": True,
            "balanced_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "validation_policy": {
            "fixed_512_exact_required": True,
            "original_caps_preserved_required": True,
            "original_stats_fields_preserved_required": True,
            "iir21_breakdown_preserved_required": True,
            "enforced_by": "existing iir18/iir21 validators",
            "measured_here": False,
            "proves_passed": False,
        },
        "policy_only": True,
        "actual_three_point_and_sampling_verified_here": False,
        "block_orders": list(BLOCK_ORDERS),
        "sensitivity_orders": list(SENSITIVITY_ORDERS),
        "thresholds": {
            "positive_control": (
                "all six C/I > 1.05 with command-window overlap above the "
                "error bound; execution-unit parallelism not proven"),
            "equivalent": "all six N/I strictly inside (0.95, 1.05)",
            "adverse": "all six N/I > 1.05",
            "return_probe": "strict +/-5% of I",
            "dual_batch_ok": (
                "agreement only for equivalent, adverse or insensitive; "
                "never queued_only, inconclusive, n_missing or discordant"),
        },
        "nullable_fields": ["gpu_time_ms", "gpu_bytes_per_ms",
                            "gpu_words_per_ms", "queue_latency_ns",
                            "command_window_overlap_ns",
                            "contention_gpu_timestamps",
                            "gpu_timestamp_valid_bits"],
        "verification_owner": VERIFICATION_OWNER,
        "handshake_verified_in_stats": False,
        "output_verified_in_stats": False,
        "dual_batch_agreement_required": True,
        "no_pooling": True,
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
        "no_raw_identifiers": True,
    }


def main():
    print(json.dumps(device_replay_interface(), indent=2, sort_keys=True,
                     allow_nan=False))


if __name__ == "__main__":
    main()
