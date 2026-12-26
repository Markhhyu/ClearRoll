#!/usr/bin/env python3
"""DIR-23 static diagnostic: same-card telemetry audit and bounded synthetic
fixed-workload check.

Static synthetic module only.  It reuses the read-only DIR-18/19/21/22 tools
and unchanged DIR-18/19/20/21/22 sources; it never starts a process, compiles,
loads a device, uses the network, reads private material or raw logs, or
writes files.  All dynamic runs remain exclusively under the coordinator
experiment_gate.py double lock.  It does not expand the IIR algorithm, relax
any original protection, or replace admission.
"""
from __future__ import annotations

import copy
import importlib
import json
import math
from pathlib import Path
import statistics
import sys

_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
_REPO = _VRAM.parents[3]

VERSIONS = ("18", "19", "20")
MAX_POINTS = 24
MAX_ATTEMPTS = 1
WORKLOAD_UNITS_PER_VERSION = 1
FLOOR_MIB = 4507
HIGH_FLOOR_MIB = 5630
RESERVE_MIB = 1536
JUMP_MIB = 128
EVENT_MIB = 256
QUIET_POINTS = 24
QUIET_SPAN_MIB = 128
QUIET_DEADLINE_S = 180
GPU_LOW_PCT = 15
LOW_FREQUENCY_MHZ = 300
CPU_LOW_PCT = 30
SETTLED_WINDOW_S = 1.0
SETTLED_MIN_POINTS = 5
SETTLED_MIN_SPAN_S = 0.55
GAP_WARN_MS = 250
VOTE_INTERVAL_MIN_S = 0.5
VOTE_INTERVAL_MAX_S = 2.0
PAIRED_INTERVAL_MIN_S = 0.01
PAIRED_INTERVAL_MAX_S = 10.0
MAX_SKEW_S = 0.1
MAX_WALL_MS = 250
SAMPLE_SLEEP_S = 0.55
MIB_BYTES = 1 << 20
EXPECTED_WORKLOAD_GROUP = "study"
FIXED_WORKLOAD_FIELDS = (
    "submissions",
    "fence_waits",
    "commands",
    "barriers",
    "copies",
    "host_unpack_calls",
    "host_unpack_bytes",
    "write_transfer_bytes",
    "read_transfer_bytes",
    "total_transfer_bytes",
    "budget_bytes",
)


def _load_module(full_name):
    if full_name in sys.modules:
        return sys.modules[full_name]
    saved_path = list(sys.path)
    inserted = str(_VRAM) not in sys.path
    if inserted:
        sys.path.insert(0, str(_VRAM))
    try:
        return importlib.import_module(full_name)
    finally:
        sys.path[:] = saved_path


ladder = _load_module("ladder")
load16 = _load_module("load16")
admit18 = _load_module("admit18")
probe19 = _load_module("probe19")
rates21 = _load_module("rates21")
browser22 = _load_module("browser22")
results18 = _load_module("results18")
results19 = _load_module("results19")
test_oracle19 = _load_module("test_oracle19")
test_oracle21 = _load_module("test_oracle21")
dir_windows = _load_module("dir_windows")
quiet_cont1 = _load_module("quiet_cont1")
iir22 = _load_module("iir22.iir22")
EXPECTED_GROUP_INDEX = test_oracle19.GROUPS.index(EXPECTED_WORKLOAD_GROUP)


def _load_synth_test():
    return _load_module("iir21.test_iir21")


_FIXED_MODEL_CACHE = None


def synthetic_stats() -> dict:
    """Fresh synthetic 512x512 three-version stats from the existing IIR tool."""
    synth = _load_synth_test()
    return {
        version: copy.deepcopy(synth._stats_with_breakdown(version, 512, 512))
        for version in VERSIONS
    }


def _parent_memory(detail):
    parents = [[0, 0, 0] for _ in load16.GROUPS]
    for parent, row in zip(probe19.PARENTS, detail, strict=True):
        for index, value in enumerate(row):
            parents[parent][index] += value
    return parents


def synthetic_panel(interference=None) -> dict:
    """Bounded 24-point anonymous panel, optionally with one synthetic fault.

    All identifiers are synthetic group labels only; no device, process name,
    connection, private image or raw log is read or produced.
    """
    if interference not in (
            None, "external_workload", "sampling_gap", "invalid_overflow",
            "node_tie", "memory_jump"):
        raise ValueError("unknown synthetic interference")
    samples, side, browser = [], [], []
    for i in range(MAX_POINTS):
        detail = [[0, 0, 0] for _ in probe19.NAMES]
        detail[1] = [200 << 20, 20 << 20, 2]
        detail[2] = [390 << 20, 1 << 20, 1]
        detail[4] = [100 << 20, 5 << 20, 1]
        free = 5000
        if interference == "memory_jump" and i >= 12:
            detail[1][0] += 300 << 20
            free = 5300
        memory = _parent_memory(detail)
        detail_engines = [None] * len(load16.TYPES)
        if interference == "external_workload":
            coarse = [0.0, 60.0, 0.0, 5.0, 0.0, 65.0, 1]
            fine = [0.0] * len(probe19.NAMES)
            fine[1] = 60.0
            fine[4] = 5.0
        elif interference == "invalid_overflow":
            coarse = [0.0, 0.0, 0.0, 120.0, 0.0, 120.0, 1]
            fine = [0.0] * len(probe19.NAMES)
            fine[4] = 120.0
        else:
            ties = 2 if interference == "node_tie" else 1
            coarse = [0.0, 0.0, 0.0, 40.0, 0.0, 40.0, ties]
            fine = [0.0] * len(probe19.NAMES)
            fine[4] = 40.0
        compute = load16.TYPES.index("compute")
        engines = [None] * len(load16.TYPES)
        engines[compute] = coarse
        detail_engines[compute] = fine
        interval = 1.0
        missing = 0
        stamp = float(i)
        if interference == "sampling_gap" and i >= 10:
            stamp += 4.57
            if i == 10:
                interval = 5.57
                missing = 1
        sample = {
            "stage": "synthetic",
            "stamp": stamp,
            "interval": interval,
            "skew": 0.001,
            "free": free,
            "gpu": 25,
            "temp": 60,
            "mhz": 2100,
            "mw": 20000,
            "source": [free, 25, 60, True, True, True, 5.0],
            "wallMs": 10.0,
            "threadMs": 1.0,
            "memory": memory,
            "engines": engines,
            "missing": missing,
        }
        samples.append(sample)
        side.append({
            "invalidNodes": 1 if interference == "invalid_overflow" else 0,
            "detail": detail,
            "detailEngines": detail_engines,
        })
        browser.append([
            list(detail[1]), [0, 0, 0], [0, 0, 0], list(detail[2]),
        ])
    return {
        "samples": samples,
        "side": side,
        "browser": browser,
        "retries": 0,
        "warmMs": 5.0,
        "closeMs": 1.0,
        "closed": True,
    }


