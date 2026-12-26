"""Replay the sealed sequence, including rejected and unadmitted groups."""
import ladder as L
from ladder import check, number
import quality10
import factors10
import component10
import audit10
import replay07
import replay10 as r
import test_oracle10 as oracle


def stopped(g, name, demand, count):
    if name in factors10.FACTORS:
        number(g["floor"], 4096, 4096, True)
        check(g["clean"] is True and g["raw"] is False and
              r.prior.oracle.screen(g["dense"], True, 4096)[0] and
              r.prior.oracle.screen(g["points"], False, 4096)[0], "no lock")
    else:
        check(r.screen(g, "edge12" if name == "vkSmall" else name, demand) is None, "no lock")
    check(set(g) == {"batch","floor","state","raw","hosts","done","clean","dense","points",
                     "checks","pre","low","diagnostic","reason"} and g["state"] == "stopped",
          "stop")
    number(g["done"], 0, 0, True)
    number(g["hosts"], 0, count, True)
    points = g["checks"]
    floor = g["floor"]
    if g["reason"] == "other" and name == "idle12":
        # The external host finally block raised OSError on stream.close().
        # No original exception or exit code survived; this is a stop only.
        number(g["hosts"], 7, 7, True)
        L.prechecks(points, floor)
        number(g["pre"], floor, points[-1][1], True)
        levels = [p[1] for p in points]+[g["pre"]]
        check(max(levels)-min(levels) <= 256, "jitter")
        number(g["low"], 1536, g["pre"], True)
        d = g["diagnostic"]
        replay07.diagnostic(d, False)
        number(d["preOpenSec"], 2, 240)
        number(d["preOpenMinFree"], g["low"], g["pre"], True)
        first, n, span, peak = d["registration"]
        number(first, .001, 1000)
        check(first+span <= d["preOpenSec"]*1000, "registration clock")
        check(d["samplerError"] is None and d["segments"]["closed"]["missingCause"] == "unreached"
              and all(d["segments"][k]["missingCause"] == "none"
                      for k in ("registration", *replay07.m.STAGES[:-1])), "last window")
    elif g["reason"] == "registration" and name in factors10.FACTORS:
        number(g["hosts"], 1, count, True)
        L.prechecks(points, floor)
        number(g["pre"], floor, points[-1][1], True)
        values = [p[1] for p in points] + [g["pre"]]
        number(g["low"], 1536, g["pre"], True)
        d = g["diagnostic"]
        replay07.diagnostic(d, False)
        first, n, span, peak = d["registration"]
        check(max(values)-min(values) <= 256 and d["samplerError"] is None and
              all(d["segments"][k]["missingCause"] == "unreached" for k in replay07.m.STAGES)
              and d["observedOpenMiB"] is None and d["preOpenMinFree"] is None and
              (first is None or first > 1000 or n < 5 or span < 550), "registration")
        number(d["preOpenSec"], 2, 240)
        if first is not None:
            check(first+span <= d["preOpenSec"]*1000, "registration clock")
    elif g["reason"] == "jitter":
        L.prechecks(points, floor)
        number(g["pre"], floor, points[-1][1], True)
        values = [p[1] for p in points] + [g["pre"]]
        check(g["hosts"] < count and g["diagnostic"] is None and
              g["low"] == g["pre"] and max(values)-min(values) > 256, "jitter")
    elif g["reason"] == "preflight-free":
        check(g["hosts"] < count and g["low"] is None and g["diagnostic"] is None and
              len(points) == 1 and g["pre"] == points[0][1], "preflight")
        ms, free, gpu, temp, ac, disk, clear, cpu = points[0]
        number(ms, 0, 900000, True)
        number(free, 0, floor-1, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(t) is bool for t in (ac, disk, clear)), "status")
    elif g["reason"] == "interim-free":
        check(g["hosts"] < count and g["low"] is None and g["diagnostic"] is None and
              len(points) in (1, 2) and g["pre"] == points[-1][1], "interim")
        last = None
        for ms, free, gpu, temp, ac, disk, clear, cpu in points:
            number(ms, 0, 900000, True)
            number(free, floor, 8192, True)
            number(gpu, 0, 29, True)
            number(temp, 1, 84, True)
            number(cpu, 0, 40)
            check(cpu < 40 and ac is disk is clear is True and
                  (last is None or 5000 <= ms-last <= 7000), "check")
            last = ms
    else:
        raise ValueError("unreviewed stop")
    return dict(accepted=0, reason=g["reason"], hosts=g["hosts"])


