"""Recheck published aggregates only. No launch, filesystem discovery or PID data."""
from math import isfinite
from statistics import median_high

import budget26 as b
import ladder
from ladder import check


def coverage(data, count):
    pos = data["positive"]
    missing = data["before"]
    check(type(pos) is int and pos >= count * 30 and len(missing) == 2
          and all(type(x) is int and x >= 0 for x in missing), "samples")
    ticks = pos + sum(missing)
    check(type(data["checks"]) is int and ticks + 2 * count <= data["checks"] <= 2 * ticks + count, "ownership")
    for ms, n in zip(data["maxMs"], data["warn"], strict=True):
        check(type(ms) in (int, float) and 0 < ms <= 1000 and type(n) is int
              and 0 <= n <= count and (ms > 250) == (n > 0), "coverage")
    check(len(data["maxMs"]) == 3, "first/gap/tail")
    n, span = data["minWindow"]
    check(type(n) is int and 5 <= n <= pos and type(span) in (int, float)
          and 550 <= span <= 1000, "windows")


def stages(records):
    check(1 <= len(records) <= 4, "incomplete ladder prefix")
    past = []
    for i, record in enumerate(records):
        check(i < 4, "unexpected stage")
        coverage(record["profile"], 2)
        estimate = b.forecast("D26-A", "default", None, i, past)
        check(estimate["floor"] == record["floor"] and record["low"] >= 1536,
              "admission")
        observed = record["values"]
        b.audit({"limits": estimate["safety"]}, observed)
        past.append(("D26-A", "default", None, observed))
    return [p[-1] for p in past]


def drift(times):
    check(len(times) in (3, 6) and all(0 < x <= 100000 for x in times), "repeats")
    return (max(times) - min(times)) / median_high(times)


def iir(tier, data):
    from verify25 import batch_plan, baseline_expect, iir24
    plan = batch_plan(tier)
    check(data["valid"] == plan["expected_entries"] and 0 < data["elapsed"] < 900
          and data["minFree"] >= 1536, "batch")
    coverage(data["profile"], data["valid"])
    arms = set(plan["arms"])
    check(set(data["allocation"]) == set(data["normal"]) == arms
          and set(data["aa"]) == set(plan["v24_arms"]), "arms")
    for arm in arms:
        cap = (256 if arm == "18" else 4) * b.M
        check(0 < data["allocation"][arm] <= cap, "allocation")
        w, h = plan["width"], plan["height"]
        if arm in plan["v24_arms"]:
            model = iir24.tile_plan(w, h, 85, arm)
            request = model["requested_total_bytes"]
        else:
            model = baseline_expect(arm, w, h)
            request = model["request_total"]
        expected = [request] + [model[k] for k in ("upload_bytes", "readback_bytes", "submissions",
                                                   "host_unpack_calls", "external_full_frame_bytes")]
        order = data["normal"][arm]
        check([r["side"] for r in order] == ["forward", "reverse"], "direction")
        for row in order:
            check(all(x is None or (type(x) in (int, float) and isfinite(x) and x >= 0)
                      for key, x in row.items() if key != "side"), "cost")
            check([row[k] for k in ("request", "upload", "read", "submits", "unpackCalls",
                                    "external")] == expected, "transfer")
            check(type(row["actual"]) is int and request <= row["actual"] <= data["allocation"][arm]
                  and (arm == "18" or request <= 3932160), "single pass")
            check(6000 <= row["ready"] <= 8000 and 1450 <= row["drainedWait"] <= 3000
                  and row["xToWait"] >= 0 and type(row["process"]) is int
                  and abs(row["summary"] - row["process"]) <= 1
                  and row["gToDrained"] > 0 and row["process"] <= 100000
                  and sum(row[k] for k in ("ready", "drainedWait", "gToDrained", "xToWait"))
                  <= row["process"] + 1, "clock")
            check(row["fenceWait"] <= row["submitThroughWait"] + .001, "nested")
            if arm in plan["v24_arms"]:
                check(row["phaseA"] > 0 and row["phaseA"] + row["phaseB"]
                      <= row["stream"] + .001 and row["stream"] + row["drain"]
                      <= row["gToDrained"] and row["phaseB"] > 0, "stream")
            else:
                check(row["drain"] is row["phaseB"] is row["phaseA"] is None
                      and (row["stream"] is None) == (arm == "18"), "unmeasured")
    scores = {}
    for arm in plan["v24_arms"]:
        aa = data["aa"][arm]
        x, y = aa["blocks"]
        check(len(x) == len(y) == 3 and
              aa["warning"] is (max(drift(x), drift(y), drift(x + y)) > .05), "A/A")
        for ref in sorted(arms.intersection({"18", "20"})):
            pairs = list(zip(data["normal"][arm], data["normal"][ref], strict=True))
            ratios = [c["process"] / r["process"] for c, r in pairs]
            scores[arm + "-" + ref] = dict(ratio=ratios, both5=all(
                20 * c["process"] <= 19 * r["process"] for c, r in pairs))
    check(scores == data["whole"], "5%")
    return scores


