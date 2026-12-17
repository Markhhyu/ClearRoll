"""Strict parser and snapshot summarizer for CRGPU GPU-trace rows.

``read_snapshot(rows, counters, previous, phase)`` accepts:

* ``rows`` -- CRGPU-prefixed stderr lines already stripped of the ``CRGPU ``
  prefix and strict-JSON-parsed into Python objects (one snapshot header row
  followed by submit/kernel rows from that adjacent snapshot interval);
* ``counters`` and ``previous`` -- current and previous CRVK dictionaries
  (``previous`` is None for the first snapshot);
* ``phase`` -- one of initial/open/warm/hit/set/switch/reset/restore/export.

It returns a plain JSON-friendly dict with capability and calibration,
separate CPU submit/wait timing, GPU submit/kernel/transfer breakdown and
validated counts.  Wire ticks are integer device timestamp ticks and CPU
values are integer nanoseconds; the returned timing values are nanoseconds
(keys end in ``_ns``), byte counts end in ``_bytes`` or live under
``transfers[...]["bytes"]``.  GPU submit totals, kernel totals and transfer
timings are kept in separate views and must not be added together (kernel
intervals are nested inside submit intervals; mixed batches are not
attributed to a single transfer direction).  GPU timing values are interval
unions in the device tick domain; overlapping submits/kernels/stages are
never added twice, and ``submits.sum_ns`` minus ``submits.gpu_ns`` (exposed as
``overlap_ns``) shows any concurrent overlap.  Per-kernel totals are interval
unions, not naive sums of overlapping intervals.

Only real GPU timestamps are reported: when the queue family has no timestamp
valid bits (validBits 0), capability.status is "unsupported" and the GPU
timing keys are omitted with a reason.  Malformed/contradictory data raises
raw_pairs.Reject with fixed, non-sensitive text.
"""

from __future__ import annotations

import math
import re

import raw_pairs

Reject = raw_pairs.Reject

PHASES = ("initial", "open", "warm", "hit", "set", "switch", "reset", "restore", "export")
CAP_STATUS = ("ok", "unsupported", "rejected", "failed")
CAL_STATUS = ("ok", "unavailable", "rejected")
KINDS = ("compute", "upload", "readback", "fill", "copy", "batch")
QUEUES = ("compute", "transfer")
STAGE_BUCKETS = ("compute", "mixed", "upload", "readback", "fill", "copy", "batch")
COUNT_FIELDS = (
    "pools",
    "allocs",
    "updates",
    "binds",
    "pushes",
    "dispatches",
    "submits",
    "max_bindings",
    "layouts",
    "push_layouts",
    "resets",
)
HEADER_KEYS = ("t", "v", "seq", "events", "err", "totals", "cap", "cal")
CAP_KEYS = (
    "status",
    "reason",
    "queue_family",
    "queue_valid_bits",
    "transfer_family",
    "transfer_valid_bits",
    "period_ns",
    "query_capacity",
    "compute_supported",
    "transfer_supported",
    "transfer_reason",
)
CAL_KEYS = (
    "status",
    "reason",
    "host_domain",
    "device_domain",
    "host_frequency_hz",
    "samples",
    "max_deviation_ns",
    "device_time",
    "host_time",
)
SUB_KEYS = ("t", "i", "bid", "kind", "queue", "dispatches", "threads", "mixed", "xfer", "cpu", "gpu")
KER_KEYS = ("t", "i", "bid", "name", "threads", "groups", "gpu")
XFER_KEYS = ("upload", "readback", "fill", "copy")
CPU_KEYS = ("submit_ns", "wait_ns", "start_ns", "end_ns")
SUB_GPU_KEYS = ("start_tick", "end_tick", "queries")
KER_GPU_KEYS = ("start_tick", "end_tick", "qstart", "qend")
ERR_MESSAGES = {
    "query_capacity_exceeded": "GPU trace query capacity exceeded",
    "query_results_failed": "GPU timestamp query failed",
    "query_unavailable": "GPU timestamp query was not available",
    "query_availability_invalid": "GPU timestamp availability value is invalid",
    "batch_abandoned": "GPU trace batch was abandoned",
    "submit_failed": "GPU trace submit failed",
    "query_index_invalid": "GPU trace query index is invalid",
    "transfer_slot_invalid": "GPU trace transfer slot is invalid",
    "transfer_submit_failed": "GPU trace transfer submit failed",
    "transfer_wait_failed": "GPU trace transfer wait failed",
    "transfer_drain_failed": "GPU trace transfer drain failed",
    "transfer_readback_failed": "GPU trace transfer readback failed",
}
KERNEL_NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _fail(message: str):
    raise Reject(message)


