"""Validate the entire anonymous run before summarizing any comparison."""

import json
import sys
from fractions import Fraction
from pathlib import Path
from statistics import mean, median

import attribution as m
import overlap as plan
import overlap_summary as ref
from raw_checks import check

PAIRS = (("S1", "O128"), ("D128", "O128"), ("S1", "D128"))


def setup(row, label):
    ref.public(row, "setup metrics")
    check(row["setup"] == label, "setup")
    v = row["metrics"]
    extra = {"B0": "", "S0": " provider 0 1 mask", "R0": " provider 0 1", "reset": " provider"}
    ref.public(v, "version draws renders stale hit inference cache" + extra[label])
    ref.nums([v[k] for k in ("version", "draws", "renders", "stale", "inference", "cache")], 6)
    check(v["hit"] is (label != "B0") and min(v["version"], v["draws"], v["renders"]) > 0, "startup")
    check(v["stale"] < v["renders"], "no startup presentation")
    if label == "B0":
        check(v["inference"] == 0, "cold")
        return
    check(v["provider"] == "CPU" and v["inference"] == 2, "ISNet")
    if label == "reset":
        return
    if label == "S0":
        mask = v["mask"]
        ref.public(mask, "area asymmetric")
        check(0 < mask["area"] < 1 and 0.001 < mask["asymmetric"] <= 1, "mask")
    for face, pixels in enumerate((1680633, 11862421)):
        s = v[str(face)]
        ref.public(s, "peak nz pixels" + (" near_peak near_n far_n far d" if label == "R0" else ""))
        values = [x for k, x in s.items() if k != "d"]
        ref.nums(values, len(values))
        check(s["pixels"] == pixels and s["peak"] >= 256 and 0 < s["nz"] <= pixels, "pixels")
        if label == "R0":
            check(
                s["near_peak"] >= 256
                and s["near_n"] >= 64
                and s["far"] == s["far_n"] == 0
                and 0 <= s["d"] <= 0.08,
                "R0",
            )
        else:
            check(0.02 <= s["nz"] / pixels <= 0.85, "S0")


def zones(row, pixels):
    ref.nums(row["zones"], 4)
    peak, n, near, far = row["zones"]
    check(65535 >= peak >= 256 and 64 <= n <= near and far > 0 and near + far <= pixels, "zones")


def boundary(v, entry):
    ref.nums(v, 3)
    ref.resource(v, entry)


def parse(records, pilot=False, model=m):
    try:
        return _parse(records, pilot, model)
    except StopIteration:
        check(False, "truncated run")


def _parse(records, pilot, model):
    it = iter(records)
    result = {"plain": [], "ticks": []}
    for mode, b in model.schedule(pilot):
        row = next(it)
        ref.public(row, "mode batch sample admission")
        check((row["mode"], row["batch"], row["sample"]) == (mode, b, b % 4), "batch")
        boundary(row["admission"], True)
        ramp = mode == "pilot"
        timed = mode in ("pilot", "ticks")
        for label in ("B0", "S0", "R0", "reset") if ramp else ("B0", "S0"):
            setup(next(it), label)
        arms = (
            ["S1"] + [f"{a}{n}" for n in plan.RAMP[1:] for a in "DO"]
            if ramp
            else [a for a in plan.order(b) if a in m.ARMS]
        )
        block = {}
        action = gen = trace = rpc = 0
        for arm in arms:
            load, data = next(it), next(it)
            ref.public(load, "load zones size" + (" device" if timed else ""))
            ref.public(data, "arm warm rows aux boundary")
            check(load["load"] == data["arm"] == arm, "arm")
            zones(load, 1680633)
            check(load["size"] == [s[::-1] if b % 2 else s for s in [[648, 432], [1587, 1059]]], "Fit")
            if timed:
                check(load["device"] == [64, 1, 10272], "device")
                ref.nums([data["aux"]], 1)
                check(data["aux"] <= 2 * (len(data["warm"]) + len(data["rows"])), "auxiliary dispatches")
            else:
                check(data["aux"] is None, "unexpected probe")
            boundary(data["boundary"], False)
            check(
                len(data["warm"]) == 3 and len(data["rows"]) == (0 if ramp else 2 if pilot else plan.REPS),
                "count",
            )
            for index, sample in enumerate(data["warm"] + data["rows"]):
                action += 1
                if model is not m and mode != "plain":
                    model.decompose(sample, action)
                    if index and sample[-1][0]:
                        check(sample[-1][3] == gen, "previous action mismatch")
                    check(sample[5] > gen and sample[8][0] > trace, "old light frame")
                    gen, trace = sample[5], sample[9][0]
                    if ramp:
                        ref.nums(sample[2:4], 2)
                        check(
                            0 < min(sample[2:4]) <= max(sample[2:4]) < 80000 and sample[1] < 2000000,
                            "light ramp",
                        )
                    else:
                        check(sample[2:4] == [None, None], "unexpected device")
                elif timed:
                    m.decompose(sample, action)
                    check(sample[5] > gen and sample[8][0] > trace and sample[8][2][0] > rpc, "old frame")
                    gen, trace, rpc = sample[5], sample[9][0], sample[9][2][0]
                    if ramp:
                        check(max(sample[2:4]) < 80000 and sample[1] < 2000000, "ramp")
                else:
                    ref.nums(sample, 2)
                    check(0 < sample[0] < sample[1] < 15000000, "plain")
            if timed and not pilot:
                check(all(len({r[i] for r in data["rows"]}) > 1 for i in (2, 3)), "dead timer")
            if ramp and arm in ("O128", "D128"):
                export = next(it)
                ref.public(export, "export zones")
                check(export["export"] == arm and max(r[3] for r in data["warm"]) < 25000, "export")
                zones(export, 11862421)
            block[arm] = data["rows"] or data["warm"]
        check(next(it) == {"done": b}, "incomplete")
        result["ticks" if timed or (mode == "lean" and not pilot) else "plain"].append(block)
    check(list(it) == [{"inventory": True}, {"empty": True}], "end")
    return result


