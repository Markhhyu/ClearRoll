"""Descriptive SUP controls. No change to the original qualification gates."""

import json
import sys
from itertools import pairwise
from pathlib import Path
from statistics import median

import desktop_records as dr
import navigation_summary as ns

KEYS = ["host_private_mib", "desktop_private_mib", "webview2_private_mib"]


def window(samples, a, b):
    inside = [s for s in samples if a <= s["wall_s"] <= s["through"] < b]
    crossings = sum(s["wall_s"] < b and a <= s["through"] for s in samples) - len(
        inside
    )
    peaks = [max((s[k] for s in inside), default=None) for k in KEYS]
    gaps = [y["wall_s"] - x["wall_s"] for x, y in pairwise(inside)]
    return [len(inside), crossings, max(gaps, default=None), *peaks]


def series(record):
    samples = record["samples"]
    rows = record["report"]["rows"][-54:]
    t = rows[0][2] / 1000
    last = rows[-1][5] / 1000
    intervals = []
    for j, (a, b) in enumerate(pairwise(rows)):
        intervals.append(
            [
                j,
                record["report"]["series"][j],
                a[5] - a[2],
                a[7] - a[5],
                b[2] - a[7],
                b[2] - a[2],
            ]
        )
    return {
        "busy": window(samples, t, last),
        "late": window(samples, t + 30, rows[-1][2] / 1000 - 2),
        "recovery": window(samples, last, last + 30),
        "last_ms": rows[-1][7] - rows[-1][5],
        "gaps": intervals,
    }


def paired(blocks, a, b):
    values = [row[a] - row[b] for row in blocks]
    first = [
        v for v, o in zip(values, ns.ORDERS, strict=True) if o.index(a) < o.index(b)
    ]
    second = [
        v for v, o in zip(values, ns.ORDERS, strict=True) if o.index(a) > o.index(b)
    ]
    return ns.contrast(values) + [median(first), median(second)]


def tables(rows):
    parsed = ns.parse(rows)
    cycles = [{} for _ in ns.ORDERS]
    records = iter(r for r in rows if "report" in r)
    for i, seq in enumerate(ns.ORDERS):
        for mode in seq:
            cycles[i][mode] = series(next(records))
    result = {}
    for label in ns.GROUPS:
        for k, key in enumerate(KEYS):
            data = [{m: b[m][label][key] for m in "OAB"} for b in parsed["blocks"]]
            metrics = {}
            for i, name in enumerate(
                ("base", "peak", "last", "rise", "retained", "area")
            ):
                metrics[name] = [{m: v[i] for m, v in row.items()} for row in data]
            if label == "series":
                for name in ("busy", "late", "recovery"):
                    metrics[name] = [
                        {m: v[name][k + 3] for m, v in row.items()} for row in cycles
                    ]
            entry = {}
            for name, blocks in metrics.items():
                entry[name] = {
                    "raw": blocks,
                    "pairs": {
                        a + b: paired(blocks, a, b)
                        for a, b in ("BA", "AO", "BO")
                        if all(
                            row[a] is not None and row[b] is not None for row in blocks
                        )
                    },
                }
            entry["curve"] = {
                m: [
                    median(v) if None not in v else None
                    for v in zip(*(row[m][6:] for row in data), strict=True)
                ]
                for m in "OAB"
            }
            result[label + "_" + key] = entry
    return {"stages": result, "series": cycles}


if __name__ == "__main__":
    print(
        json.dumps(
            tables(dr.unpack(dr.read_records(Path(sys.argv[1])), "control")),
            allow_nan=False,
        )
    )
