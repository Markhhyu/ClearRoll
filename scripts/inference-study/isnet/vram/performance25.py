"""Full-process screens and fixed-work A/A diagnostics for a validated tier."""
from statistics import median, median_high

from ladder import check, number
from verify25 import batch_plan, validate_batch_record


def spread(walls):
    check(len(walls) in (3, 6), "repeat count")
    for x in walls:
        number(x, 1e-12, 100000)
    mid = median_high(walls)
    delta = max(walls) - min(walls)
    return dict(walls=walls, upperMedian=mid, rangeMs=delta, warning=delta/mid > .05)


def compare(plan, normal, repeats):
    """Each normal process runs once. Repeats never enter that denominator."""
    arms = plan["arms"]
    order = [(a, "forward") for a in arms] + [(a, "reverse") for a in reversed(arms)]
    check([(a, d) for a, d, _ in normal] == order, "balance")
    check([a for a, _ in repeats] == plan["repeat_sequence"], "repeat order")
    values = {a: [] for a in arms}
    for a, _, ms in normal:
        number(ms, 7450, 100000)
        values[a].append(ms)
    aa, pairs = {}, {}
    for a in plan["v24_arms"]:
        x, y = [w for tag, w in repeats if tag == a]
        check(len(x) == len(y) == 3, "fixed work")
        aa[a] = [spread(x), spread(y), spread(x+y)]
        for b in ("18", "20"):
            if b not in values:
                continue
            ratios = [u/v for u, v in zip(values[a], values[b], strict=True)]
            pairs[a + "/" + b] = dict(ratios=ratios, meets=[r <= .95 for r in ratios])
    summary = {k: dict(both=v, median=median(v), slowest=max(v)) for k, v in values.items()}
    return dict(normalMs=summary, comparisons=pairs, repeatsMs=aa, release=False)


def report(data):
    validate_batch_record(data)
    check(data["passed"] is True, "excluded")
    plan = batch_plan(data["index"])
    normal, repeats = [], []
    for e in data["entries"]:
        if e["phase"] == "normal":
            normal.append((e["arm"], e["direction"], e["row"]["process_ms"]))
        if e["phase"] == "repeat":
            blocks = e["stats"]["repeat_verification"]["repeats"]
            repeats.append((e["arm"], [b["repeat_wall_ms"] for b in blocks]))
    return compare(plan, normal, repeats)
