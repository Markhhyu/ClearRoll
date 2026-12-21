"""Strict SUP replay. Window values are sampled, not interpolated. This never votes on adoption."""

import json
import sys
from itertools import pairwise
from pathlib import Path
from statistics import median

import exercise_replay as er
from overlap_summary import public, read_records, resource
from raw_checks import check

ORDERS = ("OAB", "BAO", "ABO", "OBA", "BOA", "AOB")
FIELDS = er.MEMORY + ["host_vram_mib", "adapter_vram_pct"]
GROUPS = ["new", "repeat", "subject", "S1", "D128", "O128", "return", "series"]
TARGETS = [
    [0, 1, 2, 3],
    [0, 1, 2, 3, 0],
    [0],
    [0] * 5,
    [0] * 5,
    [0] * 5,
    [0, 1, 0],
    [0] * 54,
]


def segment(samples, start, full, end, final, key):
    def window(a, b):
        return [
            (s["wall_s"], s[key])
            for s in samples
            if a <= s["wall_s"] <= s["through"] < b and key in s
        ]

    def mid(values):
        return median(x for _, x in values) if values else None

    prior = window(start - 4, start)[-3:]
    busy = window(start, full)
    tail = window(full, end)
    intervals = [0, 2, 5, 10, 20, 30] + ([60] if final else [])
    recovery = [
        mid(window(full + a, min(end, full + b))) for a, b in pairwise(intervals)
    ]
    base = mid(prior) if len(prior) == 3 else None
    peak = max((v for _, v in busy + tail), default=None)
    last = mid(tail[-3:]) if len(tail) >= 3 else None
    if base is None or peak is None or last is None:
        return [base, peak, last, None, None, None, *recovery]
    # Positive area under the observed recovery curve only, MiB*s for memory.
    area = sum(
        (b - a) * (max(0, x - base) + max(0, y - base)) / 2
        for (a, x), (b, y) in pairwise(tail)
    )
    if None in recovery or any(b - a > 1.5 for (a, _), (b, _) in pairwise(tail)):
        area = None
    return [base, peak, last, peak - base, last - base, area, *recovery]


