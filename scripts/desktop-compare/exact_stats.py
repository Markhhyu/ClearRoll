"""K916 paired statistics from two complete, non-pilot batches (stdlib only)."""
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import median
import sys

from summarize import ORDERS, sensor_identity


ARMS = "TQR"
DRAG = "HLXK"
NAV = "EDB"
BLOCKS = range(6)
TOL = .012  # ms, accommodate timestamps rounded separately
MORE = {"inputs", "held", "rendered"}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def number(x):
    return type(x) in (int, float) and isfinite(x) and x >= 0


def times(record, keys):
    for k in keys.split():
        check(number(record[k]), "invalid time " + k)


def q95(xs):
    return sorted(xs)[ceil(.95 * len(xs)) - 1]


def scheduled(policies):
    orders = (("EDB", "DBE", "BED", "BDE", "DEB", "EBD") if policies == NAV else
              ("HLKX", "LXHK", "XKLH", "KHXL", "HXKL", "LKXH"))
    return [(i, a, p) for i, arms in enumerate(ORDERS) for a in arms
            for p in orders[(i+2*ARMS.index(a)) % 6]]


def index(batch, policies):
    kind = "nav" if policies == NAV else "drag"
    check(batch["kind"] == kind and batch["pilot"] is False and
          number(batch["seconds"]) and batch["seconds"] > 0 and batch["binary"],
          "wrong batch or pilot")
    device = sensor_identity(batch["before"])
    check(len(batch["loads"]) == 6 and sensor_identity(batch["after"]) == device, "device")
    for i, (block, gpu, cpu) in enumerate(batch["loads"]):
        check(block == i and sensor_identity(gpu, gated=True) == device and number(cpu)
              and cpu <= 100, "load")
    backends, rows = {}, {}
    for row in batch["rows"]:
        block, arm, policy = key = row["block"], row["arm"], row["policy"]
        check(type(block) is int and key not in rows, "duplicate or invalid block")
        check(row["backend"] and backends.setdefault(arm, row["backend"]) == row["backend"]
              and (arm == "T" or device[0] in row["backend"][0]), "backend")
        times(row, "total drain close ready peak")
        check(0 < row["drain"] <= row["close"] < row["total"]-row["ready"], "shutdown")
        idle = row["idle"]
        check(not any(idle[k] for k in ("in_flight", "pending", "cache_bytes", "cache_entries",
                                        "estimated_in_flight_bytes", "hits", "joins")), "prefetch")
        trace = row["trace"]
        check(all(type(trace[k]) is int and trace[k] >= 0 for k in ("lazy", "transient", "fast"))
              and (trace["lazy"] > 0) == (policy in ("D", "B"))
              and (trace["transient"] > 0) == (policy == "X"), "native path")
        g = row.get("gesture", {})
        n = len(g.get("frames", []))
        check(trace["transient"] == (n+1 if policy == "X" else 0)
              and trace["lazy"] == {"B": 7, "D": 5}.get(policy, 0)
              and trace["fast"] == (g["anchors"]+2 if policy == "K"
                                     else n-2 if policy == "L" else n), "native path count")
        check("start" in row["checks"] and all(number(x) and x <= 1 for x in row["checks"].values()),
              "GPU evidence")
        rows[key] = row
    check(list(rows) == scheduled(policies), "missing cell or changed order")
    return rows


def process(row):
    return {k: row[k] for k in ("ready", "drain", "close", "peak")}


