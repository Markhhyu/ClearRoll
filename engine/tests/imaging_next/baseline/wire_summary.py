"""Replay anonymous evidence without touching a photograph, model or desktop."""

import json
import random
import sys
from fractions import Fraction
from pathlib import Path
from statistics import median

import attribution_summary as gates
import overlap_summary as ref
import wire_plan as plan
from raw_checks import check


def parse(records, phase, plan=plan, *, pipe=False):
    attempt = None
    it = iter(records)
    pairs = []
    diagnostic = phase != "main"
    synthetic = phase == "synthetic"
    reps = 2 if diagnostic else 20
    for mode, block, arms in plan.schedule(phase):
        row = next(it)
        ref.public(row, "mode batch sample admission binary_match" + (" attempt position" if pipe else ""))
        if pipe:
            ref.nums([row["attempt"], row["position"]], 2)
            attempt = attempt or row["attempt"]
            check(attempt == row["attempt"] > 0, "mixed attempts")
        ref.nums([row["batch"], row["sample"]], 2)
        check(
            (row["mode"], row["batch"], row["sample"]) == (mode, block, block % 4)
            and row["binary_match"] is True,
            "identity",
        )
        gates.boundary(row["admission"], True)
        if block == len(pairs):
            pairs.append({})
        pair = pairs[block]
        if pipe:
            check(row["position"] == len(pair), "position")
        side = pair[(mode, len(pair)) if pipe else mode] = {}
        labels = ["B0", "S0", "R0", "reset"] if diagnostic else ["B0", "S0"]
        for label in labels:
            setup = next(it)
            if synthetic:
                ref.public(setup, "setup metrics")
                check(setup["setup"] == label, "synthetic setup")
                metrics = setup["metrics"]
                check(
                    metrics["hit"] is (label != "B0")
                    and metrics["inference"] == (0 if label == "B0" else 2),
                    "synthetic path",
                )
                if label != "B0":
                    check(metrics["provider"] == "CPU", "CPU")
                if label == "R0":
                    for k in ("0", "1"):
                        s = metrics[k]
                        check(
                            s["near_peak"] >= 256
                            and s["near_n"] >= 64
                            and s["far"] == s["far_n"] == 0
                            and s["d"] <= 0.08,
                            "local",
                        )
            else:
                gates.setup(setup, label)
            side[label] = setup["metrics"]
            check(label != "S0" or side[label]["stale"] == 0, "S0 stale")
        matched = len(labels) * 2
        for j, arm in enumerate(arms):
            load, data = next(it), next(it)
            ref.public(load, "load zones size" + (" device" if diagnostic else ""))
            ref.public(data, "arm warm rows receipts roundtrip stale aux boundary")
            check(load["load"] == data["arm"] == arm, "arm")
            gates.zones(load, 622080 if synthetic else 1680633)
            sizes = [[648, 540], [864, 720]] if synthetic else [[648, 432], [1587, 1059]]
            check(load["size"] == [s[::-1] if block % 2 else s for s in sizes], "Fit")
            gates.boundary(data["boundary"], False)
            extra = diagnostic and arm == "O128" and mode == "A"
            check(
                len(data["warm"]) == 3
                and len(data["rows"]) == reps
                and len(data["roundtrip"]) == 6 * extra,
                "length",
            )
            ref.nums(data["stale"], 3)
            check(not any(data["stale"]), "stale")
            samples = data["warm"] + data["rows"] + data["roundtrip"]
            matched += len(samples) * 2
            if diagnostic:
                ref.nums([data["aux"]], 1)
                check(load["device"] == [64, 1, 10272] and data["aux"] <= 2 * len(samples), "GPU")
            else:
                check(data["aux"] is None, "unexpected timer")
            for s in samples:
                ref.nums(s, 4 if diagnostic else 2)
                check(0 < s[0] <= s[1] < (2000000 if diagnostic else 15000000), "timing")
                if diagnostic:
                    check(all(0 < s[i + 2] < 80000 and s[i + 2] <= s[i] for i in range(2)), "GPU time")
            proof = data["receipts"]
            check(len(proof) == 1 + 3 * extra, "receipts")
            plan.receipt(proof[0], mode, 3 + reps, diagnostic if pipe else j > 0)
            if extra:
                for r, k in zip(proof[1:], ["B", "miss", "A"], strict=True):
                    if pipe:
                        plan.receipt(r, k, 2, True)
                        if k != "A":
                            plan.roundtrip(r)
                    else:
                        plan.receipt(r, k, 2)
            data = {**data, "zones": load["zones"]}
            if diagnostic and (arm in ("D128", "O128") or (pipe and arm == "S1")):
                check(max(s[3] for s in samples) < 25000, "export safety")
                export = next(it)
                ref.public(export, "export zones")
                check(export["export"] == arm, "export")
                gates.zones(export, 622080 if synthetic else 11862421)
                data["export"] = export["zones"]
                matched += 1
            side[arm] = data
            if pipe and len(pair) > 1:
                first = next(iter(pair.values()))[arm]
                check(
                    first["zones"] == data["zones"] and first.get("export") == data.get("export"),
                    "response",
                )
                for (other, _), prior in pair.items():
                    if other != mode:
                        a, b = (data, prior[arm]) if mode == "A" else (prior[arm], data)
                        plan.compare(a["receipts"][0], b["receipts"][0], arm)
            elif len(pair) == 2:
                a, b = pair["A"][arm], pair["B"][arm]
                check(a["zones"] == b["zones"] and a.get("export") == b.get("export"), "response")
                if arm in ("D128", "O128"):
                    plan.reduction(a["receipts"][0], b["receipts"][0], diagnostic)
        if synthetic and mode == "B" and not getattr(plan, "thumb", False):
            check(next(it) == {"controls": 42}, "synthetic controls")
        done = next(it)
        ref.public(done, "done matched")
        ref.nums([done["done"], done["matched"]], 2)
        check(done["done"] == block and done["matched"] == (matched if len(pair) >= 2 else 0), "completion")
    for key in ("empty",) if synthetic else ("inventory", "empty"):
        row = next(it)
        ref.public(row, key)
        check(row[key] is True, "privacy")
    sentinel = object()
    check(next(it, sentinel) is sentinel, "trailing")
    return pairs


