"""Frozen DIR-25 numeric checks for the excluded prefix only.

The original records have no sampler handoff timestamps. They cannot meet
the DIR-26 contract or be used to admit any new measurements.
"""
from verify25 import (
    FLOOR_PROCESS, GUARD_READY_MIN_MS, GUARD_READY_MAX_MS,
    GUARD_DRAIN_MIN_MS, GUARD_DRAIN_MAX_MS, START_TO_WAIT_SCOPE,
    _bool, _integer, _is_int, _is_number, _keys, _number, check, validate_locked_prestart,
)


def archived_sample(row, launch_checks, sample, floor=FLOOR_PROCESS):
    check(type(row) is dict, "missing process row")
    check(type(sample) is dict, "missing process sample")
    _keys(launch_checks, {
        "regular", "interim", "sensors", "final_instantaneous", "pre", "low",
        "complete"}, "launch checks")
    check(launch_checks["complete"] is True, "incomplete pre-start record")
    pre = _integer(launch_checks["pre"], "pre-start pre")
    low = _integer(launch_checks["low"], "pre-start low")
    check(pre == low, "pre-start pre/low mismatch")
    locked = validate_locked_prestart(
        {key: launch_checks[key]
         for key in ("regular", "interim", "sensors")},
        launch_checks["final_instantaneous"], low, floor=floor)
    instant = min(launch_checks["final_instantaneous"]["smi"],
                  launch_checks["final_instantaneous"]["nvml"])
    required_row = {
        "first", "first_late", "gapMs", "gap_late", "tailMs", "tail_late",
        "pre_first_missing", "post_first_missing", "sample", "coverage",
        "windows", "wallMs", "postExit", "ready_wait_ms",
        "drained_wait_ms", "guard_windows_ms", "process_ms", "warnings",
        "g_start_ms", "start_to_wait_ms", "start_to_wait_scope",
        "x_send_ms", "proc_wait_return_ms", "summary_clock_ms",
    }
    check(required_row <= set(row), "missing process row fields")
    check(_is_number(row["first"]), "missing-first-sample")
    first = _number(row["first"], "first", positive=True)
    if first > 1000:
        raise ValueError("late-first-sample")
    _bool(row["first_late"], "first_late")
    check(row["first_late"] is (first > 250), "first warning mismatch")
    required_sample = {
        "preflightFree", "free", "samples", "peak", "gapMs", "elapsedSec",
        "extCpuBusyPct", "shared", "working", "acPower", "adapters",
    }
    missing = required_sample - set(sample)
    check(not missing, "missing-measurement: %s" % sorted(missing))
    for key in required_sample:
        check(sample[key] is not None, "missing-measurement: %s" % key)
    preflight = _integer(sample["preflightFree"], "preflightFree", floor,
                         8192)
    check(preflight == low, "pre-start final instantaneous mismatch")
    free = _integer(sample["free"], "free", 1536, 8192)
    samples = _integer(sample["samples"], "samples", 30)
    _number(sample["peak"], "peak", 0, 6144, positive=True)
    _number(sample["working"], "working", 0, 6144, positive=True)
    _number(sample["shared"], "shared", 0, 2048)
    gap = _number(sample["gapMs"], "gapMs", positive=True)
    if gap > 1000:
        raise ValueError("missing-measurement: gapMs late")
    _bool(row["gap_late"], "gap_late")
    check(row["gapMs"] == sample["gapMs"], "gapMs row mismatch")
    check(row["gap_late"] is (gap > 250), "gap warning mismatch")
    elapsed = _number(sample["elapsedSec"], "elapsedSec", positive=True,
                      maximum=100)
    cpu = _number(sample["extCpuBusyPct"], "extCpuBusyPct", 0)
    check(cpu < 40, "external cpu")
    check(sample["acPower"] is True and sample["adapters"] == 1,
          "power/adapter")
    coverage = row["coverage"]
    check(type(coverage) is list and len(coverage) == 2 and
          all(_is_int(value) for value in coverage), "missing coverage")
    ticks, owner = coverage
    check(ticks + 2 <= owner <= 2 * ticks + 1, "coverage")
    windows = row["windows"]
    check(type(windows) is list and len(windows) == 2,
          "missing ready/drained windows")
    for count, span in windows:
        _integer(count, "window points", 5)
        _number(span, "window span", 550, 1000)
    tail = _number(row["tailMs"], "tailMs", positive=True)
    if tail > 1000:
        raise ValueError("late-tail-sample")
    _bool(row["tail_late"], "tail_late")
    check(row["tail_late"] is (tail > 250), "tail warning mismatch")
    pre_first = _keys(row["pre_first_missing"],
                      {"no-instance", "no-positive-local", "events"},
                      "pre-first missing")
    counts = {
        "no-instance": _integer(pre_first["no-instance"],
                                "no-instance", 0),
        "no-positive-local": _integer(pre_first["no-positive-local"],
                                      "no-positive-local", 0),
    }
    events = pre_first["events"]
    check(type(events) is list, "missing pre-first events")
    observed = {"no-instance": 0, "no-positive-local": 0}
    previous_when = -1.0
    for event in events:
        check(type(event) is list and len(event) == 2,
              "invalid pre-first event")
        when, reason = event
        check(reason in observed, "invalid pre-first reason")
        _number(when, "pre-first event time", 0)
        check(when > previous_when, "pre-first event order")
        check(when < first, "pre-first event after first sample")
        previous_when = when
        observed[reason] += 1
    check(counts == observed, "pre-first missing count mismatch")
    check(ticks == samples + counts["no-instance"] +
          counts["no-positive-local"],
          "ticks != samples + pre-first missing")
    post_first = _keys(row["post_first_missing"],
                       {"no-instance", "no-positive-local", "events"},
                       "post-first missing")
    post_counts = {
        "no-instance": _integer(post_first["no-instance"],
                                "post no-instance", 0),
        "no-positive-local": _integer(post_first["no-positive-local"],
                                      "post no-positive-local", 0),
    }
    post_events = post_first["events"]
    check(type(post_events) is list, "missing post-first events")
    post_observed = {"no-instance": 0, "no-positive-local": 0}
    for event in post_events:
        check(type(event) is list and len(event) == 2,
              "invalid post-first event")
        when, reason = event
        check(reason in post_observed, "invalid post-first reason")
        _number(when, "post-first event time", 0)
        post_observed[reason] += 1
    check(post_counts == post_observed, "post-first missing count mismatch")
    check(post_counts["no-instance"] == 0 and
          post_counts["no-positive-local"] == 0 and not post_events,
          "post-first missing measurement")
    warnings = _keys(row["warnings"],
                     {"first", "gap", "tail", "count"}, "warnings")
    for key, value in (("first", first > 250), ("gap", gap > 250),
                       ("tail", tail > 250)):
        _bool(warnings[key], "warning." + key)
        check(warnings[key] is value, "warning mismatch: " + key)
    expected_count = int(first > 250) + int(gap > 250) + int(tail > 250)
    check(warnings["count"] == expected_count, "warning count mismatch")
    ready = _number(row["ready_wait_ms"], "ready_wait_ms",
                    GUARD_READY_MIN_MS, GUARD_READY_MAX_MS)
    drained = _number(row["drained_wait_ms"], "drained_wait_ms",
                      GUARD_DRAIN_MIN_MS, GUARD_DRAIN_MAX_MS)
    guard = _keys(row["guard_windows_ms"],
                  {"ready_after_ms", "drained_after_ms", "total_ms",
                   "measured_in_host", "owner"}, "guard windows")
    check(guard["ready_after_ms"] == ready and
          guard["drained_after_ms"] == drained and
          guard["total_ms"] == ready + drained and
          guard["measured_in_host"] is False and
          guard["owner"] == "coordinator_external_measurement",
          "guard window record mismatch")
    wall = _number(row["wallMs"], "wallMs", positive=True)
    process_ms = _number(row["process_ms"], "process_ms", positive=True,
                         maximum=100001)
    g_start = _number(row["g_start_ms"], "g_start_ms", positive=True)
    start_wait = _number(row["start_to_wait_ms"], "start_to_wait_ms",
                         positive=True)
    check(row["start_to_wait_scope"] == START_TO_WAIT_SCOPE,
          "start_to_wait_ms scope label")
    x_send = _number(row["x_send_ms"], "x_send_ms", positive=True)
    wait_return = _number(row["proc_wait_return_ms"],
                          "proc_wait_return_ms", positive=True,
                          maximum=100001)
    summary_clock = _number(row["summary_clock_ms"], "summary_clock_ms",
                            positive=True, maximum=100001)
    check(start_wait > g_start, "start_to_wait clock order")
    check(abs((start_wait - g_start) - wall) <= 0.01,
          "G-to-DRAINED wall clock mismatch")
    check(start_wait >= ready + wall - 0.001,
          "start-to-wait before ready+wall")
    check(x_send >= start_wait + drained - 0.001,
          "X send before drained wait")
    check(wait_return >= x_send - 0.001,
          "proc.wait return before X send")
    check(summary_clock >= wait_return - 0.001,
          "summary clock before proc.wait return")
    check(abs(process_ms - 1000.0 * elapsed) <= 0.01,
          "process whole mismatch")
    check(abs(process_ms - round(process_ms)) <= 1e-6,
          "original full-process 1ms basis")
    check(abs(process_ms - summary_clock) <= 1.0,
          "process/summary monotonic clock mismatch")
    check(ready + drained + wall <= process_ms + 1.0,
          "process bounds")
    post = _integer(row["postExit"], "postExit", 1536, 8192)
    if "checks" in row:
        check(row["checks"] == launch_checks["regular"],
              "launch checks registration mismatch")
    if "instant" in row:
        check(row["instant"] == launch_checks["final_instantaneous"],
              "entry instant mismatch")
    return {
        "first_ms": float(first),
        "first_late": first > 250,
        "gap_ms": float(gap),
        "gap_late": gap > 250,
        "tail_ms": float(tail),
        "tail_late": tail > 250,
        "warnings_count": expected_count,
        "pre_first_missing": {
            "no-instance": counts["no-instance"],
            "no-positive-local": counts["no-positive-local"],
            "events": len(events),
        },
        "post_first_missing": {
            "no-instance": post_counts["no-instance"],
            "no-positive-local": post_counts["no-positive-local"],
            "events": len(post_events),
        },
        "samples": samples,
        "ticks": ticks,
        "owner_checks": owner,
        "preflight_free": preflight,
        "final_instantaneous": dict(
            launch_checks["final_instantaneous"]),
        "instantaneous_min": instant,
        "free_min": free,
        "peak_mib": float(sample["peak"]),
        "shared_mib": float(sample["shared"]),
        "working_mib": float(sample["working"]),
        "ready_wait_ms": ready,
        "drained_wait_ms": drained,
        "guard_windows_ms": dict(guard),
        "wall_ms": float(wall),
        "g_start_ms": float(g_start),
        "start_to_wait_ms": float(start_wait),
        "start_to_wait_scope": row["start_to_wait_scope"],
        "x_send_ms": float(x_send),
        "proc_wait_return_ms": float(wait_return),
        "summary_clock_ms": float(summary_clock),
        "process_ms": process_ms,
        "post_exit": post,
        "prestart": locked,
    }


