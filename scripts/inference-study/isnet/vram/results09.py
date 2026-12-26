"""Replay the anonymous deployment and image evidence in dependency order."""
import json
from statistics import median

import ladder as L
import launch09
import replay09 as r
from ladder import check


def clock_parts(entries, *, overlapping=True):
    """Only B retains RPC edges. Classify by overlap, without cutting cycles."""
    arms = []
    for record in entries:
        data = record["detail"]
        if "ticks" not in data:
            continue
        begin, end = data["export"]
        overlap = []
        for index, (stamps, finish, duration) in enumerate(zip(
                data["ticks"], data["ends"], data["cycles"], strict=True)):
            if overlapping and (finish <= begin or finish-duration >= end):
                continue
            pairs = [(b[0]-a[0])/1e6 for a,b in zip(stamps[::2], stamps[1::2])]
            wait, *dup, exclusive, free, pdh = pairs
            overlap.append(dict(index=index, missing=index in data["missing"],
                                startVsRpcEnd=(finish-duration-end)/1e6,
                                endVsRpcEnd=(finish-end)/1e6,
                                cycle=duration/1e6, wait=wait, extra=dup[0] if dup else None,
                                exclusive=exclusive, free=free, pdh=pdh,
                                residual=duration/1e6-sum(pairs),
                                cpu=(stamps[-1][1]-stamps[0][1])/1e6))
        arms.append(overlap)
    return arms


def descriptive(g):
    records = g["entries"]
    for tag in dict.fromkeys(r.ORDERS[g["batch"][:-2]]):
        group = [entry for code,entry in zip(r.ORDERS[g["batch"][:-2]], records) if tag == code]
        rows = [e["entry"]["sample"]["row"] for e in group]
        med = {k:round(median(x[k] for x in rows),3) for k in
               ("heapPeak", "peak", "shared", "free", "elapsedSec", "inferPeak", "exportPeak")}
        med["exportMs"] = [round(x["rpcMs"]["export_frame"], 3) for x in rows]
        med["maxGap"] = [round(x["gapMs"], 3) for x in rows]
        med["exportSegmentGap"] = [round(e["diagnostic"]["segments"]["export"]["gapMs"],3)
                                   for e in group]
        med["samples"] = sum(x["samples"] for x in rows)
        print(tag, med)


def replay(bundle):
    for name, group in bundle.items():
        check(group["batch"] == name, "batch identity")
    d4, d12 = r.previous()
    report = {}
    for t in "OC":
        cold, deployed = "cold"+t, "reg"+t
        report[cold] = launch09.failed_start(bundle[cold], cold)
        report[deployed] = launch09.deployment(bundle[deployed], deployed)
    demands = [d12]
    proceed = True
    for size, dims in (("12", r.rule.SMALL), ("24", r.rule.LARGE)):
        floor = r.rule.floor(dims, d4, demands)
        for kind in ("probe", "sync", "budget", "float", "plain"):
            if not proceed:
                break
            label = kind+size
            if label == "float12":
                report[label] = r.report(bundle[label], kind, dims, floor)
                check(report[label] == dict(accepted=0, reason="interim-free")
                      and bundle[label]["hosts"] == 0 and len(bundle[label]["checks"]) == 2
                      and max(x[1] for x in bundle[label]["points"]) >= 4584, "sealed")
                label = "strong12"
            result = report[label] = r.report(bundle[label], kind, dims, floor)
            proceed = result["accepted"] > 0
            if proceed and size == "12":
                demands.append(result["demand"])
    label = "diagnostic24"
    report[label] = r.report(bundle[label], "diagnostic", r.rule.LARGE, floor)
    check(set(report) == set(bundle), "scope")
    return report


if __name__ == "__main__":
    evidence = L.read(L.HERE/"dir09.json")
    for label, result in replay(evidence).items():
        print(label, json.dumps({k:v for k,v in result.items() if k!="frames"}))
        if "entries" in evidence[label] and label != "strong12":
            descriptive(evidence[label])
    rows = evidence["diagnostic24"]["entries"]
    for full, overlap in zip(clock_parts(rows, overlapping=False), clock_parts(rows)):
        print("B overlap", len(overlap), "slowest overall", max(full, key=lambda x:x["cycle"]))
