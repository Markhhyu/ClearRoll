"""Join validated Vulkan events to recording scopes and an independently sampled QPC clock."""

from collections import defaultdict
from statistics import median

from gpu_trace import read_snapshot
from raw_pairs import check, describe


def union(intervals):
    total = 0
    right = None
    for a, b in sorted(intervals):
        check(a <= b, "reversed interval")
        if right is None or a >= right:
            total += b - a
        elif b > right:
            total += b - right
        right = b if right is None else max(right, b)
    return total


def correlate(clock, cal, cap, submits, copies=()):
    # Only compare synchronous compute submits. The end of a transfer's host
    # window is its retirement, which can be much later than GPU completion.
    check(
        isinstance(clock, (list, tuple))
        and len(clock) == 4
        and all(type(x) is int and x > 0 for x in clock),
        "invalid clock sample",
    )
    before, counter, after, hz = clock
    check(before <= after, "reversed clock bracket")
    if not cal["available"]:
        return {"status": "unavailable", "reason": cal["reason"]}
    check(cal["host_domain"] == "qpc" and hz == cal["host_frequency_hz"], "inconsistent QPC")
    anchor = (before + after) / 2 + (cal["host_time"] - counter) * 1e9 / hz
    period = cap["period_ns"]
    modulus = 1 << cap["queue_valid_bits"]
    uncertainty = cal["max_deviation_ns"] + (after - before) / 2 + 1e9 / hz + period
    if after - anchor + uncertainty >= modulus * period / 2:
        return {"status": "unavailable", "reason": "ambiguous_epoch"}
    windows, waits, transfers = [], [], []
    transfer_complete = True
    outside = 0
    for s in submits:
        if s["queue"] == "transfer" and not s["gpu"]:
            transfer_complete = False
        if not s["gpu"]:
            continue
        cpu, ticks = s["cpu"], s["gpu"]
        if s["queue"] == "transfer":
            modulus = 1 << cap["transfer_valid_bits"]
            if after - anchor + uncertainty >= modulus * period / 2:
                transfer_complete = False
                continue
        else:
            modulus = 1 << cap["queue_valid_bits"]
        half = modulus // 2
        delta = (ticks["start_tick"] - cal["device_time"] + half) % modulus - half
        start = anchor + delta * period
        end = start + (ticks["end_tick"] - ticks["start_tick"]) % modulus * period
        outside = max(outside, cpu["start_ns"] - start, end - cpu["end_ns"])
        if s["queue"] == "transfer":
            if s["kind"] == "readback":
                transfers.append((start, end))
            continue
        windows.append((start, end))
        waits.append((cpu["end_ns"] - cpu["wait_ns"], cpu["end_ns"]))
    # The calibrated mapping is descriptive. Clock drift beyond the advertised
    # calibration sample and call-boundary jitter remain visible as excursions.
    if outside > uncertainty + 100_000:
        return {"status": "unavailable", "reason": "clock_disagreement", "outside_ns": outside}
    return {
        "status": "estimated",
        "sample_bound_ns": uncertainty,
        "outside_ns": outside,
        "compute_ns": union(windows),
        "compute_wait_ns": union(waits),
        "intersection_ns": max(0, union(windows) + union(waits) - union(windows + waits)),
        "copy_overlap_ns": max(0, union(transfers) + union(copies) - union([*transfers, *copies]))
        if transfer_complete
        else None,
        "offset_ns": anchor,
        "age_ns": after - anchor,
    }


def node_windows(rows, cap):
    # Relative offsets are computed in integer ticks per command buffer.
    # Merge intervals before scaling. Do not add overlapping kernel clocks.
    parents = {s["bid"]: s for s in rows if s["t"] == "sub"}
    windows, calls, threads, groups = (
        defaultdict(list),
        defaultdict(int),
        defaultdict(int),
        defaultdict(int),
    )
    for ker in rows:
        if ker["t"] != "ker":
            continue
        stage, sep, kernel = ker["name"].partition("__")
        check(
            stage in ("film", "print", "view", "pack", "other") and sep and kernel,
            "missing recording scope",
        )
        calls[stage] += 1
        threads[stage] += ker["threads"]
        groups[stage] += ker["groups"]
        parent = parents[ker["bid"]]
        if ker["gpu"]:
            start = parent["gpu"]["start_tick"]
            mask = (1 << cap["queue_valid_bits"]) - 1
            offsets = tuple((ker["gpu"][k] - start) & mask for k in ("start_tick", "end_tick"))
            windows[stage, ker["bid"]].append(offsets)
    return {
        stage: {
            "dispatches": count,
            "threads": threads[stage],
            "groups": groups[stage],
            "gpu_ns": cap["period_ns"] * sum(union(v) for (s, _), v in windows.items() if s == stage)
            if cap["supported"]
            else None,
        }
        for stage, count in calls.items()
    }


