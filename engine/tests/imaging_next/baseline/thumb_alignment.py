"""Offline event alignment and closed numeric statistics for anonymized receipts.

No photographs, private material, devices, processes, network or repository
writes. Historical parsing and schemas are reused from desktop_records,
exercise_replay, navigation_halt and thumb_live.
"""

import hashlib
import json
import math
import sys
from itertools import pairwise
from pathlib import Path
from statistics import median

import desktop_records as dr
import exercise_replay as er
import navigation_halt as halt
import navigation_tables as nt
import thumb_live as live
from overlap_summary import public
from raw_checks import Reject, check

SAMPLE_WAIT_S = 1.65
WALL_ROUND_S = 0.0005
EVENT_ROUND_S = 0.0005
MAX_NUMBER = 10**12
MAX_DEPTH = 64
GAP_LIMIT_MS = 5000
HOST_PEAK_ADD_MIB = 512.0
DESKTOP_PEAK_ADD_MIB = 128.0
LATE_START_S = 30.0
LATE_END_S = 2.0
METRICS = ("desktop_private_mib", "host_private_mib", "webview2_private_mib")
REST_METRICS = METRICS + ("host_vram_mib", "js_heap_mib")
ALIGN_FIELDS = (
    "points",
    "offset_lo_s",
    "offset_hi_s",
    "drift_s",
    "point_offset_s",
    "first_wall_s",
    "last_wall_s",
)
WINDOW_FIELDS = (
    "segment",
    "start_lo_s",
    "start_hi_s",
    "end_lo_s",
    "end_hi_s",
    "point_start_s",
    "point_end_s",
)
GAP_FIELDS = (
    "segment",
    "before",
    "after",
    "gap_ms",
    "gap_lo_ms",
    "gap_hi_ms",
    "live_ms",
    "bounded_ms",
    "bounded_lo_ms",
    "bounded_hi_ms",
    "unknown_ms",
    "unknown_lo_ms",
    "unknown_hi_ms",
    "over",
)
REST_FIELDS = (
    "first",
    "last",
    "rest_top",
    "sample_top",
    "ts",
    "ols",
    "net",
)
RECOVERY_FIELDS = (
    "peak",
    "peak_window",
    "next",
    "base",
    "state",
    "return_index",
    "return_wall_s",
    "return_lag_s",
    "lag_lo_s",
    "lag_hi_s",
    "min_after",
    "tail",
)
HALT_FIELDS = (
    "complete",
    "interrupted",
    "samples",
    "last_wall_s",
    "last_through_s",
    "stop_used",
    "stop_temp",
    "same_time_host",
    "splice",
    "recovery_windows",
    "recovery_arms",
)
SOAK_FIELDS = (
    "history",
    "align",
    "gaps",
    "samples",
    "extra",
    "windows",
    "classify",
    "rest",
    "recovery",
    "boundary",
)
P03_FIELDS = (
    "done",
    "desktop_marks",
    "stop_line",
    "stop_index_reason",
    "cause_known",
    "pilot_rejected",
    "quarantined",
)
SOAK_SHA256 = "67f8abf5d5f8232a75ab67235737a266fde9072f5a0b477cab0bbf7cf1fb9e83"
HALTED_SHA256 = "08939010c87ba8cc98df1a3c9eca9d459366ec3a52eac2af27a6a9058c7370c5"
P03_SHA256 = "e15b28a2cce8acf29a00e8c0f9b6b5da6cccf01bcd69a0a9102973272f1f34f4"
STOPS_SHA256 = "84f2b8f7d50ec9bf653af7dc16f508bf661175f279b5ced2b34928baa166450b"
FAILURE_CATEGORIES = frozenset(
    {
        "warmup", "active", "activity", "gap", "interval", "sampling",
        "drain", "time coverage", "drift1", "drift2", "long stall",
        "desktop_private_mib/delta", "host_private_mib/delta",
        "webview2_private_mib/delta", "host_vram_mib/delta",
        "js_heap_mib/delta", "desktop_handles/delta",
        "desktop_gdi_user/delta", "host_handles/delta",
        "desktop_private_mib/slope", "host_private_mib/slope",
        "webview2_private_mib/slope", "host_vram_mib/slope",
        "js_heap_mib/slope", "desktop_private_mib/ols",
        "desktop_private_mib/peak", "host_private_mib/peak",
        "webview2_private_mib/peak",
    }
)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        check(key not in result, "duplicate key")
        result[key] = value
    return result


