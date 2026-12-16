"""Offline bounds for unmeasured client time in completed perf-scenes reports.

These bounds describe the outer request interval around client.ts renderView's
inner `ms` interval. They are interval bounds only: do not read them as copy,
bridge, or queue time. Run as: py -3 -B trace_bounds.py <local report.json>.
"""
import json
from fractions import Fraction
from math import inf, isfinite, nextafter
from pathlib import Path
import sys

import audit_frames

HALF_MS = Fraction(1, 2)
# Same absolute tolerance as audit_frames.close, in milliseconds (1 ns).
MAX_ROUNDING = Fraction(1, 1_000_000)
# Keep r +/- 0.5 exactly representable as binary64: spacing reaches 1 ms at 2**52.
MAX_REQUEST_MS = (1 << 52) - 1
PERCENTILES = (("p50_ms", 50), ("p95_ms", 95), ("max_ms", 100))


def require(ok):
    if not ok:
        raise ValueError("inconsistent trace bounds")


def interval(lower, upper):
    # Compare against the exact sum of the recorded binary64 inputs. Never
    # move a bound inward, even when the nearest float is on the wrong side.
    lo, hi = float(lower), float(upper)
    if lo > lower:
        lo = nextafter(lo, -inf)
    if hi < upper:
        hi = nextafter(hi, inf)
    require(0 <= lo < hi and isfinite(hi))
    require(lower - Fraction(lo) <= MAX_ROUNDING and Fraction(hi) - upper <= MAX_ROUNDING)
    return lo, hi


def request_ms(frame):
    require(isinstance(frame, dict) and "requestMs" in frame)
    value = frame["requestMs"]
    # JS Math.round yields a nonnegative integer; Python bool is an int subclass.
    require(type(value) is int and 0 <= value <= MAX_REQUEST_MS)
    return value


def frame_bounds(frame):
    m = Fraction(frame["ms"])
    r = request_ms(frame)
    upper_outer = r + HALF_MS
    require(m < upper_outer)
    lower_outer = max(m, r - HALF_MS)
    overhead = Fraction(frame["schedule_ms"]) + Fraction(frame["present_ms"])
    gap = interval(lower_outer - m, upper_outer - m)
    submit = interval(overhead + lower_outer, overhead + upper_outer)
    return gap, submit


def distribution(values):
    ordered = sorted(values)
    n = len(ordered)
    require(n > 0)
    return {name: ordered[(p * n + 99) // 100 - 1] for name, p in PERCENTILES}


def bound_range(intervals):
    # Lower and upper frame bounds are summarized independently so no
    # percentile is reconstructed from another percentile.
    lower, upper = zip(*intervals)
    return {"lower": distribution(lower), "upper": distribution(upper)}


def group_bounds(frames):
    gaps, submissions = zip(*(frame_bounds(f) for f in frames))
    return {
        "outer_gap_ms": bound_range(gaps),
        "to_submit_ms": bound_range(submissions),
        "positive_gap": sum(lo > 0 for lo, _ in gaps),
    }


def analyze(report):
    # audit() returns fresh aggregate dictionaries in the report's group order.
    audited = audit_frames.audit(report)
    for scene, result in zip(report["perfMetrics"]["render_scenarios"], audited):
        require(isinstance(scene["frames"], list) and isinstance(scene["groups"], list))
        grouped = {}
        for frame in scene["frames"]:
            if frame["status"] == "presented":
                grouped.setdefault(audit_frames.key(frame), []).append(frame)
        for group in result["groups"]:
            group.update(group_bounds(grouped[group["key"]]))
    return audited


def _reject_constant(token):
    raise ValueError("non-finite constant")


def _parse_float(token):
    value = float(token)
    if not isfinite(value):
        raise ValueError("non-finite number")
    return value


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def load_report(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    return json.loads(text, parse_float=_parse_float, parse_constant=_reject_constant,
                      object_pairs_hook=_unique_object)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: trace_bounds.py <local report.json>")
    try:
        report = load_report(sys.argv[1])
        output = json.dumps(analyze(report), allow_nan=False)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        sys.exit("trace bounds rejected")
    print(output)
