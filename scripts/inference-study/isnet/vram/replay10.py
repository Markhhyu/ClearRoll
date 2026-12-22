"""DIR-10. Only synthetic groups, never concatenate attempts or historical arms."""
from fractions import Fraction
from math import ceil
from statistics import median

import ladder as L
from ladder import check, number
import replay09 as source
import replay09c1 as prior
import results09c1

MODES = dict(sync24="sync", slowBudget="budget", default12="default", default24="default")
PLAIN = "DCCDDCCD"


def baseline():
    records = results09c1.check_bundle(L.read(L.HERE / "dir09c1.json"))
    check(all(records[k+"-1"]["deviceBenefit"] for k in ("plain12", "plain24")), "eligibility")
    return max(records[k+"-1"]["demand"] for k in ("float12", "plain12"))


def settings(name, demand):
    dims = source.rule.SMALL if name.endswith("12") else source.rule.LARGE
    floor = source.rule.floor(dims, 1306.03515625, [1643, demand])
    return dims, (4608 if dims == source.rule.SMALL else floor), floor


def screen(g, name, demand):
    dims, high, floor = settings(name, demand)
    number(g["floor"], floor, floor, True)
    check(g["clean"] is True and g["raw"] is False, "isolation")
    dense, resource = prior.oracle.screen(g["dense"], True, high)
    ready = False
    if dense:
        ready, resource = prior.oracle.screen(g["points"], False, high)
        resource &= all(p[4] and p[5] and p[6] and p[8] and 0 < p[3] < 85 for p in g["dense"])
    if not ready:
        fields = {"batch", "floor", "hosts", "done", "state", "clean", "raw", "dense"}
        check(set(g) == fields | ({"points"} if dense else set()) and g["state"] == "unadmitted", "screen")
        for key in ("hosts", "done"):
            number(g[key], 0, 0, True)
        return dict(accepted=0, retry=bool(resource and g["batch"].endswith("-1")))
    return None


def benefit(rows):
    pairs = []
    for i in range(0, 8, 2):
        j, k = (i+1, i) if i in (2, 6) else (i, i+1)
        d, c = rows[j], rows[k]
        pairs.append(dict(order="DC" if j == i else "CD",
                          exportMs=c["rpcMs"]["export_frame"] - d["rpcMs"]["export_frame"],
                          **{key: c[key]-d[key] for key in
                             ("heapPeak", "peak", "shared", "free", "released", "closed", "elapsedSec")}))
    maxima = [max(Fraction(str(r["rpcMs"]["export_frame"]))
                  for r, tag in zip(rows, PLAIN, strict=True) if tag == arm) for arm in "DC"]
    memory = all(p["heapPeak"] < 0 and p["peak"] < 0 and p["free"] > 0 for p in pairs)
    return dict(pairs=pairs, memory=memory, ratio=float(maxima[1]/maxima[0]),
                benefit=memory and maxima[1]*100 <= maxima[0]*105)


def plain(g, name, demand):
    dims, high, floor = settings(name, demand)
    check(name in MODES and g["batch"] in (name+"-1", name+"-2"), "identity")
    early = screen(g, name, demand)
    if early is not None:
        return early
    check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense","points",
                     "entries","elapsed","match","float"} and g["state"] == "passed" and
          g["match"] is True and g["float"] is None, "group")
    for count in (g["done"], g["hosts"], len(g["entries"])):
        number(count, 8, 8, True)
    rows, values = [], []
    for tag, rec in zip(PLAIN, g["entries"], strict=True):
        value, _ = source.arm(rec, tag, dims, MODES[name], floor)
        rows.append(rec["entry"]["sample"]["row"])
        values.append(value)
    number(g["elapsed"], sum(x["elapsedSec"] for x in rows)-.008, 900)
    check(g["elapsed"] < 900, "deadline")
    return dict(accepted=8, demand=max(values), free=min(r["free"] for r in rows),
                gap=max(r["gapMs"] for r in rows), **benefit(rows))
