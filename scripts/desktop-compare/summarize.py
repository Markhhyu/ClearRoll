"""Reduce only complete crossover batches. No local paths or raw device identifiers."""
from collections import defaultdict
import itertools
import json
import math
from pathlib import Path
from statistics import median
import sys

ORDERS = ("TQR", "QRT", "RTQ", "RQT", "QTR", "TRQ")


def check(value, condition):
    if not value:
        raise ValueError(condition)


def planned():
    return [(mode, i, arm) for mode in ("resident", "upload", "transfer")
            for i, order in enumerate(ORDERS) for arm in order
            if mode != "transfer" or arm == "T"]


def reduce_report(report):
    rows = report["rows"]
    check(not report["pilot"], "pilot")
    check([(x["mode"], x["block"], x["arm"]) for x in rows] == planned(), "order or count")
    check(len(set(row["hz"] for row in rows)) == 1, "display mode changed")
    check(all(row["endpoint"] == "fence" for row in rows), "mixed endpoints")
    check(len(report["loads"]) == 18, "sensor coverage")
    hz = rows[0]["hz"]
    samples = defaultdict(list)
    checked = 0
    for row in rows:
        readings = row["timing"]
        check(len(readings) == 48 and len(row["warm"]) == 4, "incomplete timing")
        check(all(math.isfinite(x) and x > 0 for x in readings), "nonpositive timing")
        check([x["step"] for x in row["checks"]] == [0, 1, 4, 52], "missing checks")
        check(all(x["maximum"] <= 1 and x["above_one"] == 0 for x in row["checks"]), "pixels")
        checked += len(row["checks"])
        check(row["p50"] == median(readings) and row["p95"] == sorted(readings)[45], "percentile")
        check(row["peak"] == max(readings) and row["stalls"] == sum(x > 50 for x in readings), "tail")
        samples[row["mode"] + "-" + row["arm"]].append(row)
    results = {}
    for label, group in samples.items():
        results[label] = dict(
            **{k: round(median(t[k] for t in group), 3) for k in ("first", "total", "p50", "p95")},
            peak=max(t["peak"] for t in group), stalls=sum(t["stalls"] for t in group),
            processes=[min(t["usage"]["processes"] for t in group),
                       max(t["usage"]["processes"] for t in group)],
            private=round(median(t["usage"]["private_mib"] for t in group), 1),
            # RSS can count shared pages repeatedly across processes.
            rss=round(median(t["usage"]["rss_mib"] for t in group), 1),
            p95s=[t["p95"] for t in group])
    pairs = {}
    for mode in ("resident", "upload"):
        for arm in "QR":
            name = mode + "-" + arm
            values = [a - b for a, b in zip(results[name]["p95s"], results[mode + "-T"]["p95s"], strict=True)]
            # Exact enumeration of six-block pairs; descriptive only.
            boost = sorted(median(x) for x in itertools.product(values, repeat=6))
            pairs[name] = dict(delta=round(median(values), 3), faster=sum(x < 0 for x in values),
                               interval=[round(boost[math.ceil(q*len(boost))-1], 3) for q in (.025, .975)])
    return dict(runs=len(rows), steps=len(rows)*48, hz=hz, interval=round(1000/hz, 3),
                checked=checked, maximum=max(x["maximum"] for r in rows for x in r["checks"]),
                groups=results, pairs=pairs)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    report = json.loads(path.read_text(encoding="utf8"))
    result = reduce_report(report)
    print(json.dumps(result, indent=2))
    if len(sys.argv) > 2:
        with Path(sys.argv[2]).open("x", encoding="utf8") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