def _int(value, message: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        _fail(message)
    return value


def _bool(value, message: str) -> bool:
    if type(value) is not bool:
        _fail(message)
    return value


def _number(value, message: str):
    if type(value) not in (int, float) or not math.isfinite(value):
        _fail(message)
    return float(value)


def _string(value, message: str) -> str:
    if type(value) is not str:
        _fail(message)
    return value


def _keys(obj, expected: tuple[str, ...], message: str) -> dict:
    if type(obj) is not dict or set(obj.keys()) != set(expected):
        _fail(message)
    return obj


def _check_drift(previous: dict, counters: dict) -> None:
    for key in (*raw_pairs.DEVICE, "arm", "api", "feature", "limit", "entry", "enabled"):
        if previous[key] != counters[key]:
            _fail("CRVK device drift")
    for key in COUNT_FIELDS:
        if counters[key] < previous[key]:
            _fail("CRVK counter drift")


def _parse_capability(raw) -> tuple[dict, bool]:
    cap = _keys(raw, CAP_KEYS, "invalid trace capability")
    status = _string(cap["status"], "invalid trace capability")
    if status not in CAP_STATUS:
        _fail("invalid trace capability")
    reason = _string(cap["reason"], "invalid trace capability")
    queue_family = _int(cap["queue_family"], "invalid trace capability")
    queue_bits = _int(cap["queue_valid_bits"], "invalid trace capability")
    transfer_family = _int(cap["transfer_family"], "invalid trace capability")
    transfer_bits = _int(cap["transfer_valid_bits"], "invalid trace capability")
    period = _number(cap["period_ns"], "invalid trace capability")
    capacity = _int(cap["query_capacity"], "invalid trace capability")
    compute_supported = _bool(cap["compute_supported"], "invalid trace capability")
    transfer_supported = _bool(cap["transfer_supported"], "invalid trace capability")
    transfer_reason = _string(cap["transfer_reason"], "invalid trace capability")
    if (queue_bits != 0 and (queue_bits < 36 or queue_bits > 64)) or (
        transfer_bits != 0 and (transfer_bits < 36 or transfer_bits > 64)
    ):
        _fail("invalid timestamp bits")
    if status == "rejected":
        _fail("invalid timestamp capability")
    if status == "failed":
        _fail("GPU trace capability failed")
    if status == "unsupported":
        if compute_supported or transfer_supported or not reason:
            _fail("invalid trace capability")
        if period < 0.0 or capacity < 0:
            _fail("invalid trace capability")
        parsed = {
            "supported": False,
            "status": status,
            "reason": reason,
            "queue_family": queue_family,
            "queue_valid_bits": queue_bits,
            "transfer_family": transfer_family,
            "transfer_valid_bits": transfer_bits,
            "period_ns": period,
            "query_capacity": capacity,
            "transfer_supported": False,
            "transfer_reason": transfer_reason,
        }
        return parsed, False
    # status == "ok"
    if reason or not compute_supported:
        _fail("invalid trace capability")
    if not 36 <= queue_bits <= 64 or period <= 0.0 or capacity < 2:
        _fail("invalid timestamp capability")
    if transfer_supported:
        if not 36 <= transfer_bits <= 64 or transfer_reason:
            _fail("invalid trace capability")
    else:
        if not transfer_reason:
            _fail("invalid trace capability")
        if transfer_bits > 0:
            _fail("invalid trace capability")
    parsed = {
        "supported": True,
        "status": status,
        "reason": "",
        "queue_family": queue_family,
        "queue_valid_bits": queue_bits,
        "transfer_family": transfer_family,
        "transfer_valid_bits": transfer_bits,
        "period_ns": period,
        "query_capacity": capacity,
        "transfer_supported": transfer_supported,
        "transfer_reason": transfer_reason,
    }
    return parsed, True


def _parse_calibration(raw) -> dict:
    cal = _keys(raw, CAL_KEYS, "invalid calibration")
    status = _string(cal["status"], "invalid calibration")
    if status not in CAL_STATUS:
        _fail("invalid calibration")
    reason = _string(cal["reason"], "invalid calibration")
    host_domain = _string(cal["host_domain"], "invalid calibration")
    device_domain = _string(cal["device_domain"], "invalid calibration")
    frequency = _number(cal["host_frequency_hz"], "invalid calibration")
    samples = _int(cal["samples"], "invalid calibration")
    deviation = _number(cal["max_deviation_ns"], "invalid calibration")
    device_time = _int(cal["device_time"], "invalid calibration")
    host_time = _int(cal["host_time"], "invalid calibration")
    if status == "rejected":
        _fail("invalid calibration")
    if status == "unavailable":
        if not reason:
            _fail("invalid calibration")
        return {
            "available": False,
            "reason": reason,
            "host_domain": host_domain,
            "device_domain": device_domain,
            "host_frequency_hz": frequency,
            "samples": samples,
            "max_deviation_ns": deviation,
            "device_time": device_time,
            "host_time": host_time,
        }
    if reason or host_domain not in ("qpc", "clock_monotonic"):
        _fail("invalid calibration")
    if device_domain != "device_timestamp" or frequency <= 0.0 or deviation <= 0.0:
        _fail("invalid calibration")
    if samples < 1 or samples > 1024:
        _fail("invalid calibration")
    return {
        "available": True,
        "reason": "",
        "host_domain": host_domain,
        "device_domain": device_domain,
        "host_frequency_hz": frequency,
        "samples": samples,
        "max_deviation_ns": deviation,
        "device_time": device_time,
        "host_time": host_time,
    }


def _parse_xfer(raw) -> dict:
    xfer = _keys(raw, XFER_KEYS, "invalid transfer counters")
    out = {}
    for kind in XFER_KEYS:
        item = _keys(xfer[kind], ("ops", "bytes"), "invalid transfer counters")
        out[kind] = {
            "ops": _int(item["ops"], "invalid transfer counters"),
            "bytes": _int(item["bytes"], "invalid transfer counters"),
        }
    return out


def _parse_cpu(raw) -> dict:
    cpu = _keys(raw, CPU_KEYS, "invalid CPU timing")
    out = {key: _int(cpu[key], "invalid CPU timing") for key in CPU_KEYS}
    if out["end_ns"] < out["start_ns"]:
        _fail("invalid CPU timing")
    window = out["end_ns"] - out["start_ns"]
    if out["submit_ns"] + out["wait_ns"] > window + 100:
        _fail("invalid CPU timing")
    return out


def _parse_sub_gpu(raw, capacity: int):
    if raw is None:
        return None
    gpu = _keys(raw, SUB_GPU_KEYS, "invalid GPU timestamp")
    queries = _int(gpu["queries"], "invalid GPU timestamp")
    if queries < 2 or queries > capacity:
        _fail("GPU timestamp query capacity mismatch")
    return {
        "start_tick": _int(gpu["start_tick"], "invalid GPU timestamp"),
        "end_tick": _int(gpu["end_tick"], "invalid GPU timestamp"),
        "queries": queries,
    }


def _parse_ker_gpu(raw, capacity: int):
    if raw is None:
        return None
    gpu = _keys(raw, KER_GPU_KEYS, "invalid kernel timestamp")
    qstart = _int(gpu["qstart"], "invalid kernel timestamp")
    qend = _int(gpu["qend"], "invalid kernel timestamp")
    if qstart < 2 or qend != qstart + 1 or qend >= capacity or qstart % 2:
        _fail("GPU timestamp query capacity mismatch")
    return {
        "start_tick": _int(gpu["start_tick"], "invalid kernel timestamp"),
        "end_tick": _int(gpu["end_tick"], "invalid kernel timestamp"),
        "qstart": qstart,
        "qend": qend,
    }


def _merge_ticks(intervals: list[tuple[int, int]]) -> int:
    """Union length of tick intervals; overlapping times are never added twice."""
    if not intervals:
        return 0
    ordered = sorted(intervals)
    total = 0
    cur_start, cur_end = ordered[0]
    for start, end in ordered[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += cur_end - cur_start
            cur_start, cur_end = start, end
    total += cur_end - cur_start
    return total


def _window_slack(window_ns: int) -> float:
    return max(100_000.0, float(window_ns) * 0.05)


def _tick_span(start: int, end: int, window_ns: int, period_ns: float, valid_bits: int):
    mask = (1 << 64) - 1 if valid_bits == 64 else (1 << valid_bits) - 1
    if start > mask or end > mask:
        _fail("timestamp outside valid range")
    modulus = 1 << 64 if valid_bits == 64 else 1 << valid_bits
    wrap_ns = float(modulus) * period_ns
    if wrap_ns <= float(window_ns) * 1.25 + 1000.0:
        _fail("ambiguous timestamp wrap")
    if valid_bits < 64:
        diff = (end - start) % modulus
    else:
        if end < start:
            _fail("timestamp order mismatch")
        diff = end - start
    duration = float(diff) * period_ns
    if not math.isfinite(duration):
        _fail("invalid timestamp duration")
    if duration > float(window_ns) + _window_slack(window_ns):
        _fail("timestamp exceeds host window")
    return diff, duration


def read_snapshot(rows, counters, previous, phase):
    """Validate one adjacent snapshot interval and return its JSON-friendly summary."""
    if type(phase) is not str or phase not in PHASES:
        _fail("invalid phase")
    if type(rows) is not list:
        _fail("invalid trace rows")
    raw_pairs.check_gpu(counters, "C")
    if previous is not None:
        raw_pairs.check_gpu(previous, "C")
        _check_drift(previous, counters)
    baseline = {key: 0 for key in raw_pairs.FIELDS}
    if previous is not None:
        baseline = previous
    delta = {key: counters[key] - baseline.get(key, 0) for key in COUNT_FIELDS}
    if delta["dispatches"] < 0 or delta["submits"] < 0:
        _fail("CRVK counter drift")

    if not rows or type(rows[0]) is not dict or rows[0].get("t") != "snap":
        _fail("missing trace header")
    header = _keys(rows[0], HEADER_KEYS, "invalid trace header")
    for row in rows[1:]:
        if type(row) is not dict:
            _fail("invalid trace row")
        if row.get("t") == "snap":
            _fail("duplicate trace header")
    version = _int(header["v"], "invalid trace header")
    if version != 1:
        _fail("unsupported trace version")
    _int(header["seq"], "invalid trace header")
    event_count = _int(header["events"], "invalid trace header")
    error_token = _string(header["err"], "invalid trace header")
    if error_token:
        _fail(ERR_MESSAGES.get(error_token, "GPU trace reported a hard failure"))
    totals = _keys(header["totals"], ("dispatches", "submits", "queries"), "invalid trace totals")
    total_dispatches = _int(totals["dispatches"], "invalid trace totals")
    total_submits = _int(totals["submits"], "invalid trace totals")
    _int(totals["queries"], "invalid trace totals")
    if total_dispatches != counters["dispatches"] or total_submits != counters["submits"]:
        _fail("trace totals disagree with CRVK")
    cap, supported = _parse_capability(header["cap"])
    calibration = _parse_calibration(header["cal"])
    if event_count != len(rows) - 1:
        _fail("trace event count mismatch")

    submits = []
    kernels = []
    for index, row in enumerate(rows[1:]):
        event_type = row.get("t")
        if event_type == "sub":
            event = _keys(row, SUB_KEYS, "invalid submit row")
            if _int(event["i"], "invalid trace event", 0) != index:
                _fail("trace event index mismatch")
            kind = _string(event["kind"], "invalid submit row")
            queue = _string(event["queue"], "invalid submit row")
            if kind not in KINDS or queue not in QUEUES:
                _fail("invalid submit row")
            dispatches = _int(event["dispatches"], "invalid submit row")
            threads = _int(event["threads"], "invalid submit row")
            mixed = _bool(event["mixed"], "invalid submit row")
            bid = _int(event["bid"], "invalid submit row")
            xfer = _parse_xfer(event["xfer"])
            cpu = _parse_cpu(event["cpu"])
            gpu = _parse_sub_gpu(event["gpu"], cap["query_capacity"])
            submits.append(
                {
                    "bid": bid,
                    "kind": kind,
                    "queue": queue,
                    "dispatches": dispatches,
                    "threads": threads,
                    "mixed": mixed,
                    "xfer": xfer,
                    "cpu": cpu,
                    "gpu": gpu,
                }
            )
        elif event_type == "ker":
            event = _keys(row, KER_KEYS, "invalid kernel row")
            if _int(event["i"], "invalid trace event", 0) != index:
                _fail("trace event index mismatch")
            name = _string(event["name"], "invalid kernel row")
            if not KERNEL_NAME.match(name):
                _fail("invalid kernel name")
            kernels.append(
                {
                    "bid": _int(event["bid"], "invalid kernel row"),
                    "name": name,
                    "threads": _int(event["threads"], "invalid kernel row"),
                    "groups": _int(event["groups"], "invalid kernel row"),
                    "gpu": _parse_ker_gpu(event["gpu"], cap["query_capacity"]),
                }
            )
        else:
            _fail("invalid trace event")

    if len(submits) != delta["submits"] or len(kernels) != delta["dispatches"]:
        _fail("missing or duplicate trace events")
    if sum(submit["dispatches"] for submit in submits) != len(kernels):
        _fail("workload mismatch")
    by_bid = {}
    for submit in submits:
        if submit["bid"] in by_bid:
            _fail("duplicate submit identifier")
        by_bid[submit["bid"]] = submit
    kernels_by_bid = {bid: [] for bid in by_bid}
    for kernel in kernels:
        submit = by_bid.get(kernel["bid"])
        if submit is None or submit["queue"] != "compute":
            _fail("kernel without submit")
        kernels_by_bid[kernel["bid"]].append(kernel)
    for bid, submit in by_bid.items():
        group = kernels_by_bid[bid]
        if len(group) != submit["dispatches"]:
            _fail("workload mismatch")
        if sum(kernel["threads"] for kernel in group) != submit["threads"]:
            _fail("workload mismatch")
        xfer_ops = sum(item["ops"] for item in submit["xfer"].values())
        kinds = sum(1 for item in submit["xfer"].values() if item["ops"] > 0)
        expected_mixed = (submit["dispatches"] > 0 and xfer_ops > 0) or kinds > 1
        if submit["mixed"] != expected_mixed:
            _fail("workload mismatch")
        if submit["queue"] == "transfer":
            if submit["dispatches"] or submit["kind"] not in ("upload", "readback") or submit["mixed"]:
                _fail("workload mismatch")
            item = submit["xfer"][submit["kind"]]
            other = sum(
                value["ops"] + value["bytes"]
                for key, value in submit["xfer"].items()
                if key != submit["kind"]
            )
            if item["ops"] != 1 or item["bytes"] <= 0 or other:
                _fail("workload mismatch")
        elif submit["dispatches"] > 0:
            if submit["kind"] != "compute":
                _fail("workload mismatch")
        else:
            if submit["kind"] not in ("fill", "copy", "readback", "upload", "batch") or xfer_ops == 0:
                _fail("workload mismatch")

    # Capability-dependent timestamp presence and query layout.
    for submit in submits:
        has_gpu = submit["gpu"] is not None
        if not supported:
            if has_gpu:
                _fail("timestamps unexpectedly present")
            for kernel in kernels_by_bid[submit["bid"]]:
                if kernel["gpu"] is not None:
                    _fail("timestamps unexpectedly present")
            continue
        if submit["queue"] == "compute":
            if not has_gpu:
                _fail("missing timestamp")
            expected_queries = 2 + 2 * submit["dispatches"]
            if submit["gpu"]["queries"] != expected_queries:
                _fail("GPU timestamp query capacity mismatch")
        else:
            if cap["transfer_supported"]:
                if not has_gpu or submit["gpu"]["queries"] != 2:
                    _fail("missing timestamp")
            elif has_gpu:
                _fail("timestamps unexpectedly present")
        for kernel in kernels_by_bid[submit["bid"]]:
            if has_gpu and kernel["gpu"] is None:
                _fail("missing timestamp")
            if not has_gpu and kernel["gpu"] is not None:
                _fail("timestamps unexpectedly present")

    cpu_summary = {
        "submit_events": len(submits),
        "submit_ns": sum(submit["cpu"]["submit_ns"] for submit in submits),
        "wait_ns": sum(submit["cpu"]["wait_ns"] for submit in submits),
        "max_submit_ns": max((submit["cpu"]["submit_ns"] for submit in submits), default=0),
        "max_wait_ns": max((submit["cpu"]["wait_ns"] for submit in submits), default=0),
        "span_ns": 0,
    }
    if submits:
        starts = [submit["cpu"]["start_ns"] for submit in submits]
        ends = [submit["cpu"]["end_ns"] for submit in submits]
        cpu_summary["span_ns"] = max(ends) - min(starts)

    transfers = {
        kind: {
            "ops": sum(submit["xfer"][kind]["ops"] for submit in submits),
            "bytes": sum(submit["xfer"][kind]["bytes"] for submit in submits),
        }
        for kind in XFER_KEYS
    }
    mixed_ops = sum(
        item["ops"]
        for submit in submits
        if submit["mixed"]
        for item in submit["xfer"].values()
    )
    mixed_bytes = sum(
        item["bytes"]
        for submit in submits
        if submit["mixed"]
        for item in submit["xfer"].values()
    )
    kernel_calls = {}
    for kernel in kernels:
        entry = kernel_calls.setdefault(kernel["name"], {"calls": 0, "threads": 0})
        entry["calls"] += 1
        entry["threads"] += kernel["threads"]
    query_total = sum(
        submit["gpu"]["queries"] for submit in submits if submit["gpu"] is not None
    )

    if not supported:
        stages = {}
        for bucket in STAGE_BUCKETS:
            members = [submit for submit in submits if (submit["kind"] if not submit["mixed"] else "mixed") == bucket]
            if members:
                stages[bucket] = {"submits": len(members)}
        gpu = {
            "supported": False,
            "reason": cap["reason"],
            "stages": stages,
            "kernels": {"by_name": kernel_calls, "total": {
                "calls": len(kernels),
                "threads": sum(kernel["threads"] for kernel in kernels),
            }},
            "transfers": {
                **transfers,
                "mixed_ops": mixed_ops,
                "mixed_bytes": mixed_bytes,
            },
        }
        return {
            "phase": phase,
            "capability": cap,
            "calibration": calibration,
            "cpu": cpu_summary,
            "gpu": gpu,
            "counts": {
                "crvk_delta": delta,
                "crvk_totals": {
                    "dispatches": counters["dispatches"],
                    "submits": counters["submits"],
                },
                "trace": {
                    "events": event_count,
                    "submits": len(submits),
                    "dispatches": len(kernels),
                    "threads": sum(kernel["threads"] for kernel in kernels),
                    "queries": 0,
                },
            },
            "units": {"time": "ns", "bytes": "bytes", "ticks": "device timestamp ticks"},
        }

    # Validate and convert GPU intervals. Each queue family uses its own valid
    # bits. Intervals are merged in the device tick domain (unwrapped relative
    # to the earliest host submission), so overlapping GPU work is counted once
    # and surfaced as overlap rather than being added twice. Kernel intervals
    # stay nested inside their parent submit interval and are reported as a
    # separate view from submits.
    period = cap["period_ns"]
    queue_bits = cap["queue_valid_bits"]
    transfer_bits = cap["transfer_valid_bits"]
    submit_ticks = {}
    submit_bits = {}
    timed_submits = []
    for submit in submits:
        gpu = submit["gpu"]
        if gpu is None:
            continue
        bits = queue_bits if submit["queue"] == "compute" else transfer_bits
        window = submit["cpu"]["end_ns"] - submit["cpu"]["start_ns"]
        diff, _duration = _tick_span(
            gpu["start_tick"], gpu["end_tick"], window, period, bits
        )
        submit_ticks[submit["bid"]] = diff
        submit_bits[submit["bid"]] = bits
        timed_submits.append(submit)
    for submit in submits:
        if submit["gpu"] is not None:
            expected_queries = 2 + 2 * len(kernels_by_bid[submit["bid"]])
            if submit["gpu"]["queries"] != expected_queries:
                _fail("GPU timestamp query capacity mismatch")

    snapshot_span_ns = cpu_summary["span_ns"]
    global_bits = min(submit_bits.values(), default=64)
    global_modulus = 1 << global_bits
    global_mask = global_modulus - 1
    if timed_submits:
        global_wrap_ns = float(global_modulus) * period
        if global_wrap_ns <= float(snapshot_span_ns) * 1.25 + 1000.0:
            _fail("ambiguous timestamp wrap")
    span_tick_bound = (float(snapshot_span_ns) + _window_slack(snapshot_span_ns)) / period
    ordered_timed = sorted(
        timed_submits, key=lambda submit: (submit["cpu"]["start_ns"], submit["bid"])
    )
    submit_offsets = {}
    if ordered_timed:
        base_tick = ordered_timed[0]["gpu"]["start_tick"] & global_mask
        for submit in ordered_timed:
            gpu = submit["gpu"]
            own_bits = submit_bits[submit["bid"]]
            own_mask = (1 << own_bits) - 1
            if gpu["start_tick"] > own_mask or gpu["end_tick"] > own_mask:
                _fail("timestamp outside valid range")
            start_global = gpu["start_tick"] & global_mask
            end_global = gpu["end_tick"] & global_mask
            off_start = (start_global - base_tick) % global_modulus
            off_end = (end_global - base_tick) % global_modulus
            if off_end < off_start or off_end - off_start != submit_ticks[submit["bid"]]:
                _fail("timestamp order mismatch")
            if float(off_end) > span_tick_bound:
                _fail("timestamp exceeds host window")
            submit_offsets[submit["bid"]] = (off_start, off_end)

    kernel_global_by_name = {}
    all_kernel_intervals = []
    kernel_max = {}
    for submit in submits:
        group = kernels_by_bid[submit["bid"]]
        if not group:
            continue
        parent = submit["gpu"]
        if parent is None:
            continue
        parent_start = parent["start_tick"]
        parent_diff = submit_ticks[submit["bid"]]
        parent_bits = submit_bits[submit["bid"]]
        submit_off_start, _submit_off_end = submit_offsets[submit["bid"]]
        window = submit["cpu"]["end_ns"] - submit["cpu"]["start_ns"]
        q_starts = set()
        for kernel in group:
            gpu = kernel["gpu"]
            if gpu is None:
                continue
            diff, _duration = _tick_span(
                gpu["start_tick"], gpu["end_tick"], window, period, parent_bits
            )
            if parent_bits < 64:
                modulus = 1 << parent_bits
                off_start = (gpu["start_tick"] - parent_start) % modulus
                off_end = (gpu["end_tick"] - parent_start) % modulus
                if not (off_start <= off_end <= parent_diff):
                    _fail("kernel timestamp outside submit")
            else:
                if not (
                    parent["start_tick"]
                    <= gpu["start_tick"]
                    <= gpu["end_tick"]
                    <= parent["end_tick"]
                ):
                    _fail("kernel timestamp outside submit")
                off_start = gpu["start_tick"] - parent_start
                off_end = gpu["end_tick"] - parent_start
            if off_end - off_start != diff:
                _fail("timestamp order mismatch")
            if gpu["qstart"] in q_starts:
                _fail("GPU timestamp query capacity mismatch")
            q_starts.add(gpu["qstart"])
            if gpu["qend"] >= parent["queries"]:
                _fail("GPU timestamp query capacity mismatch")
            name = kernel["name"]
            kernel_duration = float(off_end - off_start) * period
            kernel_max[name] = max(kernel_max.get(name, 0.0), kernel_duration)
            interval = (submit_off_start + off_start, submit_off_start + off_end)
            kernel_global_by_name.setdefault(name, []).append(interval)
            all_kernel_intervals.append(interval)
    submit_intervals = list(submit_offsets.values())
    submit_union_ticks = _merge_ticks(submit_intervals)
    submit_sum_ticks = sum(end - start for start, end in submit_intervals)
    overlap_ticks = submit_sum_ticks - submit_union_ticks
    total_gpu_submit_ns = float(submit_union_ticks) * period
    if submits and total_gpu_submit_ns > float(snapshot_span_ns) + _window_slack(snapshot_span_ns):
        _fail("overlapping or stale GPU intervals")
    by_name = {}
    for name, entry in kernel_calls.items():
        item = {"calls": entry["calls"], "threads": entry["threads"]}
        item["gpu_ns"] = float(_merge_ticks(kernel_global_by_name.get(name, []))) * period
        item["max_ns"] = kernel_max.get(name, 0.0)
        by_name[name] = item
    kernel_union_ns = float(_merge_ticks(all_kernel_intervals)) * period
    kernel_total = {
        "calls": len(kernels),
        "threads": sum(kernel["threads"] for kernel in kernels),
        "gpu_ns": kernel_union_ns,
    }
    stages = {}
    for bucket in STAGE_BUCKETS:
        members = [
            submit
            for submit in submits
            if ("mixed" if submit["mixed"] else submit["kind"]) == bucket
        ]
        if not members:
            continue
        timed = [submit for submit in members if submit["bid"] in submit_offsets]
        intervals = [submit_offsets[submit["bid"]] for submit in timed]
        stages[bucket] = {
            "submits": len(members),
            "timed_submits": len(timed),
            "untimed_submits": len(members) - len(timed),
            "gpu_ns": float(_merge_ticks(intervals)) * period,
        }
    transfers_gpu = {}
    for kind in XFER_KEYS:
        pure = [
            submit
            for submit in submits
            if not submit["mixed"]
            and submit["kind"] == kind
            and submit["bid"] in submit_offsets
        ]
        intervals = [submit_offsets[submit["bid"]] for submit in pure]
        transfers_gpu[kind] = {
            "ops": transfers[kind]["ops"],
            "bytes": transfers[kind]["bytes"],
            "timed_submits": len(pure),
            "gpu_ns": float(_merge_ticks(intervals)) * period,
        }
    mixed_intervals = [
        submit_offsets[submit["bid"]]
        for submit in submits
        if submit["mixed"] and submit["bid"] in submit_offsets
    ]
    mixed_gpu_ns = float(_merge_ticks(mixed_intervals)) * period
    submits_summary = {
        "count": len(submits),
        "compute": sum(1 for submit in submits if submit["queue"] == "compute"),
        "transfer": sum(1 for submit in submits if submit["queue"] == "transfer"),
        "mixed": sum(1 for submit in submits if submit["mixed"]),
        "timed": len(submit_offsets),
        "untimed": len(submits) - len(submit_offsets),
        "gpu_ns": total_gpu_submit_ns,
        "sum_ns": float(submit_sum_ticks) * period,
        "overlap_ns": float(overlap_ticks) * period,
        "max_ns": max(
            (float(end - start) * period for start, end in submit_intervals),
            default=0.0,
        ),
    }
    gpu = {
        "supported": True,
        "reason": "",
        "period_ns": period,
        "valid_bits": queue_bits,
        "submits": submits_summary,
        "stages": stages,
        "kernels": {"by_name": by_name, "total": kernel_total},
        "transfers": {
            **transfers_gpu,
            "mixed_ops": mixed_ops,
            "mixed_bytes": mixed_bytes,
            "mixed_gpu_ns": mixed_gpu_ns,
        },
    }
    return {
        "phase": phase,
        "capability": cap,
        "calibration": calibration,
        "cpu": cpu_summary,
        "gpu": gpu,
        "counts": {
            "crvk_delta": delta,
            "crvk_totals": {
                "dispatches": counters["dispatches"],
                "submits": counters["submits"],
            },
            "trace": {
                "events": event_count,
                "submits": len(submits),
                "dispatches": len(kernels),
                "threads": sum(kernel["threads"] for kernel in kernels),
                "queries": query_total,
            },
        },
        "units": {"time": "ns", "bytes": "bytes", "ticks": "device timestamp ticks"},
    }
