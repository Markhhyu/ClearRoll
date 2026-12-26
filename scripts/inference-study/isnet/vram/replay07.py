"""Device-free DIR-07 replay. Durations in ms, sizes in MiB unless specified."""
import hashlib
import json
import math
from statistics import median, mean

import iir07
import ladder as L
import meter07 as m
import phase
import replay_phase
import replay_dir06
import test_meter07_oracle as oracle
from ladder import check, number

PRIOR = "c688d427c6a082e1ef38ce9dd54348f1d96d1170ebb25ec9258862f9987da961"


def budgets(d4=1, d12=0, d24=0):
    number(d4, 1, 6144)
    number(d12, 0, 6144)
    number(d24, 0, 6144)
    png = max(2715, d24)
    high = max(5496, math.ceil(1792 + max(d12, png, png * math.prod(L.TARGET) / 24000000)))
    return dict(low=4096, medium=math.ceil(1792+max(d4, d12, 2715)), high=high)


def block(row, detail):
    check(set(row) == {"cycles", "components", "spanMs", "count"}, "cycle")
    g = row["cycles"]
    parts = row["components"]
    check(type(g) is list and len(g) == 16 and type(parts) is list
          and len(parts) == (16 if detail else 0), "detail")
    for t in g:
        number(t, .001, 1000)
    for i, values in enumerate(parts):
        check(type(values) is list and len(values) == 6, "columns")
        for t in values:
            number(t, 0, 2000)
        # Last column is overlapping thread CPU, not a wall-clock component.
        check(sum(values[:-1]) <= g[i]+.001, "double count")
    tail = 0
    count = 1
    for t in reversed(g[1:]):
        if tail+t > 1000:
            break
        tail += t
        count += 1
    number(row["count"], count, count, True)
    number(row["spanMs"], max(0, tail-.001), tail+.001)
    return median(g), max(g), int(count < 5 or tail < 550)


def crossover(rows, factor):
    check(type(rows) is list and len(rows) == len(m.ORDER), "blocks")
    cells = {"A": [], "B": []}
    summary = {}
    for arm, row in zip(m.ORDER, rows):
        cells[arm].append(block(row, factor != "timing" or arm == "B"))
    for arm in cells:
        items = [x for tag, x in zip(m.ORDER, rows) if tag == arm]
        costs = [v for x in items for v in x["components"]]
        summary[arm] = dict(cycles=m.span([t for x in items for t in x["cycles"]]),
                            above250=sum(t > 250 for x in items for t in x["cycles"]),
                            short=sum(p[2] for p in cells[arm]),
                            components=[m.span(col) for col in zip(*costs)] if costs else None)
    for i, key in enumerate(("medianDelta", "maxDelta")):
        summary[key] = [round(b[i]-a[i], 2) for a, b in zip(cells["A"], cells["B"])]
    return summary


def cost(data):
    check(set(data) == {"batch", "state", "done", "hosts", "rawAccess", "points", "checks",
                        "blocks", "pre", "low", "maxCpu"}, "cost schema")
    check(data["batch"] == "cost07" and data["state"] == "passed"
          and data["rawAccess"] is False and replay_phase.screen(data["points"], 4096), "scope")
    number(data["hosts"], 0, 0, True)
    number(data["done"], 2, 2, True)
    oracle.validate_prechecks(data["checks"], 4096, data["pre"])
    number(data["maxCpu"], 0, 40)
    check(data["maxCpu"] < 40, "power")
    number(data["low"], 1536, data["pre"], True)
    check(set(data["blocks"]) == {"timing", "duplicate"}, "factor")
    return {k: crossover(rows, k) for k, rows in data["blocks"].items()}


def registration(d):
    check(type(d["registration"]) is list and len(d["registration"]) == 4, "registration")
    first, count, span, peak = d["registration"]
    return dict(firstMs=first, count=count, spanMs=span, preOpenPeakMiB=peak,
                preOpenDurationSec=d["preOpenSec"],
                preOpenMaxGapMs=d["segments"]["registration"]["gapMs"])


