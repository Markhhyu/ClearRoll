"""Recompute paired effects from aggregate process counters. No GPU or input files."""

import json
import math
from pathlib import Path
from statistics import median

ORDERS = {"practice": ["ABR"], "embedded": ["ABR", "BRA", "RAB"], "embeddedIdle": ["AI"]}
LOCAL = {"open", "mask", "beforeView", "render", "released", "closed", "inferPeak", "renderPeak"}
FIELDS = LOCAL | {"arm", "peak", "shared", "working", "free", "samples", "gapMs"}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def unique(items):
    obj = dict(items)
    check(len(obj) == len(items), "duplicate field")
    return obj


def validate(row, arm):
    check(type(row) is dict and row.get("arm") == arm, "order")
    check(set(row) == FIELDS | ({"idleSeconds"} if arm == "I" else set()), "row schema")
    for key, value in row.items():
        if key != "arm":
            check(type(value) in (float, int) and math.isfinite(value) and value >= 0, "number")
    check(type(row["samples"]) is int and row["samples"] >= 30 and row["gapMs"] > 0, "sampling")
    check(type(row["free"]) is int and 1024 <= row["free"] <= 8192, "device")
    check(0 < row["working"] <= 6144 and row["shared"] <= 2048, "host budget")
    check(0 < min(row[k] for k in LOCAL) and max(row[k] for k in LOCAL) <= row["peak"] <= 6144, "peak")
    check(row["inferPeak"] >= row["mask"] and row["renderPeak"] >= row["render"], "window")
    if arm == "I":
        check(0 < row["idleSeconds"] <= 131, "idle time")


def bounds(values):
    return [round(x, 2) for x in (min(values), median(values), max(values))]


def replay(layer, result):
    keys = {"layer", "state", "stage", "done", "background", "clean", "groups"}
    if layer != "practice":
        keys.add("unchanged")
        check(result.get("unchanged") is True, "originals")
    check(set(result) == keys and result["layer"] == layer, "layer schema")
    check(result["state"] == "passed" and result["stage"] == "verified", "incomplete")
    check(result["clean"] is True and type(result["background"]) is bool, "environment")
    orders, groups = ORDERS[layer], result["groups"]
    check(type(groups) is list and type(result["done"]) is int, "counts")
    check(len(orders) == result["done"] == len(groups), "partial group")
    pairs = []
    for order, rows in zip(orders, groups, strict=True):
        check(type(rows) is list and len(rows) == len(order), "missing arm")
        for arm, row in zip(order, rows, strict=True):
            validate(row, arm)
        pairs.append(dict(zip(order, rows, strict=True)))
    all_rows = [r for group in groups for r in group]
    report = {
        "minFree": min(r["free"] for r in all_rows),
        "maxGapMs": max(r["gapMs"] for r in all_rows),
        "maxShared": max(r["shared"] for r in all_rows),
        "maxWorking": max(r["working"] for r in all_rows),
    }
    if layer == "embeddedIdle":
        a, idle = pairs[0]["A"], pairs[0]["I"]
        report["seconds"] = idle["idleSeconds"]
        report["lateEnough"] = idle["idleSeconds"] >= 119
        report["fall"] = round(idle["mask"] - idle["beforeView"], 2)
        report["afterMinusDefault"] = round(idle["beforeView"] - a["beforeView"], 2)
        return report
    for key in ("mask", "beforeView", "render", "released", "closed", "inferPeak", "renderPeak", "peak"):
        for arm in "BR":
            report[f"{key}.{arm}-A"] = bounds([p[arm][key] - p["A"][key] for p in pairs])
    report["earlyDrop"] = bounds([p["R"]["mask"] - p["R"]["beforeView"] for p in pairs])
    report["lateDrop"] = bounds([p["B"]["render"] - p["B"]["released"] for p in pairs])
    report["reversible"] = all(
        p["B"]["render"] - p["A"]["render"] > 512
        and abs(p["R"]["render"] - p["A"]["render"]) <= 128
        and abs(p["B"]["released"] - p["A"]["released"]) <= 128
        for p in pairs
    )
    return report


def load():
    return json.loads(
        Path(__file__).with_name("evidence.json").read_text(encoding="utf8"), object_pairs_hook=unique
    )


def cycle_summary(batch):
    check(
        set(batch) == {"layer", "state", "stage", "done", "background", "clean", "unchanged", "groups"},
        "cycle fields",
    )
    check(
        batch["layer"] == "loops" and batch["state"] == "passed" and batch["stage"] == "verified", "cycles"
    )
    check(
        batch["clean"] is True and batch["unchanged"] is True and type(batch["background"]) is bool,
        "cycle cleanup",
    )
    check(type(batch["done"]) is int and batch["done"] == 1 and len(batch["groups"]) == 1, "cycle groups")
    pair = batch["groups"][0]
    check(type(pair) is list and len(pair) == 2, "cycle pair")
    a, b = pair
    for arm, entry in (("A", a), ("B", b)):
        check(set(entry) == {"arm", "peak", "free", "rounds"} and entry["arm"] == arm, "cycle arm")
        check(type(entry["free"]) is int and type(entry["peak"]) in (int, float), "cycle counters")
        check(1024 <= entry["free"] <= 8192 and 0 < entry["peak"] <= 6144, "cycle budget")
        check(type(entry["rounds"]) is list and len(entry["rounds"]) == 4, "rounds")
        for points in entry["rounds"]:
            check(type(points) is list and len(points) == 2, "point pair")
            for reading in points:
                check(type(reading) in (int, float) and 0 < reading <= entry["peak"], "point")
    return {
        "afterMinusDefault": bounds([y[1] - x[1] for x, y in zip(a["rounds"], b["rounds"], strict=True)]),
        "drops": bounds([live - after for live, after in b["rounds"]]),
        "drift": [
            round(last - first, 2) for first, last in zip(b["rounds"][0], b["rounds"][-1], strict=True)
        ],
        "afterWithin64": abs(b["rounds"][-1][1] - b["rounds"][0][1]) <= 64,
    }


def verify(data):
    check(set(data) == set(ORDERS) | {"primary", "full", "loops"}, "layers")
    check(data["full"] == "not-run", "full layer")
    stop = data["primary"]
    check(
        stop
        == {
            "layer": "primary",
            "stage": "paired verification",
            "state": "stopped",
            "done": 0,
            "background": True,
            "clean": True,
            "unchanged": True,
            "error": "RuntimeError",
            "reason": "free-memory",
        }
        and type(stop["done"]) is int
        and all(stop[k] is True for k in ("background", "clean", "unchanged")),
        "keep the excluded native RAW batch",
    )
    return {k: replay(k, data[k]) for k in ORDERS} | {"loops": cycle_summary(data["loops"])}


if __name__ == "__main__":
    print(json.dumps(verify(load()), indent=2))
