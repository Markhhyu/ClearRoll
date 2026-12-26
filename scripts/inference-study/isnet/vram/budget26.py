"""Versioned pressure forecasts. No capture, authorization or safety reduction."""
from math import prod

import budget25 as base
from ladder import check

M = base.M
VERSIONS = ("D25-A", "D26-A", "D26-B", "D26-E", "D26-T")
PATHS = ("fir", "iir", "mixed", "unknown")
MODES = ("default", "budget", "sync")


def operator(width, height, channels):
    """Check all three actual channels of both same-layer passes independently."""
    check(all(type(x) is int and x > 0 for x in (width, height)), "dimensions")
    expected = "fir" if 16 * max(width, height) < 3 * 35000 else "iir"
    check(len(channels) == 2 and all(len(row) == 3 and
          all(v in ("fir", "iir") for v in row) for row in channels), "channels")
    observed = {op for row in channels for op in row}
    if len(observed) > 1:
        return "mixed"
    check(observed == {expected}, "unexpected kernel")
    return expected


def slopes(size, path):
    check(path in PATHS, "kernel")
    terms = base.model(size)
    if path == "iir":
        for key in ("filmReq", "filmCap", "filmRes", "heapPeak", "exportPeak",
                    "peak", "drop", "exportDrop"):
            count, offset = terms[key]
            terms[key] = count - 1, offset
    return terms


def route(index, evidence):
    if evidence is None:
        return "unknown"
    return operator(*base.SIZES[index], evidence)


def forecast(version, mode, channels, index, history):
    """History is ordered (version, submission mode, two channel triples or None,
    measured envelope).

    The original conservative line includes every completed stage. Only the two
    designated training stages may tighten a same-configuration prediction.
    """
    check(version in VERSIONS and mode in MODES, "configuration")
    check(type(index) is int and 0 <= index <= 4 and len(history) == index, "order")
    path = route(index, channels)
    prior = []
    for i, (v, m, passes, _) in enumerate(history):
        check((version, mode) == (v, m), "mixed training")
        prior.append(route(i, passes))
    observed = [row[3] for row in history]
    floor, upper = base.predict(observed, index)
    size = base.SIZES[index]
    terms = slopes(size, path)
    limits = {}
    calibrated = path != 'unknown' and index >= 2 and all(op == path for op in prior[:2])
    for key, (planes, fixed) in terms.items():
        cap = planes * prod(size) * 12 + fixed * M
        if calibrated:
            slack = (64 if key in base.old.ENGINE else 128) * M
            for i, row in enumerate(observed[:2]):
                increment = planes * (prod(size) - prod(base.SIZES[i])) * 12
                cap = max(cap, row[key] + increment + slack)
        limits[key] = cap
    check(all(limits[k] <= upper[k] for k in upper), "safety")
    return dict(path=path, calibrated=calibrated, limits=limits, floor=floor, safety=upper)


def audit(estimate, measured):
    """A one-byte miss disqualifies even a model with excess board headroom."""
    check(all(type(n) is int and n >= 0 for n in measured.values()), "units")
    delta = base.errors(measured, estimate["limits"])
    check(max(delta.values()) <= 0, "underestimate")
    return delta


def paired(rows):
    """Per mode. Each arm uses its own baseline in the same half."""
    check([row["arm"] for row in rows] == list("BETTEB"), "pair order")
    for row in rows:
        check(row["mode"] == rows[0]["mode"] in MODES, "submission mode")
        for key in ("heap", "dedicated", "request", "capacity", "registered", "low",
                    "pre", "exportUs", "totalUs"):
            check(type(row[key]) is int and row[key] > 0, "units")
        check(row["pre"] >= row["low"] >= 1536 and row["totalUs"] > row["exportUs"],
              "reserve or time")
    result = {}
    for arm, i in (("E", 1), ("T", 2)):
        comparisons = [(rows[0], rows[i]), (rows[5], rows[5-i])]
        gains = []
        for baseline, candidate in comparisons:
            row = {k: baseline[k] - candidate[k] for k in
                   ("heap", "dedicated", "request", "capacity", "registered")}
            row["reserve"] = candidate["low"] - baseline["low"]
            row["drop"] = baseline["pre"] - candidate["pre"] + row["reserve"]
            row["elapsedUs"] = candidate["totalUs"] - baseline["totalUs"]
            gains.append(row)
        result[arm] = dict(
            gains=gains,
            capacity=all(min(g["heap"], g["dedicated"]) >= 288000000 for g in gains),
            headroom=all(g["reserve"] > 0 for g in gains),
            export=100 * max(c["exportUs"] for _, c in comparisons)
            <= 105 * max(b["exportUs"] for b, _ in comparisons),
            speed=all(100 * c["totalUs"] <= 95 * b["totalUs"] for b, c in comparisons))
    return result


def pressure(version, history):
    """Counterfactual operator labels from the default 35 mm dispatch probe.

    Never claim observed operators from dimensions. The first two stages are
    calibration only. Holdouts can increase safety, never change the fit.
    """
    check(version in ("D25-A", "D26-A") and 1 <= len(history) <= 4, "default ladder")
    records, past = [], []
    for i, obs in enumerate(history):
        size = base.SIZES[i]
        plane = prod(size) * 12
        kernel = "fir" if 16 * max(size) < 105000 else "iir"
        passes = [[kernel] * 3 for _ in range(2)]
        est = forecast(version, "default", passes, i, past)
        audit({"limits": est["safety"]}, obs)
        delta = base.errors(obs, est["limits"])
        wrong = obs["filmReq"] - (7 * plane + M)
        records.append(dict(size=list(size), assumed=kernel, floor=est["floor"],
                            calibrated=est["calibrated"], holdout=i >= 2,
                            candidateDelta=delta, sevenPlaneError=wrong))
        past.append((version, "default", passes, obs))
    return records
