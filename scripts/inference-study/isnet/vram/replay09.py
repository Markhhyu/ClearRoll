"""Recompute only complete, protected DIR-09 synthetic groups."""
from fractions import Fraction
from statistics import median

import ladder as L
import meter07
import phase
import quiet_cont1
import replay07
import replay_dir06 as old
import replay_host_cont1 as prior
import test_dir09_oracle as rule
from ladder import number, check

ORDERS = dict(rule.ORDERS, float="DC")
WINDOWS = ("registration", *meter07.STAGES)


def previous():
    data = L.read(L.HERE/"host_cont1.json")
    report = prior.replay(data)
    for name, dims in (("C1-dt12b", rule.SMALL), ("C1-dt24", rule.LARGE)):
        check(report[name]["attribution"], "old control")
        for x in data[name]["entries"]:
            if x["variant"] == "T":
                rule.frame(x["nodes"], dims, False, "default",
                           [r["peaks"][1] for r in x["sample"]["trace"]])
    return report["C1-ready4b"]["demand"], report["C1-dt12b"]["demand"]


def trace(detail, ticks, enabled, d, calls, row):
    expected = {"cycles", "missing"} | ({"ticks", "export", "ends"} if enabled else set())
    cycles = detail["cycles"]
    check(set(detail) == expected and len(cycles) == ticks, "cycles")
    for t in cycles:
        number(t, 79000000, 240000000000, True)
    check(sum(cycles) <= row["elapsedSec"]*1e9
          and all(abs(a-b) <= .000051 for a,b in zip(d["costs"]["cycle"],
              (min(cycles)/1e6, median(cycles)/1e6, max(cycles)/1e6)))
          and abs(max(cycles)-d["slowest"][0]*1e6) <= 1, "cycle clocks")
    missing = detail["missing"]
    for index in missing:
        number(index, 0, ticks-1, True)
    check(sorted(set(missing)) == missing and ticks-len(missing) == row["samples"], "missing")
    gap = largest = 0
    for i,c in enumerate(cycles):
        gap += c
        if i not in missing:
            if i > len(missing) or any(j not in missing for j in range(i)):
                largest = max(gap, largest)
            gap = 0
    check(abs(largest-row["gapMs"]*1e6) <= ticks, "gap clock")
    if not enabled:
        return
    start, end = detail["export"]
    number(start, 0, 900000000000, True)
    number(end, start+1, 900000000000, True)
    check(0 <= end-start-row["rpcMs"]["export_frame"]*1e6+2 <= 5000000, "rpc")
    check(len(detail["ticks"]) == len(detail["ends"]) == ticks, "missing stamp")
    check(len(detail["ticks"][0]) == 10 and
          calls == ticks+1+sum(len(s)==10 for s in detail["ticks"]), "calls")
    wall = cpu = 0
    for i, (stamps, finish) in enumerate(zip(detail["ticks"], detail["ends"])):
        check(len(stamps) in (8, 10), "parts")
        for t, c in stamps:
            number(t, wall, 900000000000, True)
            number(c, cpu, 240000000000, True)
            wall, cpu = t, c
        number(finish, wall, 900000000000, True)
        check(stamps[1][0]-stamps[0][0] >= 79000000 and
              finish-stamps[0][0] <= cycles[i]+2 and
              (not i or abs(finish-detail["ends"][i-1]-cycles[i]) <= 2), "bracket")
        wall = finish
    check(detail["ticks"][0][0][0] < start < end < wall, "export time")


def export_window(detail, segments):
    # The preceding render window closes before the RPC starts. The export
    # window includes the 1.45 s settled wait after the reply.
    cursor = 0
    missing = set(detail["missing"])
    for name in (*WINDOWS, "tail"):
        segment = segments[name]
        invalid = sum(segment["invalid"].values())
        end_index = cursor + segment["samples"] + invalid
        check(len(missing.intersection(range(cursor, end_index))) == invalid, "poll alignment")
        if name == "export":
            start, end = detail["export"]
            ends = detail["ends"]
            check(0 < cursor < end_index <= len(ends) and
                  ends[cursor-1]-2 <= start < end <= ends[end_index-1]+2, "export alignment")
        cursor = end_index
    check(cursor == len(detail["ends"]), "timeline length")