def same_card_nodes(use, ticks, old, dedicated, shared, adapter, seconds,
                    groups=None) -> dict:
    """Reuse load16/admit18/probe19 on synthetic same-adapter counter maps.

    The original tools filter other adapters, reject duplicate/alias nodes and
    reject out-of-range values.  Nothing is caught or merged here.
    """
    if groups is None:
        groups = {}
    if type(groups) is not dict:
        raise ValueError("groups must be a dict")
    joined_use = load16.join(use, adapter)
    joined_ticks = load16.join(ticks, adapter)
    joined_old = load16.join(old, adapter)
    joined_dedicated = admit18.memory(dedicated, adapter)
    joined_shared = admit18.memory(shared, adapter)

    def classify(pid):
        name = groups.get(pid, "other")
        if name not in probe19.NAMES:
            raise ValueError("unknown synthetic group")
        return probe19.NAMES.index(name)

    result, detail = probe19.panel(
        joined_dedicated, joined_shared, joined_use, joined_ticks,
        joined_old, seconds, classify)
    excluded = {
        "use": len(use) - len(joined_use),
        "ticks": len(ticks) - len(joined_ticks),
        "old": len(old) - len(joined_old),
        "dedicated": len(dedicated) - len(joined_dedicated),
        "shared": len(shared) - len(joined_shared),
    }
    return {
        "schema": "diag23-same-card-nodes-v1",
        "adapter": adapter,
        "same_adapter_only": True,
        "excluded_other_adapter": excluded,
        "engine_nodes": result["engines"],
        "memory_groups": result["memory"],
        "missing": result["missing"],
        "invalidNodes": detail["invalidNodes"],
        "detail": detail["detail"],
        "detail_engines": detail["detailEngines"],
        "engine_types": list(load16.TYPES),
        "group_names": list(probe19.NAMES),
        "parent_groups": list(test_oracle19.GROUPS),
        "parent_map": list(probe19.PARENTS),
        "static_synthetic_only": True,
        "measured": False,
    }


def clock_summary(clocks) -> dict:
    """Summarize quiet21-style timing boundaries without resampling anything.

    Rows must be strictly ordered across the whole list: each row's sleepStart
    cannot precede the previous row's diagEnd.  Counts and flags are reported
    so an anomalous trace cannot pass as clean evidence.
    """
    if type(clocks) is not list or not clocks:
        raise ValueError("clocks must be a non-empty list")
    keys = {
        "plan", "sleepStart", "wake", "lockStart", "lockEnd",
        "readStart", "readThread", "readEnd", "diagStart", "diagEnd",
    }
    rows = []
    previous_end = None
    for item in clocks:
        if type(item) is not dict or set(item) != keys:
            raise ValueError("clock schema")
        for value in item.values():
            ladder.number(value, 0, 10 ** 16, True)
        if previous_end is not None:
            ladder.check(item["sleepStart"] >= previous_end,
                         "clock cross-row order")
        ladder.check(item["sleepStart"] <= item["wake"] <= item["lockStart"],
                     "clock sleep order")
        ladder.check(item["lockStart"] <= item["lockEnd"] <= item["readStart"],
                     "clock lock order")
        ladder.check(item["readStart"] <= item["readEnd"] <= item["diagStart"],
                     "clock read order")
        ladder.check(item["diagStart"] <= item["diagEnd"], "clock diag order")
        previous_end = item["diagEnd"]
        rows.append({
            "sleepMs": round((item["wake"] - item["sleepStart"]) / 1e6, 4),
            "planMs": round(item["plan"] / 1e6, 4),
            "sleepJitterMs": round(
                (item["wake"] - item["sleepStart"] - item["plan"]) / 1e6, 4),
            "lockMs": round(
                (item["lockEnd"] - item["lockStart"]) / 1e6, 4),
            "readMs": round(
                (item["readEnd"] - item["readStart"]) / 1e6, 4),
            "readThreadMs": round(item["readThread"] / 1e6, 4),
            "diagMs": round(
                (item["diagEnd"] - item["diagStart"]) / 1e6, 4),
            "totalMs": round(
                (item["diagEnd"] - item["lockStart"]) / 1e6, 4),
        })
    fields = (
        "sleepMs", "planMs", "sleepJitterMs", "lockMs", "readMs",
        "readThreadMs", "diagMs", "totalMs",
    )
    flags = []
    if any(row["diagMs"] > GAP_WARN_MS for row in rows):
        flags.append("diagnostic_gap_over_limit")
    return {
        "schema": "diag23-clocks-v1",
        "n": len(rows),
        "count": len(rows),
        "crossRowOrderOk": True,
        "flags": flags,
        "summary": {
            field: results18.spread(row[field] for row in rows)
            for field in fields
        },
        "causal_claim": False,
        "static_synthetic_only": True,
    }


def window_checks(trace, expected_samples=None) -> dict:
    """Reuse original window helpers and record counts/flags for anomalies."""
    if type(trace) is not dict:
        raise ValueError("trace must be a dict")
    out = {"schema": "diag23-window-checks-v1"}
    counts = {"expectedSamples": expected_samples}
    if "firstMs" in trace or "gapMs" in trace:
        out["coverage"] = test_oracle19.coverage(
            trace.get("firstMs"), trace.get("gapMs"))
    if all(key in trace for key in ("gapMs", "preOpenMax", "openSettled")):
        out["calibration"] = dir_windows.calibration(
            trace["gapMs"], trace["preOpenMax"], trace["openSettled"])
    if "settledRows" in trace:
        rows = trace["settledRows"]
        end = trace["settledEnd"]
        detail = dir_windows.settled_window(rows, end)
        window = [row[1] for row in rows if end - 1 <= row[0] <= end]
        detail["settledMiB"] = statistics.median(window) if window else None
        out["settled"] = detail
    if "quietRows" in trace:
        rows = trace["quietRows"]
        out["admission_window"] = admit18.window(
            rows, trace.get("floor", FLOOR_MIB))
        counts["quietRows"] = len(rows)
        counts["quietRowsMatch"] = (
            expected_samples is None or len(rows) == expected_samples)
    if "quietRowsMs" in trace:
        out["quiet_cont1"] = quiet_cont1.quiet(trace["quietRowsMs"])
    if "denseRowsNs" in trace:
        out["dense"] = quiet_cont1.dense(trace["denseRowsNs"])
    if "clocks" in trace:
        rows = trace["clocks"]
        out["clocks"] = clock_summary(rows)
        counts["clocks"] = len(rows)
        counts["clocksMatch"] = (
            expected_samples is None or len(rows) == expected_samples)
    out["counts"] = counts
    out["flags"] = _window_flags(out)
    return out


