"""CPU-only audit of full-01. Admission, pilot and RAW evidence stay separate."""

import hashlib
import json
from collections import Counter

import admission as a
from replay import bounds, check, validate
from replay2 import BASE, EXTRA, number, read, singles

PRIOR = "7658ee0b2ec10b2716562b026a0531b1e829753de9a9f2a6fe4a7bbbd9ca3f4f"
BASELINE = "ed9d5f21e5b7fc0b2163347e600f711444f8c680"
ORDERS = ("ABR", "RBA")
OTHER_STOPS = {
    "preflight", "unstable", "external-load", "stop", "deadline", "system-clock", "disk", "gpu-load",
    "ac", "lock", "sampler", "sampling", "short-window", "working-budget", "local-budget",
    "shared-budget", "changed-device", "identity", "freeze", "source", "copy", "inventory",
    "link", "distinct", "pair", "mask", "execution", "provider", "model-log", "dimensions",
    "orientation", "export", "icc", "backend", "shutdown", "render_view", "export_frame",
    "open", "close", "state", "protocol", "other",
}


def sensor(point):
    check(type(point) is list and len(point) == 8, "sensor schema")
    ms, free, gpu, temp, ac, disk, exclusive, cpu = point
    number(ms, 0, 930_000, True)
    number(free, 0, 8192, True)
    number(gpu, 0, 100, True)
    number(temp, 0, 150, True)
    number(cpu, 0, 100)
    check(all(type(x) is bool for x in (ac, disk, exclusive)), "sensor flags")


def window(points):
    check(type(points) is list and 1 <= len(points) <= 181, "window")
    streak = longest = 0
    for i, point in enumerate(points):
        sensor(point)
        delta = point[0] - points[i - 1][0] if i else 0
        check(5000 <= delta <= 7000 if i else point[0] <= 7000, "cadence")
        streak = streak + 1 if a.eligible(point) else 0
        longest = max(longest, streak)
        if i < len(points) - 1:
            check(streak < 3 and point[0] < a.LIMIT_MS, "continued beyond decision")
    ready = a.stable(points)
    check(ready or points[-1][0] >= a.LIMIT_MS, "premature stop")
    free = [p[1] for p in points]
    return dict(ready=ready, count=len(points), elapsedMs=points[-1][0],
                freeMiB=bounds(free), strata=dict(Counter(map(a.band, free))),
                longest=longest, occupied=sum(not p[6] for p in points),
                busy=sum(p[2] >= 30 for p in points), cpu=sum(p[7] >= 40 for p in points),
                gaps=sum(q[0] - p[0] > 7000 for p, q in zip(points, points[1:])))


def measurements(record, raw):
    check(type(record) is dict and set(record) == {"stability", "checks", "duration", "groups"}, "run")
    number(record["duration"], 0, 900)
    check(record["duration"] < 900, "deadline")
    start, checks, groups = (record[key] for key in ("stability", "checks", "groups"))
    check(type(start) is list and len(start) == 3 and type(checks) is list
          and len(checks) == (6 if raw else 3), "preflights")
    prev = -1
    for p in start + checks:
        sensor(p)
        check(prev < p[0] <= 1000 * record["duration"] and a.eligible(p), "inadmissible")
        prev = p[0]
    check(a.stable(start), "unstable")
    check(type(groups) is list and len(groups) == (2 if raw else 1), "photo count")
    rows = []
    for group, order in zip(groups, ORDERS):
        check(type(group) is list and len(group) == 3, "partial")
        for row, arm in zip(group, order):
            check(type(row) is dict and row.get("raw") is raw and row.get("arm") == arm, "identity")
            number(row.get("preflightFree"), a.FLOOR, checks[len(rows)][1], True)
            number(row.get("elapsedSec"), 0.001, 240)
            rows.append(row)
    check(sum(r["elapsedSec"] for r in rows) <= record["duration"] + 0.003, "elapsed")
    return groups


def pilot(record):
    rows = measurements(record, False)[0]
    for row, arm in zip(rows, "ABR"):
        extra = EXTRA | {"opens", "export", "exportPeak"}
        check(extra <= row.keys(), "pilot fields")
        validate({k: v for k, v in row.items() if k not in extra}, arm)
        number(row["opens"], 1, 1, True)
        number(row["preflightFree"], a.FLOOR, 8192, True)
        number(row["free"], 1024, row["preflightFree"], True)
        number(row["elapsedSec"], 0.001, 240)
        number(row["gapMs"], 0.001, 1000)
        number(row["extCpuBusyPct"], 0, 40)
        check(row["acPower"] is True and row["extCpuBusyPct"] < 40, "pilot load")
        for key in ("exitCode", "restarts", "cacheHits", "cpuFallbacks"):
            number(row[key], 0, 0, True)
        for key in ("directmlInferences", "adapters"):
            number(row[key], 1, 1, True)
        number(row["exportPeak"], 0.01, row["peak"])
        number(row["export"], 0.01, row["exportPeak"])


