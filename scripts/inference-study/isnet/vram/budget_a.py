"""Offline survey diagnostics. No branch of this program can authorize a launch."""

import hashlib
import json
import math

from replay import check
from replay2 import number, read
from replay3 import PRIOR

FULL01 = "0235b36a9a15f63d2932a92ddd06519ea1879907136b6a26cf5536e93a49b4ac"
# VULKAN-RAW.md, completed full-view processes followed by cached export.
HEAP_MIB = 3351.25
COUNT = 31
TRIPLES = {
    "free", "used", "budget", "current", "adapterDedicated", "adapterShared", "adapterLocal",
    "sumLocal", "sumShared", "dedicatedMinusLocal", "sumMinusAdapterLocal",
    "dedicatedMinusUsed", "util", "temp", "intervalMs",
}
COUNTS = {"locked", "nonexclusive", "clear", "overCapacitySamples", "acFailures", "diskFailures"}


def assess(data, previous, historical):
    for snapshot, expected in ((previous, FULL01), (historical, PRIOR)):
        canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        check(hashlib.sha256(canonical).hexdigest() == expected, "history changed")
    check(type(data) is dict and set(data) == TRIPLES | COUNTS | {
        "survey", "count", "total", "reserved", "elapsedMs", "maxDrop", "adapterMatched",
    }, "schema")
    check(data["survey"] == "survey-a-01" and data["adapterMatched"] is True, "identity")
    number(data["count"], COUNT, COUNT, True)
    number(data["total"], 8188, 8188, True)
    number(data["reserved"], 240, 240, True)
    for key in COUNTS:
        number(data[key], 0, COUNT, True)
    locked, busy = data["locked"], data["nonexclusive"]
    check(max(0, COUNT - locked - busy) <= data["clear"] <= COUNT - max(locked, busy), "overlap")
    for key in TRIPLES:
        triple = data[key]
        check(type(triple) is list and len(triple) == 3, "range")
        low = -data["total"] if "Minus" in key else 0
        high = {"util": 100, "temp": 150, "intervalMs": 5000}.get(key, data["total"])
        if key in ("sumLocal", "sumShared", "sumMinusAdapterLocal"):
            high = 1 << 30  # Not distinct physical bytes.
        for value in triple:
            number(value, low, high)
        check(triple == sorted(triple), "order")
    intervals = data["intervalMs"]
    number(data["elapsedMs"], intervals[0] * (COUNT - 1), intervals[2] * (COUNT - 1), True)
    check(intervals[0] >= 1900, "cadence")
    for free, used in zip(data["free"], reversed(data["used"])):
        check(abs(free + used + data["reserved"] - data["total"]) < 0.001, "NVML conservation")
    for delta, left, right in [
        ("dedicatedMinusLocal", "adapterDedicated", "adapterLocal"),
        ("dedicatedMinusUsed", "adapterDedicated", "used"),
        ("sumMinusAdapterLocal", "sumLocal", "adapterLocal"),
    ]:
        # These are distributions of coincident differences, never differences of medians.
        check(data[delta][0] >= data[left][0] - data[right][-1] - 0.001
              and data[delta][-1] <= data[left][-1] - data[right][0] + 0.001, "counter bounds")
    minimum, _, maximum = data["free"]
    number(data["maxDrop"], 0, maximum - minimum + 0.001)
    default = [row for group in historical["nativeRaw"]["groups"] for row in group if row["arm"] == "A"]
    check(len(default) == 3, "history")
    # Sensitivity only. A mask-minus-open difference is not a measured export cost.
    extra = max(row["mask"] - row["open"] for row in default)
    drift = max(128, math.ceil(maximum - minimum))
    scenarios = [math.ceil(HEAP_MIB + extra + gap + drift + 1024) for gap in (256, 512)]
    return {
        "belowExistingFloorAtEveryPoint": maximum < 5100,
        "deficitAtBestMiB": max(0, 5100 - math.floor(maximum)),
        "headroomAfterReserveMiB": math.floor(minimum) - 1024,
        "maskDeltaScenarioMiB": round(extra, 2),
        "backgroundScenarioMiB": drift,
        "sensitivityMiB": scenarios,
        "processDedicatedSuspect": data["overCapacitySamples"] > 0,
        "rawPairs": 0,
        "launchAuthorized": False,
    }


if __name__ == "__main__":
    print(json.dumps(assess(read("survey-a.json"), read("evidence3.json"), read("evidence2.json")), indent=2))
