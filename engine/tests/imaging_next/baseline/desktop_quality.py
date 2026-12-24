"""Descriptive only. A stopped trial cannot be replaced by new data."""

import json
import sys
from pathlib import Path
from statistics import median

import thumb_live as live

ARMS = ("S1", "D128", "O128")


def levels(us):
    return [
        median(us) / 1000,
        sorted(us)[(95 * len(us) + 99) // 100 - 1] / 1000,
        max(us) / 1000,
    ]


def scope(group):
    edits = [r for d in group for r in d["rows"]]
    all_edits = [r for d in group for r in d["warm"] + d["rows"]]
    receipts = [d["receipts"][0] for d in group]
    return {
        "n": len(edits),
        "all": len(all_edits),
        "live": levels([r[0] for r in edits]),
        "full": levels([r[1] for r in edits]),
        "spikes": [
            sum(r[i] >= t for r in edits)
            for i, t in ((0, 500000), (1, 900000), (1, 1000000))
        ],
        "all_live": levels([r[0] for r in all_edits]),
        "all_full": levels([r[1] for r in all_edits]),
        "all_spikes": sum(r[0] >= 500000 for r in all_edits),
        "first": [median(d["warm"][0][i] for d in group) / 1000 for i in (0, 1)],
        "drain": levels([p["drain"] for p in receipts]),
        "wall": levels([p["wall"] for p in receipts]),
        "thumb": [
            sum(p["thumb"][i] for p in receipts)
            for i in (0, 1, 2, 3, 4, 5, 6, 11, 12, 13, 14, 16)
        ],
        "worst": max(p["thumb"][15] for p in receipts) / 1000,
        "per_image": [
            [
                r["wall"] / 1000,
                r["drain"] / 1000,
                *[v / 1000 for s in d["rows"] for v in s[:2]],
            ]
            for d, r in zip(group, receipts, strict=True)
        ],
    }


def diagnostic(rows):
    blocks = live.parse(rows, "pilot")
    loads = [r for r in rows if "zones" in r]
    data = [r for r in rows if "arm" in r]
    events = [v for r in data for v in r["warm"] + r["rows"] + r["roundtrip"]]
    return {
        "diagnostic_only": True,
        "processes": sum("done" in r for r in rows),
        "matched": sum(r.get("matched", 0) for r in rows),
        "edits": len(events),
        "exports": sum("export" in r for r in rows),
        "jpeg": sum(len(r["receipts"]) for r in data),
        "near_min": [min(r["zones"][i] for r in loads) for i in (0, 1)],
        "max_ms": [max(e[i] for e in events) / 1000 for i in range(4)],
        "b0_stale": sum(r["metrics"]["stale"] for r in rows if r.get("setup") == "B0"),
        "groups": {
            arm + mode: scope(
                [d[arm] for b in blocks for (m, _), d in b.items() if m == mode]
            )
            for arm in ARMS
            for mode in "AB"
        },
    }


if __name__ == "__main__":
    print(
        json.dumps(
            diagnostic(live.history.ref.read_records(Path(sys.argv[1]))),
            allow_nan=False,
        )
    )