def _admission_gpu(sample):
    source = sample.get("source")
    if type(source) is list and len(source) >= 2:
        value = source[1]
        if type(value) is int or (
                type(value) is float and math.isfinite(value)):
            if 0 <= value <= 100:
                return value
    return None


def _gpu_read_analysis(samples, summary, side, mhz_values):
    admission_values, diagnostic_values = [], []
    low_busy, low_freq_high, opposite, other = [], [], [], []
    missing, out_of_range = [], []
    overflow = {index for index, _ in summary["overflow"]}
    for index, sample in enumerate(samples, 1):
        admission = _admission_gpu(sample)
        diagnostic = sample["gpu"]
        diagnostic_values.append(diagnostic)
        if admission is not None:
            admission_values.append(admission)
        side_invalid = (
            index - 1 < len(side)
            and bool(side[index - 1].get("invalidNodes", 0)))
        if index in overflow or side_invalid:
            out_of_range.append(index)
            continue
        if index in summary["incomplete"] or admission is None:
            missing.append(index)
            continue
        admission_high = admission >= GPU_LOW_PCT
        diagnostic_high = diagnostic >= GPU_LOW_PCT
        if admission_high != diagnostic_high:
            opposite.append(index)
        elif not admission_high and not diagnostic_high:
            low_busy.append(index)
        elif admission_high and diagnostic_high and (
                sample["mhz"] <= LOW_FREQUENCY_MHZ):
            low_freq_high.append(index)
        else:
            other.append(index)
    return {
        "schema": "diag23-gpu-reads-v1",
        "n": len(samples),
        "admissionGpu": (
            results18.spread(admission_values)
            if admission_values else None),
        "diagnosticGpu": results18.spread(diagnostic_values),
        "admissionHighPoints": sum(
            value >= GPU_LOW_PCT for value in admission_values),
        "diagnosticHighPoints": sum(
            value >= GPU_LOW_PCT for value in diagnostic_values),
        "lowBusy": low_busy,
        "lowFrequencyHighBusy": low_freq_high,
        "missingOrIncomplete": missing,
        "outOfRange": out_of_range,
        "oppositeSide": opposite,
        "other": other,
        "counts": {
            "lowBusy": len(low_busy),
            "lowFrequencyHighBusy": len(low_freq_high),
            "missingOrIncomplete": len(missing),
            "outOfRange": len(out_of_range),
            "oppositeSide": len(opposite),
            "other": len(other),
        },
        "lowFrequencyThresholdMhz": LOW_FREQUENCY_MHZ,
        "note": (
            "two GPU reads are reported separately (admission source and "
            "diagnostic direct); missing/out-of-range/opposite-side/other "
            "points are listed separately; skew is a direct-read to PDH "
            "acquisition difference, not a sensor internal integration "
            "window; no external application attribution"),
        "static_synthetic_only": True,
    }


def _node_rate_summary(samples):
    summary = {}
    for index, kind in enumerate(load16.TYPES):
        rows = []
        for sample in samples:
            row = sample["engines"][index]
            if row is None:
                continue
            rows.append((sum(row[:5]), row[5], row[6]))
        if not rows:
            summary[kind] = {
                "observed": 0, "rate": None, "delta": None,
                "tiesGtOne": 0, "maxRate": None, "maxDelta": None,
            }
            continue
        summary[kind] = {
            "observed": len(rows),
            "rate": results18.spread(row[0] for row in rows),
            "delta": results18.spread(row[1] for row in rows),
            "tiesGtOne": sum(row[2] > 1 for row in rows),
            "maxRate": round(max(row[0] for row in rows), 4),
            "maxDelta": round(max(row[1] for row in rows), 4),
        }
    return summary


def _point_dominance(samples, summary):
    """Classify each high point by the winning row's parent-group majority.

    A clean point needs the expected study group to be a strict majority
    (2 * study > total); a different strict-majority group is measured
    interference; no strict majority is split/unattributed quality loss.
    """
    high = set(summary["highAt"])
    expected, unexpected, split = [], [], []
    for index, sample in enumerate(samples, 1):
        if index not in high:
            continue
        rows = [
            (kind_index, row)
            for kind_index, row in enumerate(sample["engines"])
            if row is not None
        ]
        if not rows:
            split.append(index)
            continue
        best = max(rows, key=lambda item: (sum(item[1][:5]), item[1][5]))
        values = best[1][:5]
        total = sum(values)
        if total <= 0:
            split.append(index)
            continue
        if 2 * values[EXPECTED_GROUP_INDEX] > total:
            expected.append(index)
        elif any(
                2 * value > total
                for group, value in enumerate(values)
                if group != EXPECTED_GROUP_INDEX):
            unexpected.append(index)
        else:
            split.append(index)
    return {
        "expectedDominant": expected,
        "unexpectedDominant": unexpected,
        "splitOrUnattributed": split,
        "counts": {
            "expectedDominant": len(expected),
            "unexpectedDominant": len(unexpected),
            "splitOrUnattributed": len(split),
        },
    }