def diagnostic(d, passed):
    check(set(d) == {"segments", "costs", "slowest", "registration", "observedOpenMiB",
                     "calibration", "gapMs", "preOpenSec", "preOpenMinFree", "samplerError", "failedCycle"}, "diagnostic")
    segs = d["segments"]
    check(set(segs) == {"registration", *m.STAGES, "tail"}, "stages")
    maxima = []
    for key, seg in segs.items():
        check(set(seg) == {"gapMs", "samples", "invalid", "count", "spanMs", "missingCause",
                          "settledMiB"}, "window schema")
        if seg["missingCause"] == "unreached":
            check(not passed and all(v is None for k, v in seg.items() if k != "missingCause"), "missing")
            continue
        number(seg["samples"], 0, 100000, True)
        check(set(seg["invalid"]) <= {"no-instance", "no-positive-local"}, "poll reason")
        for count in seg["invalid"].values():
            number(count, 1, 100000, True)
        if seg["samples"] >= 2:
            check(seg["gapMs"] is not None, "missing interval")
        if seg["gapMs"] is not None:
            number(seg["gapMs"], .001, 1000 if passed else 240000)
            maxima.append(seg["gapMs"])
        if key == "tail":
            check(seg["missingCause"] == "no-window" and seg["count"] is None
                  and seg["spanMs"] is None and seg["settledMiB"] is None, "tail")
            continue
        number(seg["count"], 0, seg["samples"], True)
        number(seg["spanMs"], 0, 1000)
        cause = m.missing(seg["count"] < 5, seg["spanMs"] < 550)
        check(cause == seg["missingCause"] and (not passed or cause == "none"), "cause")
        if cause == "none" and key != "registration":
            number(seg["settledMiB"], .001, 6144)
        else:
            check(seg["settledMiB"] is None, "zero fill")
    check(d["gapMs"] == max(maxima, default=None), "gap")
    if d["observedOpenMiB"] is not None:
        number(d["observedOpenMiB"], .001, 6144)
    if segs["open"]["settledMiB"] is not None:
        check(segs["open"]["settledMiB"] == d["observedOpenMiB"], "open")
    if d["registration"] is not None:
        reg = registration(d)
        check(reg["count"] == segs["registration"]["count"]
              and reg["spanMs"] == segs["registration"]["spanMs"], "registration")
        if reg["firstMs"] is None:
            check(not passed and reg["preOpenPeakMiB"] is None and reg["count"] == 0
                  and reg["spanMs"] == 0, "absent registration")
        else:
            number(reg["firstMs"], .001, 240000)
            number(reg["preOpenPeakMiB"], .001, 6144)
        if passed or d["calibration"] is not None:
            oracle.validate_registration(reg, 0, d["preOpenMinFree"], [1], 1)
    if d["calibration"] is not None:
        import dir_windows
        check(d["calibration"] == dir_windows.calibration(d["gapMs"], d["registration"][3],
                                                          segs["open"]["settledMiB"]), "split")
    check(d["samplerError"] in (None, "wait", "duplicate", "guard", "pdh", "process"), "sampler")
    failed = d["failedCycle"]
    if d["samplerError"] is None:
        check(failed is None, "spurious failure")
    else:
        check(type(failed) is dict and set(failed) == {"elapsedMs", "completedMs"}, "failure")
        number(failed["elapsedMs"], 0, 240000)
        n = ("wait", "duplicate", "guard", "pdh", "process").index(d["samplerError"])
        parts = failed["completedMs"]
        check(type(parts) is list and len(parts) == 4 and parts[n:] == [None]*(4-n), "partial")
        for part in parts[:n]:
            number(part, 0, failed["elapsedMs"])
        check(sum(parts[:n]) <= failed["elapsedMs"]+.001, "failure clock")
    if passed:
        check(d["samplerError"] is None and d["registration"] is not None, "failure")
    if not d["costs"]:
        check(not passed and d["costs"] == {} and d["slowest"] is None
              and d["gapMs"] is None, "no samples")
        return
    check(set(d["costs"]) == set(m.FIELDS) and len(d["slowest"]) == len(m.FIELDS), "costs")
    for k, v in zip(m.FIELDS, d["slowest"]):
        lo, mid, hi = d["costs"][k]
        number(lo, 0, 240000)
        number(hi, lo, 240000)
        number(mid, lo, hi)
        number(v, max(0, lo-.001), hi+.001)
    check(sum(d["slowest"][1:-1]) <= d["slowest"][0]+.001, "wall components")
    check(abs(d["slowest"][0]-d["costs"]["cycle"][2]) <= .001, "slowest")