def _constant(_value):
    raise Reject("non-finite")


def _finite(value, depth=0):
    check(depth <= MAX_DEPTH, "depth")
    if value is None or type(value) is bool or type(value) is str:
        return
    if type(value) in (int, float):
        check(abs(value) <= MAX_NUMBER, "range")
        check(type(value) is int or math.isfinite(value), "non-finite")
        return
    if type(value) is list:
        for item in value:
            _finite(item, depth + 1)
        return
    if type(value) is dict:
        for key, item in value.items():
            check(type(key) is str, "key")
            _finite(item, depth + 1)
        return
    raise Reject("type")


def _out(value, depth=0):
    check(depth <= MAX_DEPTH, "depth")
    if value is None:
        return
    if type(value) is str:
        check(value in FAILURE_CATEGORIES, "text")
        return
    if type(value) in (int, float):
        check(abs(value) <= MAX_NUMBER, "range")
        check(type(value) is int or math.isfinite(value), "non-finite")
        return
    if type(value) is list:
        for item in value:
            _out(item, depth + 1)
        return
    if type(value) is dict:
        for key, item in value.items():
            check(type(key) is str, "key")
            _out(item, depth + 1)
        return
    raise Reject("output")


def _fields(record, fields):
    public(record, " ".join(fields))


def _num(value):
    check(type(value) in (int, float), "number")
    check(abs(value) <= MAX_NUMBER, "range")
    check(type(value) is int or math.isfinite(value), "non-finite")
    return value


def _int(value):
    check(type(value) is int and abs(value) <= MAX_NUMBER, "int")
    return value


def _loads(text):
    try:
        value = json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_constant)
    except Reject:
        raise
    except (ValueError, RecursionError):
        raise Reject("json") from None
    _finite(value)
    return value