def exclusion(stop):
    check(stop["tier"] == 4 and stop["valid"] == 0 and stop["hosts"] == 2
          and stop["clean"] is True and stop["unknown"] is False, "stopped batch")
    check(stop["arm"] == "18" and stop["mode"] == "reset-y"
          and stop["reason"] == "jitter", "exclusion")
    bounds = stop["regular"] + stop["interimRange"] + stop["final"]
    check(len(stop["regular"]) == 4 and stop["interimCount"] == 40
          and len(stop["final"]) == len(stop["interimRange"]) == 2
          and all(type(v) is int and 4096 <= v <= 8192 for v in bounds), "start gate")
    check(stop["interimRange"] == sorted(stop["interimRange"])
          and max(stop["regular"]) - min(stop["regular"]) <= 256, "regular gate")
    values = bounds[:-2] + [min(stop["final"])]
    check(max(values) - min(values) == stop["spread"] > 256, "spread")
    coverage(stop["prefix"], 2)


def replay(data):
    import results25
    check(data["schema"] == 26 and data["controls"] == 2 and data["boot"] == 3, "controls")
    coverage(data["startup"], 3)
    past = stages(data["default"])
    check(data["targetFloor"] == results25.target_floor(past), "floor")
    check(len(past) == 3 and set(data["modes"]) == set(b.MODES)
          and all("pair" in run for run in data["modes"].values()), "scope")
    check("quiet" in data, "missing exclusion")
    q = data["quiet"]
    floor, _ = b.base.predict(past, len(past))
    check(q["floor"] == floor and q["valid"] == q["hosts"] == 0
          and 0 < q["windows"] == q["count"] - 24 == q["freeOnly"]
          and 180 < q["seconds"] < 182 and q["free"][1] - q["free"][0] <= 128
          and 0 <= q["free"][0] <= q["free"][1] < floor,
          "quiet exclusion")
    check("screen" in data, "missing screen")
    screen = data["screen"]
    check(screen["required"] == data["targetFloor"] and screen["state"] == "unadmitted"
          and 0 <= screen["freeMiB"][0] <= screen["freeMiB"][1] <= screen["freeMiB"][2] <= 8192
          and 600000 <= screen["elapsedMs"] < 607000
          and screen["elapsedMs"] <= 7000 * screen["count"] and 86 <= screen["count"] <= 121
          and screen["count"] == screen["below"] and screen["freeMiB"][-1] < screen["required"]
          and screen["longest"] == screen["eligible"] == screen["locked"] == screen["occupied"] == 0, "screen")
    results = {}
    for mode, run in data["modes"].items():
        check(mode in b.MODES and run["quality"]["words"] == [72000000] * 2, "FP32")
        coverage(run["quality"]["profile"], 3)
        rows = run["pair"]["rows"]
        coverage(run["pair"]["profile"], 6)
        for r in rows:
            check(r["mode"] == mode and r["fences"] > 0 and
                  (r["trim"] > 0) == (r["arm"] == "T"), "lifetime")
            submits = dict(default=14, budget=35, sync=110)
            check(r["frame"][1:] == [submits[mode], 6], "submissions")
            times = r["endUs"]
            check(len(times) == 5 and times == sorted(times) and times[0] >= r["exportUs"]
                  and abs(times[-1] - r["totalUs"]) <= 1000, "drain")
            check(len(r["loans"]) == 2 and len(r["maxima"]) == 4, "observer")
            check([v[0] for v in r["maxima"]] == [r[k] for k in
                  ("request", "capacity", "registered", "heap")], "physical peaks")
            if r["arm"] != "E":
                check(r["maxima"][0][1] == [2, 5], "ties")
            for loan in r["loans"]:
                check(loan["lastRead"] < loan["release"] and loan["queued"] in (0, 1)
                      and loan["reused"] is (r["arm"] == "E"), "loans")
                if loan["reused"]:
                    check(loan["release"] < loan["nextAlloc"]
                          and loan["queued"] == int(mode == "default"), "order")
        results[mode] = b.paired(rows)
    check(data["iirBoot"] == 2, "qualification")
    coverage(data["iirStartup"], 2)
    check(len(data["tiers"]) == 4, "complete tiers")
    exclusion(data["stop"])
    return results, [iir(i, record) for i, record in enumerate(data["tiers"])]


if __name__ == "__main__":
    measurements = ladder.read(ladder.HERE / "results26.json")
    paired, scores = replay(measurements)
    for mode, arms in paired.items():
        print(mode, arms)
    for i, score in enumerate(scores):
        print("IIR", i, score)
        for name, aa in measurements["tiers"][i]["aa"].items():
            x, y = aa["blocks"]
            for label, block in zip(("first", "last", "combined"), (x, y, x + y), strict=True):
                print("A/A", i, name, label, dict(upperMedianMs=median_high(block),
                      rangeMs=max(block) - min(block), fraction=drift(block), warn=drift(block) > .05))
    print("IIR stop", measurements["stop"]["reason"], "valid", measurements["stop"]["valid"])
    print("quiet", measurements["quiet"], "screen", measurements.get("screen"))