def arm(record, expected, dims, kind, floor):
    check(set(record) == {"entry", "diagnostic", "coverage", "detail"}, "arm")
    x, d, detail = record["entry"], record["diagnostic"], record["detail"]
    mode = kind if kind in ("sync", "budget") else "default"
    tag = "D" if kind == "diagnostic" else expected
    check(set(x) == {"variant", "execution", "sample", "nodes", "batches", "ready"}
          and x["variant"] == tag and x["execution"] == mode, "order")
    sample = x["sample"]
    row = sample["row"]
    traced = tag in ("T", "O")
    demand = phase.validate(sample, "T" if traced else "D", dims, floor)
    replay07.diagnostic(d, True)
    old.registration(x["ready"], row, False)
    check(d["registration"] == x["ready"] and d["calibration"] is None
          and d["gapMs"] == row["gapMs"], "registration")
    segments = d["segments"]
    check(sum(z["samples"] for z in segments.values()) == row["samples"]
          and all(segments[k]["settledMiB"] == row[k] for k in meter07.STAGES), "window")
    ticks = row["samples"] + sum(sum(z["invalid"].values()) for z in segments.values())
    n, calls = record["coverage"]
    number(n, ticks, ticks, True)
    number(calls, ticks+2, ticks*2+1, True)
    check(type(x["batches"]) is list and bool(x["batches"]) == traced, "timing")
    frame = None
    if traced:
        check(1 <= max(x["batches"]) and len(x["batches"]) <= 4096, "submit")
        for count in x["batches"]:
            number(count, 0, 4096, True)
        old.n.records(x["nodes"], dims, sample["trace"])
        frame = rule.frame(x["nodes"], dims, tag == "O", mode,
                           [r["peaks"][1] for r in sample["trace"]])
    else:
        check(x["nodes"] is None, "plain")
    if kind == "diagnostic":
        trace(detail, ticks, expected == "B", d, calls, row)
        if expected == "B":
            export_window(detail, segments)
    elif kind == "float":
        check(set(detail) == {"exrMs", "linear", "uncached"} and detail["linear"] is True
              and detail["uncached"] is True, "float")
        number(detail["exrMs"], .001, row["elapsedSec"]*1000)
    else:
        check(detail == {}, "unexpected clocks")
    return demand, frame


def pair(a, b, dims):
    t, o = sorted((a, b), key=lambda x: x["entry"]["variant"] == "O")
    x, y = t["entry"], o["entry"]
    check(x["variant"] == "T" and y["variant"] == "O" and len(x["batches"]) == len(y["batches"])
          and x["nodes"]["frame"][0][2:] == y["nodes"]["frame"][0][2:], "submit-count")
    peak = lambda g: max(row[4] for row in g["nodes"]["req"])
    drop = peak(x)-peak(y)
    check(drop >= 12*dims[0]*dims[1]-4096, "drop")
    return drop


