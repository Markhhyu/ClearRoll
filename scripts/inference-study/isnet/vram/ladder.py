"""Pure replay of ordered, single-process default-release observations. MiB unless noted."""

import json
import math
from pathlib import Path

HERE = Path(__file__).parent


def check(test, reason):
    if not test:
        raise ValueError(reason)


def number(value, lower, upper, integer=False):
    check(type(value) is int or (not integer and type(value) is float and math.isfinite(value)), "type")
    check(lower <= value <= upper, "range")


def unique(pairs):
    data = dict(pairs)
    check(len(data) == len(pairs), "duplicate")
    return data


def read(path):
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)


COUNTS = dict(opens=1, directmlInferences=1, exitCode=0, cacheHits=0, restarts=0, cpuFallbacks=0,
              adapters=1)
LOCAL = {"open", "mask", "beforeView", "render", "export", "released", "closed",
         "inferPeak", "renderPeak", "exportPeak"}
FIELDS = LOCAL | set(COUNTS) | {
    "arm", "raw", "verified", "printCached", "dims", "checks", "floor", "preflightFree", "free",
    "peak", "shared", "working", "samples", "gapMs", "elapsedSec", "rpcMs", "acPower",
    "extCpuBusyPct", "heapPeak", "printMs", "encodeMs", "jitter", "kind", "pidDedicatedSuspect",
}


def prechecks(points, floor):
    check(type(points) is list and len(points) == 4, "checks")
    previous = None
    for i, p in enumerate(points):
        check(type(p) is list and len(p) == 8, "sensor")
        ms, free, gpu, temp, ac, disk, clear, cpu = p
        number(ms, 0, 900000, True)
        number(free, floor, 8192, True)
        number(gpu, 0, 29, True)
        number(temp, 1, 84, True)
        number(cpu, 0, 40)
        check(cpu < 40 and ac is True and disk is True and clear is True, "load")
        if i in (1, 2):
            check(5000 <= ms - previous <= 7000, "stability")
        if i == 3:
            check(0 < ms - previous <= 7000, "admit")
        previous = ms


def validate(row, dims, floor, raw, reserve):
    check(type(row) is dict and set(row) == FIELDS, "schema")
    check(row["raw"] is raw and row["arm"] == "A" and row["printCached"] is False
          and row["verified"] is True and row["acPower"] is True, "execution")
    check(row["dims"] == list(dims) and all(type(x) is int for x in row["dims"]), "dimensions")
    for key, expected in COUNTS.items():
        number(row[key], expected, expected, True)
    number(row["floor"], floor, floor, True)
    prechecks(row["checks"], floor)
    number(row["jitter"], 256, 256, True)
    expected = "native" if reserve == 1024 else ("dng" if raw else "png")
    check(row["kind"] == expected and row["pidDedicatedSuspect"] is False, "source")
    number(row["preflightFree"], floor, row["checks"][-1][1], True)
    free = [p[1] for p in row["checks"]] + [row["preflightFree"]]
    check(max(free) - min(free) <= row["jitter"], "jitter")
    number(row["free"], reserve, row["preflightFree"], True)
    number(row["samples"], 30, 100000, True)
    number(row["gapMs"], 0.001, 1000)
    number(row["elapsedSec"], 0.001, 240)
    number(row["extCpuBusyPct"], 0, 40)
    check(row["extCpuBusyPct"] < 40, "cpu")
    number(row["peak"], 0.001, 6144)
    number(row["shared"], 0, 2048)
    number(row["working"], 0.001, 6144)
    number(row["heapPeak"], 0.001, 8192)
    check(abs(row["peak"] - (row["preflightFree"] - row["free"])) <= 512
          and row["heapPeak"] <= row["peak"] + 512, "pid-counter")
    for key in LOCAL:
        number(row[key], 0.001, row["peak"])
    for stage, peak in (("mask", "inferPeak"), ("render", "renderPeak"), ("export", "exportPeak")):
        check(row[stage] <= row[peak], "window")
    times = row["rpcMs"]
    check(type(times) is dict and set(times) == {"open", "mask_preview", "render_view", "export_frame"},
          "rpc")
    for value in times.values():
        number(value, 0.001, 240000)
    check(sum(times.values()) <= row["elapsedSec"] * 1000 + 1, "time")
    for key in ("printMs", "encodeMs"):
        number(row[key], 0, times["export_frame"] + 1)
    return max(row["peak"], row["preflightFree"] - row["free"])


LABELS = ("png12", "png24", "png33", "dng")
TARGET = (7008, 4672)
DIMS = ((4000, 3000), (6000, 4000), TARGET, TARGET)
STOPS = {
    "mutex", "external-load", "preflight-free", "interim-free", "load", "gpu-load", "disk",
    "ladder-reserve", "free-memory", "pressure", "sampling", "stop", "deadline", "ac",
    "working-budget", "shared-budget", "local-budget", "process-budget", "changed-device",
    "short-window", "pid-counter", "cadence", "jitter", "model", "provider", "execution",
    "mask", "loaded", "preview", "export", "icc", "orientation", "target", "shutdown",
    "other",
}


def spike(dims, gap):
    plane = math.ceil(math.prod(dims) * 12 / (1 << 20))
    return max(plane, 512 if gap > 250 or plane > 256 else 256)


def required(rows, jitter=256):
    """Ordered synthetic tiers. Never turn a failed gate into a smaller floor."""
    number(jitter, 256, 8192, True)
    check(len(rows) < len(LABELS), "no further synthetic tier")
    demands = []
    worst_gap = 0
    for i, row in enumerate(rows):
        demand = validate(row, DIMS[i], required(rows[:i], row["jitter"]), False, 1536)
        demands.append(demand)
        worst_gap = max(worst_gap, row["gapMs"])
    if not rows:
        return max(4096, 1024 + 2048 + 512 + jitter)
    if len(rows) == 1:
        return max(4488, math.ceil(1024 + max(2696, *demands) + 512 + jitter))
    if len(rows) == 2:
        return max(5100, math.ceil(1024 + max(3351.25 + 240.52, *demands) + 512 + jitter))
    return max(5100, math.ceil(1024 + max(demands) + 512 + spike(TARGET, worst_gap) + jitter))


def raw_floor(rows, jitter=256):
    check(len(rows) == 4, "uncovered")
    dng = rows[-1]
    demand = validate(dng, TARGET, required(rows[:-1], dng["jitter"]), True, 1536)
    number(jitter, 256, 8192, True)
    return max(5100, math.ceil(1024 + demand + 256 + spike(TARGET, dng["gapMs"]) + jitter))


def comparison_floor(rows, real, jitter=256):
    check(type(real) is dict and set(real) == {"batch", "row", "clean", "unchanged"}
          and real["batch"] == "raw-a-01" and real["clean"] is True
          and real["unchanged"] is True, "real A required")
    number(jitter, 256, 8192, True)
    row = real["row"]
    demand = validate(row, TARGET, raw_floor(rows, row["jitter"]), True, 1024)
    return max(5100, math.ceil(1024 + demand + 1081 + spike(TARGET, row["gapMs"]) + jitter))
