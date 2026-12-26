"""Offline DIR-06 evidence gates. No host, GPU or input discovery."""
import hashlib
import json
from statistics import median

import dir_nodes as n
import ladder as L
import phase
import replay_phase
import target_screen
import test_dir_oracle as oracle
from ladder import check, number


def locations(index):
    rows = index["req"]
    names = dict(enumerate(oracle.REQUIRED_SITES, 1))
    result = []
    for j, name in names.items():
        r = rows[j]
        result.append(dict(site=name, frame=1, round=1 if j <= 4 else 2,
                           branch=("apply_corr", "same", "inter")[(j-1) % 3],
                           component=r["part"], alloc_seq=r["seq"], requested=r["request"],
                           capacity=r["capacity"], live=r["capacity"], free=r["idle"],
                           pending=r["pending"], persistent=r["persistent"], alloc_bytes=r["block"],
                           resident=r["registered"], batch_serial=r["batch"], submit_serial=r["completed"],
                           tied_set=[names[k] for k in names if rows[k]["request"] == r["request"]]))
    return result


def node_gate(entry, dims):
    data = entry["nodes"]
    trace = entry["sample"]["trace"]
    index = n.records(data, dims, trace)
    external = max(r["request"] for j, r in index["req"].items() if j not in range(1, 8))
    verdict = oracle.evaluate_attribution_gate(locations(index), dims, trace[0]["peaks"][1], external)
    attrs = n.attribution(index, dims)
    return attrs["eligible"] and verdict["allowFirConsume"] and all(
        n.lifetime(data, j)["nextAlloc"] is None for j in (2, 5))


BASE = {"batch", "floor", "hosts", "done", "rawAccess", "state", "points", "clean"}


def probe_pairs(rows, dims):
    """Matched instrumented pairs only. Reject a displaced whole-frame peak too."""
    check([x["variant"] for x in rows] == list("TOOT"), "probe order")
    drops = []
    for a, b in zip(rows[::2], rows[1::2]):
        t, o = (a, b) if a["variant"] == "T" else (b, a)
        check(node_gate(t, dims), "control attribution")
        for site in (2, 5):
            life = n.lifetime(o["nodes"], site)
            check(life["nextAlloc"] is not None and life["release"] < life["nextAlloc"], "early release")
        drop = max(p[4] for p in t["nodes"]["req"]) - max(p[4] for p in o["nodes"]["req"])
        check(drop >= oracle.plane_bytes(dims) - 4096, "drop")
        drops.append(drop)
    return drops


def device_metrics(rows):
    """Numeric condition only. No authorization to run, change defaults or skip quality gates."""
    check([x["variant"] for x in rows] == list("DCCDDCCD"), "plain order")
    pairs = []
    for a, b in zip(rows[::2], rows[1::2]):
        d, c = (a, b) if a["variant"] == "D" else (b, a)
        pairs.append((d["sample"]["row"], c["sample"]["row"]))
    deltas = {k: [c[k] - d[k] for d, c in pairs] for k in ("heapPeak", "peak", "free")}
    dmax, cmax = (max(pair[i]["rpcMs"]["export_frame"] for pair in pairs) for i in (0, 1))
    tail = 100 * (cmax - dmax) / dmax
    benefit = (max(deltas["heapPeak"]) < 0 and max(deltas["peak"]) < 0
               and min(deltas["free"]) > 0 and tail <= 5)
    return dict(delta=deltas, tailExportDeltaPct=round(tail, 4), deviceBenefit=benefit)