def report(g, kind, dims, floor):
    tier = "12" if dims == rule.SMALL else "24"
    revised = g["batch"] == "strong12" and kind == "float" and tier == "12"
    check(dims in (rule.SMALL, rule.LARGE) and (g["batch"] == kind+tier or revised)
          and (kind != "diagnostic" or tier == "24") and floor >= (4096 if tier == "12" else 4507),
          "batch")
    order = ORDERS[kind]
    fields = {"batch", "state", "floor", "raw", "hosts", "done", "clean", "dense"}
    check(g["raw"] is False and g["clean"] is True, "cleanup")
    number(g["floor"], floor, floor, True)
    complete = rule.terminal(g["state"], g["hosts"], g["done"], len(order),
                             stopped=g["state"] != "passed", drained=g["clean"], retried=False)
    dense = quiet_cont1.dense(g["dense"])
    if dense != "eligible":
        check(dense == g["state"] == "unadmitted" and set(g) == fields, "screen")
        return dict(accepted=0, reason="dense")
    fields.add("points")
    replay07.preselection(g, 4608 if revised or g["batch"] == "plain12" else floor)
    if not complete:
        if g["state"] == "unadmitted":
            check(set(g) == fields, "screen")
            return dict(accepted=0, reason="preselection")
        check(set(g) == fields | {"checks","pre","low","diagnostic","reason"}, "partial")
        check(g["reason"] in phase.STOPS | {"registration","drop","submit-count","fp32",
              "other","range","FIR shape","loan state","diagnostic","coverage","identity",
              "not consumed","axes","order","stage mismatch","calibration","pressure",
              "FP32 export","EXR ICC","EXR float","EXR layout"}, "reason")
        checks = g["checks"]
        if g["reason"] == "interim-free":
            check(g["low"] is None and g["diagnostic"] is None and len(checks) in (1, 2)
                  and g["pre"] == checks[-1][1], "interim")
            for i, (ms, free, gpu, temp, ac, disk, clear, cpu) in enumerate(checks):
                number(ms, 0, 900000, True)
                number(free, floor, 8192, True)
                number(gpu, 0, 29, True)
                number(temp, 1, 84, True)
                number(cpu, 0, 40)
                check(cpu < 40 and ac is disk is clear is True and
                      (not i or 5000 <= ms-checks[i-1][0] <= 7000), "check")
        else:
            check(False, "unreviewed stop")
        if g["diagnostic"] is not None:
            replay07.diagnostic(g["diagnostic"], False)
        return dict(accepted=0, reason=g["reason"])
    check(set(g) == fields | {"entries","elapsed","match","float"} and g["match"] is True, "scope")
    records = g["entries"]
    check(len(records) == len(order), "length")
    number(g["elapsed"], .001, 900)
    values = [arm(x, tag, dims, kind, floor) for x, tag in zip(records, order)]
    rows = [x["entry"]["sample"]["row"] for x in records]
    check(sum(x["elapsedSec"] for x in rows) <= g["elapsed"]+.001*len(order) and g["elapsed"] < 900, "deadline")
    result = dict(accepted=len(order), demand=max(d for d,_ in values), free=min(r["free"] for r in rows),
                  gap=max(r["gapMs"] for r in rows), warnings=sum(r["gapMs"] > 250 for r in rows))
    if kind == "float":
        check(rule.quality_fp32(dims, **g["float"]), "FP32")
    else:
        check(g["float"] is None, "scope")
    if kind in ("probe", "sync", "budget"):
        result["frames"] = [f for _,f in values]
        result["drops"] = [pair(a,b,dims) for a,b in zip(records[::2], records[1::2])]
    if kind == "plain":
        result.update(old.device_metrics([x["entry"] for x in records]))
        d, c = (max(Fraction(str(r["rpcMs"]["export_frame"])) for r,t in zip(rows, order)
                    if t == tag) for tag in "DC")
        delta = result["delta"]
        result["deviceBenefit"] = (max(delta["heapPeak"]) < 0 and max(delta["peak"]) < 0
                                   and min(delta["free"]) > 0 and c*100 <= d*105)
    if kind == "diagnostic":
        cycles = [x["detail"]["cycles"] for x in records]
        sides = [[i for i, k in enumerate(order) if k == name] for name in "AB"]
        delta = [median(cycles[j])-median(cycles[i]) for i,j in zip(*sides)]
        maximum = [max(max(cycles[i]) for i in side) for side in sides]
        counts = [sum(rows[i]["gapMs"] > 250 for i in side) for side in sides]
        result.update(deltaNs=delta, worstNs=maximum, over=counts,
                      stable=max(map(abs, delta)) <= 5000000 and
                      abs(maximum[0]-maximum[1]) <= 25000000 and counts[0] == counts[1])
    return result
