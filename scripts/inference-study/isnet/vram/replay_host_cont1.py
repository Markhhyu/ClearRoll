"""Offline control flow for stock registration and synthetic groups."""
import json
from statistics import median

import ladder as L
import quiet_cont1
import replay07
import replay_basic
from ladder import check, number


def chronology(timing, registration, gap):
    check(set(timing) == {"calls", "marks", "points", "polls"}, "timing")
    marks, polls, points = (timing[k] for k in ("marks", "polls", "points"))
    main = ("start", "create", "created", "constructed", "init", "check", "checked",
            "thread", "hello", "helloEnd", "registered", "shutdown", "shutdownEnd", "exit")
    check(set(marks) == {*main, "loop"} and marks["start"] == 0, "marks")
    last = 0
    for name in main:
        number(marks[name], last, 240000)
        last = marks[name]
    number(marks["loop"], marks["thread"], marks["registered"])
    check(marks["registered"] - marks["helloEnd"] >= 2000, "wait")
    check(type(polls) is list and type(points) is list and len(points) >= 5, "samples")
    number(timing["calls"], len(polls)+2, 2*len(polls)+1, True)
    last = marks["loop"]
    count = 0
    for ts, valid in polls:
        number(ts, last, marks["shutdown"])
        check(type(valid) is bool, "flag")
        last = ts
        if valid:
            check(count < len(points), "point")
            last = points[count]
            number(last, ts, marks["shutdown"])
            count += 1
    check(count == len(points), "missing")
    first, n, span, peak = registration
    number(first, .001, 1000)
    number(n, 5, count, True)
    number(span, 550, 1000)
    number(peak, .001, 6144)
    number(gap, .001, 250)
    end = marks["registered"]
    window = [p for p in points if end-1000 <= p <= end]
    check(len(window) == n and abs(window[-1]-window[0]-span) < .00001, "window")
    check(first == points[0] and abs(max(b-a for a,b in zip(points, points[1:]))-gap)
          < .00001, "first/gap")
    return dict(first=first, gap=gap, valid=count, invalid=len(polls)-count,
                spawn=marks["created"]-marks["create"], loop=marks["loop"],
                check=marks["checked"]-marks["check"])


def entry(data, label, order, dims, floor):
    g = dict(data)
    check(quiet_cont1.dense(g.pop("dense")) == "eligible", "dense")
    coverage = g.pop("coverage") if g["state"] == "passed" else None
    result = replay07.render_group(g, label, order, dims, floor)
    if g["state"] == "passed":
        check(type(coverage) is list and len(coverage) == len(order)
              and all(type(row) is list and len(row) == 2 for row in coverage), "coverage")
        for (n, calls), record in zip(coverage, g["entries"], strict=True):
            detail = record["diagnostic"]["segments"]
            ticks = sum((s["samples"] or 0) + sum((s["invalid"] or {}).values())
                        for s in detail.values())
            number(n, ticks, ticks, True)
            number(calls, ticks+2, 2*ticks+1, True)
        result["observed"] = observed(g["entries"], dims)
    return result


def observed(entries, dims):
    def span(values):
        return [round(x, 4) for x in (min(values), median(values), max(values))]

    result = {}
    for mode in sorted({x["variant"] for x in entries}):
        arm = [x for x in entries if x["variant"] == mode]
        rows = [x["sample"]["row"] for x in arm]
        summary = {k: span([r[k] for r in rows]) for k in (
            "samples", "gapMs", "elapsedSec", "peak", "heapPeak", "shared", "working",
            "preflightFree", "free", "inferPeak", "renderPeak", "exportPeak", "closed")}
        summary["rpcMs"] = {k: span([r["rpcMs"][k] for r in rows]) for k in rows[0]["rpcMs"]}
        summary["warnings"] = sum(r["gapMs"] > 250 for r in rows)
        summary["invalid"] = sum(sum((seg["invalid"] or {}).values())
                                 for x in arm for seg in x["diagnostic"]["segments"].values())
        summary["submits"] = [len(x["batches"]) or None for x in arm]
        if mode == "T":
            n = replay07.replay_dir06.n
            index = [n.records(x["nodes"], dims, x["sample"]["trace"]) for x in arm]
            summary["attribution"] = [n.attribution(i, dims) for i in index]
            summary["nodeBytes"] = {n.SITES[k]: span([i["req"][k]["request"] for i in index])
                                    for k in range(1, 8)}
        result[mode] = summary
    return result


