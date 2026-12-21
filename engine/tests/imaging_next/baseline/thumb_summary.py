"""Replay only anonymous, complete attempts. Units in output are ms and percent."""

import json
import sys
from fractions import Fraction as F
from pathlib import Path
from statistics import median

import overlap_summary as ref
import pipe_summary as pipe
import thumb_plan as plan
import wire_summary as wire
from raw_checks import check


def parse(records, phase):
    try:
        blocks = wire.parse(records, phase, plan, pipe=True)
    except StopIteration:
        check(False, "truncated")
    for block in blocks:
        for data in block.values():
            for arm in data.values():
                if "receipts" in arm:
                    plan.bind(arm)
    return blocks


def groups():
    return {
        **{f"image{i}": list(range(i, 24, 4)) for i in range(4)},
        **{
            order: [i for i, (seq, _) in enumerate(plan.matrix()) if seq == order]
            for order in ("ABBA", "BAAB")
        },
    }


def sides(blocks, arm, extract):
    return [
        [[extract(d[arm]) for (m, _), d in block.items() if m == mode] for block in blocks] for mode in "AB"
    ]


def extra(blocks, arm, extract, percent=False):
    x, y = sides(blocks, arm, extract)
    a, b = [[F(sum(p), 2) / 1000 for p in group] for group in (x, y)]
    delta = [v - u for u, v in zip(a, b, strict=True)]
    result = {
        "levels": [median(a), median(b)],
        "ms": pipe.stats(delta),
        "strata": {k: [median(z[i] for i in ids) for z in (a, b, delta)] for k, ids in groups().items()},
        "maximum": [max(map(max, series)) / 1000 for series in (x, y)],
    }
    if percent:
        result["pct"] = pipe.stats([100 * v / u for u, v in zip(a, delta, strict=True)])
    return result


def spikes(blocks, arm):
    def count(row, all_edits=False):
        xs = row["warm"] + row["rows"] if all_edits else row["rows"]
        return sum(s[0] >= 500000 for s in xs)

    a, b = [list(map(sum, side)) for side in sides(blocks, arm, count)]

    def measure(indices, size=40):
        x, y = (sum(vec[i] for i in indices) for vec in (a, b))
        n = size * len(indices)
        return {
            "count": [x, y],
            "n": n,
            "rates": [F(x, n), F(y, n)],
            "delta": F(y - x, n),
            "reduction": F(x - y, x) if x else None,
        }

    rates = measure(range(24))
    draws = [measure(ids) for ids in pipe.draws()]
    rates["zero"] = sum(r["reduction"] is None for r in draws)
    for name in ("delta", "reduction"):
        ordered = [r[name] for r in draws]
        if None in ordered:
            rates[name + "_ci"] = None
        else:
            ordered.sort()
            rates[name + "_ci"] = [ordered[249], ordered[9749]]
    d = [v - u for u, v in zip(a, b, strict=True)]
    rates.update(
        strata={k: measure(ids) for k, ids in groups().items()},
        block_median=F(median(list(map(F, d)))) / 40,
        wins=[sum(x < 0 for x in d), d.count(0), sum(x > 0 for x in d)],
    )
    a, b = [list(map(sum, side)) for side in sides(blocks, arm, lambda r: count(r, True))]
    rates["all"] = measure(range(24), 46)
    return rates