def stops(index, expected):
    check(type(index) is list and len(index) == expected, "stop count")
    prev = None
    for i, r in enumerate(index, 1):
        ref.nums(r, 4)
        seq, phase, reason, n = r
        check(seq == i and phase <= 2 and reason <= 2 and n <= [2, 8, 32][phase], "stop index")
        check(not (reason == prev == 1), "rollback")
        prev = reason


def image_interval(values):
    """Sensitivity: resample two pairs within each image x order cell."""
    rng = random.Random(12403)
    groups = [[i, i + 4] for i in [0, 1, 2, 3, 8, 9, 10, 11]]
    ordered = sorted(values)
    ranks = [ordered.index(x) for x in values]
    result = []
    for _ in range(10000):
        sample = sorted(ranks[g[rng.randrange(2)]] for g in groups for _ in range(2))
        result.append((ordered[sample[7]] + ordered[sample[8]]) / 2)
    result.sort()
    return [result[249], result[9749]]


def paired(pairs, values):
    ab, ba = [[], []]
    for pair, v in zip(pairs, values, strict=True):
        (ab if next(iter(pair)) == "A" else ba).append(v)
    return ref.estimate([ab, ba])


def metric(pairs, arm, tier, kind):
    def sequence(side):
        d = side[arm]
        rows = {"cold": d["warm"][:1], "warmup": d["warm"][1:], "all": d["warm"] + d["rows"]}.get(
            kind, d["rows"]
        )
        return [s[tier] for s in rows]

    def q(xs):
        if kind in ("p50", "p95"):
            return ref.quantile(xs, kind == "p95")
        return median(list(map(Fraction, xs)))

    x, y = [[sequence(pair[k]) for pair in pairs] for k in "AB"]
    a, b = [list(map(q, v)) for v in (x, y)]
    diff = [(v - u) / 1000 for u, v in zip(a, b, strict=True)]
    ms = paired(pairs, diff)
    pct = paired(pairs, [100 * (v - u) / u for u, v in zip(a, b, strict=True)])
    mid, _lo, _hi, ab, ba = ms
    gap = 2 * abs(ab - ba) > abs(mid)
    result = {
        "levels": [float(median(v) / 1000) for v in (a, b)],
        "ms": list(map(float, ms)),
        "pct": list(map(float, pct)),
        "ms_exact": list(map(str, ms)),
        "pct_exact": list(map(str, pct)),
        "order_gap": gap,
        "reversal": gap and ab * ba < 0,
        "small": sum(t <= 1000 for t in a),
        "images": [float(median(diff[i::4])) for i in range(4)],
        "faster": sum(d < 0 for d in diff),
    }
    if kind in ("p50", "p95"):
        result["image_ci"] = list(map(float, image_interval(diff)))
        result["hot"] = [sum(ref.drift(xs) for xs in v) for v in (x, y)]
        result["cool"] = [sum(ref.drift(xs[::-1]) for xs in v) for v in (x, y)]
        result["max"] = [max(map(max, v)) / 1000 for v in (x, y)]
        result["slow"] = [sum(t >= 500000 for xs in v for t in xs) for v in (x, y)]
    return result