def _window_flags(windows):
    if windows is None:
        return []
    flags = []
    counts = windows.get("counts")
    if counts:
        if counts.get("quietRowsMatch") is False:
            flags.append("quiet_row_count_mismatch")
        if counts.get("clocksMatch") is False:
            flags.append("clock_count_mismatch")
    for key, prefix in (
            ("admission_window", "admission_window"),
            ("quiet_cont1", "quiet_cont1"),
            ("dense", "dense")):
        state = windows.get(key)
        if state is not None and state != "eligible":
            flags.append(prefix + "_" + str(state))
    coverage = windows.get("coverage")
    if coverage is not None:
        first_warn, gap_warn = coverage
        if first_warn:
            flags.append("coverage_first_warning")
        if gap_warn:
            flags.append("coverage_gap_warning")
    calibration = windows.get("calibration")
    if calibration is not None:
        if calibration["gapExceeded"]:
            flags.append("calibration_gap_exceeded")
        if calibration["preOpenNotLower"]:
            flags.append("calibration_pre_open_not_lower")
    settled = windows.get("settled")
    if settled is not None:
        if settled["insufficientCount"]:
            flags.append("settled_insufficient_count")
        if settled["insufficientSpan"]:
            flags.append("settled_insufficient_span")
    clocks = windows.get("clocks")
    if clocks is not None:
        flags.extend(clocks.get("flags", []))
    return list(dict.fromkeys(flags))


def analyze_telemetry(log, trace=None, control=False) -> dict:
    """P0 static analysis of one anonymous panel using original DIR tools."""
    if type(log) is not dict:
        raise ValueError("log must be a dict")
    samples = rates21.diagnostics(log)
    profile = results19.profile(log)
    audit = rates21.report(log)
    summary = test_oracle19.summarize(samples, audit["invalid"])
    source_errors = []
    for index, sample in enumerate(samples):
        source = sample.get("source")
        valid_source = (
            type(source) is list and len(source) == 7
            and type(source[0]) in (int, float)
            and not isinstance(source[0], bool)
            and source[0] == sample["free"]
            and type(source[1]) in (int, float)
            and not isinstance(source[1], bool)
            and source[1] == sample["gpu"]
            and type(source[2]) in (int, float)
            and not isinstance(source[2], bool)
            and source[2] == sample["temp"]
            and all(type(source[i]) is bool for i in (3, 4, 5))
            and type(source[6]) in (int, float)
            and not isinstance(source[6], bool)
            and math.isfinite(source[6]) and 0 <= source[6] <= 100)
        if not valid_source:
            source_errors.append(index + 1)
    source_checks = {
        "schema": "diag23-sample-source-v1",
        "n": len(samples),
        "errors": source_errors,
        "valid": not source_errors,
        "policy": (
            "each sample source must be a 7-item admission observation "
            "matching free/gpu/temp with boolean flags and numeric cpu; "
            "empty, mismatched or malformed source is quality insufficient"),
    }
    browser_summary = (
        browser22.summary(log) if "browser" in log else None)
    windows = (
        window_checks(trace, len(samples)) if trace is not None else None)
    timeline_report = None
    timeline_flags = []
    if trace is not None:
        has_rows = trace.get("quietRows") is not None
        has_clocks = trace.get("clocks") is not None
        if has_rows and has_clocks:
            try:
                timeline_report = test_oracle21.timeline(
                    trace["quietRows"], samples, trace["clocks"])
            except ValueError:
                timeline_flags.append("timeline_mismatch")
        elif has_rows:
            timeline_flags.append("timeline_missing_clocks")
        elif has_clocks:
            timeline_flags.append("timeline_missing_quiet_rows")
        else:
            timeline_flags.append("timeline_missing_rows_and_clocks")
    window_flags = list(dict.fromkeys(
        _window_flags(windows) + timeline_flags))
    probe_control = (
        probe19.review(log, True) if control else None)

    missing_per_sample = [sample["missing"] for sample in samples]
    missing_bounds = {
        "schema": "diag23-missing-bounds-v1",
        "missingPerSample": missing_per_sample,
        "missingTotal": sum(missing_per_sample),
        "missingSamples": [
            index + 1 for index, value in enumerate(missing_per_sample)
            if value],
        "incomplete": summary["incomplete"],
        "overflow": summary["overflow"],
        "invalidNodes": summary["invalidNodes"],
        "retries": log["retries"],
        "fault": log.get("fault"),
        "outOfRangeWinners": profile["winners"],
        "checked": audit["checked"],
        "legacyConflicts": audit["legacyConflicts"],
        "reconstructed": False,
        "policy": (
            "original validators reject out-of-range values; missing readings "
            "are counted and excluded from votes, never reconstructed"),
    }

    mhz_values = [sample["mhz"] for sample in samples]
    mw_values = [sample["mw"] for sample in samples]
    busy_values = [sample["gpu"] for sample in samples]
    frequency_power = {
        "schema": "diag23-frequency-power-v1",
        "n": len(samples),
        "mhz": results18.spread(mhz_values),
        "watts": results18.spread([value / 1000 for value in mw_values]),
        "busyPct": results18.spread(busy_values),
        "highPoints": sum(value >= GPU_LOW_PCT for value in busy_values),
        "peakThroughputScaled": False,
        "causalAttribution": False,
        "note": (
            "low-frequency busy percentage is not converted to proportional "
            "peak throughput and does not attribute an application"),
    }

    wall_values = [sample["wallMs"] for sample in samples]
    thread_values = [sample["threadMs"] for sample in samples]
    skew_values = [1000 * sample["skew"] for sample in samples]
    interval_values = [sample["interval"] for sample in samples]
    outside_vote = [
        index + 1 for index, sample in enumerate(samples)
        if not (VOTE_INTERVAL_MIN_S <= sample["interval"]
                <= VOTE_INTERVAL_MAX_S)]
    skew_over = [
        index + 1 for index, sample in enumerate(samples)
        if sample["skew"] > MAX_SKEW_S]
    wall_over = [
        index + 1 for index, sample in enumerate(samples)
        if sample["wallMs"] >= MAX_WALL_MS]
    votes_total = sum(summary["votes"].values())
    flags = []
    if outside_vote:
        flags.append("interval_outside_vote_window")
    if skew_over:
        flags.append("skew_over_limit")
    if wall_over:
        flags.append("wall_cost_over_limit")
    if missing_bounds["missingTotal"]:
        flags.append("missing_readings")
    if audit["invalid"] or summary["invalidNodes"] or summary["overflow"]:
        flags.append("invalid_node_overflow")
    if summary["high"] and votes_total < summary["high"]:
        flags.append("high_points_without_votes")
    if summary["jumps"]:
        flags.append("memory_jump_observed")
    if source_errors:
        flags.append("invalid_sample_source")
    flags.extend(window_flags)
    flags = list(dict.fromkeys(flags))
    sampling_self_interference = {
        "schema": "diag23-sampling-self-interference-v1",
        "n": len(samples),
        "wallMs": results18.spread(wall_values),
        "threadMs": results18.spread(thread_values),
        "skewMs": results18.spread(skew_values),
        "intervalSec": results18.spread(interval_values),
        "costMsMedian": round(statistics.median(wall_values), 2),
        "outsideVoteWindow": outside_vote,
        "skewOverLimit": skew_over,
        "wallAtOrOverLimit": wall_over,
        "voteEligiblePoints": len(samples) - len(outside_vote),
        "highWithoutVote": summary["high"] - votes_total,
        "flags": flags,
        "causalClaim": False,
        "skewNote": (
            "skew is direct-read to PDH acquisition difference, not a "
            "sensor internal integration window"),
        "static_synthetic_only": True,
    }
    gpu_reads = _gpu_read_analysis(
        samples, summary, log["side"], mhz_values)
    node_rates = _node_rate_summary(samples)

    nodes = {
        "schema": "diag23-nodes-v1",
        "engineTypes": list(load16.TYPES),
        "groups": list(test_oracle19.GROUPS),
        "probeNames": list(probe19.NAMES),
        "parentMap": list(probe19.PARENTS),
        "winners": summary["votes"],
        "votes": summary["votes"],
        "peaks": summary["peaks"],
        "engine": summary["engine"],
        "high": summary["high"],
        "highAt": summary["highAt"],
        "invalidNodes": summary["invalidNodes"],
        "overflow": summary["overflow"],
        "incomplete": summary["incomplete"],
        "nodeOverLimit": profile["winners"],
        "nodeRates": node_rates,
        "nodeRatePolicy": (
            "winning physical node per type with running-time delta; node "
            "percentages are not summed as whole-card utilization"),
        "sameAdapterOnly": True,
        "sameCardChecks": "load16.join/admit18.memory filter by adapter LUID",
        "aliasPolicy": (
            "rejected by load16.join/admit18.memory/probe19.panel; never "
            "merged"),
    }

    validated_by = [
        "rates21.diagnostics", "results19.profile", "rates21.report",
        "test_oracle19.summarize",
    ]
    if browser_summary is not None:
        validated_by.append("browser22.summary")
    if probe_control is not None:
        validated_by.append("probe19.review(control=True)")

    return {
        "schema": "diag23-p0-analysis-v1",
        "n": len(samples),
        "validated_by": validated_by,
        "original_profile": profile,
        "audit": audit,
        "summarize": summary,
        "dir22_panel_summary": browser_summary,
        "nodes": nodes,
        "windows": windows,
        "window_flags": window_flags,
        "source_checks": source_checks,
        "timeline": {
            "validator": "test_oracle21.timeline",
            "checked": timeline_report is not None,
            "n": len(timeline_report) if timeline_report is not None else 0,
            "flags": timeline_flags,
            "rows": timeline_report,
            "policy": (
                "quiet rows, diagnostic source and clocks must share one "
                "timeline; mismatch or missing inputs cannot be clean"),
        },
        "missing_bounds": missing_bounds,
        "gpu_reads": gpu_reads,
        "frequency_power": frequency_power,
        "sampling_self_interference": sampling_self_interference,
        "probe_control": probe_control,
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
        "no_reconstruction": True,
        "no_attribution": True,
    }


