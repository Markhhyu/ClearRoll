"""Offline paired replay. Only numeric summaries and fixed labels are accepted."""
from collections import Counter
import json
import math
from pathlib import Path
import random
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "state/tools"))
from group import classify


def check(ok):
    if not ok:
        raise ValueError("incomplete or inconsistent trial")


def number(x):
    return type(x) in (int, float) and 0 <= x <= 1e9 and math.isfinite(x)


def plan(real):
    return ["auto", *("cpu" if letter == "A" else "dml"
                      for letter in "ABBABAAB" * (1 if real else 2)), "auto"]


def image_order(i, n, real):
    order = list(range(n)) if real else [0, 1] * 3
    if i == len(plan(real)) - 1 or i > 0 and ((i - 1) // 2) % 2:
        order.reverse()
    return "".join(map(str, order))


def stats(seq):
    return [len(seq), median(seq), sorted(seq)[(95 * len(seq) - 1) // 100], max(seq)]


def overlap_floor(frames, windows, slack):
    """Minimum overlap for an unknown session start. Both lists are disjoint."""
    check(slack >= 0 and frames and windows)
    for spans in (frames, windows):
        last = -1
        for a, b in spans:
            check(0 <= a < b and last <= a + .001001)
            last = b
    # Round both inferred ends inwards. The native clock is reported in ms.
    windows = [(a + .001, b - .001) for a, b in windows if b - a > .002]
    # Piecewise linear. Slope changes only when two endpoints meet.
    shifts = {0, slack}
    for frame in frames:
        for run in windows:
            shifts.update(x - y for x in frame for y in run if 0 < x - y < slack)
    return min(sum(max(0, min(b, d + shift) - max(a, c + shift))
                   for a, b in frames for c, d in windows) for shift in shifts)


def interval(changes, seed):
    rng = random.Random(seed)
    ab, ba = changes
    dist = sorted(median(rng.choices(ab, k=len(ab)) + rng.choices(ba, k=len(ba)))
                  for _ in range(10000))

    def point(p):
        x = (len(dist) - 1) * p
        i = int(x)
        return dist[i] + (x - i) * (dist[i + 1] - dist[i])
    return [point(.025), point(.975)]


def paired(rows, key):
    changes = [[], []]
    delta, groups = [], []
    for j in range(0, len(rows), 2):
        a, b = rows[j:j + 2]
        reverse = a["ep"] == "dml"
        if reverse:
            a, b = b, a
        check(a["ep"] == "cpu" and b["ep"] == "dml")
        delta.append(key(b) - key(a))
        changes[reverse].append(100 * delta[-1] / key(a))
        groups.append((a["state"], b["state"]))
    check(len(changes[0]) == len(changes[1]))
    both = changes[0] + changes[1]
    return dict(ms=median(delta), pct=median(both), order=list(map(median, changes)),
                primary=interval(changes, 650807), independentSeed=interval(changes, 65087),
                worst=max(both), underLine=sum(v < -5 for v in both),
                states=dict(Counter("/".join(g) for g in groups)))


KEYS = {"ep", "provider", "created", "runs", "outer", "peakMiB", "systemMiB", "cpuMs",
        "meanMHz", "offloadMax", "state", "samples", "local", "shared", "engine", "ticks",
        "deviceMatch", "reuse", "fallback", "cached", "n", "calls", "working", "release"}
# Per-call times are prepare, run through CPU copy, normalize, mask, elapsed.
def validate(row, ep, n):
    check(type(row) is dict and row.keys() == KEYS)
    check(row["ep"] == ep and row["provider"] == ("CPU" if ep == "cpu" else "DirectML"))
    check(row["fallback"] is False and row["cached"] is False)
    check(type(row["runs"]) is int and type(row["n"]) is int and row["runs"] == row["n"] == n)
    check(type(row["calls"]) is list and len(row["calls"]) == n)
    check(type(row["reuse"]) is int and 0 <= row["reuse"] < n)
    check(number(row["release"]) and type(row["working"]) is list and len(row["working"]) == n)
    check(all(number(x) and 0 < x <= 6144 for x in row["working"]))
    for k in ("created", "outer", "peakMiB", "systemMiB", "cpuMs"):
        check(number(row[k]) and row[k] > 0)
    for k in ("local", "shared", "engine", "ticks", "meanMHz", "offloadMax"):
        check(row[k] is None or number(row[k]))
    check(row["peakMiB"] <= 6144 and row["outer"] <= 240000)
    check(row["offloadMax"] is None or row["offloadMax"] < 40)
    check(row["deviceMatch"] is (ep != "cpu"))
    if ep != "cpu":
        check((row["local"] or 0) > 0 and ((row["ticks"] or 0) > 0 or (row["engine"] or 0) > 0))
    check(type(row["samples"]) is list and len(row["samples"]) <= 500)
    previous = -1
    for pair in row["samples"]:
        check(type(pair) is list and len(pair) == 2)
        t, v = pair
        check(number(t) and previous < t <= row["outer"] and (v is None or number(v)))
        previous = t
    check(row["state"] == classify(row["samples"]))
    total = row["created"] + row["release"]
    for call in row["calls"]:
        check(type(call) is list and len(call) == 5 and all(number(t) and t > 0 for t in call))
        check(sum(call[:4]) <= call[4] + .01)
        total += call[4]
    check(total <= row["outer"] + .01)


def limitations(row):
    out = []
    if (row["local"] or 0) > 4096:
        out.append("dedicated-memory")
    if row["n"] >= 3 and row["working"][-1] - row["working"][2] > 64:
        out.append("warm-working-set")
    # Process-wide engine time includes setup and simultaneous engines.
    # Treat an overrun as a reason to withhold attribution, not a kernel timer.
    if (row["ticks"] or 0) > sum(c[1] for c in row["calls"]) + .5:
        out.append("engine-time-exceeds-run")
    return out


def regression(before, after):
    return after > 1.25 * before or (after > 1.15 * before and after - before > 50)


def summary(rows, real):
    check(type(rows) is list and len(rows) == len(plan(real)))
    n = rows[0]["n"]
    check(type(n) is int and (2 <= n <= 8 if real else n == 6))
    for row, ep in zip(rows, plan(real)):
        validate(row, ep, n)
    result = {}
    for ep in ("cpu", "dml", "auto"):
        data = [r for r in rows if r["ep"] == ep]
        calls = [c for r in data for c in r["calls"]]
        stalls = 0
        for row in data:
            ref = median(c[1] for c in row["calls"][1:3])
            stalls += sum(c[1] >= max(2 * ref, 1500 if ep == "cpu" else 250)
                          for c in row["calls"][1:])
        result[ep] = dict(
            cold=stats([r["created"] for r in data]),
            release=stats([r["release"] for r in data]),
            active=stats([r["created"] + sum(c[-1] for c in r["calls"]) for r in data]),
            maxDrift=max((r["working"][-1] - r["working"][2] for r in data if n >= 3), default=None),
            first=stats([r["calls"][0][-1] for r in data]),
            coldFirst=stats([r["created"] + r["calls"][0][-1] for r in data]),
            warm=stats([c[-1] for r in data for c in r["calls"][1:]]),
            all=stats([c[-1] for c in calls]), stages=[stats(col) for col in zip(*calls)],
            outer=stats([r["outer"] for r in data]), stalls=stalls,
            states=dict(Counter(r["state"] for r in data)), runs=len(calls),
            peaks={k: max((r[k] for r in data if r[k] is not None), default=None)
                   for k in ("peakMiB", "systemMiB", "local", "shared", "offloadMax")})
    for name, key in (("warm", lambda r: median(c[-1] for c in r["calls"][1:])),
                      ("coldFirst", lambda r: r["created"] + r["calls"][0][-1]),
                      ("active", lambda r: r["created"] + sum(c[-1] for c in r["calls"])),
                      ("outer", lambda r: r["outer"]),
                      ("tail", lambda r: stats([c[-1] for c in r["calls"]])[2])):
        result[name] = paired(rows[1:-1], key)
    issues = Counter(code for r in rows for code in limitations(r))
    pairs = rows[1:-1]
    if len(pairs) < 16:
        issues["under-eight-pairs"] += 1
    if any(r["state"] != "normal" for r in pairs):
        issues["missing-balanced-normal-state"] += 1
    if max(result["warm"]["order"]) >= 0:
        issues["order-direction"] += 1
    if max(result["warm"][seed][1] for seed in ("primary", "independentSeed")) >= -5:
        issues["warm-interval"] += 1
    if max(result["tail"][seed][1] for seed in ("primary", "independentSeed")) > 0:
        issues["tail-regression"] += 1
    result["diagnosticOnly"] = True
    result["limitations"] = dict(issues)
    return result


def unique(entries):
    obj = dict(entries)
    check(len(obj) == len(entries))
    return obj


def compact(rows, real):
    """Publish process summaries only. Never export individual photograph records."""
    result = summary(rows, real)
    arms = []
    for r in rows:
        calls = [c[-1] for c in r["calls"]]
        arms.append(dict(ep=r["ep"], provider=r["provider"], n=r["n"], runs=r["runs"],
                         cached=r["cached"], fallback=r["fallback"], deviceMatch=r["deviceMatch"],
                         reuse=r["reuse"], state=r["state"], created=r["created"],
                         coldFirst=r["created"] + calls[0], warm=median(calls[1:]),
                         active=r["created"] + sum(calls), tail=stats(calls)[2],
                         outer=r["outer"], release=r["release"]))
    check(recompute(arms, real) == {key: result[key] for key in PAIRS})
    return arms


PAIRS = ("warm", "coldFirst", "active", "tail", "outer")


def recompute(arms, real):
    check(type(arms) is list and len(arms) == len(plan(real)))
    for r, ep in zip(arms, plan(real)):
        check(type(r) is dict and r.keys() == set(PAIRS) | {
            "ep", "provider", "n", "runs", "cached", "fallback", "deviceMatch",
            "reuse", "state", "created", "release"})
        n = r["n"]
        check(type(n) is int and (2 <= n <= 8 if real else n == 6))
        check(r["ep"] == ep and r["provider"] == ("CPU" if ep == "cpu" else "DirectML"))
        check(r["cached"] is False and r["fallback"] is False and r["deviceMatch"] is (ep != "cpu"))
        check(type(r["runs"]) is int and r["runs"] == n == arms[0]["n"])
        check(type(r["reuse"]) is int and r["reuse"] == n - 1)
        check(r["state"] in ("normal", "abnormal", "uncertain"))
        check(all(number(r[k]) and 0 < r[k] <= 240000 for k in (*PAIRS, "created", "release")))
        check(r["created"] < r["coldFirst"] < r["active"] <= r["outer"] - r["release"] + .01)
        check(max(r["warm"], r["coldFirst"] - r["created"]) <= r["tail"] + .01)
        check(r["tail"] <= r["active"] - r["created"] <= n * r["tail"] + .01)
    return {key: paired(arms[1:-1], lambda r: r[key]) for key in PAIRS}


def published(rows, real, recorded):
    pairs = recompute(rows, real)
    check(recorded["diagnosticOnly"] is True and type(recorded["limitations"]) is dict)
    check(all(recorded[k] == v for k, v in pairs.items()))
    if any(r["state"] != "normal" for r in rows[1:-1]):
        check(recorded["limitations"].get("missing-balanced-normal-state") == 1)
    if real:
        check(recorded["limitations"].get("under-eight-pairs") == 1)
    return dict(diagnosticOnly=True, limitations=recorded["limitations"], **pairs)


if __name__ == "__main__":
    raw = json.loads((HERE / "paired.json").read_text(encoding="utf-8"), object_pairs_hook=unique)
    metrics = json.loads((HERE / "metrics.json").read_text(encoding="utf-8"), object_pairs_hook=unique)
    check(raw.keys() == {"synthetic", "real"})
    for label, rows in raw.items():
        print(label, json.dumps(published(rows, label == "real", metrics[label]["summary"]), allow_nan=False))