def preselection(row, floor=4096):
    check(replay_phase.screen(row["points"], floor) == (row["state"] != "unadmitted"), "decision")
    p = row["points"]
    return dict(count=len(p), elapsedMs=p[-1][0], locks=sum(not x[8] for x in p),
                host=sum(not x[6] for x in p), cpu=sum(x[7] >= 40 for x in p),
                free=m.span([x[1] for x in p]))


def no_entry(g, keys):
    check(g["state"] == "unadmitted" and set(g) == keys | {"points"}, "unadmitted")
    for k in ("hosts", "done"):
        number(g[k], 0, 0, True)


def render_group(g, label, order, dims, floor):
    keys = {"batch", "state", "hosts", "done", "rawAccess", "floor", "duplicate", "clean"}
    check(g["batch"] == label and g["clean"] is True and g["duplicate"] is True
          and g["rawAccess"] is False, "group")
    number(g["floor"], floor, floor, True)
    number(g["hosts"], 0, len(order), True)
    number(g["done"], 0, len(order), True)
    summary = dict(state=g["state"], screen=preselection(g, floor), accepted=0)
    if g["state"] == "unadmitted":
        no_entry(g, keys)
        return summary
    if g["state"] == "stopped":
        check(set(g) == keys | {"points", "reason", "checks", "pre", "low", "diagnostic"}
              and g["done"] == 0 and g["reason"] in phase.STOPS |
              {"calibration", "registration", "diagnostic", "submit-count", "census"}, "stop")
        if g["diagnostic"] is not None:
            oracle.validate_prechecks(g["checks"], floor, g["pre"])
            number(g["low"], 0, g["pre"], True)
            diagnostic(g["diagnostic"], False)
        if g["reason"] == "calibration":
            cal = g["diagnostic"]["calibration"]
            check(cal["gapExceeded"] or cal["preOpenNotLower"], "calibration")
        if g["reason"] == "short-window":
            check(any(x["missingCause"] in ("span", "count", "both")
                      for x in g["diagnostic"]["segments"].values()), "short")
        return dict(summary, reason=g["reason"])
    check(g["state"] == "passed" and set(g) == keys | {"points", "entries", "match", "elapsed"}
          and g["match"] is True, "passed")
    entries = g["entries"]
    check(len(entries) == g["done"] == g["hosts"] == len(order)
          and [x["variant"] for x in entries] == list(order), "order")
    number(g["elapsed"], .001, 900)
    check(g["elapsed"] < 900 and replay_phase.screen(g["points"], floor), "time")
    demands = []
    for x in entries:
        check(set(x) == {"variant", "sample", "execution", "nodes", "batches", "diagnostic", "ready"}
              and x["execution"] == "default", "entry")
        diag = x["diagnostic"]
        diagnostic(diag, True)
        sample = x["sample"]
        row = sample["row"]
        demands.append(phase.validate(sample, x["variant"], dims, floor))
        check(sum(segment["samples"] for segment in diag["segments"].values())
              == row["samples"], "sample total")
        check(x["ready"] == diag["registration"] and diag["gapMs"] == row["gapMs"]
              and all(diag["segments"][k]["settledMiB"] == row[k] for k in m.STAGES), "agreement")
        replay_dir06.registration(x["ready"], row, order == "DD")
        if order == "DD":
            check(diag["calibration"] is not None and x["batches"] == [], "calibration")
        else:
            check(diag["calibration"] is None and 1 <= len(x["batches"]) <= 4096, "timing")
            for count in x["batches"]:
                number(count, 0, 4096, True)
        if x["variant"] == "T":
            replay_dir06.n.records(x["nodes"], dims, sample["trace"])
        else:
            check(x["nodes"] is None, "unexpected trace")
    if order == phase.ORDER:
        for a, b in zip(entries[::2], entries[1::2]):
            phase.paired(a["sample"], b["sample"])
            check(len(a["batches"]) == len(b["batches"]), "submits")
        summary["attribution"] = all(replay_dir06.node_gate(x, dims) for x in entries if x["variant"] == "T")
    return dict(summary, demand=max(demands), accepted=len(entries))