def _build_fixed_workload_model():
    model = iir22.model_512()
    qualification = iir22.qualification_checks()
    versions = model["iir21_model"]["versions"]
    signature = {
        version: {
            field: versions[version][field]
            for field in FIXED_WORKLOAD_FIELDS
        }
        for version in VERSIONS
    }
    return {
        "schema": "diag23-fixed-workload-v1",
        "tier": dict(model["tier"]),
        "mode": model["mode"],
        "versions": list(VERSIONS),
        "no_fourth_version": True,
        "fourth_version": False,
        "same_condition": True,
        "expected_group": EXPECTED_WORKLOAD_GROUP,
        "bounded": {
            "max_samples": MAX_POINTS,
            "max_attempts": MAX_ATTEMPTS,
            "workload_units_per_version": WORKLOAD_UNITS_PER_VERSION,
            "dynamic_execution": False,
        },
        "workload_signature": signature,
        "iir22_model": model,
        "iir22_qualification": qualification,
        "admission_authority": False,
        "hard_protections_preserved": True,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
        "coordinator_gate": (
            "experiment_gate.py double-lock owns all dynamic runs"),
    }


def fixed_workload_model() -> dict:
    """Minimal bounded synthetic fixed-workload model reusing iir22/iir21."""
    global _FIXED_MODEL_CACHE
    if _FIXED_MODEL_CACHE is None:
        _FIXED_MODEL_CACHE = _build_fixed_workload_model()
    return copy.deepcopy(_FIXED_MODEL_CACHE)


