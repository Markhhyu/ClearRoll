"""Offline DIR-08 admission, monotonic timestamps and paired evidence."""
from fractions import Fraction
import hashlib
import json
from statistics import mean

import ladder as L
import replay07
import replay_phase
import tail08
import test_meter07_oracle as guard
import test_tail08_oracle as oracle
from ladder import check, number


def integer(x, lower=0, upper=900_000_000_000):
    number(x, lower, upper, True)
    return x


def normalized(rows, arm, hz):
    """All offsets in ns from one arm start. No timestamps cross processes."""
    check(type(rows) is list and len(rows) == 16, "incomplete")
    ticks, timeline = [], []
    last = None
    previous = 0

    def call(entry, earliest, latest):
        check(type(entry) is list and len(entry) == 3, "calls")
        begin, finish, parts = entry
        integer(begin, earliest, latest)
        integer(finish, begin + 1, latest)
        if arm == "I":
            check(type(parts) is list and len(parts) == 3, "incomplete split")
            parts = [Fraction(integer(x)*1000, hz) for x in parts]
            check(sum(parts) <= Fraction(finish-begin+1000, 10**6), "clock containment")
        else:
            check(parts is None, "wrong version")
        return (dict(total=(finish-begin)/1e6, parts=None if parts is None else list(map(float, parts))),
                dict(begin=Fraction(begin, 10**6), end=Fraction(finish, 10**6), inner=parts, clear=True))

    for row in rows:
        check(type(row) is list and len(row) == 9, "timing fields")
        start, wake, extra, regular, g0, g1, p0, end, cpu = row
        for t in (start, wake, g0, g1, p0, end, cpu):
            integer(t)
        check(previous <= start < wake < g0 < g1 <= p0 < end <= previous+10**9, "period")
        due = last is None or wake-last > 500_000_000
        check(due == (extra is not None), "missed or spurious census")
        dup = extra_time = None
        if due:
            dup, extra_time = call(extra, wake, g0)
            last = extra[1]
        main, regular_time = call(regular, last if due else wake, g0)
        ticks.append(dict(cycle=(end-previous)/1e6, wait=(wake-start)/1e6, cpu=cpu/1e6,
                          free=(g1-g0)/1e6, pdh=(end-p0)/1e6, dup=dup, main=main))
        timeline.append(dict(start=Fraction(start, 10**6), wake=Fraction(wake, 10**6),
                             end=Fraction(end, 10**6), extra=extra_time,
                             regular=regular_time, healthy=True))
        previous = end
    return ticks, timeline


def compare(blocks, arms, hz):
    integer(hz, 1, 10**10)
    check(arms in ("PN", "NI") and type(blocks) is list and len(blocks) == 8, "design")
    name = "implementation" if arms == "PN" else "clock"
    dataset = []
    independent = []
    for i, (block, letter) in enumerate(zip(blocks, "ABBABAAB", strict=True)):
        index = int(letter == "B")
        arm = arms[index]
        check(set(block) == {"arm", "rows"} and block["arm"] == arm, "order")
        ticks, rows = normalized(block["rows"], arm, hz)
        dataset.append(dict(arm=arm, ticks=ticks))
        independent.append(dict(variant=oracle.ARMS[name][index], rows=rows, index=i))
    verdict = oracle.contrast(name, dict(state="complete", policy=oracle.POLICY,
                                         blocks=independent))
    verdict = json.loads(json.dumps(verdict, default=float))
    analysis = tail08.analyze(dataset, arms)
    for column, letter in enumerate("AB"):
        summary = analysis["perArm"][letter]
        check(summary["over250"] == verdict["over"][column]
              and summary["shortWindows"] == verdict["short"][column], "independent totals")
        windows = iter(summary["lastSecond"])
        for block in independent:
            if block["variant"] == oracle.ARMS[name][column]:
                model = next(windows)
                exact = oracle.arm(block["rows"], block["variant"])
                check(model["count"] == exact["count"] and model["short"] == exact["short"]
                      and abs(model["spanMs"]-float(exact["span"])) < .000001, "window drift")
    return dict(oracle=verdict, analysis=analysis)