# ---------------------------------------------------------------------------
# Baseline expectations and validation (V18 256 MiB, V20 cumulative 4 MiB)
# ---------------------------------------------------------------------------


def archived_partial(partial):
    if partial is None:
        return None
    _keys(partial, {
        "stage", "pre_first_missing", "post_first_missing", "first",
        "gapMs", "tailMs", "ready_wait_ms", "drained_wait_ms", "wallMs",
        "process_ms", "g_start_ms", "start_to_wait_ms", "x_send_ms",
        "proc_wait_return_ms", "summary_clock_ms"},
        "failure partial")
    check(type(partial["stage"]) is str and partial["stage"] != "",
          "failure partial stage")
    missing = _keys(partial["pre_first_missing"], {
        "no-instance", "no-positive-local", "events"},
        "failure partial pre-first")
    counts = {
        "no-instance": _integer(missing["no-instance"],
                                "failure no-instance", 0),
        "no-positive-local": _integer(missing["no-positive-local"],
                                      "failure no-positive-local", 0),
    }
    check(type(missing["events"]) is list, "failure pre-first events")
    observed = {"no-instance": 0, "no-positive-local": 0}
    previous_when = -1.0
    for event in missing["events"]:
        check(type(event) is list and len(event) == 2,
              "failure pre-first event")
        when, reason = event
        check(reason in observed, "failure pre-first reason")
        _number(when, "failure pre-first time", 0)
        check(when > previous_when, "failure pre-first event order")
        previous_when = when
        observed[reason] += 1
    check(counts == observed, "failure pre-first count mismatch")
    post = _keys(partial["post_first_missing"], {
        "no-instance", "no-positive-local", "events"},
        "failure partial post-first")
    post_counts = {
        "no-instance": _integer(post["no-instance"],
                                "failure post no-instance", 0),
        "no-positive-local": _integer(post["no-positive-local"],
                                      "failure post no-positive-local", 0),
    }
    check(type(post["events"]) is list, "failure post-first events")
    post_observed = {"no-instance": 0, "no-positive-local": 0}
    for event in post["events"]:
        check(type(event) is list and len(event) == 2,
              "failure post-first event")
        when, reason = event
        check(reason in post_observed, "failure post-first reason")
        _number(when, "failure post-first time", 0)
        post_observed[reason] += 1
    check(post_counts == post_observed,
          "failure post-first count mismatch")
    for key in ("first", "gapMs", "tailMs", "ready_wait_ms",
                "drained_wait_ms", "wallMs", "process_ms", "g_start_ms",
                "start_to_wait_ms", "x_send_ms", "proc_wait_return_ms",
                "summary_clock_ms"):
        if partial[key] is not None:
            _number(partial[key], "failure partial " + key, 0)
    if partial["first"] is not None:
        for event in missing["events"]:
            check(event[0] < partial["first"],
                  "failure pre-first event after first sample")
    return {
        "stage": partial["stage"],
        "pre_first_missing": {
            "no-instance": counts["no-instance"],
            "no-positive-local": counts["no-positive-local"],
            "events": len(missing["events"]),
        },
        "post_first_missing": {
            "no-instance": post_counts["no-instance"],
            "no-positive-local": post_counts["no-positive-local"],
            "events": len(post["events"]),
        },
        "first_ms": partial["first"],
        "gap_ms": partial["gapMs"],
        "tail_ms": partial["tailMs"],
        "ready_wait_ms": partial["ready_wait_ms"],
        "drained_wait_ms": partial["drained_wait_ms"],
        "wall_ms": partial["wallMs"],
        "process_ms": partial["process_ms"],
        "g_start_ms": partial["g_start_ms"],
        "start_to_wait_ms": partial["start_to_wait_ms"],
        "x_send_ms": partial["x_send_ms"],
        "proc_wait_return_ms": partial["proc_wait_return_ms"],
        "summary_clock_ms": partial["summary_clock_ms"],
    }