def fixed_workload_diagnostic(stats_by_version, telemetry, trace=None) -> dict:
    """Diagnose bounded synthetic telemetry against the fixed IIR workload.

    Original iir22 validators are called unchanged and raise on forged or
    mismatched stats.  Telemetry is bounded to MAX_POINTS and validated by
    the original panel tools.  Interference is reported, never attributed
    causally and never used as admission.
    """
    if type(telemetry) is not dict:
        raise ValueError("telemetry must be a dict")
    samples = telemetry.get("samples")
    if type(samples) is not list or not (1 <= len(samples) <= MAX_POINTS):
        raise ValueError("bounded telemetry requires 1..24 samples")
    comparison = iir22.fair_compare_512(stats_by_version)
    analysis = analyze_telemetry(telemetry, trace)
    model = fixed_workload_model()
    signature = model["workload_signature"]
    mismatches = []
    for version in VERSIONS:
        sync = comparison["sync_transfer_total_cost"][version]
        unpack = comparison["unpack"]["versions"][version]
        observed = {
            "submissions": sync["submissions"],
            "fence_waits": sync["fence_waits"],
            "commands": sync["commands"],
            "barriers": sync["barriers"],
            "copies": sync["copies_model"],
            "host_unpack_calls": unpack["host_unpack_calls"],
            "host_unpack_bytes": unpack["host_unpack_bytes"],
            "write_transfer_bytes": sync["write_transfer_bytes"],
            "read_transfer_bytes": sync["read_transfer_bytes"],
            "total_transfer_bytes": sync["total_transfer_bytes"],
            "budget_bytes": sync["budget_bytes"],
        }
        for field in FIXED_WORKLOAD_FIELDS:
            if observed[field] != signature[version][field]:
                mismatches.append({
                    "version": version,
                    "field": field,
                    "expected": signature[version][field],
                    "observed": observed[field],
                })
    summary = analysis["summarize"]
    audit = analysis["audit"]
    self_interference = analysis["sampling_self_interference"]
    dominance = _point_dominance(telemetry["samples"], summary)
    votes_total = sum(summary["votes"].values())
    quality_reasons = []
    telemetry_reasons = []
    interference_reasons = []
    if len(samples) != MAX_POINTS:
        quality_reasons.append("incomplete_sample_count")
    if mismatches:
        quality_reasons.append("workload_signature_mismatch")
    if audit["invalid"] or summary["invalidNodes"] or summary["overflow"]:
        quality_reasons.append("invalid_node_overflow")
    if summary["incomplete"] or analysis["missing_bounds"]["missingTotal"]:
        quality_reasons.append("missing_or_incomplete_readings")
    if self_interference["outsideVoteWindow"]:
        quality_reasons.append("interval_outside_vote_window")
    if self_interference["skewOverLimit"]:
        quality_reasons.append("skew_over_limit")
    if self_interference["wallAtOrOverLimit"]:
        quality_reasons.append("probe_cost_over_limit")
    if summary["high"] == 0:
        quality_reasons.append("workload_not_observed")
    if summary["high"] and votes_total < summary["high"]:
        quality_reasons.append("high_points_without_votes")
    if dominance["splitOrUnattributed"]:
        quality_reasons.append("high_points_without_expected_dominance")
    if analysis["source_checks"]["errors"]:
        quality_reasons.append("invalid_sample_source")
    quality_reasons.extend(analysis["window_flags"])
    if summary["jumps"]:
        telemetry_reasons.append("memory_jump_observed")
    peaks = summary["peaks"]
    external_dominance = bool(
        dominance["unexpectedDominant"]
        or (peaks and any(
            group != EXPECTED_WORKLOAD_GROUP for group in peaks)))
    if external_dominance:
        telemetry_reasons.append("unexpected_dominant_group")
    quality_reasons = list(dict.fromkeys(quality_reasons))
    telemetry_reasons = list(dict.fromkeys(telemetry_reasons))
    interference_reasons = list(dict.fromkeys(interference_reasons))
    quality_insufficient = bool(quality_reasons)
    telemetry_warning = bool(telemetry_reasons)
    measured_interference = False
    workload_observed = (
        summary["high"] > 0
        and summary["engine"] is not None
        and len(dominance["expectedDominant"]) == summary["high"]
        and not mismatches
    )
    clean_ok = (
        not quality_insufficient
        and not telemetry_warning
        and not measured_interference
        and workload_observed
        and votes_total == summary["high"]
        and len(samples) == MAX_POINTS
        and not mismatches
    )
    if quality_insufficient:
        verdict = "quality_insufficient"
    elif telemetry_warning:
        verdict = "telemetry_warning"
    elif measured_interference:
        verdict = "interference"
    elif clean_ok:
        verdict = "clean"
    else:
        verdict = "inconclusive"
    interference = measured_interference
    return {
        "schema": "diag23-fixed-workload-diagnostic-v1",
        "verdict": verdict,
        "clean": verdict == "clean",
        "quality_insufficient": quality_insufficient,
        "quality_reasons": quality_reasons,
        "telemetry_warning": telemetry_warning,
        "telemetry_reasons": telemetry_reasons,
        "measured_interference": measured_interference,
        "interference_detected": interference,
        "interference_reasons": interference_reasons,
        "measured_interference_scope": (
            "false without an independent fixed-workload device probe with "
            "overlap and foreground effect; external dominance is telemetry "
            "warning only"),
        "workload_observed": workload_observed,
        "dominance": dominance,
        "sample_count_complete": len(samples) == MAX_POINTS,
        "votes_total": votes_total,
        "window_flags": list(analysis["window_flags"]),
        "source_errors": list(analysis["source_checks"]["errors"]),
        "workload_signature_ok": not mismatches,
        "workload_signature_mismatches": mismatches,
        "bounded": {
            "max_samples": MAX_POINTS,
            "max_attempts": MAX_ATTEMPTS,
            "n_samples": len(samples),
            "workload_units_per_version": WORKLOAD_UNITS_PER_VERSION,
        },
        "tier": dict(model["tier"]),
        "mode": model["mode"],
        "versions": list(VERSIONS),
        "no_fourth_version": True,
        "same_condition": comparison["same_condition"],
        "expected_group": EXPECTED_WORKLOAD_GROUP,
        "engine": summary["engine"],
        "votes": summary["votes"],
        "peaks": peaks,
        "high": summary["high"],
        "analysis": analysis,
        "stats_summary": {
            "schema": comparison["schema"],
            "unpack_origin": comparison["unpack_origin"],
            "product_path_uses_iir_tile_unpack": (
                comparison["product_path_uses_iir_tile_unpack"]),
            "new_host_instrumentation_required": (
                comparison["new_host_instrumentation_required"]),
            "no_fourth_version": comparison["no_fourth_version"],
            "fairness_all_equal": comparison["fairness"]["all_equal"],
            "sync_transfer_total_cost": comparison[
                "sync_transfer_total_cost"],
        },
        "iir22_comparison": comparison,
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
        "no_reconstruction": True,
        "causal_attribution": False,
    }