def replay(data):
    # The first driver never reached either crossover. Preserve it as a separate record.
    first = L.HERE / "tail08-01.json"
    raw = first.read_text(encoding="utf8").encode()
    check(hashlib.sha1(b"blob %d\0" % len(raw)+raw).hexdigest() ==
          "3cace98e3f66e423425be887c0bc62c019a8288e", "startup stop changed")
    previous = L.read(first)
    check(previous["batch"] == "tail08-01" and previous["state"] == "stopped"
          and previous["done"] == previous["hosts"] == 0 and previous["raw"] is False
          and previous["failure"] == {"stage": "identity"} and previous["checks"] == []
          and previous["pre"] is previous["low"] is None
          and replay_phase.screen(previous["points"], 4096), "startup failure")
    for name, blob in (("cost07.json", "fb63172772a75a885acb86ff03cba319575b8da7"),
                       ("dir07.json", "e3f6abad897fda5f712204fff7d957617ce9efbf")):
        contents = (L.HERE / name).read_text(encoding="utf8").encode()
        check(hashlib.sha1(b"blob %d\0" % len(contents) + contents).hexdigest() == blob,
              "sealed DIR-07 evidence")
    replay07.replay(L.read(L.HERE / "dir07.json"))
    common = {"batch", "state", "done", "hosts", "raw", "points"}
    check(data["batch"] == "tail08-02" and data["raw"] is False, "scope")
    integer(data["hosts"], 0, 0)
    result = dict(state=data["state"], renderAllowed=False, pairs=0)
    if data["state"] == "unadmitted":
        replay07.no_entry(data, common - {"points"})
        check(not replay_phase.screen(data["points"], 4096), "unadmitted")
        return result
    if data["state"] == "stopped":
        integer(data["done"], 0, 0)
        check(set(data) in (common | {"failure", "reason", "checks", "pre", "low"},
                            (common - {"points"}) | {"failure", "reason", "checks", "pre", "low"}),
              "no survivors")
        return stopped(data, result)
    check(set(data) == common | {"checks", "pre", "low", "blocks", "cpu", "elapsed", "hz"}
          and data["state"] == "complete" and replay_phase.screen(data["points"], 4096), "schema")
    integer(data["done"], 2, 2)
    guard.validate_prechecks(data["checks"], 4096, data["pre"])
    integer(data["low"], 1536, data["pre"])
    number(data["elapsed"], .001, 900)
    check(data["elapsed"] < 900 and type(data["cpu"]) is list and len(data["cpu"]) >= 10, "duration")
    for v in data["cpu"]:
        number(v, 0, 100)
    load = max(mean(data["cpu"][i-10:i]) for i in range(10, len(data["cpu"])+1))
    check(load < 40 and set(data["blocks"]) == {"PN", "NI"}, "load")
    reports = {arms: compare(data["blocks"][arms], arms, data["hz"]) for arms in ("PN", "NI")}
    elapsed = sum(b["rows"][-1][7] for blocks in data["blocks"].values() for b in blocks)
    check(elapsed/1e9 < data["elapsed"], "duration")
    pn, ni = (reports[k]["oracle"] for k in ("PN", "NI"))
    screened = (pn["strictB"] and ni["disturbanceScreen"]
                and not any(ni["over"]) and not any(ni["short"]))
    return dict(result, pairs=8, maxExternalCpu=load, meetsScreen=screened, reports=reports)


def stopped(d, result):
    f = d["failure"]
    where = f["stage"]
    if where in ("wait", "extra", "regular", "free", "pdh", "clock", "health"):
        check(set(f) == {"stage", "factor", "index", "tick"} and f["factor"] in ("PN", "NI"), "stop")
        integer(f["index"], 0, 7)
        integer(f["tick"], 0, 15)
    else:
        check(set(f) == {"stage"} and where in ("screen", "locks", "monitor", "identity", "parity",
                                                 "admission", "drain"), "stage")
    check(d["reason"] in replay07.phase.STOPS | {"close", "collect", "array", "clock",
          "extra-clock", "census", "gap", "wait", "guard", "system-clock", "lock access",
          "unavailable", "unexpected-hook", "mapping", "initialization"}, "reason")
    if "points" in d:
        check(replay_phase.screen(d["points"], 4096), "preselection")
    else:
        check(where == "screen", "missing preselection")
    checks = d["checks"]
    check(type(checks) is list and len(checks) <= 4, "checks")
    for row in checks:
        check(type(row) is list and len(row) == 8, "check")
        for v in row[:4]:
            integer(v)
        check(all(type(x) is bool for x in row[4:7]), "sensor")
        number(row[7], 0, 100)
    for k in ("pre", "low"):
        if d[k] is not None:
            integer(d[k], 0, 8192)
    if where not in ("screen", "locks", "monitor", "identity", "parity", "admission"):
        guard.validate_prechecks(checks, 4096, d["pre"])
        integer(d["low"], 0, d["pre"])
    return dict(result, failure=f, reason=d["reason"])


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE / "dir08.json")), indent=2, allow_nan=False))