def diagnosis(g, label="C1-reg"):
    check(set(g) == {"batch", "state", "done", "clean", "raw", "opens", "timing",
                     "points", "dense", "checks", "pre", "low", "registration", "gap"}
          and g["state"] == "passed" and g["batch"] == label and g["clean"] is True
          and g["raw"] is False, "scope")
    number(g["done"], 1, 1, True)
    number(g["opens"], 0, 0, True)
    check(quiet_cont1.dense(g["dense"]) == "eligible", "dense")
    replay07.preselection(g)
    replay07.oracle.validate_prechecks(g["checks"], 4096, g["pre"])
    number(g["low"], 1536, g["pre"], True)
    return chronology(g["timing"], g["registration"], g["gap"])


def replay(bundle):
    check(replay_basic.replay(L.read(L.HERE/"basic_cont1.json"))["second"]["meetsScreen"], "B")
    check(set(bundle) == {"C1-ready4", "C1-reg", "C1-ready4b", "C1-dt12", "C1-regT", "C1-dt12b", "C1-dt24"}, "batches")
    failed = bundle["C1-ready4"]
    result = entry(failed, "C1-ready4", "DD", (2400, 1668), 4096)
    diag = failed["diagnostic"]
    check(result["reason"] == "registration" and failed["hosts"] == 1
          and diag["registration"][0] > 1000 and diag["observedOpenMiB"] is None
          and diag["segments"]["registration"]["invalid"] == {"no-positive-local": 1}
          and diag["samplerError"] is None, "registration failure")
    result["loopLowerMs"] = diag["registration"][0]-2*diag["slowest"][0]
    out = {"C1-ready4": result, "C1-reg": diagnosis(bundle["C1-reg"])}
    out["C1-ready4b"] = entry(bundle["C1-ready4b"], "C1-ready4b", "DD", (2400, 1668), 4096)
    check(out["C1-ready4b"]["accepted"] == 2, "calibration")
    failed12 = bundle["C1-dt12"]
    second = entry(failed12, "C1-dt12", replay07.phase.ORDER, (4000, 3000), 4096)
    dt = failed12["diagnostic"]
    check(second["reason"] == "registration" and failed12["hosts"] == 2
          and dt["registration"][0] > 1000 and dt["observedOpenMiB"] is None
          and dt["segments"]["registration"]["invalid"] == {"no-positive-local": 1}
          and dt["samplerError"] is None, "T registration failure")
    second["loopLowerMs"] = dt["registration"][0]-2*dt["slowest"][0]
    out["C1-dt12"] = second
    out["C1-regT"] = diagnosis(bundle["C1-regT"], "C1-regT")
    out["C1-dt12b"] = entry(bundle["C1-dt12b"], "C1-dt12b", replay07.phase.ORDER, (4000, 3000), 4096)
    check(out["C1-dt12b"]["accepted"] == 8, "incomplete")
    out["floor24"] = replay07.oracle.floor_24(out["C1-ready4b"]["demand"], out["C1-dt12b"]["demand"])
    out["C1-dt24"] = entry(bundle["C1-dt24"], "C1-dt24", replay07.phase.ORDER,
                           (6000, 4000), out["floor24"])
    for label in ("C1-dt12b", "C1-dt24"):
        check(out[label]["accepted"] == 8, "incomplete")
        check(out[label]["attribution"] is True, "attribution")
    return out


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE/"host_cont1.json")), indent=2))
