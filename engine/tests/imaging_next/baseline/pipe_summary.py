"""Anonymous block replay. No filesystem access except the two explicit input files."""

import json
import random
import sys
from fractions import Fraction as F
from functools import cache
from pathlib import Path
from statistics import median

import overlap_summary as ref
import pipe_plan as plan
import wire_summary as wire
from raw_checks import check


def parse(records, phase):
    try:
        return wire.parse(records, phase, plan, pipe=True)
    except StopIteration:
        check(False, "truncated batch")


def stops(index, count):
    check(type(index) is list and len(index) == count, "stop count")
    prev = None
    for i, r in enumerate(index, 1):
        ref.nums(r, 4)
        seq, phase, reason, n = r
        check(seq == i and phase <= 2 and reason <= 2 and n <= [2, 8, 96][phase], "stop index")
        check(not (reason == prev == 1), "rollback")
        prev = reason


@cache
def draws():
    rng = random.Random(12403)
    cells = [
        [i for i, (s, _) in enumerate(plan.matrix()) if i % 4 == j and s == seq]
        for j in range(4)
        for seq in ("ABBA", "BAAB")
    ]
    check(all(len(c) == 3 for c in cells), "balance")
    return [tuple(c[rng.randrange(3)] for c in cells for _ in c) for _ in range(10000)]


def stats(v):
    ordered = sorted(v)
    ranks = [ordered.index(x) for x in v]
    # Rank once, preserving exact rational arithmetic for the middle pair.
    means = {(i, j): (x + y) / 2 for i, x in enumerate(ordered) for j, y in enumerate(ordered) if i <= j}
    values = []
    for draw in draws():
        s = sorted(ranks[k] for k in draw)
        values.append(means[s[11], s[12]])
    values.sort()
    return [
        median(v),
        values[249],
        values[9749],
        *(
            median(x for x, (seq, _) in zip(v, plan.matrix(), strict=True) if seq == key)
            for key in ("ABBA", "BAAB")
        ),
    ]


def metric(blocks, arm, tier, kind):
    def times(d):
        rows = {
            "cold": d["warm"][:1],
            "warmup": d["warm"][1:],
            "all": d["warm"] + d["rows"],
            "total": d["warm"] + d["rows"],
        }.get(kind, d["rows"])
        return [s[tier] for s in rows]

    def q(xs):
        if kind in ("p50", "p95"):
            return ref.quantile(xs, kind == "p95")
        return F(sum(xs)) if kind == "total" else median(list(map(F, xs)))

    series = [
        [[times(d[arm]) for (m, _), d in block.items() if m == mode] for block in blocks] for mode in "AB"
    ]
    sides = [[[q(x) for x in pair] for pair in group] for group in series]
    a, b = [[sum(p) / 2 for p in side] for side in sides]
    diff = [(y - x) / 1000 for x, y in zip(a, b, strict=True)]
    ms = stats(diff)
    percentages = [100 * (y - x) / x for x, y in zip(a, b, strict=True)]
    pct = stats(percentages)
    mid, _, _, ab, ba = ms
    result = {
        "levels": [float(median(v) / 1000) for v in (a, b)],
        "ms_exact": list(map(str, ms)),
        "pct_exact": list(map(str, pct)),
        "ms": list(map(float, ms)),
        "pct": list(map(float, pct)),
        "images": [float(median(diff[i::4])) for i in range(4)],
        "images_exact": [str(median(diff[i::4])) for i in range(4)],
        "order_gap": 2 * abs(ab - ba) > abs(mid),
        "reversal": ab * ba < 0,
        "faster": sum(x < 0 for x in diff),
        "small": sum(x <= 1000 for p in sides[0] for x in p),
        "later": {
            order: [
                float(
                    median(
                        y - x for (x, y), (seq, _) in zip(side, plan.matrix(), strict=True) if seq == order
                    )
                    / 1000
                )
                for side in sides
            ]
            for order in ("ABBA", "BAAB")
        },
    }
    if kind in ("p50", "p95"):
        groups = {f"image{i}": list(range(i, 24, 4)) for i in range(4)}
        for order in ("ABBA", "BAAB"):
            groups[order] = [i for i, (s, _) in enumerate(plan.matrix()) if s == order]
        result["strata"] = {
            label: [
                float(median(values[i] for i in ids) / divisor)
                for values, divisor in ((a, 1000), (b, 1000), (diff, 1), (percentages, 1))
            ]
            for label, ids in groups.items()
        }
        xs = [[x for pair in group for x in pair] for group in series]
        result.update(
            hot=[sum(ref.drift(x) for x in v) for v in xs],
            cool=[sum(ref.drift(x[::-1]) for x in v) for v in xs],
            slow=[sum(t >= 500000 for x in v for t in x) for v in xs],
            maximum=[max(map(max, v)) / 1000 for v in xs],
        )
    return result


def aggregate(blocks):
    timing = {
        t: {
            a: {k: metric(blocks, a, i, k) for k in ("p50", "p95", "cold", "warmup", "all", "total")}
            for a in plan.ARMS
        }
        for i, t in enumerate(("first", "full"))
    }
    decision = wire.verdict(timing)
    for idx, (endpoint, d) in enumerate(timing.items()):
        for arm, group in d.items():
            if F(group["p95"]["ms_exact"][0]) > 15:
                decision["warnings"].append(f"{endpoint}/{arm}/tail_point")
        if max(map(F, d["O128"]["p50"]["images_exact"])) >= 0:
            decision["issues"].append(endpoint + "/image")
            if decision["endpoints"][idx] == "material_gain":
                decision["endpoints"][idx] = "uncertain"
            decision["material_gain"] = False
    volume = {}
    for arm in plan.ARMS:
        for mode in "AB":
            rows = [
                r
                for block in blocks
                for (m, _), d in block.items()
                if m == mode
                for r in d[arm]["receipts"][0]["pipe"]
            ]
            volume[arm + mode] = [
                len(rows),
                sum(r[2] for r in rows),
                sum(r[1] == 1 for r in rows),
                sum(r[1] == 2 for r in rows),
                sum(r[3] for r in rows if r[1] == 2),
            ]
    return {"timing": timing, "decision": decision, "volume": volume}


if __name__ == "__main__":
    path, phase, index, count = sys.argv[1:]
    stops(json.loads(Path(index).read_text(encoding="utf8")), int(count))
    blocks = parse(ref.read_records(Path(path)), phase)
    print(json.dumps(aggregate(blocks) if phase == "main" else {"pairs": len(blocks)}, allow_nan=False))