class Timeline:
    def __init__(self):
        self.seq = 0
        self.queries = 0
        self.capability = None
        self.calibration = None
        self.end = 0

    def read(self, events, counters, previous, phase, clock, reads=()):
        trace = read_snapshot(events, counters, previous, phase)
        header = events[0]
        check(header["seq"] == self.seq, "snapshot sequence gap")
        if self.capability is None:
            self.capability = trace["capability"]
            self.calibration = trace["calibration"]
        check(trace["capability"] == self.capability, "capability drift")
        check(trace["calibration"] == self.calibration, "calibration drift")
        submits = [e for e in events if e["t"] == "sub"]
        check(
            sorted(e["bid"] for e in submits)
            == list(range(counters["submits"] - len(submits), counters["submits"])),
            "stale submission",
        )
        self.queries += trace["counts"]["trace"]["queries"]
        check(header["totals"]["queries"] == self.queries, "missing query")
        check(all(e["cpu"]["start_ns"] >= self.end for e in submits), "stale CPU window")
        if submits:
            self.end = max(e["cpu"]["end_ns"] for e in submits)
        xfers = [s["xfer"]["readback"] for s in submits]
        check(
            all(type(r) is list and len(r) == 3 and all(type(x) is int for x in r) for r in reads),
            "invalid readback record",
        )
        check(
            len(reads) == sum(x["ops"] for x in xfers)
            and sum(r[2] for r in reads) == sum(x["bytes"] for x in xfers),
            "CPU readback mismatch",
        )
        copies = []
        for a, b, n in reads:
            check(
                0 < a <= b <= clock[0] and n > 0,
                "invalid readback copy",
            )
            copies.append((a, b))
        trace["cpu"]["copy_ns"] = union(copies)
        trace["nodes"] = node_windows(events, self.capability)
        if phase in ("warm", "switch", "restore", "hit", "export"):
            required = {"view", "pack"}
            if phase in ("warm", "switch", "restore"):
                required |= {"film", "print"}
            check(set(trace["nodes"]) == required, "unexpected stage path")
            check(sum(s["xfer"]["readback"]["bytes"] for s in submits) > 0, "no readback")
        if self.capability["supported"]:
            trace["alignment"] = correlate(clock, trace["calibration"], self.capability, submits, copies)
        self.seq += 1
        return trace


def report(traces):
    check(len(traces) == 16, "missing diagnostic run")
    capability = traces[0]["initial"]["capability"]
    check(all(t["initial"]["capability"] == capability for t in traces), "different timing capability")
    result = {"capability": capability, "phases": {}}
    calibrated = [t["initial"]["calibration"] for t in traces]
    result["calibrated"] = sum(c["available"] for c in calibrated)
    if result["calibrated"]:
        result["max_deviation_ns"] = describe([c["max_deviation_ns"] for c in calibrated if c["available"]])
    for phase in traces[0]:
        runs = [t[phase] for t in traces]
        entry = result["phases"][phase] = {
            "cpu": {
                k: describe([r["cpu"][k] for r in runs])
                for k in ("submit_ns", "wait_ns", "span_ns", "copy_ns")
            },
            "counts": {
                k: sum(r["counts"]["trace"][k] for r in runs)
                for k in ("dispatches", "submits", "queries", "threads")
            },
        }
        if not capability["supported"]:
            continue
        entry["nodes"] = {}
        for label in sorted(set().union(*(r["nodes"] for r in runs))):
            values = [r["nodes"][label] for r in runs if label in r["nodes"]]
            entry["nodes"][label] = {
                "runs": len(values),
                "gpu_ns": describe([v["gpu_ns"] for v in values]),
                **{k: sum(v[k] for v in values) for k in ("dispatches", "threads", "groups")},
            }
        for key, field in (("submit_ns", "gpu_ns"), ("overlap_ns", "overlap_ns")):
            times = [r["gpu"]["submits"][field] for r in runs]
            entry[key] = describe(times) if None not in times else None
        entry["untimed"] = sum(r["gpu"]["submits"]["untimed"] for r in runs)
        entry["transfer_submits"] = sum(r["gpu"]["submits"]["transfer"] for r in runs)
        entry["kernels_ns"] = describe([r["gpu"]["kernels"]["total"]["gpu_ns"] for r in runs])
        entry["transfers"] = {}
        for label in ("readback", "upload", "copy", "fill"):
            values = [r["gpu"]["transfers"][label] for r in runs]
            entry["transfers"][label] = {
                **{k: sum(v[k] for v in values) for k in ("ops", "bytes", "timed_submits")},
                "pure_ns": describe([v["gpu_ns"] for v in values])
                if all(v["timed_submits"] and v["gpu_ns"] is not None for v in values)
                else None,
            }
        entry["mixed_submits"] = sum(r["gpu"]["submits"]["mixed"] for r in runs)
        entry["mixed_bytes"] = sum(r["gpu"]["transfers"]["mixed_bytes"] for r in runs)
        aligned = [r["alignment"] for r in runs if r["alignment"]["status"] == "estimated"]
        entry["alignment_unavailable"] = sorted(
            {r["alignment"]["reason"] for r in runs if r["alignment"]["status"] != "estimated"}
        )
        if aligned:
            entry["alignment"] = {
                "runs": len(aligned),
                "copy_overlap_ns": describe([v["copy_overlap_ns"] for v in aligned])
                if all(v["copy_overlap_ns"] is not None for v in aligned)
                else None,
                **{
                    k: describe([v[k] for v in aligned])
                    for k in (
                        "intersection_ns",
                        "compute_ns",
                        "compute_wait_ns",
                        "outside_ns",
                        "sample_bound_ns",
                    )
                },
            }
        if phase == "switch":
            kernels = [r["gpu"]["kernels"]["by_name"] for r in runs]
            labels = set.intersection(*(set(k) for k in kernels))
            entry["kernel_medians_ns"] = {
                name: median(k[name]["gpu_ns"] for k in kernels) for name in sorted(labels)
            }
    return result
