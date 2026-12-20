"""Offline paired summaries. Only anonymous numeric records enter this module."""

import json
import sys
from fractions import Fraction
from pathlib import Path
from statistics import median

import numpy as np
from overlap import ARMS, BATCHES, REPS, SEED, order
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
    small = hot = 0
    for row in rows:
        seq = list(row)
        pos = int(seq.index(a) > seq.index(b))
        x, y = [quantile(row[k], tail) for k in (a, b)]
        small += int(x <= floor)
        hot += int(drift(row[a]) or drift(row[b]))
        absolute[pos].append(y - x)
        relative[pos].append((y - x) * 100 / x)
    mid, lo, hi, ab, ba = estimate(absolute)
    reversal = ab * ba < 0 and 2 * abs(ab - ba) > abs(mid)
    decision = "uncertain"
    if not hot and not reversal:
        if lo > LIMIT and min(ab, ba) > 0:
            decision = "material"
        if hi < LIMIT and max(ab, ba) < LIMIT:
            decision = "below"
    return {
        "ms": [float(x / 1000) for x in (mid, lo, hi, ab, ba)],
        "pct": [float(x) for x in estimate(relative)],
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


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("overlap.jsonl")
    parsed = parse(
        json.loads(line, object_pairs_hook=unique_keys) for line in path.read_text().splitlines()
    )
    print(json.dumps(list(summary(parsed)), allow_nan=False))
