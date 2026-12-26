"""Offline contracts for the observer crossover. Only anonymous counters leave capture."""
import json
import math

import ladder as L
from ladder import check, number

ORDER = "DTTDDTTD"
STAGES = ("film", "print", "output-export")
ENDS = ("pool_live_bytes", "pool_free_bytes", "persistent_bytes", "observed_frame_high_water_bytes")
PEAKS = ("requested_bytes_at_capacity_peak", "observed_stage_requested_live_peak_bytes",
         "observed_stage_live_peak_bytes", "observed_stage_resident_peak_bytes")
FLAGS = ("grain", "halation", "glare", "striped", "overscan")
STOPS = L.STOPS | {"events", "pair", "overhead", "identity", "stage", "telemetry", "timing"}


def trace(log, dims, mode):
    prefix = b"memory_estimate "
    events = [json.loads(line[len(prefix):], object_pairs_hook=L.unique)
              for line in log.splitlines() if line.startswith(prefix)]
    check(mode in ("D", "T") and bool(events) == (mode == "T"), "events")
    if mode == "D":
        return []
    full = [e for e in events if (e["width"], e["height"]) == dims]
    check(len(full) == 6 and sum(e["stage"] == "output-export" for e in events) == 2, "events")
    data = []
    for i, stage in enumerate(STAGES):
        begin, end = full[2*i:2*i+2]
        for e, tag in ((begin, "begin"), (end, "end")):
            check(e["event"] == tag and e["stage"] == stage and e["cache"] == "miss"
                  and e["model"] == "empirical-planes-v2-observe-only", "events")
            check(all(e[k] is False for k in FLAGS), "stage")
            check(e["estimate_available"] is (i < 2), "stage")
        check(end["stage_peak_available"] is True and end["success"] is True, "stage")
        data.append(dict(stage=stage, available=True, miss=True, ok=True, estimated=i < 2,
                         dims=list(dims), begin=[begin[k] for k in ENDS], end=[end[k] for k in ENDS],
                         peaks=[end[k] for k in PEAKS],
                         estimate=end.get("estimated_additional_live_bytes"),
                         payload=end.get("output_payload_bytes")))
    validate_trace(data, dims)
    return data


def validate_trace(data, dims):
    check(type(data) is list and len(data) == 3, "events")
    for i, row in enumerate(data):
        check(set(row) == {"stage", "available", "miss", "ok", "estimated", "dims", "begin",
                           "end", "peaks", "estimate", "payload"}, "schema")
        check(row["stage"] == STAGES[i] and row["dims"] == list(dims)
              and all(type(d) is int for d in row["dims"])
              and all(row[k] is True for k in ("available", "miss", "ok"))
              and row["estimated"] is (i < 2), "events")
        for key in ("begin", "end", "peaks"):
            check(type(row[key]) is list and len(row[key]) == 4, "telemetry")
            for value in row[key]:
                number(value, 0, 8192 << 20, True)
        at, requested, capacity, resident = row["peaks"]
        check(0 < at <= requested <= capacity <= resident, "stage")
        # Pending blocks aren't in the endpoint sum. The fourth field is a
        # cumulative frame high-water mark, not part of this snapshot.
        for live, idle, persistent, _ in (row["begin"], row["end"]):
            check(live <= capacity and live + idle + persistent <= resident, "stage endpoint")
        if i < 2:
            size = (5, 3)[i] * math.prod(dims) * 12
            number(row["estimate"], size, size, True)
            check(row["payload"] is None, "stage")
        else:
            size = 6 * math.prod(dims)
            number(row["payload"], size, size, True)
            check(row["estimate"] is None, "stage")


def validate(sample, mode, dims, floor):
    check(set(sample) == {"mode", "row", "shared", "free", "trace", "after", "aiMs"}, "schema")
    row = sample["row"]
    demand = L.validate(row, dims, floor, False, 1536)
    check(sample["mode"] == mode, "order")
    if mode == "T":
        validate_trace(sample["trace"], dims)
    else:
        check(sample["trace"] == [], "events")
    for name, low, high in (("shared", 0, row["shared"]), ("free", row["free"], 8192),
                            ("aiMs", 0, 240000)):
        check(type(sample[name]) is list and len(sample[name]) == 3, "schema")
        for value in sample[name]:
            number(value, low, high, name == "free")
    check(len(sample["after"]) == 5, "telemetry")
    for v in sample["after"]:
        number(v, 0, 8192 << 20, True)
    total, live, idle, pending, persistent = sample["after"]
    check(total == live + idle + pending and persistent > 0, "telemetry")
    return demand


def paired(a, b):
    check({a["mode"], b["mode"]} == {"D", "T"}, "pair")
    for k, bound in (("heapPeak", 64), ("peak", 128)):
        check(abs(a["row"][k] - b["row"][k]) <= bound, "overhead")


def floor12():
    return L.required([])


def floor24(demand):
    return max(4488, math.ceil(1792 + max(2696, demand)))


def target_floor(d12, d24):
    return max(5496, math.ceil(1792 + max(d12, d24, d24 * math.prod(L.TARGET) / 24000000)))
