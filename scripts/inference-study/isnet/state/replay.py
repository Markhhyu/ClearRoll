"""Recompute labels independently of latency. Run verify.mjs as well for order and native contracts."""
import json
import math
from statistics import median

from history import HERE, history, read
from oracle import state_oracle as ref
from tools.group import classify
from track import guard


def number(x):
    try:
        return type(x) in (int, float) and math.isfinite(x)
    except OverflowError:
        return False


def state(samples):
    label = classify(samples)
    assert label == ref.classify(samples)
    return label


def window(row):
    signal = row["signal"]
    assert signal and all(number(row[k]) and row[k] >= 0 for k in ("init", "samplerCpu", "wall"))
    last = cpu = 0
    load = []
    for t, v, busy, own, ac, process, end, cost in signal:
        assert all(map(number, (t, busy, own, ac, process, end, cost)))
        assert last < t <= end <= row["wall"] + 1 and 0 <= cost <= end
        assert v is None or (number(v) and v >= 0)
        assert process >= cpu and own >= 0
        load.append([t, busy, own])
        guard(load, ac)
        last, cpu = t, process
    if row["workers"]:
        origins, buckets = row["offsets"], row["buckets"]
        assert len(origins) == len(buckets) == row["workers"]
        for start, worker in zip(origins, buckets):
            assert number(start) and start >= 0 and worker
            for t, c, n in worker:
                assert number(t) and number(c) and 0 <= c <= t + 100
                assert type(n) is int and n > 0
            assert row["seconds"] * 1000 - 1 <= worker[-1][0] <= row["wall"] - start + 1
        low = max(origins)
        high = min(o + w[-1][0] for o, w in zip(origins, buckets))
    else:
        # openStart is not exported by the frozen PE. Its offset cannot exceed
        # launch-to-exit time minus the last elapsed timestamp.
        high = row["probe"]["calls"][-1][10]
        low = max(0, row["wall"] - high)
    return [[t, v] for t, v, *_ in signal if low <= t <= high]