def replay(bundle):
    check(type(bundle) is dict and bundle, "empty")
    reports = {}
    prior_end = 0
    demand = r.baseline()
    previous = {}
    for key, packet in bundle.items():
        name, serial = key.split("-")
        check(serial in ("1","2") and name in (*r.MODES, *quality10.FILMS, *factors10.FACTORS, "vkSmall"), "identity")
        check(set(packet) == {"data","receipt"} and packet["data"]["batch"] == key, "packet")
        g = packet["data"]
        if name == "effects12":
            check(previous.get("edge12", {}).get("accepted") == 4, "quality precedence")
        if name == "default24":
            check(previous.get("default12", {}).get("benefit"), "precedence")
        request, start, end, rc = packet["receipt"]
        number(request, prior_end, 10**16, True)
        number(start, request, 10**16, True)
        number(end, start+1, 10**16, True)
        number(rc, 0, 1, True)
        check(rc == int(g["state"] != "passed"), "exit")
        if serial == "2":
            check(previous.get(name, {}).get("retry") and
                  request - bundle[name+"-1"]["receipt"][2] >= 60*10**9, "retry")
        else:
            check(name not in previous, "duplicate")
        dims, high, floor = r.settings("edge12" if name == "vkSmall" else name, demand)
        if name in factors10.FACTORS:
            high = 4096
        check((high, floor) == oracle.limits(dims, [demand], diagnostic=name in factors10.FACTORS), "floor")
        if g["state"] == "stopped":
            report = stopped(g, name, demand, 12 if name == "process12" else 4 if name in quality10.FILMS else 8)
        elif name == "vkSmall":
            report = component10.replay(g)
            if report["accepted"]:
                check(len(list(audit10.summary(g))) == 2, "allocation layouts")
        elif name in factors10.FACTORS:
            report = factors10.replay(g, name)
        elif name in r.MODES:
            report = r.plain(g, name, demand)
        else:
            report = quality10.replay(g, name)
        duration = g["dense"][-1][0] + round(g.get("elapsed", 0)*1e9)
        if "points" in g:
            duration += g["points"][-1][0]*1000000
        if g["state"] == "stopped" and g["checks"]:
            duration += g["checks"][-1][0]*1000000
            if g["diagnostic"] and g["diagnostic"]["preOpenSec"] is not None:
                duration += int(g["diagnostic"]["preOpenSec"]*1e9)
        check(duration <= end-start, "coverage")
        if dims == oracle.SMALL and report["accepted"] and name not in factors10.FACTORS and name != "vkSmall":
            demand = max(demand, report["demand"])
        reports[key] = previous[name] = report
        prior_end = end
    return reports


def campaign(bundle):
    # Exact chronology of actual device attempts. No pre-screen crash can
    # contribute hosts, steady-state samples or retries.
    sequence = ["sync24-1", "slowBudget-1", "default12-1", "edge12-1", "effects12-1",
                "diag12-1", "submit12-1", "vkSmall-1", "idle12-1", "process12-1"]
    check(list(bundle) == sequence, "incomplete chronology")
    reports = replay(bundle)
    import describe10
    for label, report in reports.items():
        name = label.split("-")[0]
        if name in factors10.FACTORS and report["accepted"]:
            report["timing"] = describe10.describe(bundle[label]["data"])
    return reports


if __name__ == "__main__":
    for key, result in campaign(L.read(L.HERE/"dir10.json")).items():
        print(key, {k:v for k,v in result.items() if k != "frames"})
