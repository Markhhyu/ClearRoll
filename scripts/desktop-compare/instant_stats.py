"""P527. Reduce two complete anonymous timing batches without opening source files."""
from copy import deepcopy
from itertools import product
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import median
import sys


ARMS, BLOCKS = "TQR", range(6)
DRAG, NAV = "HPKI", "DBTN"
MORE = {"inputs", "held", "early"}
TOL = .012  # ms, allow independently rounded timestamps


class Invalid(ValueError):
    """Fixed messages only. Do not reproduce input values in failure reports."""


def check(ok, message):
    if not ok:
        raise Invalid(message)


def number(v):
    return type(v) in (float, int) and isfinite(v) and v >= 0


def times(record, names):
    check(all(number(record[name]) for name in names.split()), "invalid duration")


def q95(values):
    return sorted(values)[ceil(len(values) * .95) - 1]


def index(batch, kind, policies):
    check(batch["kind"] == kind and batch["pilot"] is False, "wrong experiment or pilot")
    expected = set(product(ARMS, BLOCKS, policies))
    result = {}
    for row in batch["rows"]:
        key = row["arm"], row["block"], row["policy"]
        check(type(row["block"]) is int and key in expected, "invalid or duplicate cell")
        expected.remove(key)
        times(row, "drain total")
        check(row["drain"] < row["total"], "drain outside run")
        result[key] = row
    check(not expected, "incomplete batch")
    return result


def gesture(row):
    policy = row["policy"]
    check(row["photo"] == "ABCCBA"[row["block"]], "wrong drag source")
    g = row["gesture"]
    times(g, "feedback release full prep edit export")
    anchors = g["anchors"]
    check(type(anchors) is int and anchors >= 0, "anchor count")
    if policy in "HP":
        check(anchors == 0, "unexpected preparation")
    if policy == "K":
        check(1 <= anchors <= 9 and (anchors == 9 or g["frames"][0]["i"] == 90)
              and (g["prep"] > 0) == (anchors > 1), "blind grid coverage")
    arrivals, frames = g["arrivals"], g["frames"]
    check(len(arrivals) == 91 and all(number(v) for v in arrivals)
          and arrivals == sorted(arrivals), "input clock")
    check(1 <= len(frames) <= 92 and frames[-1]["i"] == 90
          and frames[-1]["kind"] == "native", "missing exact release")
    waits, gaps, ages = [], [], []
    prev, generation, end = -1, 0, arrivals[0]
    for j, f in enumerate(frames):
        i, route = f["i"], f["kind"]
        times(f, "begin host end")
        check(type(i) is int and 0 <= i <= 90 and type(f["seq"]) is int
              and f["seq"] == j + 2 and type(f["generation"]) is int
              and f["generation"] > generation, "receipt sequence")
        check(route in ("native", "blend", "knot") and (policy in "KI" or route == "native"),
              "unexpected frame type")
        correction = i == prev == 90 and j == len(frames) - 1 and frames[j-1]["kind"] == "blend"
        check(prev < i or correction, "stale or repeated input")
        check(f["begin"] + TOL >= arrivals[i] and f["end"] > end
              and f["end"] + TOL >= f["begin"] + f["host"], "impossible frame time")
        # The first receipt at or beyond an input covers it. A second terminal
        # receipt closes the correction gap without counting another input.
        waits.extend(f["end"] - arrivals[k] for k in range(prev + 1, i + 1))
        ages.append(f["end"] - arrivals[i])
        gaps.append(f["end"] - end)
        prev, generation, end = i, f["generation"], f["end"]
    tail = 2 if len(frames) > 1 and frames[-2]["i"] == 90 else 1
    check(len(waits) == 91 and min(waits) >= 0 and
          abs(g["feedback"] - waits[-1]) <= TOL and
          abs(g["release"] - (end - arrivals[-1])) <= TOL and
          0 < g["feedback"] <= g["release"] + TOL and 0 < g["release"] < g["full"],
          "wrong terminal timing")
    # Blind preparation can overlap input delivery. Never add it twice.
    check(g["edit"] + TOL >= max(g["prep"], arrivals[-1] - arrivals[0] + g["full"] + g["export"])
          and row["total"] + TOL >= g["edit"] + row["drain"], "missing drag cost")
    result = {k: g[k] for k in ("feedback", "release", "full", "prep", "edit", "export", "anchors")}
    result.update(inputs=len(frames) - tail + 1, rendered=len(frames),
                  held=sum(f["end"] < arrivals[-1] for f in frames),
                  early=sum(f["end"] <= arrivals[0] + 250 for f in frames),
                  first=gaps[0], gap=max(gaps), tail_gap=max(gaps[-tail:]), last_gap=gaps[-1],
                  gaps50=sum(t > 50 for t in gaps), correction=gaps[-1] if tail == 2 else 0.,
                  wait50=median(waits), wait95=q95(waits), wait_max=max(waits),
                  age50=median(ages), age95=q95(ages), host=median(f["host"] for f in frames),
                  span=arrivals[-1] - arrivals[0], total=row["total"], drain=row["drain"])
    for kind in ("native", "blend", "knot"):
        result[kind] = sum(f["kind"] == kind for f in frames)
    return result


