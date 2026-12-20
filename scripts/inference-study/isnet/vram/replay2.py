"""Offline verification of the second, independent VRAM study."""

import hashlib
import json
import math
from pathlib import Path
from statistics import linear_regression, median

from replay import bounds, check, unique, validate

HERE = Path(__file__).parent
PRIOR = "9b4a4ac1d772a33cb6f23cab205e7b791b6e897c811beb7c6cbec675bb49c653"
PLAN = {
    "nativeRaw": ("vram2-native-01", 4608, ("ABR", "BRA", "RAB")),
    "fullExport": ("vram2-full-01", 5100, ("ABR", "RBA")),
    "switchTrend": ("vram2-switch-01", 2500, ("A", "B")),
}
SEQUENCE = list(range(4)) * 7
BASE = {"layer", "batchId", "state", "stage", "done", "clean", "unchanged", "background"}
EXTRA = {
    "preflightFree",
    "directmlInferences",
    "raw",
    "elapsedSec",
    "extCpuBusyPct",
    "acPower",
    "adapters",
    "exitCode",
    "restarts",
    "cacheHits",
    "cpuFallbacks",
}


def number(x, low, high, integer=False):
    check(type(x) is int or (not integer and type(x) is float and math.isfinite(x)), "numeric type")
    check(low <= x <= high, "range")


def budget(row, floor, rounds):
    number(row["preflightFree"], floor, 8192, True)
    number(row["free"], 1024, row["preflightFree"], True)
    number(row["gapMs"], 0.001, 1000)
    number(row["elapsedSec"], 120 if rounds > 1 else 0.001, 240)
    number(row["extCpuBusyPct"], 0, 40)
    check(row["acPower"] is True and row["extCpuBusyPct"] < 40, "interference")
    check(row["raw"] is (rounds == 1), "input")
    for k in ("adapters", "exitCode", "restarts", "cacheHits", "cpuFallbacks", "directmlInferences"):
        expected = {"adapters": 1, "directmlInferences": rounds}.get(k, 0)
        number(row[k], expected, expected, True)


def envelope(rows):
    gap = max(r["gapMs"] for r in rows)
    return {
        "minFree": min(r["free"] for r in rows),
        "gapMs": gap,
        "warning": gap > 250,
        "shared": max(r["shared"] for r in rows),
        "working": max(r["working"] for r in rows),
    }


def singles(batch, floor, orders):
    full = batch["layer"] == "fullExport"
    flags = {"distinctPhotos", "maskMatch", "pixelMatch"}
    if full:
        flags.update(("iccMatch", "orientedDimsMatch"))
    check(set(batch) == BASE | flags | {"groups"} and all(batch[k] is True for k in flags), "outputs")
    groups = batch["groups"]
    check(type(groups) is list and len(groups) == batch["done"] == len(orders), "incomplete")
    pairs = []
    for group, order in zip(groups, orders, strict=True):
        check(type(group) is list and len(group) == 3, "incomplete pair")
        for row, arm in zip(group, order, strict=True):
            exclude = EXTRA | {"opens"} | ({"export", "exportPeak"} if full else set())
            check(type(row) is dict and exclude <= row.keys(), "fields")
            validate({k: v for k, v in row.items() if k not in exclude}, arm)
            number(row["opens"], 1, 1, True)
            budget(row, floor, 1)
            if full:
                number(row["exportPeak"], 0.01, row["peak"])
                number(row["export"], 0.01, row["exportPeak"])
        pairs.append(dict(zip(order, group, strict=True)))
    stages = ["render"] + (["export"] if full else [])
    valid = all(
        abs(p["B"]["released"] - p["A"]["released"]) <= 128
        and all(p["B"][k] - p["A"][k] > 512 and abs(p["R"][k] - p["A"][k]) <= 128 for k in stages)
        for p in pairs
    )
    fields = stages + ["inferPeak", "renderPeak", "peak", "released"] + (["exportPeak"] if full else [])
    return dict(
        criterionPass=valid,
        **envelope([row for group in groups for row in group]),
        differences={
            f"{k}.{arm}-A": bounds([p[arm][k] - p["A"][k] for p in pairs]) for k in fields for arm in "BR"
        },
    )