def process(item, mode, index):
    public(item, "report samples equal exit_code")
    check(item["equal"] is True and item["exit_code"] == 0, "control")
    samples = item["samples"]
    check(len(samples) >= 240, "sample count")
    for x in samples:
        er.sample(x, " through" + (" host_vram_mib" if "host_vram_mib" in x else ""))
        er.number(x["through"])
        check(x["wall_s"] <= x["through"] <= x["wall_s"] + 5, "duration")
        if "host_vram_mib" in x:
            er.number(x["host_vram_mib"])
        else:
            check(x["wall_s"] <= 17, "missing VRAM")
    gaps = [b["wall_s"] - a["wall_s"] for a, b in pairwise(samples)]
    check(
        all(a["through"] <= b["wall_s"] + 0.001 for a, b in pairwise(samples)),
        "serial samples",
    )
    check(0 < min(gaps) and max(gaps) <= 5, "sample continuity")
    report = item["report"]
    public(report, "rows rests stopTime order audit mode series")
    check(
        type(report["mode"]) is int
        and report["mode"] == {"O": -1, "A": 0, "B": 1}[mode],
        "active mode",
    )
    check(report["order"] == [(index // 2 + k) % 3 for k in range(3)], "arm order")
    check(
        all(type(n) is int for n in report["order"] + report["series"])
        and report["series"] == [n for n in report["order"] * 3 for _ in range(6)],
        "templates",
    )
    er.number(report["stopTime"])
    check(
        samples[0]["wall_s"] < 2
        and -1 < report["stopTime"] / 1000 - samples[-1]["wall_s"] < 5,
        "coverage",
    )
    rows, rests = report["rows"], report["rests"]
    check(len(rows) == 82 and len(rests) == 8, "coverage")
    order = GROUPS.copy()
    shift = index // 2
    order[3:6] = order[3 + shift : 6] + order[3 : 3 + shift]
    start = prev = 0
    result = {}
    sizes = {}
    counts = [0] * 5
    for phase, (rest, photos, name) in enumerate(
        zip(rests, TARGETS, order, strict=True), 1
    ):
        group = rows[start : start + len(photos)]
        start += len(group)
        check(
            len(rest) == 12 and all(type(x) is int and -1 <= x <= 10**7 for x in rest),
            "rest",
        )
        for j, (row, photo) in enumerate(zip(group, photos, strict=True)):
            check(
                len(row) == 13
                and all(type(x) is int and -1 <= x <= 10**7 for x in row),
                "event",
            )
            n, i, t, selected, live, full, printed, done, fg, hit, w, h, pending = row
            check(
                (n, i) == (phase, photo) and prev <= t <= selected <= full <= done,
                "event order",
            )
            check((live == -1 and phase != 8) or t <= live <= full, "live")
            check(fg in (0, 1) and hit in (0, 1) and w > 0 and h > 0, "readback")
            check(pending in ((-1,) if mode == "O" else (0, 1)), "mode")
            early = (4 <= phase <= 6 and j < 4) or (phase == 7 and j == 0)
            check(
                max(w, h) in (864, 1587) and sizes.setdefault(photo, (w, h)) == (w, h),
                "size",
            )
            check(printed == -1 or full <= printed <= done, "early print")
            if not early:
                check(
                    full <= printed <= done and not fg and pending <= 0, "final print"
                )
            prev = done
        (
            phase_id,
            at,
            end,
            hits,
            misses,
            entries,
            active,
            ok,
            drops,
            enqueued,
            detached,
            verified,
        ) = rest
        check(
            verified >= end and hits >= counts[0] and misses >= counts[1], "post checks"
        )
        if mode == "O":
            check(enqueued == detached == -1, "legacy lane")
        else:
            check(
                ok > counts[2]
                and drops >= counts[3]
                and enqueued == ok + drops
                and enqueued >= counts[4] + len(photos)
                and detached == enqueued * int(mode == "B"),
                "lane",
            )
            if phase == 8:
                check(
                    ok - counts[2] == enqueued - counts[4] == 54 and drops == counts[3],
                    "series count",
                )
        counts = [hits, misses, ok, drops, enqueued]
        check(
            phase_id == phase
            and prev <= at < end
            and active == 1
            and 0 <= entries <= 2,
            "drain",
        )
        check(
            (ok == drops == -1) if mode == "O" else (ok > 0 and drops >= 0),
            "lane witness",
        )
        prev = verified + (4100 if phase < 8 else 0)
        first, last = group[0][2] / 1000, group[-1][5] / 1000
        seconds = 60 if phase == 7 else 30
        check(seconds - 0.05 <= end / 1000 - last < seconds + 5, "quiet")
        result[name] = {
            k: segment(samples, first, last, last + seconds, phase == 7, k)
            for k in FIELDS
        }
        result[name]["work"] = [
            first,
            last,
            hits,
            misses,
            entries,
            group[0][8],
            group[0][12],
        ]
    check(len(report["audit"]) == 2, "audit")
    for i, row in enumerate(report["audit"], 1):
        check(
            len(row) == 13
            and all(type(n) is int and -1 <= n <= 10**7 for n in row)
            and row[:2] == [9, i]
            and prev <= row[2] <= row[3] <= row[5] <= row[6] <= row[7]
            and (row[4] == -1 or row[2] <= row[4] <= row[5])
            and row[8] == 0
            and row[9] in (0, 1)
            and row[12] == (-1 if mode == "O" else 0)
            and (row[10], row[11]) == sizes[i],
            "revisit",
        )
        prev = row[7]
    check(prev <= report["stopTime"], "tail")
    return result


def contrast(values):
    check(len(values) == 6, "six blocks")
    return [values, median(values), [sum(values[i : i + 2]) / 2 for i in (0, 2, 4)]]


def parse(data, dry=False):
    it = iter(data)
    blocks = []
    for block, order in enumerate(ORDERS[:1] if dry else ORDERS):
        group = {}
        for mode in order:
            h = next(it)
            public(h, "mode block admission")
            check(h["mode"] == mode and h["block"] == block, "order")
            resource(h["admission"], True)
            group[mode] = process(next(it), mode, block)
            if not dry:
                check(next(it) == {"inventory": True}, "source")
            check(next(it) == {"done": block}, "done")
        blocks.append(group)
    check(list(it) == [{"empty": True}], "cleanup")
    paired = {}
    if not dry:
        for arm in GROUPS:
            paired[arm] = {}
            for key in FIELDS:
                for idx, stat in ((3, "peak"), (4, "retained"), (5, "area")):
                    for a, b in ("BA", "AO", "BO"):
                        pairs = [
                            (r[a][arm][key][idx], r[b][arm][key][idx]) for r in blocks
                        ]
                        if all(None not in p for p in pairs):
                            paired[arm][f"{key}_{stat}_{a}{b}"] = contrast(
                                [x - y for x, y in pairs]
                            )
    return {"blocks": blocks, "paired": paired}


if __name__ == "__main__":
    print(
        json.dumps(
            parse(read_records(Path(sys.argv[1])), sys.argv[2] == "dry"),
            allow_nan=False,
        )
    )