def group(g, name, dims, floor, order, mode="default"):
    for prefix, expected in (("probe", "TOOT"), ("plain", "DCCDDCCD")):
        if name.startswith(prefix) or order == expected:
            check(name in (prefix, prefix+"12", prefix+"24") and order == expected
                  and mode == "default", "candidate group")
    check(g["batch"] == "dir06-" + name and g["clean"] is True and g["rawAccess"] is False, "scope")
    number(g["floor"], floor, floor, True)
    number(g["hosts"], 0, len(order), True)
    number(g["done"], 0, len(order)//2, True)
    ok = replay_phase.screen(g["points"], floor)
    if not ok:
        check(set(g) == BASE and g["state"] == "unadmitted" and g["hosts"] == g["done"] == 0, "screen")
        return {"state": "unadmitted", "demand": 0, "allow": False}
    if g["state"] == "stopped":
        check(set(g) == BASE | {"checks", "reason", "pre", "low"} and g["done"] == 0, "partial")
        L.prechecks(g["checks"], floor)
        number(g["pre"], floor, g["checks"][-1][1], True)
        number(g["low"], 0, g["pre"], True)
        check(max([g["pre"]] + [p[1] for p in g["checks"]]) -
              min([g["pre"]] + [p[1] for p in g["checks"]]) <= 256, "jitter")
        check(g["reason"] in phase.STOPS | {"submit-count", "drop", "refs", "fp32", "registration", "calibration"}, "stop")
        return dict(state="stopped", reason=g["reason"], demand=0, allow=False)
    check(set(g) == BASE | {"entries", "match", "elapsed"} and g["state"] == "passed"
          and g["match"] is True, "schema")
    rows = g["entries"]
    check(g["hosts"] == len(rows) == len(order) == 2*g["done"] and
          "".join(x["variant"] for x in rows) == order, "order")
    number(g["elapsed"], .001, 900)
    check(g["elapsed"] < 900, "deadline")
    demand = 0
    for x in rows:
        check(set(x) == {"execution", "variant", "sample", "batches", "nodes", "ready"}
              and x["execution"] == mode and x["variant"] in ("D", "T", "O", "C"), "entry")
        traced = x["variant"] in ("T", "O")
        sample = x["sample"]
        phase.validate(sample, "T" if traced else "D", dims, floor)
        r = sample["row"]
        demand = max(demand, r["peak"], r["preflightFree"] - r["free"])
        registration(x["ready"], r, name == "ready4")
        batches = x["batches"]
        check(type(batches) is list and len(batches) <= 4096 and
              bool(batches) == ("T" in order), "timing")
        for value in batches:
            number(value, 0, 4096, True)
        if batches:
            check(max(batches) >= 1, "empty")
        if traced:
            n.records(x["nodes"], dims, sample["trace"])
        else:
            check(x["nodes"] is None, "unexpected trace")
    for a, b in zip(rows[::2], rows[1::2]):
        check(len(a["batches"]) == len(b["batches"]), "submit-count")
        if order == phase.ORDER:
            phase.paired(a["sample"], b["sample"])
    allow = order == phase.ORDER and all(node_gate(x, dims) for x in rows if x["variant"] == "T")
    result = dict(state="passed", pairs=g["done"], demand=demand, allow=allow,
                  free=min(x["sample"]["row"]["free"] for x in rows),
                  gap=round(max(x["sample"]["row"]["gapMs"] for x in rows), 3))
    if order == "TOOT":
        result["requestDropBytes"] = probe_pairs(rows, dims)
    elif order == "DCCDDCCD":
        result.update(device_metrics(rows))
    return result


def registration(readings, row, calibration):
    check(type(readings) is list and len(readings) == 4, "registration")
    first, points, span, peak = readings
    number(first, .001, 1000)
    number(points, 5, 100, True)
    number(span, 550, 1000)
    number(peak, .001, row["peak"])
    if calibration:
        check(row["gapMs"] <= 250 and peak < row["open"], "calibration")


PRIOR = "1f3a2c1a2f86036f3d2a054bc9f2d4c4015664bff57ae6e6b566701b788c0ea0"
# Each row describes a distinct sealed failure, never a source of surviving pairs.
STOPS = (
    ("dt12", 1, "other", "io-close"),
    ("pack12", 1, "other", "io-close"),
    ("dt12dll", 2, "short-window", "open-window"),
    ("dt12mem", 4, "short-window", "open-window"),
    ("ready4", 1, "calibration", "gap-or-preopen"),
)


def failed_groups(groups):
    check(type(groups) is list and len(groups) == len(STOPS), "sealed")
    for record, (label, hosts, reason, diagnostic) in zip(groups, STOPS):
        check(set(record) == {"result", "diagnostic", "registration"}
              and record["diagnostic"] == diagnostic, "diagnostic")
        g = record["result"]
        check(g["state"] == "stopped" and g["reason"] == reason and g["hosts"] == hosts, "history")
        probe = label == "ready4"
        group(g, label, (2400, 1668) if probe else L.DIMS[0], 4096, "DD" if probe else phase.ORDER)
        oracle.validate_prechecks(g["checks"], 4096, g["pre"])
        check(g["low"] >= 1536, "unexplained pressure")
        if probe:
            # Only this screen was retained. Do not reconstruct which term failed later.
            registration(record["registration"], dict(peak=6144), False)
        else:
            check(record["registration"] is None, "not recorded")


def replay(bundle):
    history = L.read(L.HERE / "phase.json")
    previous = json.dumps(history, sort_keys=True, separators=(",", ":")).encode()
    check(hashlib.sha256(previous).hexdigest() == PRIOR, "history")
    replay_phase.replay(history)
    check(set(bundle) == {"baseline", "groups", "target", "survey", "pdh"}
          and bundle["baseline"] == "e539109", "schema")
    failed_groups(bundle["groups"])
    survey = bundle["survey"]
    check(set(survey) == {"read", "near", "unknown", "above", "below", "bayer", "unchanged", "clean"}
          and survey["unchanged"] is True and survey["clean"] is True, "survey")
    for key in ("read", "above", "bayer"):
        number(survey[key], 312, 312, True)
    for key in ("near", "below", "unknown"):
        number(survey[key], 0, 0, True)
    pdh = bundle["pdh"]
    check(type(pdh) is list and len(pdh) == 4, "meter")
    costs = []
    for rec, count in zip(pdh, (4, 2, 2, 4)):
        check(type(rec) is list and len(rec) == 2, "meter")
        number(rec[0], count, count, True)
        times = rec[1]
        check(type(times) is list and len(times) == 20, "count")
        for val in times:
            number(val, 0, 1000)
        costs.append([round(median(times), 3), round(max(times), 3)])
    screen = bundle["target"]
    check(set(screen) == BASE and screen["batch"] == "dir06-target" and screen["clean"] is True
          and screen["rawAccess"] is False, "screen")
    for k in ("hosts", "done"):
        number(screen[k], 0, 0, True)
    required = max(target_screen.floor(), oracle.high_tier_floor(0, 2715))
    number(screen["floor"], required, required, True)
    result = target_screen.evaluate(screen["points"], required)
    check(result["state"] == screen["state"] != "pending", "screen verdict")
    return dict(stopped=len(STOPS), pairs=0, candidateAllowed=False, nativeA=0,
                survey=survey, meteringMedianMaxMs=costs, screen=result)


if __name__ == "__main__":
    print(json.dumps(replay(L.read(L.HERE / "dir06.json")), indent=2))
