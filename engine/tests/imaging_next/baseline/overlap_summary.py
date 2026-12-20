"""Offline paired summaries. Only anonymous numeric records enter this module."""

import json
import sys
from fractions import Fraction
from pathlib import Path
from statistics import median

import numpy as np
from overlap import ARMS, BATCHES, RAMP, REPS, SEED, order
from raw_checks import check

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/imaging_next/timing"))
from paired_latency import interval, median_us, unique_keys

LIMIT = 16667
CONTRASTS = (
    ("S1", "O16"),
    ("S1", "D16"),
    ("D16", "O16"),
    ("S1", "D128"),
    ("S1", "O128"),
    ("D128", "O128"),
    ("O128", "L128"),
    ("S1", "L128"),
)


def quantile(us, tail):
    check(len(us) == REPS and all(type(v) is int and v > 0 for v in us), "samples")
    return Fraction(sorted(us)[(95 * len(us) + 99) // 100 - 1]) if tail else median_us(us)


def drift(us):
    ranks = [sum((x > v) + (x >= v) for v in us) for x in us]
    rho = float(np.corrcoef(range(len(us)), ranks)[0, 1]) if len(set(us)) > 1 else 0.0
    return rho > 0.7 and 100 * median_us(us[10:]) > 115 * median_us(us[:10])


def estimate(groups):
    check(len(groups[0]) == len(groups[1]) > 0, "balance")
    paired = [v for pair in zip(*groups) for v in pair]
    low, high = interval(paired, SEED)
    return [median(paired), low, high, median(groups[0]), median(groups[1])]


def contrast(rows, a, b, tail, floor):
    absolute, relative = [[], []], [[], []]
    small = hot = cooling = 0
    for row in rows:
        seq = list(row)
        pos = int(seq.index(a) > seq.index(b))
        x, y = [quantile(row[k], tail) for k in (a, b)]
        small += int(x <= floor)
        hot += int(drift(row[a]) or drift(row[b]))
        cooling += int(drift(row[a][::-1]) or drift(row[b][::-1]))
        absolute[pos].append(y - x)
        relative[pos].append((y - x) * 100 / x)
    mid, lo, hi, ab, ba = estimate(absolute)
    order_gap = 2 * abs(ab - ba) > abs(mid)
    reversal = ab * ba < 0 and order_gap
    decision = "uncertain"
    if not hot and not reversal:
        if lo > LIMIT and min(ab, ba) > 0:
            decision = "material"
        if hi < LIMIT and max(ab, ba) < LIMIT:
            decision = "below"
    milliseconds = [x / 1000 for x in (mid, lo, hi, ab, ba)]
    percent = estimate(relative)
    return {
        "ms": list(map(float, milliseconds)),
        "pct": list(map(float, percent)),
        "ms_exact": list(map(str, milliseconds)),
        "pct_exact": list(map(str, percent)),
        "order_gap": order_gap,
        "cooling": cooling,
        "sensitivity": "uncertain"
        if order_gap or cooling
        else decision
        if floor == 1000
        else "diagnostic",
        "small": small,
        "drift": hot,
        "reversal": reversal,
        "decision": decision if floor == 1000 else "diagnostic",
    }


def public(record, fields):
    # Fail closed before publishing the complete run. No arbitrary text fields.
    check(type(record) is dict and set(record) == set(fields.split()), "fields")


def nums(values, n):
    check(
        type(values) is list
        and len(values) == n
        and all(type(x) is int and 0 <= x < 10**8 for x in values),
        "numbers",
    )


def resource(values, admission):
    # Total capacity (MiB) observed on the reference laptop.
    temp, load, used = values
    check(
        0 <= temp < 85 and 0 <= load <= (39 if admission else 100) and 0 < used * 100 <= 8188 * 85,
        "resource",
    )


def parse(records):
    it = iter(records)
    result = {}
    sizes = {}
    device = None
    for mode, count in BATCHES.items():
        rows = []
        for batch in range(count):
            item = next(it)
            public(item, "mode batch sample admission")
            nums(item["admission"], 3)
            resource(item["admission"], True)
            check((item["mode"], item["batch"], item["sample"]) == (mode, batch, batch % 4), "sequence")
            for label in ("B0", "S0"):
                setup = next(it)
                public(setup, "setup metrics")
                m = setup["metrics"]
                public(
                    m,
                    "version draws renders stale hit inference cache"
                    + (" provider 0 1 mask" if label == "S0" else ""),
                )
                nums([m[k] for k in ("version", "draws", "renders", "stale", "inference", "cache")], 6)
                check(min(m["version"], m["draws"], m["renders"]) > 0, "setup response")
                check(
                    setup["setup"] == label
                    and m["hit"] is (label == "S0")
                    and (m["inference"] > 0) == (label == "S0"),
                    "setup",
                )
                if label == "S0":
                    public(m["mask"], "area asymmetric")
                    check(0 < m["mask"]["area"] < 1 and 0.001 < m["mask"]["asymmetric"] <= 1, "mask")
                    for k in ("0", "1"):
                        public(m[k], "peak nz pixels")
                        nums(list(m[k].values()), 3)
                        check(
                            m[k]["peak"] >= 256 and 0.02 <= m[k]["nz"] / m[k]["pixels"] <= 0.85,
                            "subject",
                        )
                    check(
                        m["provider"] == "CPU"
                        and m["0"]["pixels"] == 1680633
                        and m["1"]["pixels"] == 11862421,
                        "resolution",
                    )
            block = {}
            for arm in order(batch):
                load = next(it)
                public(load, "load zones size" + (" device" if mode == "ticks" else ""))
                nums(load["zones"], 4)
                check(
                    load["zones"][1] <= load["zones"][2] and sum(load["zones"][2:]) <= 1680633, "zones"
                )
                check(
                    load["load"] == arm
                    and load["zones"][0] >= 256
                    and load["zones"][1] >= 64
                    and load["zones"][3] > 0,
                    "signal",
                )
                check(sizes.setdefault(batch % 4, load["size"]) == load["size"], "sizes")
                dimensions = [[648, 432], [1587, 1059]]
                check(load["size"] == [s[::-1] if batch % 2 else s for s in dimensions], "Fit")
                if mode == "ticks":
                    check(load["device"] == [64, 1, 10272], "clock")
                    device = device or load["device"]
                    check(load["device"] == device, "device")
                data = next(it)
                public(data, "arm warm rows aux boundary")
                nums(data["boundary"], 3)
                resource(data["boundary"], False)
                if mode == "ticks":
                    nums([data["aux"]], 1)
                else:
                    check(data["aux"] is None, "unexpected probe")
                check(data["arm"] == arm and len(data["rows"]) == REPS and len(data["warm"]) == 3, "arm")
                for values in data["warm"] + data["rows"]:
                    check(
                        len(values) == (2 if mode == "plain" else 4)
                        and all(type(x) is int and x > 0 for x in values)
                        and values[0] <= values[1] < 15000000,
                        "time or missing first",
                    )
                    if mode == "ticks":
                        check(
                            max(values[2:]) < 400000
                            and values[2] <= values[0]
                            and values[3] <= values[1],
                            "timestamp",
                        )
                if mode == "ticks":
                    for i in (2, 3):
                        check(len({r[i] for r in data["rows"]}) > 1, "dead device timer")
                block[arm] = data["rows"]
            check(next(it) == {"done": batch}, "incomplete")
            rows.append(block)
        result[mode] = rows
    check(list(it) == [{"inventory": True}, {"empty": True}], "completion")
    return result


def summary(parsed):
    for metric in ("first", "final", "gpu_live", "gpu_full"):
        column = ("first", "final", "gpu_live", "gpu_full").index(metric)
        gpu = column >= 2
        blocks = parsed["ticks" if gpu else "plain"]
        rows = [{arm: [v[column] for v in series] for arm, series in block.items()} for block in blocks]
        for tail in (False, True):
            levels = {
                arm: float(median(quantile(row[arm], tail) for row in rows) / 1000) for arm in ARMS
            }
            changes = {
                b + "-" + a: contrast(rows, a, b, tail, 100 if gpu else 1000) for a, b in CONTRASTS
            }
            yield {"metric": metric, "p": 95 if tail else 50, "levels": levels, "changes": changes}


def read_records(path):
    return [json.loads(line, object_pairs_hook=unique_keys) for line in path.read_text().splitlines()]


def pilot(records, stopped=False):
    it = iter(records)
    arms = ["S1"] + [f"{a}{n}" for n in RAMP[1:] for a in "DO"] + [f"L{n}" for n in RAMP]
    for batch in range(1 if stopped else 4):
        item = next(it)
        check((item["mode"], item["batch"], item["sample"]) == ("pilot", batch, batch), "pilot order")
        resource(item["admission"], True)
        for label in ("B0", "S0", "R0", "reset"):
            setup = next(it)
            m = setup["metrics"]
            check(
                setup["setup"] == label
                and m["hit"] is (label != "B0")
                and (label == "B0" or m["provider"] == "CPU" and m["inference"] == 2),
                "pilot setup",
            )
            if label == "R0":
                for key in ("0", "1"):
                    v = m[key]
                    check(
                        v["near_peak"] >= 256
                        and v["near_n"] >= 64
                        and v["far"] == v["far_n"] == 0
                        and v["d"] <= 0.08,
                        "pilot locality",
                    )
        for arm in arms:
            load, run = next(it), next(it)
            check(
                load["load"] == run["arm"] == arm and len(run["warm"]) == 3 and not run["rows"], "ramp"
            )
            check(
                load["zones"][0] >= 256 and load["zones"][1] >= 64 and load["zones"][3] > 0,
                "pilot signal",
            )
            for a, b, c, d in run["warm"]:
                check(0 < c <= a <= b < 2000000 and 0 < d <= b and max(c, d) < 80000, "pilot timing")
            peak = max(row[3] for row in run["warm"])
            if arm in ("D128", "O128"):
                export = next(it)
                check(
                    peak < 25000
                    and export["export"] == arm
                    and export["zones"][0] >= 256
                    and export["zones"][1] >= 64
                    and export["zones"][3] > 0,
                    "pilot export",
                )
            if stopped and arm == "L128":
                check(peak >= 25000, "export stop")
        if not stopped:
            check(next(it) == {"done": batch}, "pilot completion")
    check(not list(it), "pilot extras")


def previous(pilots, stops):
    end = [{"inventory": True}, {"empty": True}]
    check(pilots[-2:] == end, "pilot cleanup")
    pilot(pilots[:-2])
    check([r["attempt"] for r in stops] == [1] * 3 + [2] * 44 + [3] * 75 + [4] * 9, "stop inventory")
    for index in range(1, 5):
        rows = [r["record"] for r in stops if r["attempt"] == index]
        check(
            rows[-3:-1] == end
            and rows[-1]["stop"] == ("export safety" if index == 2 else "device busy"),
            "stop",
        )
        if index == 2:
            pilot(rows[:-3], True)
        if index >= 3:
            batches = 4 if index == 3 else 0
            check([r["done"] for r in rows if "done" in r] == list(range(batches)), "partial batches")
            prefix = [arm for i in range(batches + 1) for arm in order(i)][: 26 if index == 3 else 1]
            check(
                [r["arm"] for r in rows if "arm" in r] == prefix
                and rows[-4]["load"] == order(batches)[len(prefix) % 6],
                "partial arms",
            )


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("overlap.jsonl")
    if len(sys.argv) == 1:
        previous(
            read_records(path.with_name("overlap_pilot.jsonl")),
            read_records(path.with_name("overlap_stops.jsonl")),
        )
    parsed = parse(read_records(path))
    print(json.dumps(list(summary(parsed)), allow_nan=False))