def verdict(results):
    issues = []
    warnings = []
    status = []
    threshold = Fraction(-16667, 1000)
    for endpoint, d in results.items():
        for arm, rows in d.items():
            p = rows["p50"]
            mid, lo, hi, ab, ba = map(Fraction, p["ms_exact"])
            name = f"{endpoint}/{arm}"
            if arm == "O128":
                decision = "uncertain"
                if not (p["order_gap"] or any(p["hot"]) or p["small"]):
                    if hi < threshold and max(ab, ba) < 0:
                        decision = "material_gain"
                    elif lo > threshold and min(ab, ba) > threshold:
                        decision = "below"
                status.append(decision)
            if arm == "D128" and max(mid, ab, ba) >= 0:
                issues.append(name + "/direction")
            if arm == "S1" and (hi > 5 or mid > 3):
                issues.append(name + "/simple")
            if Fraction(rows["cold"]["ms_exact"][0]) > 15:
                issues.append(name + "/cold")
            if Fraction(rows["p95"]["ms_exact"][1]) > 15:
                issues.append(name + "/tail")
            if endpoint == "first":
                a, b = p["slow"]
                if b - a >= 5 and b * 2 > a * 3:
                    warnings.append(name + "/slow")
            if any(p["cool"]):
                warnings.append(name + "/cool")
    return {
        "endpoints": status,
        "issues": issues,
        "warnings": warnings,
        "material_gain": not issues and status == ["material_gain"] * 2,
    }


def complexity(pairs, tier, tail):
    result = {}
    for high, low in [("O128", "S1"), ("D128", "S1"), ("O128", "D128")]:

        def cost(side, arm):
            return ref.quantile([r[tier] for r in side[arm]["rows"]], tail)

        a, b = [[(cost(p[k], high) - cost(p[k], low)) / 1000 for p in pairs] for k in "AB"]
        did = [y - x for x, y in zip(a, b, strict=True)]
        result[high + "-" + low] = {
            k: list(map(float, paired(pairs, v))) for k, v in (("A", a), ("B", b), ("DiD", did))
        }
    return result


def aggregate(pairs):
    out = {}
    for i, t in enumerate(("first", "full")):
        out[t] = {
            a: {kind: metric(pairs, a, i, kind) for kind in ("p50", "p95", "cold", "warmup", "all")}
            for a in plan.ARMS
        }
    costs = {
        f"{t}/{p}": complexity(pairs, i, p == "p95") for i, t in enumerate(out) for p in ("p50", "p95")
    }
    return {"timing": out, "decision": verdict(out), "complexity": costs}


if __name__ == "__main__":
    path, index = sys.argv[1:3]
    stops(json.loads(Path(index).read_text(encoding="utf8")), int(sys.argv[3]))
    phase = "synthetic" if "--synthetic" in sys.argv else "pilot" if "--pilot" in sys.argv else "main"
    pairs = parse(ref.read_records(Path(path)), phase)
    print(json.dumps({"pairs": len(pairs)} if phase != "main" else aggregate(pairs), allow_nan=False))
