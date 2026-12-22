"""Offline contracts for the isolated continuation. No input discovery."""
from fractions import Fraction
from statistics import median

import ladder as L
import replay09 as prior
import results09
import test_oracle09c1 as oracle
from ladder import check, number


def baseline():
    bundle = L.read(L.HERE/"dir09.json")
    results = results09.replay(bundle)
    for name in ("probe12", "sync12", "budget12"):
        r = results[name]
        check(r["accepted"] == len(prior.ORDERS[name[:-2]]) and
              set(r["drops"]) == {144000000} and all(
                  all(event["reused"] == (a["entry"]["variant"] == "O") for event in f["life"])
                  for f,a in zip(r["frames"], bundle[name]["entries"], strict=True)), "prior")
    check(not results["strong12"]["accepted"] and not results["float12"]["accepted"], "archive")
    return max(results[name]["demand"] for name in ("probe12", "sync12", "budget12"))


def limits(label, demands):
    check(label in (*oracle.CHAIN, "diagnostic12"), "group")
    if label.endswith("12"):
        return (4096 if label == "diagnostic12" else 4608), 4096
    line = prior.rule.floor(prior.rule.LARGE, 1306.03515625, [1643, *demands])
    return line, line


def pairs(entries):
    rows = [e["entry"]["sample"]["row"] for e in entries]
    metrics = []
    for i in range(0, 8, 2):
        d,c = (i,i+1) if i in (0,4) else (i+1,i)
        x, y = rows[d], rows[c]
        metrics.append(dict(order="DC" if i == d else "CD",
                            exportMs=y["rpcMs"]["export_frame"]-x["rpcMs"]["export_frame"],
                            **{k:y[k]-x[k] for k in ("peak","heapPeak","shared","free",
                                                     "released","closed","elapsedSec")}))
    dmax, cmax = (max(Fraction(str(rows[i]["rpcMs"]["export_frame"])) for i in arm)
                  for arm in ((0,3,4,7),(1,2,5,6)))
    return metrics, float(cmax/dmax)


def report(g, key, demands):
    label, serial = key.split("-")
    check(serial in ("1","2") and g["batch"] == key, "identity")
    high, floor = limits(label, demands)
    check((high, floor) == oracle.limits(label, demands), "admission")
    number(g["floor"], floor, floor, True)
    check(g["raw"] is False and g["clean"] is True, "cleanup")
    dense, resource = oracle.screen(g["dense"], True, high)
    admitted = False
    if dense:
        admitted, resource = oracle.screen(g["points"], False, high)
        resource &= all(p[4] and p[5] and p[6] and p[8] and 0 < p[3] < 85 for p in g["dense"])
    kind = label[:-2]
    dims = prior.rule.SMALL if label.endswith("12") else prior.rule.LARGE
    if not admitted:
        check(set(g) == ({"batch","state","floor","raw","hosts","done","clean","dense"}
                         | ({"points"} if dense else set())) and g["state"] == "unadmitted", "screen")
        for k in ("hosts","done"):
            number(g[k], 0, 0, True)
        series = g["points"] if dense else g["dense"]
        values = [p[1] for p in series]
        return dict(accepted=0, offset=serial=="1" and resource, count=len(series),
                    where="triplet" if dense else "dense", free=[min(values),median(values),max(values)])
    # Only after validating the new key, adapt to the frozen strong three-point contract.
    if kind == "diagnostic":
        from system09c1 import assess
        return assess(g)
    result = prior.report(dict(g, batch="strong12" if label == "float12" else label),
                          kind, dims, floor)
    if kind == "plain" and result["accepted"]:
        result["pairs"], result["ratio"] = pairs(g["entries"])
    if kind in ("probe","sync","budget") and result["accepted"]:
        for record, frame in zip(g["entries"], result["frames"], strict=True):
            candidate = record["entry"]["variant"] == "O"
            check(all(item["reused"] == candidate for item in frame["life"]), "reuse")
            if candidate:
                check(abs(frame["request"]-7*12*dims[0]*dims[1]) <= 4096, "candidate peak")
    return result
