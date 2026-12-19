"""Fixed, descriptive RAW crossover. Only the eight input groups are resampled."""

from collections import Counter
from fractions import Fraction
from itertools import combinations_with_replacement
from math import factorial, isfinite, prod
from statistics import median

GROUPS = (1, 6, 3, 8, 5, 2, 7, 4)
PAIRS = [(i, "AB" if i % 2 else "BA") for i in GROUPS]
PAIRS += [(i, order[::-1]) for i, order in reversed(PAIRS)]
SCHEDULE = [(i, order, arm) for i, order in PAIRS for arm in order] + [(i, "C", "C") for i in GROUPS]
DEVICE = ("vendor", "device", "driver", "loader", "device_api")
CALLS = ("allocs", "updates", "binds", "pushes", "dispatches", "submits")
FIELDS = (
    *DEVICE,
    *CALLS,
    "api",
    "feature",
    "limit",
    "entry",
    "enabled",
    "pools",
    "max_bindings",
    "layouts",
    "push_layouts",
    "resets",
)
METRICS = (
    "switch",
    "open",
    "warm",
    "hit",
    "set",
    "restore",
    "export",
    "encode_write",
    "render",
    "film",
    "print",
    "view",
    "pack",
    "readback",
    "cpu_ms",
    "rss_mib",
    "heap_mib",
)


class Reject(ValueError):
    """Only fixed, non-identifying messages may cross the reporting boundary."""


def check(ok, message):
    if not ok:
        raise Reject(message)


def check_gpu(row, arm):
    check(arm in ("A", "B", "C") and row.get("arm") == arm, "wrong arm")
    check(
        set(row) == {"arm", *FIELDS} and all(type(row[k]) is int and row[k] >= 0 for k in FIELDS),
        "invalid counters",
    )
    api = (1 << 22) | ((2 if arm == "C" else 4) << 12)
    check(
        row["api"] == api and all(api <= row[k] < (1 << 29) for k in ("loader", "device_api")),
        "Vulkan version mismatch",
    )
    check(row["vendor"] == 0x10DE and row["device"] and row["driver"], "wrong device")
    check(row["enabled"] == int(arm == "B") and row["pools"] == int(arm != "B"), "wrong descriptor mode")
    check(0 < row["max_bindings"] <= 16 and row["submits"] > 0 and row["dispatches"] > 0, "empty path")
    check(
        row["layouts"] > 0
        and row["push_layouts"] == (row["layouts"] if arm == "B" else 0)
        and (arm != "B" or row["resets"] == 0),
        "wrong layout or pool reset",
    )
    if arm != "C":
        check(row["feature"] == row["entry"] == 1 and row["limit"] >= 16, "missing push capability")
    else:
        check(not any(row[k] for k in ("feature", "entry", "limit")), "unexpected 1.2 capability")
    n = row["dispatches"]
    sets = 0 if arm == "B" else n
    check(
        row["allocs"] == row["updates"] == row["binds"] == sets and row["pushes"] == n - sets,
        "descriptor calls mismatch",
    )


def delta(before, after, arm):
    for r in (before, after):
        check_gpu(r, arm)
    check(
        all(before[k] == after[k] for k in (*DEVICE, "limit", "feature", "entry"))
        and all(before[k] <= after[k] for k in ("max_bindings", "layouts", "resets")),
        "GPU changed",
    )
    diff = {k: after[k] - before[k] for k in CALLS}
    check(
        min(diff.values()) >= 0 and diff["dispatches"] > 0 and diff["submits"] > 0,
        "no submitted image work",
    )
    return diff


