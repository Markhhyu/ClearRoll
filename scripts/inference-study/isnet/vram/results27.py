"""Replay public aggregate bounds only. No capture or authority to launch."""
from math import prod
from pathlib import Path

import budget25
import cost27
import ladder
import paths27 as p
import results25
import stress27


def physical(row):
    drops = ("drop", "maskDrop", "renderDrop", "exportDrop")
    peaks = ("inferPeak", "renderPeak", "exportPeak")
    ladder.check(all(type(row[k]) is int and row[k] >= 0 and row[k] % p.M == 0 for k in drops)
                 and row["drop"] >= max(row[k] for k in drops[1:])
                 and row["peak"] >= max(row[k] for k in peaks)
                 and min(row[k] for k in (*peaks, "heapPeak")) > 0, "physical bounds")


def standard(rows):
    ladder.check(0 <= len(rows) <= 4, "formal order")
    history = []
    for i, row in enumerate(rows):
        floor, limits = budget25.predict(history, i)
        ladder.check(row["floor"] == floor and row["dims"] == list(budget25.SIZES[i])
                     and row["order"] == budget25.ORDER[i] and row["low"] >= 1536, "formal")
        ladder.check(not p.misses(row["values"], limits), "formal miss")
        physical(row["values"])
        history.append(row["values"])
    return history


def branch(path, rows, formal):
    history = []
    misses = []
    for i, row in enumerate(rows):
        dims = p.GRIDS[path][i]
        n = row["prior"]
        ladder.check(type(n) is int and 1 <= n <= len(formal), "formal prefix")
        pressure = [(prod(budget25.SIZES[j]), max(v["peak"], v["drop"]))
                    for j, v in enumerate(formal[:n])]
        identity = ("observer-B27", "default", "default")
        estimate = p.forecast(path, history, identity, pressure)
        ladder.check(row["dims"] == list(dims) and row["floor"] == estimate["floor"]
                     and row["low"] >= 1536, "diagnostic")
        vectors = row["values"]
        obs = p.envelope(vectors)
        for k, delta in (("heapPeak", 64), ("peak", 128)):
            ladder.check(abs(vectors[0][k] - vectors[1][k]) <= delta * p.M, "replicate")
        ladder.check(not p.misses(obs, estimate["safety"]), "safety")
        ladder.check(row["channels"] == [[path] * 3] * 2, "observed kernels")
        actual = p.key(*identity, row["channels"])
        if i >= 2:
            errors = p.misses(obs, estimate["candidate"])
            ladder.check(row["misses"] == errors, "holdout")
            misses.append(errors)
        else:
            ladder.check(row["misses"] is None, "training")
        history.append((actual, dims, vectors))
    return dict(calibration=min(len(rows), 2), holdouts=len(misses), misses=misses)