def paired(batch):
    check(type(batch) is dict and BASE <= batch.keys(), "batch")
    check(batch["batchId"] == "full-01" and batch["layer"] == "fullExport"
          and batch["state"] == "passed" and batch["stage"] == "verified", "identity")
    check(batch["clean"] is True and batch["unchanged"] is True and batch["background"] is False
          and type(batch["done"]) is int, "isolation")
    summary = singles(batch, a.FLOOR, ORDERS)
    pairs = []
    for group in batch["groups"]:
        arms = {row["arm"]: row for row in group}
        bands = {key: a.band(row["preflightFree"]) for key, row in arms.items()}
        near = {key: row["free"] < 2048 for key, row in arms.items()}
        same = len(set(bands.values())) == 1
        fields = ("render", "export", "released", "inferPeak", "renderPeak", "exportPeak",
                  "peak", "shared", "free")
        diff = {f"{k}.{arm}-A": arms[arm][k] - arms["A"][k] for k in fields for arm in "BR"}
        reversal = all(diff[f"{k}.B-A"] > 512 and abs(diff[f"{k}.R-A"]) <= 128
                       for k in ("render", "export")) and abs(diff["released.B-A"]) <= 128
        pairs.append(dict(bands=bands, near=near, differences=diff, reversed=reversal,
                          signal=same and reversal and near["B"] and not near["A"] and not near["R"]))
    summary["pairs"] = pairs
    for key in pairs[0]["differences"]:
        summary["differences"][key] = bounds([p["differences"][key] for p in pairs])
    return summary


def stopped(bundle, keys):
    check(set(bundle) == keys | {"reason", "stage", "preflightFree", "minFree", "clean", "unchanged"}
          and bundle["done"] == 0 and bundle["stage"] in ("pilot", "before-input", "raw"), "partial")
    check(bundle["clean"] is True, "cleanup")
    check(bundle["unchanged"] is (True if bundle["stage"] == "raw" else None), "originals")
    pre, low, reason = bundle["preflightFree"], bundle["minFree"], bundle["reason"]
    if reason == "preflight-free":
        number(pre, 0, a.FLOOR - 1, True)
        check(low is None, "preflight")
    elif reason == "free-memory":
        number(pre, a.FLOOR, 8192, True)
        number(low, 0, 1023, True)
        check(bundle["stage"] != "before-input", "runtime")
    else:
        check(type(reason) is str and reason in OTHER_STOPS, "reason")
        if pre is not None:
            number(pre, 0, 8192, True)
        if low is not None:
            check(pre is not None and pre >= a.FLOOR and bundle["stage"] != "before-input", "launch")
            number(low, 0, pre, True)
    return dict(state="stopped", reason=reason, stage=bundle["stage"], pairs=0)


def replay(bundle, prior=None):
    prior = read("evidence2.json") if prior is None else prior
    canonical = json.dumps(prior, sort_keys=True, separators=(",", ":")).encode()
    check(hashlib.sha256(canonical).hexdigest() == PRIOR, "previous batch changed")
    keys = {"baseline", "batchId", "window", "state", "done"}
    check(type(bundle) is dict and keys <= bundle.keys() and bundle["baseline"] == BASELINE
          and bundle["batchId"] == "full-01" and type(bundle["done"]) is int, "identity")
    points = bundle["window"]
    report = window(points)
    if not report["ready"]:
        check(set(bundle) == keys and bundle["state"] == "unadmitted" and bundle["done"] == 0,
              "no launches allowed")
        return dict(admission=report, state="unadmitted", pairs=0, minFree=None)
    if bundle["state"] == "stopped":
        return dict(admission=report, **stopped(bundle, keys))
    check(set(bundle) == keys | {"pilot", "raw", "verification"} and bundle["state"] == "passed"
          and bundle["done"] == 2, "incomplete")
    pilot(bundle["pilot"])
    groups = measurements(bundle["raw"], True)
    flags = bundle["verification"]
    check(type(flags) is dict and set(flags) == {"clean", "unchanged", "distinctPhotos", "maskMatch",
          "pixelMatch", "iccMatch", "orientedDimsMatch"} and all(v is True for v in flags.values()), "flags")
    summary = paired(dict(flags, groups=groups, layer="fullExport", state="passed", stage="verified",
                          batchId="full-01", background=False, done=2))
    return dict(admission=report, state="passed", measured=summary)


if __name__ == "__main__":
    print(json.dumps(replay(read("evidence3.json")), indent=2, allow_nan=False))