def grouped(values, order):
    return ref.estimate([[v for v, s in zip(values, order, strict=True) if s == j] for j in (0, 1)])


def ms(values):
    return [float(x / 1000) for x in values]


def perturb(blocks, idx, tail):
    orders = [int(mode != "plain") for mode, _ in list(m.schedule())[::2]]
    rows = {
        mode: [{k: [r[idx] for r in group] for k, group in b.items()} for b in batches]
        for mode, batches in blocks.items()
    }
    q = {
        mode: [{a: ref.quantile(v, tail) for a, v in b.items()} for b in batches]
        for mode, batches in rows.items()
    }
    delta = {a: [t[a] - p[a] for t, p in zip(q["ticks"], q["plain"], strict=True)] for a in m.ARMS}
    result = {"groups": {}, "changes": {}, "flags": []}

    def impact(key, vals, limit):
        x = grouped(vals, orders)
        if (not tail and abs(x[0]) > limit) or (tail and abs(x[0]) > 15000):
            result["flags"].append(("tail_warn " if tail else "perturb ") + key)
        if x[3] * x[4] < 0:
            result["flags"].append("order " + key)
        return x

    for a in m.ARMS:
        shifts = impact(a, delta[a], 5000)
        if not tail and max(abs(x) for x in shifts[1:3]) > 10000:
            result["flags"].append("level_ci " + a)
        result["groups"][a] = {
            "levels": [float(median(b[a] for b in batches) / 1000) for batches in q.values()],
            "shift": ms(shifts),
        }
    for a, b in PAIRS:
        key = b + "-" + a
        changes = {k: ref.contrast(v, a, b, tail, 1000) for k, v in rows.items()}
        base = Fraction(changes["plain"]["ms_exact"][0]) * 1000
        limit = min(8000, max(3000, abs(base) / 10))
        shifts = impact(key, [y - x for x, y in zip(delta[a], delta[b], strict=True)], limit)
        if {v["decision"] for v in changes.values()} == {"material", "below"}:
            result["flags"].append("flip " + key)
        result["changes"][key] = {**changes, "did": ms(shifts)}
    return result


def heating(values):
    return ref.median_us(values[:10]) > 0 and ref.drift(values)


def anchors(rows, idx, tail, model=m):
    # Rank by the endpoint, not each stage. Keep the complete vector for ties too.
    ordered = sorted(rows, key=lambda row: row[idx])
    keep = ordered[18:19] if tail else ordered[9:11]
    profiles = [model.decompose(r, r[4])[idx] for r in keep]
    vector = {k: Fraction(sum(v[k] for v in profiles), len(keep)) for k in profiles[0]}
    check(sum(vector.values()) == ref.quantile([r[idx] for r in rows], tail), "anchor closure")
    return vector