def _normalized(raw):
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _parse_records(raw):
    raw = _normalized(raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Reject("utf8") from None
    lines = text.splitlines()
    check(lines and all(line.strip() for line in lines), "lines")
    return [_loads(line) for line in lines]


def read_strict(path):
    """Strict JSONL: reject duplicate keys, non-finite numbers and blank lines."""
    return _parse_records(Path(path).read_bytes())


def read_json_strict(path):
    """Strict single JSON value: reject duplicate keys and non-finite numbers."""
    raw = _normalized(Path(path).read_bytes())
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Reject("utf8") from None
    return _loads(text)


def _archive_records(path, expected):
    raw = _normalized(Path(path).read_bytes())
    check(hashlib.sha256(raw).hexdigest() == expected, "identity")
    return _parse_records(raw)


def _archive_bytes(source, expected, gate):
    if isinstance(source, (str, Path)):
        raw = Path(source).read_bytes()
    elif isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
    else:
        raise Reject(gate)
    raw = _normalized(raw)
    check(hashlib.sha256(raw).hexdigest() == expected, gate)
    return raw


def alignment(points):
    """Conditional point-clock offset interval; not a hard clock synchronisation."""
    check(type(points) is list and len(points) >= 2, "points")
    times = []
    walls = []
    for point in points:
        check(type(point) is dict, "point")
        t = point.get("t_s")
        w = point.get("wall_s")
        _num(t)
        _num(w)
        times.append(t)
        walls.append(w)
    check(times[0] == 0, "start clock")
    check(all(b > a for a, b in pairwise(times)), "clock order")
    check(all(b > a for a, b in pairwise(walls)), "wall order")
    deltas = [w - t for w, t in zip(walls, times, strict=True)]
    check(deltas[0] <= min(deltas[1:]), "anchor order")
    lo = min(deltas) - WALL_ROUND_S
    hi = max(deltas) + WALL_ROUND_S
    result = {
        "points": len(points),
        "offset_lo_s": float(lo),
        "offset_hi_s": float(hi),
        "drift_s": float(hi - lo),
        "point_offset_s": float(median(deltas)),
        "first_wall_s": float(walls[0]),
        "last_wall_s": float(walls[-1]),
    }
    _fields(result, ALIGN_FIELDS)
    _out(result)
    return result


def _latencies(points):
    check(type(points) is list and len(points) >= 2, "points")
    rows = []
    last_t = None
    for segment, point in enumerate(points[1:], 1):
        check(type(point) is dict and "latencies" in point, "latencies")
        latencies = point["latencies"]
        check(type(latencies) is list and len(latencies) > 0, "latencies")
        previous = points[segment - 1].get("t_s")
        current = point.get("t_s")
        _num(previous)
        _num(current)
        low = previous * 1000
        high = current * 1000
        for index, row in enumerate(latencies):
            check(type(row) is list and len(row) == 3, "event")
            t, live, full = row
            _int(t)
            _int(live)
            _int(full)
            check(0 <= t and 0 < live < full, "event values")
            check(low <= t <= high, "event segment")
            if last_t is not None:
                check(t > last_t, "event order")
            last_t = t
            rows.append((segment, index, t, live, full))
    return rows


def gaps(points):
    """Recompute consecutive timed-edit gaps and split bounded full offset from unknown."""
    _latencies(points)
    result = []
    for segment, point in enumerate(points[1:], 1):
        latencies = point["latencies"]
        for index in range(1, len(latencies)):
            before = latencies[index - 1]
            after = latencies[index]
            gap = after[0] - before[0]
            live = before[1] / 1000.0
            bounded = before[2] / 1000.0
            check(gap > 0, "gap order")
            check(bounded <= gap + 1.0, "gap decomposition")
            unknown = max(0.0, gap - bounded)
            gap_lo = gap - 1.0
            gap_hi = gap + 1.0
            bounded_lo = bounded - 0.0005
            bounded_hi = bounded + 0.0005
            over = 1 if gap_lo > GAP_LIMIT_MS else 0 if gap_hi <= GAP_LIMIT_MS else 2
            row = {
                "segment": segment,
                "before": index - 1,
                "after": index,
                "gap_ms": int(gap),
                "gap_lo_ms": float(gap_lo),
                "gap_hi_ms": float(gap_hi),
                "live_ms": float(live),
                "bounded_ms": float(bounded),
                "bounded_lo_ms": float(bounded_lo),
                "bounded_hi_ms": float(bounded_hi),
                "unknown_ms": float(unknown),
                "unknown_lo_ms": float(max(0.0, gap_lo - bounded_hi)),
                "unknown_hi_ms": float(max(0.0, gap_hi - bounded_lo)),
                "over": over,
            }
            _fields(row, GAP_FIELDS)
            result.append(row)
    return result


def sample_intervals(samples, phase):
    """Conditional sample-time intervals; unknown upper bound stays None."""
    check(phase in ("soak", "control"), "phase")
    check(type(samples) is list and len(samples) > 0, "samples")
    result = []
    previous = None
    for index, sample in enumerate(samples):
        check(type(sample) is dict, "sample")
        wall = sample.get("wall_s")
        _num(wall)
        check(wall >= 0, "wall")
        if previous is not None:
            check(wall > previous, "sample order")
        previous = wall
        if phase == "control":
            through = sample.get("through")
            _num(through)
            check(0 <= wall <= through <= wall + 5, "through")
            result.append([float(wall - WALL_ROUND_S), float(through + WALL_ROUND_S)])
        elif index + 1 < len(samples):
            nxt = samples[index + 1].get("wall_s")
            _num(nxt)
            end_hi = nxt - SAMPLE_WAIT_S
            check(end_hi >= wall, "sample spacing")
            result.append([float(wall - WALL_ROUND_S), float(end_hi + WALL_ROUND_S)])
        else:
            result.append([float(wall - WALL_ROUND_S), None])
    return result


def late_windows(points, align):
    _fields(align, ALIGN_FIELDS)
    lo = align["offset_lo_s"]
    hi = align["offset_hi_s"]
    point_offset = align["point_offset_s"]
    _latencies(points)
    result = []
    for segment, point in enumerate(points[1:], 1):
        latencies = point["latencies"]
        start = latencies[0][0] / 1000.0 + LATE_START_S
        end = latencies[-1][0] / 1000.0 - LATE_END_S
        check(end > start, "window span")
        row = {
            "segment": segment,
            "start_lo_s": float(start + lo - EVENT_ROUND_S),
            "start_hi_s": float(start + hi + EVENT_ROUND_S),
            "end_lo_s": float(end + lo - EVENT_ROUND_S),
            "end_hi_s": float(end + hi + EVENT_ROUND_S),
            "point_start_s": float(start + point_offset),
            "point_end_s": float(end + point_offset),
        }
        _fields(row, WINDOW_FIELDS)
        result.append(row)
    return result


def _limits(points):
    check(type(points) is list and len(points) > 0, "points")
    first = points[0]
    check(type(first) is dict, "point")
    host = first.get("host_private_mib")
    desktop = first.get("desktop_private_mib")
    _num(host)
    _num(desktop)
    return host + HOST_PEAK_ADD_MIB, min(desktop + DESKTOP_PEAK_ADD_MIB, 512.0)


def _summarize(samples, categories, points):
    check(len(samples) == len(categories), "categories")
    host_limit, desktop_limit = _limits(points)
    counts = [0, 0, 0]
    peaks = {metric: [[-1.0, -1.0], [-1.0, -1.0], [-1.0, -1.0]] for metric in METRICS}
    exceed = {"host": [0, 0, 0], "desktop": [0, 0, 0]}
    for sample, group in zip(samples, categories, strict=True):
        check(type(sample) is dict and group in (0, 1, 2), "sample")
        counts[group] += 1
        wall = sample.get("wall_s")
        _num(wall)
        for metric in METRICS:
            value = sample.get(metric)
            _num(value)
            if value > peaks[metric][group][0]:
                peaks[metric][group] = [float(value), float(wall)]
        host = sample.get("host_private_mib")
        desktop = sample.get("desktop_private_mib")
        _num(host)
        _num(desktop)
        if host > host_limit:
            exceed["host"][group] += 1
        if desktop > desktop_limit:
            exceed["desktop"][group] += 1
    result = {"counts": counts, "peaks": peaks, "exceed": exceed}
    _fields(result, ("counts", "peaks", "exceed"))
    _out(result)
    return result


def classify(samples, intervals, windows, points):
    """Report historical point-clock groups and uncertainty-aware interval groups."""
    check(
        type(samples) is list
        and type(intervals) is list
        and len(samples) == len(intervals)
        and len(samples) > 0
        and type(windows) is list,
        "samples",
    )
    for window in windows:
        _fields(window, WINDOW_FIELDS)
    point_groups = []
    interval_groups = []
    for sample, interval in zip(samples, intervals, strict=True):
        check(type(sample) is dict and type(interval) is list and len(interval) == 2, "sample")
        wall = sample.get("wall_s")
        _num(wall)
        lo = interval[0]
        hi = interval[1]
        _num(lo)
        if hi is not None:
            _num(hi)
        check(hi is None or lo <= hi, "interval")
        point_group = 2
        for window in windows:
            if window["point_start_s"] < wall < window["point_end_s"]:
                point_group = 0
                break
            if wall == window["point_start_s"] or wall == window["point_end_s"]:
                point_group = 1
                break
        point_groups.append(point_group)
        interval_group = 2
        for window in windows:
            if hi is not None and lo > window["start_hi_s"] and hi < window["end_lo_s"]:
                interval_group = 0
                break
            if hi is None:
                outside = lo > window["end_hi_s"]
            else:
                outside = hi < window["start_lo_s"] or lo > window["end_hi_s"]
            if not outside:
                interval_group = 1
        interval_groups.append(interval_group)
    result = {
        "point_clock": _summarize(samples, point_groups, points),
        "interval": _summarize(samples, interval_groups, points),
    }
    _fields(result, ("point_clock", "interval"))
    _out(result)
    return result


def _checkpoint_groups(points, samples, windows, use_interval):
    categories = []
    sample_walls = []
    for sample in samples:
        check(type(sample) is dict, "sample")
        value = sample.get("wall_s")
        _num(value)
        sample_walls.append(value)
    point_walls = []
    for point in points:
        check(type(point) is dict, "point")
        wall = point.get("wall_s")
        _num(wall)
        point_walls.append(wall)
    for index, wall in enumerate(point_walls):
        lo = wall - WALL_ROUND_S
        later_samples = [value for value in sample_walls if value > wall]
        later_points = [value for value in point_walls[index + 1 :] if value > wall]
        if later_samples:
            hi = min(later_samples) + WALL_ROUND_S
        elif later_points:
            hi = min(later_points) + WALL_ROUND_S
        else:
            hi = None
        category = 2
        for window in windows:
            if use_interval:
                if hi is not None and lo > window["start_hi_s"] and hi < window["end_lo_s"]:
                    category = 0
                    break
                outside = lo > window["end_hi_s"] or (hi is not None and hi < window["start_lo_s"])
                if not outside:
                    category = 1
            else:
                if window["point_start_s"] < wall < window["point_end_s"]:
                    category = 0
                    break
                if wall == window["point_start_s"] or wall == window["point_end_s"]:
                    category = 1
                    break
        categories.append(category)
    return [categories.count(0), categories.count(1), categories.count(2)]


def rest(points, samples, align, windows):
    _fields(align, ALIGN_FIELDS)
    check(type(points) is list and len(points) >= 2 and type(samples) is list, "points")
    for window in windows:
        _fields(window, WINDOW_FIELDS)
    times = []
    for point in points:
        check(type(point) is dict, "point")
        value = point.get("t_s")
        _num(value)
        times.append(value)
    metrics = {}
    for metric in REST_METRICS:
        values = [point.get(metric) for point in points]
        if all(value is None for value in values):
            row = {key: None for key in REST_FIELDS}
            _fields(row, REST_FIELDS)
            metrics[metric] = row
            continue
        for value in values:
            _num(value)
        ts, ols, net = er.trend(times, values)
        if len(points) < 3:
            net = None
        rest_top = max(values)
        if metric in METRICS and samples:
            sample_values = []
            for sample in samples:
                check(type(sample) is dict, "sample")
                value = sample.get(metric)
                _num(value)
                sample_values.append(value)
            sample_top = max(sample_values)
        else:
            sample_top = None
        row = {
            "first": float(values[0]),
            "last": float(values[-1]),
            "rest_top": float(rest_top),
            "sample_top": None if sample_top is None else float(sample_top),
            "ts": float(ts),
            "ols": float(ols),
            "net": None if net is None else float(net),
        }
        _fields(row, REST_FIELDS)
        metrics[metric] = row
    result = {
        "count": len(points),
        "point_clock_groups": _checkpoint_groups(points, samples, windows, False),
        "interval_groups": _checkpoint_groups(points, samples, windows, True),
        "metrics": metrics,
    }
    _fields(result, ("count", "point_clock_groups", "interval_groups", "metrics"))
    _out(result)
    return result


def recovery(samples, intervals, baseline):
    check(
        type(samples) is list
        and type(intervals) is list
        and len(samples) == len(intervals)
        and type(baseline) is dict
        and set(baseline) == set(METRICS),
        "samples",
    )
    for metric in METRICS:
        _num(baseline[metric])
    result = {}
    for metric in METRICS:
        values = []
        walls = []
        for sample in samples:
            check(type(sample) is dict, "sample")
            value = sample.get(metric)
            wall = sample.get("wall_s")
            _num(value)
            _num(wall)
            values.append(value)
            walls.append(wall)
        check(values, "samples")
        peak_index = 0
        for index in range(1, len(values)):
            if values[index] > values[peak_index]:
                peak_index = index
        base = float(baseline[metric])
        peak_interval = intervals[peak_index]
        peak = [float(values[peak_index]), float(walls[peak_index])]
        if peak_index + 1 < len(values):
            nxt = [float(values[peak_index + 1]), float(walls[peak_index + 1])]
        else:
            nxt = [-1.0, -1.0]
        if values[peak_index] <= base:
            state = 0
            return_index = -1
            return_wall = -1.0
            return_lag = -1.0
            lag_lo = -1.0
            lag_hi = -1.0
        else:
            return_index = -1
            for index in range(peak_index + 1, len(values)):
                if values[index] <= base:
                    return_index = index
                    break
            if return_index < 0:
                state = 2
                return_wall = -1.0
                return_lag = -1.0
                lag_lo = -1.0
                lag_hi = -1.0
            else:
                state = 3 if any(value > base for value in values[return_index + 1 :]) else 1
                return_wall = float(walls[return_index])
                return_lag = float(walls[return_index] - walls[peak_index])
                return_interval = intervals[return_index]
                lag_lo = (
                    None
                    if peak_interval[1] is None
                    else float(return_interval[0] - peak_interval[1])
                )
                lag_hi = (
                    None
                    if return_interval[1] is None
                    else float(return_interval[1] - peak_interval[0])
                )
        after = values[peak_index + 1 :]
        if after:
            min_index = peak_index + 1 + after.index(min(after))
            min_after = [float(values[min_index]), float(walls[min_index])]
        else:
            min_after = [-1.0, -1.0]
        tail = float(median(values[-3:])) if len(values) >= 3 else None
        row = {
            "peak": peak,
            "peak_window": [
                float(peak_interval[0]),
                None if peak_interval[1] is None else float(peak_interval[1]),
            ],
            "next": nxt,
            "base": base,
            "state": state,
            "return_index": return_index,
            "return_wall_s": return_wall,
            "return_lag_s": return_lag,
            "lag_lo_s": lag_lo,
            "lag_hi_s": lag_hi,
            "min_after": min_after,
            "tail": tail,
        }
        _fields(row, RECOVERY_FIELDS)
        result[metric] = row
    _fields(result, METRICS)
    _out(result)
    return result


def _parts(rows):
    check(type(rows) is list, "rows")
    points = []
    samples = []
    started = False
    for row in rows:
        check(type(row) is dict, "row")
        if "point" in row:
            points.append(row["point"])
            started = True
        elif "sample" in row and started:
            samples.append(row["sample"])
    check(len(points) >= 2, "points")
    last_wall = points[-1].get("wall_s")
    _num(last_wall)
    before = [sample for sample in samples if sample.get("wall_s") < last_wall]
    extra = [sample for sample in samples if sample.get("wall_s") >= last_wall]
    check(len(before) + len(extra) == len(samples), "sample partition")
    return points, samples, extra


def soak(rows):
    check(type(rows) is list, "rows")
    _finite(rows)
    history = dr.audit(rows, "soak")
    points, samples, extra = _parts(rows)
    align = alignment(points)
    gap_rows = gaps(points)
    long_gaps = [gap for gap in gap_rows if gap["over"] == 1]
    uncertain_gaps = [gap for gap in gap_rows if gap["over"] == 2]
    intervals = sample_intervals(samples, "soak")
    windows = late_windows(points, align)
    classify_out = classify(samples, intervals, windows, points)
    rest_out = rest(points, samples, align, windows)
    baseline = {metric: points[0][metric] for metric in METRICS}
    recovery_out = recovery(samples, intervals, baseline)
    failed = sorted(history["failed"])
    check(all(category in FAILURE_CATEGORIES for category in failed), "failed category")
    history_out = {
        "checks": history["checks"],
        "samples": history["samples"],
        "extra_samples": history["extra_samples"],
        "duration_s": history["duration"],
        "active_s": history["active"],
        "gap_ms": history["gap"],
        "failed": failed,
        "failed_count": len(failed),
    }
    _fields(
        history_out,
        (
            "checks", "samples", "extra_samples", "duration_s",
            "active_s", "gap_ms", "failed", "failed_count",
        ),
    )
    gaps_out = {"count": len(gap_rows), "long": long_gaps, "uncertain": uncertain_gaps}
    _fields(gaps_out, ("count", "long", "uncertain"))
    boundary = {"reason_backfilled": 0, "through_known": 0}
    _fields(boundary, ("reason_backfilled", "through_known"))
    result = {
        "history": history_out,
        "align": align,
        "gaps": gaps_out,
        "samples": len(samples),
        "extra": len(extra),
        "windows": len(windows),
        "classify": classify_out,
        "rest": rest_out,
        "recovery": recovery_out,
        "boundary": boundary,
    }
    _fields(result, SOAK_FIELDS)
    _out(result)
    return result


def soak_archive(path):
    return soak(dr.unpack(_archive_records(path, SOAK_SHA256), "soak"))


def halt_boundary(rows, evidence):
    check(type(rows) is list and len(rows) == 13, "isolation")
    check(type(evidence) is dict and set(evidence) == {"O", "A"}, "splice")
    _finite(rows)
    _finite(evidence)
    body = rows[9]
    _fields(body, ("interrupted",))
    series = body["interrupted"]
    check(type(series) is list and len(series) > 0, "series")
    last = series[-1]
    check(type(last) is dict, "sample")
    wall = last.get("wall_s")
    through = last.get("through")
    _num(wall)
    _num(through)
    check(0 <= wall <= through <= wall + 5, "through")
    stop = rows[-1]
    _fields(stop, ("stop", "used", "temp"))
    check(stop["stop"] == "adapter", "stop")
    used = stop["used"]
    temp = stop["temp"]
    _int(used)
    _int(temp)
    check(used > 0, "used")
    check(0 <= temp < 85, "temp")
    curves = evidence["O"]["repeat"]["curves"]["host_private_mib"]
    check(type(curves) is list and len(curves) >= 6, "curves")
    result = {
        "complete": len(evidence),
        "interrupted": 1,
        "samples": len(series),
        "last_wall_s": float(wall),
        "last_through_s": float(through),
        "stop_used": used,
        "stop_temp": temp,
        "same_time_host": 0,
        "splice": 0,
        "recovery_windows": len(curves) - 6,
        "recovery_arms": len(evidence),
    }
    _fields(result, HALT_FIELDS)
    _out(result)
    return result


def halted(packed):
    check(type(packed) is list, "packed")
    _finite(packed)
    rows = halt.restore(packed)
    evidence = halt.halt(rows)
    boundary = halt_boundary(rows, evidence)
    recovery_out = {}
    for arm in ("O", "A"):
        stages = {}
        for stage in ("new", "repeat", "series"):
            data = evidence[arm][stage]["curves"]
            metrics = {}
            for metric in nt.KEYS:
                values = data[metric]
                check(type(values) is list, "curve")
                for value in values:
                    if value is not None:
                        _num(value)
                metrics[metric] = [None if value is None else float(value) for value in values]
            _fields(metrics, nt.KEYS)
            stages[stage] = metrics
        _fields(stages, ("new", "repeat", "series"))
        recovery_out[arm] = stages
    _fields(recovery_out, ("O", "A"))
    result = {"boundary": boundary, "recovery": recovery_out}
    _fields(result, ("boundary", "recovery"))
    _out(result)
    return result


def halted_archive(path):
    return halted(_archive_records(path, HALTED_SHA256))


def _check_export(row, arm):
    _fields(row, ("export", "zones"))
    check(row["export"] == arm, "export")
    zones = row["zones"]
    check(type(zones) is list and len(zones) == 4, "zones")
    for value in zones:
        _int(value)
        check(value >= 0, "zones")


def p03(source, stops_source):
    """Historical P03 and stops are Path/bytes only, fixed by normalized bytes."""
    rows = _parse_records(_archive_bytes(source, P03_SHA256, "p03 identity"))
    stops = _loads(_archive_bytes(stops_source, STOPS_SHA256, "stops identity").decode("utf-8"))
    check(type(rows) is list and type(stops) is list, "inputs")
    _finite(rows)
    _finite(stops)
    live.history.pipe.stops(stops, 2)
    try:
        live.parse(rows, "pilot")
    except Reject:
        rejected = 1
    else:
        check(False, "p03 quarantine")
    check(sum(isinstance(row, dict) and "done" in row for row in rows) == 1, "done count")
    _check_export(rows[-4], "D128")
    check(
        rows[-3:] == [{"inventory": True}, {"empty": True}, {"stop": "driver step", "line": 3}],
        "stop",
    )
    check(not any(isinstance(row, dict) and "desktop" in row for row in rows), "desktop marks")
    result = {
        "done": 1,
        "desktop_marks": 0,
        "stop_line": 3,
        "stop_index_reason": stops[-1][2],
        "cause_known": 0,
        "pilot_rejected": rejected,
        "quarantined": 1,
    }
    _fields(result, P03_FIELDS)
    _out(result)
    return result


if __name__ == "__main__":
    kind = sys.argv[1]
    if kind == "soak":
        output = soak_archive(Path(sys.argv[2]))
    elif kind == "halted":
        output = halted_archive(Path(sys.argv[2]))
    elif kind == "p03":
        output = p03(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise Reject("mode")
    print(json.dumps(output, allow_nan=False, separators=(",", ":")))