def compare(d):
    check(d["batch"] == "census07" and d["rawAccess"] is False, "experiment")
    number(d["hosts"], 0, 0, True)
    report = dict(screen=preselection(d), state=d["state"], supportsRevision=False)
    common = {"batch", "hosts", "rawAccess", "state", "done"}
    if d["state"] == "unadmitted":
        no_entry(d, common)
        return report
    check(set(d) == common | {"pre", "low", "checks", "points", "blocks", "maxCpu"}
          and d["state"] == "passed" and set(d["blocks"]) == {"exclusive"}, "scope")
    number(d["done"], 1, 1, True)
    number(d["maxCpu"], 0, 40)
    check(d["maxCpu"] < 40, "cpu")
    number(d["low"], 1536, d["pre"], True)
    oracle.validate_prechecks(d["checks"], 4096, d["pre"])
    ab = crossover(d["blocks"]["exclusive"], "exclusive")
    a, b = ab["A"], ab["B"]
    maxima = {arm: max(max(x["cycles"]) for tag, x in zip(m.ORDER, d["blocks"]["exclusive"])
                       if tag == arm) for arm in "AB"}
    support = (b["short"] == 0 and maxima["B"] <= 250
               and (maxima["A"] > maxima["B"] or a["short"] > b["short"]))
    report.update(crossover=ab, supportsRevision=support)
    return report


def history():
    previous = L.read(L.HERE / "dir06.json")
    canonical = json.dumps(previous, sort_keys=True, separators=(",", ":")).encode()
    check(hashlib.sha256(canonical).hexdigest() == PRIOR, "sealed record changed")
    replay_dir06.replay(previous)
    # Cross-check the in-memory model constants against the sealed, published rows.
    for entry, snapshot in zip(L.read(L.HERE / "staged.json")["tiers"][:2],
                               iir07.STAGED_HISTORY.values(), strict=True):
        for k, value in snapshot.items():
            check(entry["row"][k] == (list(value) if k == "dims" else value), "model history")
    sample = L.read(L.HERE / "phase.json")["low"][0]["samples"][1]
    check(sample["after"] == list(iir07.PHASE12_TRACE["after"]), "after")
    for stage in sample["trace"]:
        for k, value in iir07.PHASE12_TRACE[stage["stage"]].items():
            check(stage[k] == (list(value) if isinstance(value, tuple) else value), "trace history")
    check(tuple(tuple(g["result"][k] for k in ("batch", "state", "reason", "hosts", "done"))
                for g in previous["groups"]) == iir07.DIR06_EVIDENCE["groups"], "sealed groups")


def replay(bundle):
    history()
    check(set(bundle) == {"base", "groups", "census"} and bundle["base"] == "8f410ba", "baseline")
    output = dict(cost=cost(L.read(L.HERE / "cost07.json")), rawRuns=0)
    groups = bundle["groups"]
    check(type(groups) is list and 1 <= len(groups) <= 4, "groups")
    first = render_group(groups[0], "ready07", "DD", oracle.DIMS_4, 4096)
    check(first["state"] == "unadmitted", "old gate")
    output["ready07"] = first
    result = compare(bundle["census"])
    output["census"] = result
    d4 = d12 = d24 = 0
    last_ok = result["supportsRevision"]
    for i, (name, dims) in enumerate(zip(("cal07", "dt07-12", "dt07-24"),
                                         (oracle.DIMS_4, *L.DIMS[:2])), 1):
        if not last_ok:
            check(len(groups) == i, "no escalation")
            break
        check(len(groups) > i, "missing group")
        floor = 4096 if i < 3 else budgets(d4, d12)["medium"]
        current = render_group(groups[i], name, "DD" if i == 1 else phase.ORDER, dims, floor)
        output[name] = current
        last_ok = current["state"] == "passed"
        if last_ok:
            if i == 1:
                d4 = current["demand"]
            elif i == 2:
                d12 = current["demand"]
            else:
                d24 = current["demand"]
    output["targetFloor"] = budgets(max(1, d4), d12, d24)["high"]
    return output


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE / "dir07.json")), indent=2))