def guards(timing, costs, rates):
    prior = wire.verdict(timing)
    issues = prior["issues"].copy()
    effect = prior["endpoints"] == ["material_gain"] * 2
    for tier, data in timing.items():
        if max(map(F, data["O128"]["p50"]["images_exact"])) >= 0:
            effect = False
            prior["endpoints"][int(tier == "full")] = "uncertain"
        if any(data["O128"]["p50"]["hot"]):
            issues.append(tier + "/hot")
        for arm in plan.ARMS:
            total = costs[arm][tier + "_with_drain"]
            if (total["ms"][2] > 200 and total["pct"][2] > 5) if arm == "S1" else total["ms"][1] > 0:
                issues.append(tier + "/" + arm + "/total")
    direction = [v for v in issues if v.endswith("/direction")]
    effect &= not direction
    hard = [v for v in issues if v not in direction]
    for arm, table in costs.items():
        for name, mid, hi in (("schedule50", 3, 5), ("gap50", 3, 5) if arm == "S1" else ("gap50", 5, 10)):
            values = table[name]["ms"]
            if values[0] > mid or values[2] > hi:
                hard.append(arm + "/" + name)
        if max(table["schedule95"]["ms"][:2]) > 15:
            hard.append(arm + "/schedule95")
        if table["drain"]["levels"][1] > 2000:
            hard.append(arm + "/drain")
        if table["wall"]["ms"][1] > 0:
            hard.append(arm + "/wall_regression")
    if rates["S1"]["delta_ci"][1] > F(1, 100) or "first/S1/slow" in prior["warnings"]:
        hard.append("S1/slow")

    r = rates["O128"]
    first, full = (timing[t]["O128"]["p95"] for t in ("first", "full"))
    p, q = (list(map(F, v["ms_exact"])) for v in (first, full))
    image = [r["strata"][f"image{i}"]["delta"] for i in range(4)]
    tail = {
        "baseline": r["count"][0] >= 20,
        "absolute": r["delta_ci"][1] < F(-2, 100),
        "relative": not r["zero"] and r["reduction_ci"][0] >= F(1, 2),
        "order": all(r["strata"][s]["delta"] < 0 for s in ("ABBA", "BAAB")),
        "image": max(image) <= 0 and sum(x < 0 for x in image) >= 3,
        "first": p[2] < F(-16667, 1000) and max(p[3:]) < 0 and max(map(F, first["images_exact"])) <= 15,
        "full": q[0] <= 0 and q[2] <= 15,
        "median": all(
            F(t[a]["p50"]["ms_exact"][0]) <= 3 and F(t[a]["p50"]["ms_exact"][2]) <= 5
            for t in timing.values()
            for a in ("O128", "D128")
        ),
        "dense": (rates["D128"]["delta"] <= 0 or rates["D128"]["delta_ci"][1] <= F(1, 100))
        and "first/D128/slow" not in prior["warnings"],
    }
    return {
        "hard": hard,
        "warnings": prior["warnings"],
        "direction": direction,
        "endpoints": prior["endpoints"],
        "p50": effect,
        "tail": tail,
        "tail_pass": all(tail.values()),
        "retain_a": bool(
            hard
            or not (
                all(tail.values()) or (effect and not any(w.endswith("/slow") for w in prior["warnings"]))
            )
        ),
    }


def aggregate(blocks):
    costs, timing, rates, thumbs = {}, {"first": {}, "full": {}}, {}, {}
    for arm in plan.ARMS:
        table = costs[arm] = {}
        rates[arm] = spikes(blocks, arm)
        for i, tier in enumerate(timing):
            ts = timing[tier][arm] = {
                k: pipe.metric(blocks, arm, i, k) for k in ("p50", "p95", "cold", "warmup", "all", "total")
            }
            if i:
                for k in ("p50", "p95"):
                    del ts[k]["slow"]
            table[tier + "_with_drain"] = extra(
                blocks,
                arm,
                lambda d, i=i: sum(r[i] for r in d["warm"] + d["rows"]) + d["receipts"][0]["drain"],
                True,
            )
        for key in ("wall", "drain"):
            table[key] = extra(blocks, arm, lambda d, key=key: d["receipts"][0][key], key == "wall")
        for key in ("schedule", "gap"):
            for label, fn in (
                ("50", lambda v: median(list(map(F, v)))),
                ("95", lambda v: sorted(v)[18]),
                ("max", max),
            ):

                def extract(d, fn=fn, key=key):
                    return fn(
                        d["receipts"][0]["excess"][3:]
                        if key == "schedule"
                        else [s[1] - s[0] - 400000 for s in d["rows"]]
                    )

                table[key + label] = extra(blocks, arm, extract)
        for mode, group in zip("AB", sides(blocks, arm, lambda d: d["receipts"][0]["thumb"]), strict=True):
            thumbs[arm + mode] = [
                (max if i in (7, 8, 15) else sum)(col)
                for i, col in enumerate(zip(*(item for pair in group for item in pair), strict=True))
            ]
    return {
        "timing": timing,
        "costs": costs,
        "rates": rates,
        "thumbs": thumbs,
        "decision": guards(timing, costs, rates),
    }


if __name__ == "__main__":
    path, phase, index, count = sys.argv[1:]
    pipe.stops(json.loads(Path(index).read_text(encoding="utf8")), int(count))
    blocks = parse(ref.read_records(Path(path)), phase)
    print(
        json.dumps(
            aggregate(blocks) if phase == "main" else {"pairs": len(blocks)}, default=float, allow_nan=False
        )
    )