def prefix(record):
    """Only the completed prefix. It cannot certify the stopped experiment."""
    ladder.check(record["hosts"] == 15 and record["valid"] == record["pairs"] == 0
                 and record["planCount"] == 34 and record["regularSpreadMiB"] == 327
                 and record["regularSpreadMiB"] > 256, "stop")
    seen = cost27.workload(4)
    ladder.check(set(record["physicalMax"]) == {a["arm"] for a in seen["arms"]}, "arms")
    controls = [(item, mode) for item in seen["arms"] for mode in ("exact", "reset-x", "reset-y")]
    for (plan, mode), obs in zip(controls, record["qualification"], strict=True):
        arm = plan["arm"]
        allocation = record["physicalMax"][arm]
        ladder.check(plan["requested"] <= allocation <= (256 if arm == "18" else 4) * p.M,
                     "allocation")
        ladder.check((obs["mode"], obs["arm"], obs["words"]) == (mode, arm, 3*1021*1031)
                     and type(obs["changed"]) is int and 0 <= obs["changed"] <= obs["words"]
                     and (obs["changed"] == 0) == (mode == "exact"), "control")
        for i, axis in enumerate("xy"):
            row = obs[axis]
            n = seen["dims"][i]
            ladder.check(row["seams"] == (n - 1) // plan["tile"][i]
                         and row["tail"] == plan["last"][i]
                         and row["tailWords"] == 3 * row["tail"] * seen["dims"][1-i]
                         and 0 <= row["tailChanged"] <= row["tailWords"], "boundary")
            count, words, tail = obs["changed"], obs["words"], row["tailWords"]
            ladder.number(row["tailChanged"], max(0, tail + count - words), min(count, tail), True)
            ladder.number(row["minChangedSides"], 0, min(count, 2 * (words // n)), True)
            if mode == "reset-" + axis:
                ladder.check(row["minChangedSides"] > 0 and row["tailChanged"] > 0,
                             "disconnected control")
    return len(controls)


def replay(doc):
    ladder.check(doc["baseline"] == "e1b521c" and set(doc["diagnostic"]) == set(p.GRIDS), "family")
    ladder.check(len(doc["formal"]) == 2 and set(doc["counterexamples"]) == set(p.GRIDS),
                 "complete evidence")
    formal = standard(doc["formal"])
    print(prefix(doc["iir"]), "qualification entries, zero valid pairs")
    partial = doc["stop"]
    i = len(formal)
    floor, limits = budget25.predict(formal, i)
    arm = partial["values"]
    ladder.check(set(arm) == {"heapPeak", "peak", "drop", "inferPeak", "renderPeak",
                              "exportPeak", "maskDrop", "renderDrop", "exportDrop"}
                 and all(type(v) is int and 0 <= v <= limits[k] for k, v in arm.items())
                 and partial["dims"] == list(budget25.SIZES[i])
                 and partial["floor"] == floor > partial["blockedFree"] >= 1536
                 and partial["hosts"] == 1 and partial["valid"] == 0, "formal exclusion")
    ladder.number(partial["low"], 1536, 8192, True)
    physical(arm)

    def extra(dims):
        high = max(arm["peak"], arm["drop"])
        return 1792 + budget25.up(high * prod(dims), prod(partial["dims"]) * p.M)

    required = results25.target_floor(formal + [arm])
    ladder.check(required >= results25.target_floor(formal), "partial cannot reduce floor")
    probes = {}
    for name in ("iir", "fir"):
        row = doc["counterexamples"][name]
        actual = row["observed"]
        dims = p.GRIDS[name][0]
        pressure = [(prod(budget25.SIZES[j]), max(v["peak"], v["drop"]))
                    for j, v in enumerate(formal)]
        estimate = p.forecast(name, [], ("observer-B27", "default", "default"), pressure)
        delta = p.misses(actual, estimate["safety"])
        ladder.check(row["dims"] == list(dims) and row["floor"] == estimate["floor"]
                     and row["valid"] == row["training"] == 0 and row["hosts"] == 1
                     and row["channels"] == [[name] * 3] * 2 and row["low"] >= 1536
                     and delta and delta == row["misses"] and not doc["diagnostic"][name],
                     "uncalibrated failure")
        physical(actual)
        probes[name] = estimate, actual
        if name == "fir":
            stress = stress27.floor_for(estimate, *probes["iir"])
            ladder.check(row["floor"] >= max(stress, extra(dims)), "FIR admission pressure")
            print("FIR pressure", stress, extra(dims))
        print(name, "underpredictions in bytes", delta)
    estimate, actual = probes["fir"]
    early = doc["early"]
    obs = early["values"]
    ladder.check(early["dims"] == estimate["dims"] and early["floor"] == estimate["floor"]
                 and early["floor"] >= stress27.floor_for(estimate, estimate, actual)
                 and early["floor"] >= stress27.floor_for(estimate, *probes["iir"])
                 and early["arm"] == "B" and early["hosts"] == 1 and early["valid"] == 0
                 and early["comparison"] is None and early["dispatchObserved"] is False
                 and early["low"] >= 1536 and set(obs) == set(arm)
                 and all(type(value) is int and value >= 0 for value in obs.values()),
                 "early quality exclusion")
    physical(obs)
    delta = {k: v - estimate["safety"][k] for k, v in obs.items() if v > estimate["safety"][k]}
    ladder.check(delta and delta == early["misses"], "early miss")
    ladder.check(len(early["cooldowns"]) == 2 and min(early["cooldowns"]) >= 61
                 and sum(early["cooldowns"]) + sum(r["seconds"] for r in early["excluded"])
                 < early["span"] <= 2400
                 and len(early["excluded"]) == 2, "retry")
    for exclusion in early["excluded"]:
        low, high = exclusion["free"]
        ladder.number(low, 1536, early["floor"] - 1, True)
        ladder.number(high, low, 8192, True)
        blocked = exclusion["blocked"]
        ladder.check(set(blocked) == {"free", "gpu", "cpu", "spread"}
                     and (not blocked["spread"] or high - low > 128), "window spread")
        for count in blocked.values():
            ladder.number(count, 0, exclusion["windows"], True)
        ladder.check(exclusion["stage"] == "quiet" and exclusion["floor"] == early["floor"]
                     and exclusion["count"] - 24 == exclusion["windows"] > 0
                     and exclusion["blocked"]["free"] == exclusion["windows"]
                     and 180 <= exclusion["seconds"] <= 182, "quiet")
    print("B stopped before E", delta)
    ladder.check(required >= max(5630, 5709) and doc["target"]["required"] == required, "floor")
    target = doc["target"]
    ladder.check(target["hosts"] == 0 and 0 < target["best"] < required and
                 target["shortfall"] == required - target["best"], "preselection")
    n, elapsed, first = target["count"], target["elapsedMs"], target["firstMs"]
    lo, hi = target["gapMs"]
    ladder.number(n, 2, 125, True)
    ladder.number(first, 0, 7000, True)
    ladder.number(elapsed, 600000, 606999, True)
    ladder.number(lo, 5000, 7000, True)
    ladder.number(hi, lo, 7000, True)
    ladder.check(lo * (n-1) <= elapsed - first <= hi * (n-1) and elapsed - hi < 600000
                 and target["state"] == "unadmitted" and target["below"] == n
                 and target["reaches"] == [0, 0, 0] and target["best"] < 5630
                 and target["rawAccess"] is False and target["completed"] == len(formal)
                 and target["excludedDGuard"] == extra(budget25.SIZES[4])
                 and target["baseFloor"] == results25.target_floor(formal)
                 and all(type(target[k]) is int and target[k] == 0 for k in
                         ("eligible", "longest", "occupied", "unlocked", "hosts", "done")),
                 "incomplete preselection")
    low, median, best = target["freeMiB"]
    ladder.check(0 < low <= median <= best == target["best"], "range")
    for name in p.GRIDS:
        print(name, branch(name, doc["diagnostic"][name], formal))
    for i in (4, 3):
        print("model only", cost27.workload(i))
    print(len(formal), "standard groups. Target deficit MiB", target["shortfall"])


if __name__ == "__main__":
    replay(ladder.read(Path(__file__).with_name("results27.json")))
