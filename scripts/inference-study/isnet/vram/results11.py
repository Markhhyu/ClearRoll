"""DIR-11. Recompute decisions from complete groups and retain closed stops."""
from unittest.mock import patch

import component11
import describe10
import factors10
import ladder as L
from ladder import number, check
import reliable11
import replay10
import results10
import test_oracle11 as independent


FACTORS = ("diag12", "submit12", "idle12")
MODES = reliable11.MODES


def rejected(g, name, demand, count):
    reason = g["reason"]
    if reason in ("interim-free", "jitter"):
        return results10.stopped(g, "vkSmall" if name == "vkSym" else name, demand, count)
    # Admission can fail at any one of the four checks. Do not accept
    # a good final point as proof of a prior load or free-memory stop.
    check(reason in ("load", "preflight-free"), "unreviewed stop")
    check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense","points",
                     "checks","pre","low","diagnostic","reason"}, "stop")
    check(g["raw"] is False and g["clean"] is True and g["diagnostic"] is g["low"] is None,
          "isolation")
    number(g["hosts"], 0, count-1, True)
    number(g["done"], 0, 0, True)
    floor = g["floor"]
    high = 4096 if name in FACTORS else 4608 if name.endswith("12") or name=="vkSym" else floor
    check(all(replay10.prior.oracle.screen(g[k], k=="dense", high)[0]
              for k in ("dense", "points")), "lock")
    points = g["checks"]
    check(1 <= len(points) <= 4, "checks")
    for i, (ms, free, gpu, temp, ac, disk, clear, cpu) in enumerate(points):
        number(ms, 0, 900000, True)
        if i:
            number(ms-points[i-1][0], 1 if i == 3 else 5000, 7000, True)
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(x) is bool for x in (ac, disk, clear)), "sensor")
        failed = ("preflight-free" if free < floor else
                  "load" if gpu >= 30 or not (0 < temp < 85 and ac and disk and clear and cpu < 40)
                  else None)
        check(failed == (reason if i+1 == len(points) else None), "first failure")
    number(g["pre"], points[-1][1], points[-1][1], True)
    return dict(accepted=0, hosts=g["hosts"], reason=reason)


def evidence(packet, name):
    g = packet["data"]
    fields = {"data", "receipt"}
    if g["batch"] == "budget12-2":
        # observe() raises before returning the dense list. Only the error
        # site survives. Never infer the interval, point count or headroom.
        check(set(packet) == fields | {"fault", "failureSite"} and
              packet["fault"] == dict(primary="ValueError", secondary=[],
                                      quarantine=False, first=None) and
              packet["failureSite"] == [["<module>",57],["screen",58],["observe",49],
                                        ["dense",36],["_window",13],["number",17],["check",12]],
              "screen site")
        check(set(g) == {"batch","state","floor","raw","hosts","done","clean","reason",
                         "checks","pre","low","diagnostic"}
              and g["state"] == "stopped" and g["reason"] == "other"
              and g["raw"] is False and g["clean"] is True and g["checks"] == []
              and g["diagnostic"] is g["low"] is g["pre"] is None, "screen stop")
        number(g["hosts"], 0, 0, True)
        number(g["done"], 0, 0, True)
        return
    if name != "vkSym" and g["state"] == "passed":
        fields.add("registered")
        for r, e in zip(packet["registered"], g["entries"], strict=True):
            check(set(r) == {"firstMs", "matched", "state", "before"}
                  and r["matched"] is True and r["state"] == "on-time", "snapshot")
            number(r["firstMs"], .001, 1000)
            check(r["firstMs"] == e["entry"]["ready"][0], "first")
            check(set(r["before"]) == {"no-instance","no-positive-local"}, "absence")
            misses = e["diagnostic"]["segments"]["registration"]["invalid"]
            for k, n in r["before"].items():
                number(n, 0, misses.get(k, 0), True)
    if g["state"] == "stopped" and name not in ("vkSym", "default12", "diag12"):
        fields.add("fault")
        err = packet["fault"]
        check(set(err) == {"primary","secondary","quarantine","first"}
              and err["primary"] == "RuntimeError" and err["secondary"] == []
              and err["quarantine"] is False, "fault")
        check(err["first"] is None, "unexpected startup")
    check(set(packet) == fields, "evidence")


def replay(bundle):
    check(type(bundle) is dict and bundle, "empty")
    prior = results10.campaign(L.read(L.HERE/"dir10.json"))
    check(all(prior[k+"-1"]["accepted"] == 4 for k in ("edge12", "effects12")), "qualification")
    demand = replay10.baseline()
    previous_end = 0
    reports, last = {}, {}
    for key, packet in bundle.items():
        name, serial = key.split("-")
        check(name in (*MODES, *FACTORS, "vkSym") and serial in ("1", "2"), "identity")
        check(packet["data"]["batch"] == key, "packet")
        evidence(packet, name)
        g = packet["data"]
        request, start, end, rc = packet["receipt"]
        number(request, previous_end, 10**16, True)
        number(start, request, 10**16, True)
        number(end, start+1, 10**16, True)
        number(rc, 0, 1, True)
        check(rc == int(g["state"] != "passed"), "exit")
        if serial == "2":
            check(last.get(name, {}).get("retry") and
                  request-bundle[name+"-1"]["receipt"][2] >= 60*10**9, "offset")
        else:
            check(name not in last, "duplicate")
        if name == "default24":
            check(last.get("default12", {}).get("benefit"), "precedence")
        dims = independent.LARGE if name.endswith("24") else independent.SMALL
        high, floor = independent.ten.limits(dims, [demand], diagnostic=name in FACTORS)
        number(g["floor"], floor, floor, True)
        count = 4 if name == "vkSym" else 8
        if key == "budget12-2":
            reports[key] = last[name] = dict(accepted=0, reason="dense timestamp", retry=False)
            previous_end = end
            continue
        if g["state"] == "stopped":
            out = rejected(g, name, demand, count)
        elif name == "vkSym":
            out = component11.replay(g)
        elif name in FACTORS:
            out = factors10.replay(g, name)
            if out["accepted"]:
                out["timing"] = describe10.describe(g)
        else:
            with patch.dict(replay10.MODES, MODES):
                out = replay10.plain(g, name, demand)
            if out["accepted"] and dims == independent.SMALL:
                demand = max(demand, out["demand"])
        duration = g["dense"][-1][0] + round(g.get("elapsed", 0)*1e9)
        if "points" in g:
            duration += g["points"][-1][0]*10**6
        if g.get("checks"):
            duration += g["checks"][-1][0]*10**6
            if g["diagnostic"] and g["diagnostic"]["preOpenSec"] is not None:
                duration += int(g["diagnostic"]["preOpenSec"]*1e9)
        check(duration <= end-start, "coverage")
        reports[key] = last[name] = out
        previous_end = end
    return reports


SEQUENCE = (
    "default12-1", "sync12-1", "budget12-1", "diag12-1",
    "sync24-1", "budget24-1", "vkSym-1", "submit12-1", "idle12-1",
    "sync12-2", "budget12-2",
)


def campaign(bundle):
    check(tuple(bundle) == SEQUENCE, "incomplete chronology")
    return replay(bundle)


if __name__ == "__main__":
    for label, result in campaign(L.read(L.HERE/"dir11.json")).items():
        print(label, result)