def ledger(blocks, idx, model=m):
    # One vector per edit, then arithmetic means per batch. No marginal percentile stitching.
    vectors = [
        {a: [model.decompose(r, r[4])[idx] for r in series] for a, series in block.items()}
        for block in blocks
    ]
    names = list(vectors[0]["S1"][0])
    # Both transport boundaries are identifiable round-trip envelopes only.
    gaps = [k for k in names if k.endswith(("renderGap", "rustOther", "hostRest"))]
    for batch in vectors:
        for rows in batch.values():
            for row in rows:
                row["endpoint"] = sum(row.values())
                row["unresolved"] = sum(row[k] for k in gaps)
                row["transportBoundary"] = sum(
                    row[k] for k in names if k.endswith(("bridgeGap", "pipeGap", "commandRoundTrip"))
                )
    result = {"levels": {}, "changes": {}, "flags": [], "anchors": {}, "contributors": {}}
    for tail in (False, True):
        ranked = [{a: anchors(series, idx, tail, model) for a, series in block.items()} for block in blocks]
        target = result["anchors"]["P95" if tail else "P50"] = {}
        for a, b in PAIRS:
            order = [int(list(v).index(a) > list(v).index(b)) for v in ranked]
            target[b + "-" + a] = {
                k: ms(grouped([v[b][k] - v[a][k] for v in ranked], order)) for k in names
            }
    for a in m.ARMS:

        def med(k, arm=a):
            return median(median(r[k] for r in b[arm]) for b in vectors)

        result["levels"][a] = {k: float(med(k) / 1000) for k in ("endpoint", "unresolved")}
        if abs(med("unresolved")) > max(5000, med("endpoint") / 20):
            result["flags"].append(a)
    for a, b in PAIRS:
        order = [int(list(v).index(a) > list(v).index(b)) for v in vectors]
        stages = {}
        for key in names + ["endpoint", "unresolved", "transportBoundary"]:
            diff = [
                Fraction(sum(r[key] for r in v[b]) - sum(r[key] for r in v[a]), plan.REPS) for v in vectors
            ]
            stages[key] = [
                float(mean(diff) / 1000),
                *ms(grouped(diff, order)),
                sum(heating([r[key] for r in v[k]]) for v in vectors for k in (a, b)),
            ]
        if abs(stages["unresolved"][0]) > max(5, abs(stages["endpoint"][0]) / 10):
            result["flags"].append(b + "-" + a)
        result["changes"][b + "-" + a] = stages
        supported = sorted(
            (
                k
                for k in names
                if k not in gaps
                and stages[k][0] > 0
                and min(stages[k][2], stages[k][4], stages[k][5]) > 0
                and not stages[k][6]
            ),
            key=lambda k: -stages[k][0],
        )
        cumulative = 0
        selected = []
        for k in supported:
            selected.append(k)
            cumulative += stages[k][0]
            if cumulative >= 0.8 * stages["endpoint"][0]:
                break
        result["contributors"][b + "-" + a] = {
            "supported": selected,
            "covered": stages["endpoint"][0] > 0 and cumulative >= 0.8 * stages["endpoint"][0],
        }
    return result


def rollback(stops):
    # [attempt, phase (0..2), reason (0=competition,1=harness,2=other), completed processes]
    check(type(stops) is list, "stops")
    streak = 0
    triggered = False
    for n, item in enumerate(stops, 1):
        ref.nums(item, 4)
        seq, phase, reason, count = item
        check(seq == n and phase <= 2 and reason <= 2 and count <= (2, 8, 32)[phase], "attempt")
        streak = streak + 1 if reason == 1 else 0
        triggered = triggered or streak >= 2
    return triggered


def verdict(results, stops):
    hard = ["rollback"] if rollback(stops) else []
    warnings = []
    for name in ("first", "full"):
        report = results[name]
        for q in ("P50", "P95"):
            for flag in report[q]["flags"]:
                (warnings if flag.startswith(("tail_warn", "order")) else hard).append(f"{name} {q} {flag}")
        means = report["means"]
        for flag in means["flags"]:
            if flag in m.ARMS or report["P50"]["changes"][flag]["plain"]["decision"] == "material":
                hard.append(f"{name} residual {flag}")
        for key, entry in report["P50"]["changes"].items():
            if entry["plain"]["decision"] == "material" and (
                entry["ticks"]["decision"] != "material" or not means["contributors"][key]["covered"]
            ):
                hard.append(f"{name} unsupported {key}")
    return {
        "passed": not hard,
        "hard_failures": hard,
        "warnings": warnings,
        "fallback_action": "rollback" if "rollback" in hard else "diagnostic_only" if hard else "none",
    }


def summary(blocks, stops=None, model=m):
    results = {}
    for i, name in enumerate(("first", "full")):
        results[name] = {
            "P50": perturb(blocks, i, False),
            "P95": perturb(blocks, i, True),
            "means": ledger(blocks["ticks"], i, model),
        }
    for arm in m.ARMS:
        diagnostics = [model.diagnostics(r) for b in blocks["ticks"] for r in b[arm]]
        results[arm] = {}
        for k in diagnostics[0]:
            vals = [d[k] for d in diagnostics if d[k] is not None]
            results[arm][k] = [len(vals), median(vals) if vals else None, max(vals, default=None)]
    return {**results, **verdict(results, [] if stops is None else stops)}


if __name__ == "__main__":
    pilot = "--pilot" in sys.argv
    data = parse(ref.read_records(Path(sys.argv[1])), pilot)
    stops = json.loads(Path(sys.argv[2]).read_text(encoding="utf8"))
    result = {"pairs": len(data["ticks"]), "passed": not rollback(stops)} if pilot else summary(data, stops)
    print(json.dumps(result, allow_nan=False))
    sys.exit(0 if result["passed"] else 2)