def navigation(row):
    steps = row["steps"]
    check([s["photo"] for s in steps] == list("CB" if row["block"] % 2 else "BC"),
          "wrong navigation order")
    result = {}
    fields = "open decode live full solve total display"
    for step in steps:
        times(step, fields)
        check(0 < step["open"] < step["live"] < step["full"] <= step["total"] + TOL
              and step["display"] > 0 and step["open"] + step["display"] <= step["live"] + TOL
              and step["decode"] <= step["live"] + TOL and step["solve"] <= step["total"] + TOL,
              "impossible navigation time")
        result[step["photo"]] = {k: step[k] for k in fields.split()}
    check(row["total"] + TOL >= row["drain"] + sum(s["total"] for s in steps),
          "missing navigation cost")
    return result


def paired(key, values, base):
    diffs = [x - y for x, y in zip(values, base, strict=True)]
    pcts = [100 * d / y if y else None for d, y in zip(diffs, base, strict=True)]
    return dict(diffs=diffs, delta=median(diffs), pcts=pcts,
                pct=median(pcts) if None not in pcts else None,
                wins=sum(x > 0 if key in MORE else x < 0 for x in diffs),
                ties=diffs.count(0))


def aggregate(runs, base):
    out = dict(runs=runs, median={}, p95={}, worst={}, pairs={})
    for key in runs[0]:
        series = [r[key] for r in runs]
        out["median"][key] = median(series)
        out["p95"][key] = q95(series)
        out["worst"][key] = (min if key in MORE else max)(series)
        out["pairs"][key] = paired(key, series, [r[key] for r in base])
    return out


def analyze(drag, nav):
    d = {key: gesture(r) for key, r in index(drag, "drag", DRAG).items()}
    n = {key: navigation(r) for key, r in index(nav, "nav", NAV).items()}
    report = dict(drag={}, nav={})
    for a in ARMS:
        g = {p: [d[a, i, p] for i in BLOCKS] for p in DRAG}
        report["drag"][a] = {p: aggregate(g[p], g["H"]) for p in DRAG}
        report["nav"][a] = {
            p: {s: aggregate([n[a, i, p][s] for i in BLOCKS], [n[a, i, "D"][s] for i in BLOCKS])
                for s in "BC"} for p in NAV}
    return report


def self_check(drag, nav):
    """Reject mutations in memory. No images or extra runs are needed."""
    def reject(fn, *args):
        try:
            fn(*args)
        except Invalid:
            return
        raise Invalid("mutation not rejected")

    for batch, kind, policies in ((drag, "drag", DRAG), (nav, "nav", NAV)):
        rows = batch["rows"]
        reject(index, dict(batch, pilot=True), kind, policies)
        reject(index, dict(batch, rows=rows[:-1]), kind, policies)
        reject(index, dict(batch, rows=rows[:-1] + rows[:1]), kind, policies)
    original = next(r for r in drag["rows"] if r["policy"] == "H")
    for key, value in (("i", 91), ("seq", 0), ("generation", 0), ("kind", "blend"),
                       ("begin", -1), ("end", float("nan"))):
        r = deepcopy(original)
        r["gesture"]["frames"][-1][key] = value
        reject(gesture, r)
    for key in ("feedback", "release", "edit"):
        r = deepcopy(original)
        r["gesture"][key] = 0
        reject(gesture, r)
    r = deepcopy(nav["rows"][0])
    r["steps"].reverse()
    reject(navigation, r)
    r["steps"].reverse()
    r["steps"][0]["full"] = 0
    reject(navigation, r)
    check(q95(list(range(1, 92))) == 87, "nearest rank")
    p = paired("inputs", [2, 3, 6, 8, 9, 12], [1, 3, 3, 4, 3, 6])
    check(p["wins"] == 5 and p["ties"] == 1 and p["pct"] == 100, "paired counts")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("instant_stats.py DRAG_JSON NAV_JSON OUTPUT_JSON")
    try:
        dpath, npath, output = map(Path, sys.argv[1:])
        a, b = [json.loads(p.read_text(encoding="utf-8-sig")) for p in (dpath, npath)]
        result = analyze(a, b)
        self_check(a, b)
        text = json.dumps(result, indent=2, allow_nan=False)
        with output.open("x", encoding="utf-8") as file:
            file.write(text + "\n")
        print("PASS 72 drag runs, 72 navigation runs, 144 visits, negative controls")
    except Invalid as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        raise SystemExit("invalid anonymous input or output unavailable") from None