def interference_counterexample() -> dict:
    """Bounded synthetic clean, quality, warning and interference cases."""
    stats = synthetic_stats()
    clean = fixed_workload_diagnostic(stats, synthetic_panel(None))
    external = fixed_workload_diagnostic(
        stats, synthetic_panel("external_workload"))
    gap = fixed_workload_diagnostic(stats, synthetic_panel("sampling_gap"))
    jump = fixed_workload_diagnostic(stats, synthetic_panel("memory_jump"))
    forged = copy.deepcopy(stats)
    forged["18"]["copies"] = 4
    forgery_rejected = False
    try:
        iir22.fair_compare_512(forged)
    except ValueError:
        forgery_rejected = True
    expected = {
        "clean_clean": clean["verdict"] == "clean" and clean["clean"],
        "external_telemetry_warning": (
            external["verdict"] == "telemetry_warning"
            and external["telemetry_warning"]
            and not external["measured_interference"]
            and not external["interference_detected"]
            and "unexpected_dominant_group"
            in external["telemetry_reasons"]),
        "sampling_gap_quality": (
            gap["verdict"] == "quality_insufficient"
            and gap["quality_insufficient"]
            and not gap["measured_interference"]),
        "memory_jump_warning": (
            jump["verdict"] == "telemetry_warning"
            and jump["telemetry_warning"]
            and not jump["measured_interference"]),
        "stats_forgery_rejected": forgery_rejected,
    }
    if not all(expected.values()):
        raise ValueError("interference counterexample expectation failed")
    return {
        "schema": "diag23-interference-counterexample-v1",
        "clean": {
            "verdict": clean["verdict"],
            "interference_detected": clean["interference_detected"],
            "quality_insufficient": clean["quality_insufficient"],
            "telemetry_warning": clean["telemetry_warning"],
            "workload_observed": clean["workload_observed"],
            "engine": clean["engine"],
            "peaks": clean["peaks"],
        },
        "external_workload": {
            "verdict": external["verdict"],
            "interference_detected": external["interference_detected"],
            "measured_interference": external["measured_interference"],
            "quality_insufficient": external["quality_insufficient"],
            "telemetry_warning": external["telemetry_warning"],
            "reasons": external["telemetry_reasons"],
            "telemetry_reasons": external["telemetry_reasons"],
            "engine": external["engine"],
            "peaks": external["peaks"],
        },
        "sampling_gap": {
            "verdict": gap["verdict"],
            "interference_detected": gap["interference_detected"],
            "quality_insufficient": gap["quality_insufficient"],
            "telemetry_warning": gap["telemetry_warning"],
            "quality_reasons": gap["quality_reasons"],
            "reasons": gap["interference_reasons"],
            "engine": gap["engine"],
            "peaks": gap["peaks"],
        },
        "memory_jump": {
            "verdict": jump["verdict"],
            "interference_detected": jump["interference_detected"],
            "quality_insufficient": jump["quality_insufficient"],
            "telemetry_warning": jump["telemetry_warning"],
            "telemetry_reasons": jump["telemetry_reasons"],
            "engine": jump["engine"],
            "peaks": jump["peaks"],
        },
        "stats_forgery_rejected": forgery_rejected,
        "expected": expected,
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "static_synthetic_only": True,
        "measured": False,
    }


def device_part_interface() -> dict:
    """Static interface for a future device part; no device authorization."""
    return {
        "schema": "diag23-device-part-interface-v1",
        "authorized": False,
        "dynamic_execution": False,
        "static_only": True,
        "coordinator_gate": (
            "experiment_gate.py double-lock owns all dynamic runs"),
        "preserved_versions": list(VERSIONS),
        "no_fourth_version": True,
        "existing_versions_unchanged": True,
        "foreground_workload": {
            "tier": {"width": 512, "height": 512, "strip_rows": 85},
            "mode": "exact",
            "versions": list(VERSIONS),
            "fixed_same_workload": True,
            "workload_units_per_version": WORKLOAD_UNITS_PER_VERSION,
            "source": "fixed_workload_model() from iir22.model_512()",
        },
        "fixed_bytes": {
            "output_bytes": 3 * 512 * 512 * 4,
            "source": "fixed_workload_model() workload_signature",
        },
        "arms": {
            "I": "idle",
            "N": (
                "natural appearance only after legal admission in the fixed "
                "observation segment"),
            "C": (
                "from idle add fixed light load in the same process; second "
                "queue and overlap evidence required"),
        },
        "three_consecutive_points": {"I": 3, "N": 3},
        "legal_admission_required": True,
        "contention": {
            "scope": "same_process",
            "bounded": True,
            "second_queue": True,
            "light_contention": True,
            "max_extra_queues": 1,
            "changes_existing_versions": False,
            "default_enabled": False,
            "enable_flag": "--diag-contention",
            "disable_flag": "--diag-no-contention",
        },
        "timestamp_valid_bits": {
            "source": "selected VkQueueFamilyProperties.timestampValidBits",
            "wrap_handled": True,
            "half_range_protection": True,
            "ambiguous_half_range_conclusion": False,
            "foreground_readback_all_arms": True,
        },
        "prerequisite_policy": {
            "required_consecutive_same_type_points": 3,
            "same_type_required": True,
            "aligned_required": True,
            "enforced_by": "coordinator_block_runner",
            "measured_here": False,
            "proves_passed": False,
        },
        "overlap_rule": {
            "requires_actual_overlap": True,
            "requires_second_queue": True,
            "launch_order_not_enough": True,
            "no_overlap_not_counted": True,
            "missing_timestamps_not_counted": True,
            "overlap_fields": ["queue_id", "role", "start", "end", "overlap"],
            "scope": "command_window_top_bottom_timestamp_intersection",
            "execution_unit_parallelism_proven": False,
        },
        "stats_verification": {
            "handshake_verified_in_stats": False,
            "output_verified_in_stats": False,
            "owner": "coordinator separate in-place proof",
        },
        "measurement_fields": [
            "device_timestamp_span",
            "foreground_launch_to_complete",
            "throughput",
            "actual_queue_latency",
            "submit_to_reclaim",
            "nested_wait",
            "exit_full_path",
        ],
        "unmeasurable_policy": "null or blank when unavailable; never estimated",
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
        "nullable_fields": {
            "gpu_timestamps": None,
            "queue_latency": None,
            "policy": "null or blank when unavailable; never estimated",
        },
        "record_schema": {
            "queue_id": "anonymous bounded label",
            "role": "foreground or contention",
            "version": "18, 19 or 20",
            "start": "monotonic timestamp or null",
            "end": "monotonic timestamp or null",
            "overlap": "boolean actual overlap only",
            "gpu_start": "nullable",
            "gpu_end": "nullable",
            "queue_latency": "nullable",
        },
        "admission_authority": False,
        "hard_protections_relaxed": False,
        "measured": False,
        "private_material": False,
        "raw_logs": False,
        "process_or_connection_info": False,
    }