def trend(batch, floor):
    check(
        set(batch) == BASE | {"distinctPhotos", "maskMatch", "revisitMaskMatch", "roundsCount", "arms"},
        "trend schema",
    )
    check(batch["maskMatch"] is True and batch["revisitMaskMatch"] is True, "mask mismatch")
    n = len(SEQUENCE)
    number(batch["roundsCount"], n, n, True)
    number(batch["distinctPhotos"], 4, 4, True)
    arms = batch["arms"]
    check(batch["done"] == 1 and type(arms) is list and len(arms) == 2, "arms")
    result = {}
    passed = True
    for arm, row in zip("AB", arms, strict=True):
        check(
            type(row) is dict
            and set(row)
            == EXTRA
            | {
                "arm",
                "rounds",
                "peak",
                "shared",
                "working",
                "samples",
                "free",
                "gapMs",
                "timeoutSec",
                "embeddedNoMetadata",
            },
            "arm schema",
        )
        check(row["arm"] == arm and row["embeddedNoMetadata"] is True, "input")
        budget(row, floor, n)
        number(row["timeoutSec"], 240, 240, True)
        number(row["peak"], 0.01, 6144)
        number(row["shared"], 0, 2048)
        number(row["working"], 0.01, 6144)
        number(row["samples"], 15 * n, 10000, True)
        rounds = row["rounds"]
        check(type(rounds) is list and len(rounds) == n, "rounds")
        for point, idx in zip(rounds, SEQUENCE, strict=True):
            check(
                type(point) is dict
                and set(point) == {"photoIdx", "live", "after", "closed", "roundPeak", "roundFree"},
                "point",
            )
            number(point["photoIdx"], idx, idx, True)
            number(point["roundFree"], row["free"], 8192, True)
            number(point["roundPeak"], 0.01, row["peak"])
            for key in ("live", "after", "closed"):
                number(point[key], 0.01, point["roundPeak"])
        after = [r["after"] for r in rounds]
        closed = [r["closed"] for r in rounds]
        drift = after[-1] - after[0]
        shift = median(after[-7:]) - median(after[:7])
        span = max(after) - min(after)
        passed &= abs(drift) <= 64 and abs(shift) <= 64 and span <= 128
        result[arm] = {
            "drift": round(drift, 2),
            "shift": round(shift, 2),
            "span": round(span, 2),
            "peak": row["peak"],
            "free": row["free"],
            "peakDrift": round(rounds[-1]["roundPeak"] - rounds[0]["roundPeak"], 2),
            "afterSlope": linear_regression(range(n), after).slope,
            "closedSlope": linear_regression(range(n), closed).slope,
        }
    paired = list(zip(*(r["rounds"] for r in arms), strict=True))
    passed &= all(abs(b["after"] - a["after"]) <= 128 and b["live"] - a["after"] > 512 for a, b in paired)
    return dict(criterionPass=passed, **envelope(arms), arms=result)


def summarize(layer, batch):
    name, floor, orders = PLAN[layer]
    check(type(batch) is dict and BASE <= batch.keys(), "batch")
    check(batch["layer"] == layer and batch["batchId"] == name and type(batch["done"]) is int, "identity")
    check(
        batch["clean"] is True and batch["unchanged"] is True and batch["background"] is False, "isolation"
    )
    if batch["state"] == "stopped":
        check(set(batch) == BASE | {"reason", "minFree", "preflightFree"} and batch["done"] == 0, "stop")
        if batch["reason"] == "preflight-free":
            number(batch["preflightFree"], 0, floor - 1, True)
            check(batch["minFree"] is None and batch["stage"] == "preflight", "admission")
        else:
            check(batch["reason"] == "free-memory" and batch["stage"] == "runtime", "runtime")
            number(batch["preflightFree"], floor, 8192, True)
            number(batch["minFree"], 0, 1023, True)
        return {"stopped": batch["reason"], "pre": batch["preflightFree"], "minimum": batch["minFree"]}
    check(batch["state"] == "passed" and batch["stage"] == "verified", "unverified")
    return trend(batch, floor) if layer == "switchTrend" else singles(batch, floor, orders)


def read(name):
    return json.loads((HERE / name).read_text(encoding="utf8"), object_pairs_hook=unique)


def replay(bundle, prior):
    canonical = json.dumps(prior, sort_keys=True, separators=(",", ":")).encode()
    check(hashlib.sha256(canonical).hexdigest() == PRIOR, "previous record changed")
    check(
        set(bundle) == PLAN.keys() | {"schemaVersion", "baselineCommit", "priorSnapshotSha256"}
        and bundle["schemaVersion"] == "vram2-v1"
        and bundle["baselineCommit"] == "8a6d0c1"
        and bundle["priorSnapshotSha256"] == PRIOR,
        "bundle",
    )
    return {layer: summarize(layer, bundle[layer]) for layer in PLAN}


if __name__ == "__main__":
    print(json.dumps(replay(read("evidence2.json"), read("evidence.json")), indent=2))