def percentile(values, numerator, denominator=100):
    return sorted(values)[(numerator * len(values) - 1) // denominator]


def group_interval(values):
    """Exact empirical percentile bootstrap. Keep both orders of a group together."""
    n = len(GROUPS)
    check(len(values) == n, "incomplete groups")
    weights = Counter()
    for draw in combinations_with_replacement(range(n), n):
        # Number of ordered draws represented by this multiset of group indices.
        weight = factorial(n) // prod(factorial(count) for count in Counter(draw).values())
        weights[median(values[i] for i in draw)] += weight
    check(weights.total() == n**n, "resampling error")
    ends = []
    count = 0
    for value, weight in sorted(weights.items()):
        count += weight
        while len(ends) < 2 and count * 40 >= (1, 39)[len(ends)] * n**n:
            ends.append(value)
    return ends


def describe(values):
    return {"p50": median(values), "p95": percentile(values, 95), "max": max(values)}


def check_work(row, groups):
    # Keep adaptive batching intact. A drift invalidates this controlled comparison
    # even though it need not mean the backend itself malfunctioned.
    work = [row["gpu"][k] for k in ("layouts", "max_bindings", "dispatches", "submits")]
    for stage in ("switch", "export"):
        work.extend(row[stage][2][k] for k in ("dispatches", "submits"))
    check(groups.setdefault(row["group"], work) == work, "different work within group")


def summarize(rows):
    check(
        all(type(r["group"]) is int for r in rows)
        and [(r["group"], r["order"], r["arm"]) for r in rows] == SCHEDULE,
        "incomplete or reordered",
    )
    first = rows[0]["gpu"]
    arms = {k: [] for k in "ABC"}
    groups = {}
    for row in rows:
        check(
            set(row)
            == {
                "group",
                "order",
                "arm",
                "gpu",
                "matched",
                "metrics",
                "switch",
                "export",
                "preflight",
                "export_cached",
            },
            "unknown or missing run field",
        )
        check(row["export_cached"] is True, "unexpected export cache state")
        check(set(row["metrics"]) == set(METRICS), "unknown or missing measurement")
        check(
            set(row["preflight"]) == {"free_mib", "busy_pct", "temp_c"}
            and all(type(n) is int for n in row["preflight"].values()),
            "invalid preflight",
        )
        arm, gpu = row["arm"], row["gpu"]
        check_gpu(gpu, arm)
        check(
            all(gpu[k] == first[k] for k in DEVICE) and (arm == "C" or gpu["limit"] == first["limit"]),
            "device drift",
        )
        check(row["matched"] is True, "pixel mismatch")
        check(
            all(
                type(row["metrics"][k]) in (int, float)
                and isfinite(row["metrics"][k])
                and row["metrics"][k] > 0
                for k in METRICS
            ),
            "bad measurement",
        )
        previous = None
        for stage in ("switch", "export"):
            start, end, diff = row[stage]
            expected = delta(start, end, arm)
            check(diff == expected and all(type(v) is int for v in diff.values()), "stage mismatch")
            if previous is not None:
                delta(previous, start, arm)  # restoration must do real work as well
            previous = end
        check(previous == gpu, "final counters drifted")
        check(arm == "B" or gpu["resets"] > 0, "set pool never reset")
        check_work(row, groups)
        arms[arm].append(row)
    report = {}
    for arm, runs in arms.items():
        report[arm] = {k: describe([r["metrics"][k] for r in runs]) for k in METRICS}
        report[arm]["runs"] = len(runs)
        report[arm]["exports_cached"] = sum(r["export_cached"] for r in runs)
        report[arm]["objects"] = {
            k: sum(r["gpu"][k] for r in runs) for k in ("pools", "layouts", "push_layouts", "resets")
        }
        report[arm]["calls"] = {
            stage: {k: sum((r["gpu"] if stage == "all" else r[stage][2])[k] for r in runs) for k in CALLS}
            for stage in ("all", "switch", "export")
        }
    # C is a separate correctness control. Never pair by sorted latency or by completion order.
    for key in ("switch", "render", "export"):
        pairs = {}
        for j, (i, order) in enumerate(PAIRS):
            vals = {r["arm"]: Fraction(str(r["metrics"][key])) for r in rows[2 * j : 2 * j + 2]}
            diff = vals["B"] - vals["A"]
            pairs[i, order] = {"ms": diff, "pct": 100 * diff / vals["A"]}
        grouped = {
            i: {k: median(pairs[i, order][k] for order in ("AB", "BA")) for k in ("ms", "pct")}
            for i in GROUPS
        }
        pct = [g["pct"] for g in grouped.values()]
        report[key] = {
            "ms": median(g["ms"] for g in grouped.values()),
            "pct": median(pct),
            "orders_pct": {o: describe([pairs[i, o]["pct"] for i in GROUPS]) for o in ("AB", "BA")},
            "orders_ms": {o: describe([pairs[i, o]["ms"] for i in GROUPS]) for o in ("AB", "BA")},
            "groups_faster": sum(x < 0 for x in pct),
            "groups_below_minus5": sum(x < -5 for x in pct),
            "interval_pct": group_interval(pct),
            "worst_group_pct": max(pct),
            "pair_pct": describe([p["pct"] for p in pairs.values()]),
            "pair_ms": describe([p["ms"] for p in pairs.values()]),
            "groups": [
                {"group": i, **grouped[i], "AB": pairs[i, "AB"], "BA": pairs[i, "BA"]} for i in GROUPS
            ],
        }
        for unit in ("pct", "ms"):
            orders = report[key]["orders_" + unit]
            ab, ba = (orders[o]["p50"] for o in ("AB", "BA"))
            report[key]["ba_minus_ab_" + unit] = ba - ab
            report[key]["worst_order_" + unit] = [o for o in orders if orders[o]["p50"] == max(ab, ba)]
    return report
