"""Replay only the synthetic lifetime comparisons, without access to a host."""
from math import prod

import budget25
import instant25
import ladder as L
import lifetime25
import phase
import results24
import results25
from ladder import check

DIMS = budget25.SIZES[0]
P = 12 * prod(DIMS)
M = budget25.M
MODES = {
    "default": {},
    "budget": {"SPEKTRAFILM_VULKAN_BATCH_BUDGET_PX": "24000000"},
    "sync": {"SPEKTRAFILM_VULKAN_SYNC_DISPATCH": "1"},
}


def measured(group, quality):
    order = "BET" if quality else "BETTEB"
    floor = group["floor"]
    check(group["order"] == order and group["hosts"] == len(order)
          and group["match"] is group["passed"] is True and 0 < group["elapsed"] < 900
          and floor >= budget25.predict([], 0)[0], "complete")
    results24.prefix(group["scan"], floor)
    counts = set()
    rows = []
    for tag, record, sample, meter, instant in zip(order, group["records"], group["samples"],
                                                   group["meters"], group["instant"], strict=True):
        check(record["dispatch"] == MODES[group["execution"]], "mode")
        first, points, span, peak = record["ready"]
        check(0 < first <= 1000 and points >= 5 and 550 <= span <= 1000 and peak > 0, "registration")
        results25.arm(sample, meter, instant, floor)
        status(meter, sample["row"], record["ready"])
        phase.validate(sample, "D" if quality else "T", DIMS, floor)
        if quality:
            check(record["linear"] is record["uncached"] is True and record["exrMs"] > 0, "EXR")
            continue
        graph = record["nodes"]
        counts.add(tuple(graph["frame"][0][2:]))
        report = lifetime25.analyze(graph, DIMS, sample["trace"], tag)
        check(report == record["audit"], "events")
        if tag == "T":
            (blocks, capacity, allocation), = record["trim"]
            check(blocks >= report["trimmed"] and
                  allocation >= capacity >= report["trimmed"] * P, "trim")
        else:
            check(record["trim"] == [], "trim")
        r = sample["row"]
        rows.append([*(max(e["peaks"][i] for e in sample["trace"]) for i in (1, 2, 3)),
                     round(r["heapPeak"] * M), round(r["peak"] * M), r["free"],
                     r["rpcMs"]["export_frame"], r["elapsedSec"],
                     r["preflightFree"] - r["free"], r["shared"], r["working"],
                     meter["times"][0]["shutdownMs"]])
    if quality:
        check(len(group["fp32"]) == 2 and all(
            q["count"] == P // 4 and q["maximum"] == q["outliers"] == 0 and
            all(q[key] is True for key in ("finite", "linear", "uncached", "sameRecipe",
                                           "isolated", "orientation", "icc"))
            for q in group["fp32"]), "words")
    else:
        check(len(counts) == 1, "submission")
    return rows


def compare(rows):
    result = {}
    for tag, a, b in (("E", 1, 4), ("T", 2, 3)):
        pairs = [(rows[0], rows[a]), (rows[-1], rows[b])]
        savings = [[x - y for x, y in zip(base[:5], change[:5], strict=True)]
                   for base, change in pairs]
        reserve = [change[5] - base[5] for base, change in pairs]
        ratio = max(y[6] for _, y in pairs) / max(x[6] for x, _ in pairs)
        result[tag] = dict(savingsBytes=savings, freeGainMiB=reserve, slowestExportRatio=ratio,
                           processDeltaSec=[round(y[7] - x[7], 3) for x, y in pairs],
                           cardDropSavedMiB=[x[8] - y[8] for x, y in pairs],
                           wholePlane=all(min(row[3:]) >= P for row in savings),
                           reserveUp=min(reserve) > 0, exportOK=ratio <= 1.05)
    return result


def replay(data):
    check(data, "no trials")
    result = {}
    for mode, trials in data.items():
        check(mode in MODES and set(trials) in ({"quality"}, {"quality", "life"}), "mode")
        for key, trial in trials.items():
            check(trial["execution"] == mode, "identity")
            rows = measured(trial, key == "quality")
            if rows:
                result[mode] = compare(rows)
    return result


def status(meter, row, ready):
    st = meter["status"]
    check(st["pre"] == row["preflightFree"] and st["registration"] == ready and
          st["fault"] is st["sampleFailure"] is None and st["secondary"] == [] and
          st["quarantine"] is False and st["exit"] == 0 and
          all(st[k] is True for k in ("exited", "joined", "closed", "adapter", "stopped")), "drain")
    check(1536 <= st["low"] <= min(st["pre"], st["reserve"]) and
          ready[0] == meter["firstMs"] <= st["cutoffMs"], "sampling")
    previous = 0
    for when, present in st["missing"]:
        check(previous < when < ready[0] and type(present) is bool, "pre-first")
        previous = when
    check(len(st["missing"]) <= meter["ticks"] - row["samples"], "pre-first coverage")