def slices(row, samples, baseline):
    zero = min(row["offsets"])
    pieces = ref.slice_60s_pdh([[t - zero, v] for t, v in samples], classifier=state)
    totals = [[0, 0, 0] for _ in pieces]
    for origin, worker in zip(row["offsets"], row["buckets"]):
        t = cpu = n = 0
        for end, c, count in worker:
            # Avoid inventing sub-bucket samples. Charge each bin to its midpoint.
            i = int((origin - zero + (t + end) / 2) // 5000)
            if i < len(pieces):
                totals[i][0] += end - t
                totals[i][1] += c - cpu
                totals[i][2] += count - n
            t, cpu, n = end, c, count
    for part, (ms, cpu, count) in zip(pieces, totals):
        rate = count * 1000 / ms if ms else None
        part.update(rate=rate, relative=rate / baseline if rate and baseline else None,
                    occupancy=cpu / ms if ms else None)
    return pieces


def assess(row, baseline=None):
    samples = window(row)
    assert type(row["extraTicks"]) is int and row["extraTicks"] >= 0
    assert len(row["bands"]) == 2
    for band in row["bands"]:
        if band is not None:
            assert row["meter"] and len(band) == 6
            assert all(x is None or number(x) for x in band)
    label = state(samples)
    values = [v for _, v in samples if v is not None]
    result = dict(state=label, n=len(samples), valid=len(values),
                  pdh=median(values) if values else None, bands=row["bands"])
    if row["workers"]:
        stats = ref.evaluate_cpu_decay(row["buckets"], row["seconds"], baseline)
        offsets = row["offsets"]
        end = min(o + w[-1][0] for o, w in zip(offsets, row["buckets"]))
        result.update(spreadMs=max(offsets) - min(offsets), commonMs=max(0, end - max(offsets)))
        result.update(stats)
        result["rate"] = stats["overall"]["iter_per_s"]
        if row["seconds"] == 60:
            result["slices"] = slices(row, samples, baseline)
    else:
        p = row["probe"]
        calls = p["calls"]
        result.update(ref.evaluate_isnet_decay([c[5] for c in calls]))
        result.update(active=p["primaryMs"], p95=p["p95FullCallMs"], cpu=p["processCpuMs"],
                      uncertainty=row["wall"] - calls[-1][10])
    result["discordant"] = ((label == "normal" and result["regime"] == "decayed") or
                            (label == "abnormal" and result["regime"] in ("normal", "non_decayed")))
    return result


def block_summary(rows):
    base = {}
    items = []
    for row in rows:
        w = row["workers"]
        item = assess(row, base.get(w))
        if row["role"] == "anchor" and w not in base:
            clean = item["state"] == item["regime"] == "normal"
            base[w] = item["rate"] if clean else None
        items.append(item)

    def find(role, workers, meter=True):
        return [i for i, r in enumerate(rows) if r["role"] == role and r["workers"] == workers
                and r["meter"] == meter and r["seconds"] in (0, 10)]

    recovery = []
    for w in (1, 12, 0):
        a, b = [items[i] for i in find("anchor" if w else "probe", w)]
        key = "rate" if w else "active"
        result = ref.evaluate_recovery(a["state"], b["state"], a[key], b[key],
                                       metric_kind="throughput" if w else "latency")
        normal = "normal" if w else "non_decayed"
        if result["status"] == "recovered" and any(
            x["discordant"] or x["regime"] != normal for x in (a, b)
        ):
            result["status"] = "uncertain_recovery"
        recovery.append(result)

    costs = []
    for w in (12, 0):
        off, = find("cost" if w else "probe", w, False)
        on, = [i for i in find("scan" if w else "probe", w) if abs(i - off) == 1]
        k = "rate" if w else "active"
        pct = (items[on][k] / items[off][k] - 1) * (-100 if w else 100)
        delta = rows[on]["wall"] - rows[off]["wall"]
        wall_pct = delta * 100 / rows[off]["wall"]
        if items[on]["regime"] != items[off]["regime"]:
            verdict = "regime_change"
        elif abs(pct) > 5 or abs(wall_pct) > 5:
            verdict = "exceeded" if abs(delta) > 500 else "relative_only"
        elif items[on]["state"] != items[off]["state"] or items[on]["state"] == "uncertain":
            verdict = "unresolved"
        else:
            verdict = "within_bounds"
        costs.append(dict(pct=pct, delta=delta, wallPct=wall_pct, verdict=verdict,
                          totalDelta=rows[on]["total"] - rows[off]["total"],
                          on=items[on]["regime"], off=items[off]["regime"]))
    return dict(items=items, recovery=recovery, costs=costs)


def replay(data):
    if not __debug__:
        raise RuntimeError("assertions required")
    assert len(data["blocks"]) == 4
    previous = []
    for name, r, samples, label in history(read(HERE / "history.json"), state):
        stats = (ref.evaluate_cpu_decay(r["workers"], 15) if "workers" in r else
                 ref.evaluate_isnet_decay([c[5] for c in r["calls"]]))
        previous.append([name, len(samples), label, stats["regime"]])
    excluded = data["excluded"]
    if excluded:
        assert excluded["status"] == "INVALID_INTERFERENCE_DIAGNOSTIC"
        residual = excluded["residual"]
        assert all(map(number, residual)) and len(residual) >= 10
        assert sum(residual[-10:]) >= 400
        assert all(sum(residual[i:i+10]) < 400 for i in range(len(residual)-10))
    return dict(previous=previous, blocks=[block_summary(b["runs"]) for b in data["blocks"]],
                invalid=[assess(r) for r in excluded["runs"]] if excluded else [])


if __name__ == "__main__":
    print(json.dumps(replay(read(HERE / "study.json")), allow_nan=False))