def gesture(row):
    g = row["gesture"]
    times(g, "feedback release full prep edit")
    ready, frames = g["arrivals"], g["frames"]
    check(len(ready) == 91 and all(number(v) and v + TOL >= i * 1000 / 60
          for i, v in enumerate(ready)) and ready == sorted(ready), "arrival clock")
    is_grid = row["policy"] == "K"
    times(g, "export check_ms")
    anchors = g["anchors"]
    check(type(anchors) is int and anchors in ((9, 17, 33) if is_grid else (0,))
          and g["anchor_bytes"] == anchors * 1920 * 1280 * 4 and (g["prep"] > 0) == is_grid,
          "anchor preparation")
    check(row["sent"] == len(frames) + 2 and set(row["checks"]) == {"start", "Afull"},
          "drag receipts")
    n_tail = 2 if is_grid else 1
    check(len(frames) > n_tail and [z["i"] for z in frames[-n_tail:]] == [90] * n_tail,
          "missing release")
    gaps, waits, ages = [], [], []
    prev, last = -1, ready[0]
    for j, z in enumerate(frames):
        i = z["i"]
        correction = is_grid and j == len(frames) - 1
        check(type(i) is int and 0 <= i <= 90 and
              (i == prev == 90 if correction else prev < i), "frame order")
        prefix = ("H" if j == len(frames)-1 else
                  {"H": "H", "L": "L", "X": "H", "K": "K"}[row["policy"]])
        check(z["key"] == prefix + str(i) and z["seq"] == j+2 and
              z["generation"] == z["seq"] + anchors, "incorrect generation or frame")
        times(z, "begin end host display")
        display = z["display"]
        check(display > 0 and z["begin"] + TOL >= ready[i] and
              z["end"] > last and z["end"] + TOL >= z["begin"] + z["host"] + display,
              "frame time")
        if j:
            check(z["begin"] + TOL >= frames[j-1]["begin"], "dispatch order")
        check((z["engine"] is None if prefix == "K" else number(z["engine"])), "frame route")
        gaps.append(z["end"] - last)
        ages.append(z["end"] - ready[i])
        # Coverage of each input stops at its first feedback. In particular
        # K's second i=90 completes correction, not another user input.
        waits.extend(z["end"] - ready[k] for k in range(prev + 1, i + 1))
        prev, last = i, z["end"]
    check(len(waits) == 91 and min(waits) >= 0, "incomplete coverage")
    check(abs(g["feedback"] - waits[-1]) <= TOL and
          abs(g["release"] - (last - ready[-1])) <= TOL and
          g["feedback"] > 0 and g["feedback"] <= g["release"] + TOL and
          0 < g["release"] < g["full"] and
          g["edit"] + TOL >= g["prep"] + ready[-1] + g["full"] + g["check_ms"] + g["export"] and
          row["total"] + TOL >= g["edit"] + row["close"] + row["ready"],
          "release accounting")
    return dict(inputs=len(frames) - n_tail + 1, rendered=len(frames),
                held=sum(f["end"] < ready[-1] for f in frames),
                first=gaps[0], gap=max(gaps), tail_gap=max(gaps[-n_tail:]),
                last_gap=gaps[-1], gaps50=sum(v > 50 for v in gaps),
                feedback=g["feedback"], release=g["release"], full=g["full"],
                correction=gaps[-1] if is_grid else 0.,
                prep=g["prep"], edit=g["edit"], total=row["total"], export=g["export"],
                anchor_mib=g["anchor_bytes"]/2**20, check_ms=g["check_ms"],
                display=median(z["display"] for z in frames), **process(row),
                wait50=median(waits), wait95=q95(waits), wait_max=max(waits),
                age50=median(ages), age95=q95(ages),
                host=median(z["host"] for z in frames),
                jitter95=q95([v - i * 1000 / 60 for i, v in enumerate(ready)]))


def navigation(row):
    steps = row["steps"]
    check([s["photo"] for s in steps] == list("BC" if row["block"] % 2 == 0 else "CB"),
          "destination order")
    half = row["policy"] == "B"
    check(set(row["checks"]) == {"start"} and row["sent"] == (7 if half else 5), "navigation checks")
    out = {}
    seq = 1
    for step in steps:
        check(step["half"] is half and step["bayer_reused"] is half and
              step["hit"] is False and step["reuse"] is False, "navigation reuse")
        times(step, "first live full solve total open upgrade decode lookup diagnostic_ms")
        check(step["diagnostic_ms"] == 0 and step["open"] + TOL >= step["decode"] and
              0 < step["open"] < step["first"] <= step["live"] < step["full"] and
              step["total"] + TOL >= step["full"] + step["solve"], "navigation timing")
        check((0 < step["upgrade"] < step["live"] - step["first"]) if half else
              (step["upgrade"] == 0 and step["first"] == step["live"]), "source upgrade")
        m = {k: step[k] for k in ("first", "live", "full", "solve", "total", "decode",
                                   "open", "lookup", "upgrade")}
        stages = step["stages"]
        order = ["half", "live", "full"] if half else ["live", "full"]
        check(set(stages) == set(order), "missing stage")
        prev = step["open"]
        for i, key in enumerate(order):
            stage = stages[key]
            times(stage, "view display engine")
            seq += 1
            check(stage["seq"] == stage["generation"] == seq, "navigation frame order")
            done = step["first"] if key == "half" else step[key]
            if key == "live":
                prev += step["upgrade"]
            check(stage["view"] > 0 and stage["display"] > 0 and
                  done + TOL >= prev + stage["view"] + stage["display"], "stage timing")
            for k in ("view", "display", "engine"):
                m[key+"_"+k] = stage[k]
            prev = done
        m.update(process=row["total"], pair=row["pair"], **process(row))
        out[step["photo"]] = m
    times(row, "pair")
    check(row["total"] - row["ready"] - row["close"] + TOL >= row["pair"] and
          row["pair"] + TOL >= sum(s["total"] for s in steps), "navigation total")
    return out