def interface_list() -> dict:
    return {
        "schema": "diag23-interface-v1",
        "module": "diag23",
        "reused_tools": [
            "load16", "admit18", "probe19", "rates21", "browser22",
            "results18", "results19", "test_oracle19", "dir_windows",
            "quiet_cont1", "iir22", "iir21", "iir18", "iir19", "iir20",
        ],
        "reused_versions": list(VERSIONS),
        "no_fourth_version": True,
        "fourth_version": False,
        "tiers": [
            {"width": 37, "height": 341, "strip_rows": 85},
            {"width": 512, "height": 512, "strip_rows": 85},
        ],
        "primary": {"width": 37, "height": 341, "strip_rows": 85},
        "comparison_tier": {"width": 512, "height": 512, "strip_rows": 85},
        "fixed_workload_tier": {"width": 512, "height": 512, "strip_rows": 85},
        "fixed_workload_mode": "exact",
        "fixed_workload_versions": list(VERSIONS),
        "expected_group": EXPECTED_WORKLOAD_GROUP,
        "bounds": {
            "max_points": MAX_POINTS,
            "max_attempts": MAX_ATTEMPTS,
            "workload_units_per_version": WORKLOAD_UNITS_PER_VERSION,
            "quiet_points": QUIET_POINTS,
            "quiet_span_mib": QUIET_SPAN_MIB,
            "quiet_deadline_s": QUIET_DEADLINE_S,
            "gpu_low_pct": GPU_LOW_PCT,
            "low_frequency_mhz": LOW_FREQUENCY_MHZ,
            "cpu_low_pct": CPU_LOW_PCT,
            "vote_interval_s": [VOTE_INTERVAL_MIN_S, VOTE_INTERVAL_MAX_S],
            "paired_interval_s": [
                PAIRED_INTERVAL_MIN_S, PAIRED_INTERVAL_MAX_S],
            "max_skew_s": MAX_SKEW_S,
            "max_wall_ms": MAX_WALL_MS,
            "settled_window_s": SETTLED_WINDOW_S,
            "settled_min_points": SETTLED_MIN_POINTS,
            "settled_min_span_s": SETTLED_MIN_SPAN_S,
            "gap_warn_ms": GAP_WARN_MS,
            "jump_mib": JUMP_MIB,
            "event_mib": EVENT_MIB,
            "reserve_mib": RESERVE_MIB,
            "floor_mib": FLOOR_MIB,
            "high_floor_mib": HIGH_FLOOR_MIB,
            "streaming_budget_bytes": 4 * 1024 * 1024,
            "resident_cap_bytes": 256 * 1024 * 1024,
            "sample_sleep_s": SAMPLE_SLEEP_S,
        },
        "p0_api": [
            "analyze_telemetry(log, trace=None, control=False)",
            "same_card_nodes(use, ticks, old, dedicated, shared, adapter, "
            "seconds, groups=None)",
            "window_checks(trace)",
            "clock_summary(clocks)",
        ],
        "diagnostic_api": [
            "fixed_workload_model()",
            "fixed_workload_diagnostic(stats_by_version, telemetry, "
            "trace=None)",
            "synthetic_stats()",
            "synthetic_panel(interference=None)",
            "interference_counterexample()",
        ],
        "api": [
            "analyze_telemetry(log, trace=None, control=False)",
            "same_card_nodes(use, ticks, old, dedicated, shared, adapter, "
            "seconds, groups=None)",
            "window_checks(trace)",
            "clock_summary(clocks)",
            "fixed_workload_model()",
            "fixed_workload_diagnostic(stats_by_version, telemetry, "
            "trace=None)",
            "synthetic_stats()",
            "synthetic_panel(interference=None)",
            "interference_counterexample()",
            "device_part_interface()",
            "interface_list()",
            "main()",
        ],
        "device_part": device_part_interface(),
        "output_schema": {
            "p0_analysis": "diag23-p0-analysis-v1",
            "same_card_nodes": "diag23-same-card-nodes-v1",
            "window_checks": "diag23-window-checks-v1",
            "clocks": "diag23-clocks-v1",
            "gpu_reads": "diag23-gpu-reads-v1",
            "fixed_workload": "diag23-fixed-workload-v1",
            "fixed_workload_diagnostic": (
                "diag23-fixed-workload-diagnostic-v1"),
            "interference_counterexample": (
                "diag23-interference-counterexample-v1"),
            "device_run": "diag23-device-run-v1",
            "device_diagnostic": "diag23-device-diagnostic-v1",
            "device_sensitivity": "diag23-device-sensitivity-v1",
        },
        "device_source_module": "diag23.device_diag",
        "device_replay_module": "diag23.device_replay",
        "device_source_api": [
            "generate_iir18_source()",
            "validate_generated_source(text)",
            "device_source_interface()",
            "main()",
        ],
        "device_replay_api": [
            "synthetic_run_record(launch_ms=100.0, contention=False, "
            "gpu_available=True, overlap_ns=500000, period_ns=1.0, "
            "tag=None)",
            "validate_run_record(record, expect_contention=None)",
            "recompute_diagnostic(sets, work_bytes=3145728, "
            "extra_bytes=1048576)",
            "recompute_sensitivity(pairs)",
            "device_replay_interface()",
            "main()",
        ],
        "reused_original_protections": [
            "rates21.diagnostics strict binary64 parent audit",
            "results19.profile and test_oracle19.summarize/details",
            "browser22.review/summary same-window splits",
            "load16.join/admit18.memory same-adapter filter",
            "probe19.panel alias and paired-interval checks",
            "admit18.window/quiet_cont1/dir_windows/test_oracle19.coverage "
            "windows",
            "iir22.fair_compare_512 same-condition/no-fourth/copies policy",
            "iir22.qualification_checks 37x341 and 4 MiB protections",
        ],
        "admission_authority": False,
        "hard_protections_preserved": True,
        "hard_protections_relaxed": False,
        "no_reconstruction": True,
        "no_app_attribution": True,
        "no_causality_claim": True,
        "static_synthetic_only": True,
        "dynamic_execution": False,
        "network": False,
        "device": False,
        "model_only": True,
        "measured": False,
        "private_material": False,
        "raw_logs": False,
        "process_or_connection_info": False,
        "coordinator_gate": (
            "experiment_gate.py double-lock owns all dynamic runs"),
        "usage_peak": "unknown left blank; worker does not infer",
        "notes": (
            "P0 reuses original same-card node, window, missing/out-of-range, "
            "frequency/power and sampling self-interference tools; the "
            "fixed-workload diagnostic is minimal, bounded to 24 samples and "
            "one synthetic 512x512 exact pass per version, and never grants "
            "admission"),
    }


def main():
    payload = {
        "interface": interface_list(),
        "fixed_workload": fixed_workload_model(),
        "clean_diagnostic": fixed_workload_diagnostic(
            synthetic_stats(), synthetic_panel(None)),
        "interference_counterexample": interference_counterexample(),
    }
    print(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
