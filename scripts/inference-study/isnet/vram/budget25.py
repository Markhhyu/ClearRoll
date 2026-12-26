"""DIR-25. Predict bytes, apply separate whole-MiB admission floors."""
from math import prod

import budget24 as old
from budget24 import M, ORDER, SIZES, envelope, errors, up
from ladder import check
import phase


def model(size):
    # Slopes in simultaneous RGB FP32 planes, intercepts in MiB.
    terms = {}
    for stage, active, pool, retained in zip(phase.STAGES, (8, 3, 2), (8, 7, 3),
                                             (1, 2, 3), strict=True):
        terms[stage + "Req"] = terms[stage + "Cap"] = (active, 1)
        terms[stage + "Res"] = (pool + retained, 129)
    terms.update(heapPeak=(9, 256), exportPeak=(9, 256),
                 inferPeak=(0, 1792), renderPeak=(0, 1280))
    terms["peak"] = max((terms[k] for k in ("inferPeak", "renderPeak", "exportPeak")),
                        key=lambda pair: prod(size) * 12 * pair[0] + M * pair[1])
    for key, drop in zip(("peak", "inferPeak", "renderPeak", "exportPeak"),
                         ("drop", "maskDrop", "renderDrop", "exportDrop"), strict=True):
        planes, fixed = terms[key]
        terms[drop] = (planes, fixed + 256)
    check(set(terms) == set(old.KEYS), "metrics")
    return terms


def predict(previous, index):
    check(type(index) is int and len(previous) == index and 0 <= index <= 4, "order")
    dst = SIZES[index]
    pressure = old.scaled(2871 * M, dst, SIZES[0])
    for i, row in enumerate(previous):
        check(set(row) == set(old.KEYS) and all(type(x) is int and x >= 0 for x in row.values()),
              "observation")
        pressure = max(pressure, old.scaled(max(row["peak"], row["drop"]), dst, SIZES[i]))
    limits = {}
    for key, (planes, fixed) in model(dst).items():
        limit = planes * prod(dst) * 12 + fixed * M
        if index >= 2:
            margin = (64 if key in old.ENGINE else 128) * M
            for i in (0, 1):
                increment = planes * (prod(dst) - prod(SIZES[i])) * 12
                limit = max(limit, previous[i][key] + increment + margin)
        limits[key] = limit
    return max(5709 if index == 4 else 4507,
               1792 + up(max(pressure, *limits.values()), M)), limits


def replay(groups):
    previous = []
    for i, group in enumerate(groups):
        floor, bound = predict(previous, i)
        check(i < 4 and group["index"] == i and group["floor"] == floor, "sequence")
        check(group["match"] is True and group["hosts"] == 2 and group["passed"] is True,
              "incomplete")
        for mode, sample in zip(ORDER[i], group["samples"], strict=True):
            phase.validate(sample, mode, SIZES[i], floor)
        phase.paired(*group["samples"])
        obs = envelope(group["samples"])
        delta = errors(obs, bound)
        check(delta == group["delta"] and max(delta.values()) <= 0, "underestimate")
        previous.append(obs)
    return previous

def arm_errors(sample, bound):
    """Reject known misses before authorizing the next process."""
    if sample["mode"] == "T":
        observed = envelope([sample])
    else:
        from math import ceil
        row = sample["row"]
        observed = {k: ceil(row[k] * M) for k in
                    ("peak", "heapPeak", "inferPeak", "renderPeak", "exportPeak")}
        for k, free in zip(("drop", "maskDrop", "renderDrop", "exportDrop"),
                           [row["free"], *sample["free"]], strict=True):
            observed[k] = max(0, (row["preflightFree"] - free) * M)
    return {k: value - bound[k] for k, value in observed.items()}