def comparison(series, base, name):
    diffs = [x - y for x, y in zip(series, base, strict=True)]
    changes = [100*(x/y - 1) for x, y in zip(series, base, strict=True) if y]
    return dict(diffs=diffs, delta=median(diffs),
                pct=median(changes) if len(changes) == len(base) else None,
                wins=sum(v > 0 if name in MORE else v < 0 for v in diffs),
                ties=diffs.count(0))


def aggregate(runs, baseline, drag):
    result = dict(median={}, worst={}, p95={}, pairs={}, runs=runs)
    for k in runs[0]:
        xs = [v[k] for v in runs]
        check(all(isfinite(x) for x in xs), "non-finite statistic " + k)
        result["median"][k] = median(xs)
        result["p95"][k] = q95(xs)
        result["worst"][k] = (min if k in MORE else max)(xs)
        if k in baseline[0]:
            result["pairs"][k] = comparison(xs, [v[k] for v in baseline], k)
    if drag:
        worst = result["worst"]
        gates = dict(inputs=worst["inputs"] >= 81, feedback=worst["feedback"] <= 33.4,
                     release=worst["release"] <= 50, tail_gap=worst["tail_gap"] <= 50)
    else:
        def pct(k):
            return result["pairs"][k]["pct"]
        gates = dict(first=result["median"]["first"] <= 250, live=pct("live") <= -20 + 1e-10,
                     full=pct("full") <= 5 + 1e-10, total=pct("total") <= 5 + 1e-10)
        result["first_all"] = result["worst"]["first"] <= 250
    # These are timing gates only. Independent full-image validation remains mandatory.
    gates["pass"] = all(gates.values())
    result["gates"] = gates
    return result


def analyze(drag, nav):
    d, n = index(drag, DRAG), index(nav, NAV)
    check(len({r["gesture"]["anchors"] for r in d.values() if r["policy"] == "K"}) == 1,
          "grid size drift")
    check(drag["hz"] == nav["hz"] > 1 and drag["binary"] == nav["binary"], "setup changed")
    check(sensor_identity(drag["before"]) == sensor_identity(nav["before"]), "device changed")
    check(0 < drag["seconds"] + nav["seconds"] < 1500, "combined budget")
    check(all(d[0, a, "H"]["backend"] == n[0, a, "E"]["backend"] for a in ARMS),
          "backend changed between batches")
    result = dict(drag={}, nav={}, seconds=drag["seconds"]+nav["seconds"], hz=drag["hz"])
    for a in ARMS:
        drags = {p: [gesture(d[i, a, p]) for i in BLOCKS] for p in DRAG}
        result["drag"][a] = {p: aggregate(drags[p], drags["H"], True) for p in DRAG}
        steps = {p: [navigation(n[i, a, p]) for i in BLOCKS] for p in NAV}
        result["nav"][a] = {
            p: {photo: aggregate([s[photo] for s in steps[p]],
                                 [s[photo] for s in steps["E"]], False)
                for photo in "BC"} for p in NAV}
    result["timing_pass"] = dict(
        drag={p: all(result["drag"][a][p]["gates"]["pass"] for a in ARMS) for p in DRAG},
        nav={p: all(result["nav"][a][p][t]["gates"]["pass"]
                    for a in ARMS for t in "BC") for p in NAV})
    return result


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("exact_stats.py DRAG_COMPLETE NAV_COMPLETE OUTPUT_JSON")
    a, b, output = map(Path, sys.argv[1:])
    summary = analyze(json.loads(a.read_text(encoding="utf-8-sig")),
                      json.loads(b.read_text(encoding="utf-8-sig")))
    text = json.dumps(summary, indent=2, allow_nan=False)
    with output.open("x", encoding="utf8") as stream:
        stream.write(text + "\n")
    print("K916 timing gates", summary["timing_pass"])