def registration_stop(trial):
    """Replay the measured prefix, without manufacturing a successful comparison."""
    mode = trial["execution"]
    floor = trial["floor"]
    check(floor == 4776 and trial["order"] == "BET" and trial["match"] is False and
          trial["reason"] == "registration" and trial["exit"] == 1 and
          trial["valid"] == 0 and 1 <= trial["hosts"] <= 3 and
          len(trial["samples"]) + 1 == trial["hosts"], "excluded")
    results24.prefix(trial["scan"], floor)
    for i, (info, meter, point, _) in enumerate(zip(
            trial["records"], trial["meters"], trial["instant"], range(trial["hosts"]), strict=True)):
        check(info["dispatch"] == MODES[mode], "mode")
        start, = meter["startup"]
        check(0 < start["constructorMs"] <= start["helloMs"] < 240000, "startup")
        if i < len(trial["samples"]):
            sample = trial["samples"][i]
            results25.arm(sample, meter, point, floor)
            phase.validate(sample, "D", DIMS, floor)
            status(meter, sample["row"], info["ready"])
            check(info["linear"] is info["uncached"] is True and info["exrMs"] > 0, "prefix")
            continue
        locked = meter["locked"]
        results25.checks.locked(locked, floor)
        results25.instant_time(locked, point)
        low = min(locked["regular"][-1][1], point["smi"], point["nvml"])
        instant25.validate(locked, point, low, floor)
        check("ready" not in info and "firstMs" not in meter, "failed registration")
        if mode == "default":
            check("status" not in meter and trial["registration"] is None, "unknown window")
            continue
        st = meter["status"]
        check(st["registration"] == trial["registration"] and
              trial["failure"] == dict(kind="RuntimeError", registration=True, secondary=[]) and
              st["fault"] == "RuntimeError" and st["sampleFailure"] is None and
              st["secondary"] == [] and st["quarantine"] is False and st["exit"] == 1 and
              all(st[k] is True for k in ("exited", "joined", "closed", "adapter", "stopped")) and
              st["pre"] == low and 1536 <= st["low"] <= min(low, st["reserve"]), "recovery")
        f, n, span, peak = st["registration"]
        check(0 <= n and 0 <= span <= 1000 and 0 <= peak and
              start["helloMs"] <= st["cutoffMs"] and
              (f is None or 0 < f <= st["cutoffMs"]) and
              (f is None or f > 1000 or n < 5 or span < 550 or peak == 0), "rejection")
        last = 0
        for when, present in st["missing"]:
            check(last < when and (f is None or when < f) and type(present) is bool, "missing")
            last = when


def sealed(packet):
    check(set(packet) == set(MODES), "mode coverage")
    result = {}
    for mode, trials in packet.items():
        check(set(trials) == {"quality", "life"}, "stages")
        for stage in ("quality", "life"):
            trial = trials[stage]
            if stage == "life" and not trials["quality"]["passed"]:
                check(trial is None, "blocked")
                continue
            check(trial["execution"] == mode and trial["released"] is True, "identity")
            if trial["passed"] is True:
                check(trial["exit"] == 0, "exit")
                rows = measured(trial, stage == "quality")
                if rows:
                    result[mode] = dict(pairs=compare(rows), observations=rows)
            else:
                if stage == "quality" and trial["reason"] == "registration":
                    registration_stop(trial)
                check(trial["passed"] is False and trial["exit"] != 0 and trial["valid"] == 0
                      and trial["reason"] and 0 <= trial["hosts"] <= (3 if stage == "quality" else 6),
                      "failure")
    sync = packet["sync"]["quality"]
    check(sync["passed"] is False and sync["reason"] == "registration" and
          sync["hosts"] == 3 and sync["registration"][0] > 1000, "sync")
    fp, = sync["fp32"]
    check(fp["count"] == P // 4 and fp["maximum"] == fp["outliers"] == 0 and
          all(fp[k] is True for k in ("finite", "linear", "uncached", "sameRecipe",
                                      "isolated", "orientation", "icc")), "excluded FP32")
    fixed = packet["budget"]["quality"]
    check(fixed["reason"] == "registration" and fixed["hosts"] == 2 and
          fixed["registration"][0] > 1000 and fixed["passed"] is False, "fixed budget")
    first = packet["default"]["quality"]
    check(first["reason"] == "registration" and first["hosts"] == 1 and
          first["registration"] is None and first["prior"] ==
          dict(reason="module-identity", hosts=0, exit=1), "sealed default")
    return result


def excluded(packet):
    check(not sealed(packet), "unexpected promotion")
    prefix = {}
    for mode, trials in packet.items():
        q = trials["quality"]
        prefix[mode] = dict(first=None if mode == "default" else q["registration"][0],
                            valid=0, completed=[])
        for s, m in zip(q["samples"], q["meters"][:-1], strict=True):
            r = s["row"]
            prefix[mode]["completed"].append(
                [r["heapPeak"], r["peak"], r["preflightFree"] - r["free"],
                 r["free"], r["shared"], r["working"], r["rpcMs"]["export_frame"],
                 m["times"][0]["shutdownMs"], r["elapsedSec"]])
    return prefix


if __name__ == "__main__":
    print("Excluded prefixes only", excluded(L.read(L.HERE / "life25.json")))
