"""Strict replay of numeric interaction receipts. Windows, files and WebView are not needed."""

import json
import math
import sys
from fractions import Fraction as F
from itertools import pairwise
from pathlib import Path
from statistics import median

from overlap_summary import public, read_records
from raw_checks import check

NAMES = ("desktop", "webview2", "host")
MEMORY = [
    f"{group}_{key}"
    for group in NAMES
    for key in ("private_mib", "rss_mib", "handles", "gdi_user")
]
SAMPLE = MEMORY + [
    "wall_s",
    "webview_count",
    "adapter_vram_pct",
    "gpu_temp_max_c",
    "gpu_load",
]
POINT = (
    "drain_ms host_active_sessions pool_mib prefetch_mib display_cache_mib library_thumbs js_heap_mib "
    "live_print_urls visited_photos blobs stale_urls revoked_urls active_peak pending_peak lane_errors "
    "idle_after_drain queue active pending stale_presentations submitted completed started discarded "
    "t_s active_s"
)
SUMMARY = "metrics drags cal maxGap faults"
COUNTS = (
    "edits switches history library drags comparisons overlap requests embedded cold reads concurrent "
    "discards maxReads maxEmbedded edgePeak edgeChannels edgeTransitions hits prefetch readOverlap fulls globalWrites guard observed wrong aborted urls releases"
)


def number(value):
    check(
        type(value) in (int, float) and math.isfinite(value) and 0 <= value < 10**9,
        "number",
    )


def drag(rows):
    check(type(rows) is list and len(rows) > 0, "drag missing")
    for row in rows:
        check(
            type(row) is list
            and len(row) == 8
            and all(type(n) is int and 0 <= n < 10**6 for n in row),
            "drag row",
        )
        ms, moves, turns, frames, linear, updates, commits, error = row
        check(
            500 <= ms <= 1200
            and moves >= 30
            and turns >= 1
            and frames > 0
            and linear <= frames
            and error <= 100,
            "gesture",
        )
        check(
            (not updates and commits == 1)
            if linear
            else (0 < updates <= frames + 2 and commits <= 1),
            "throttle",
        )


def counts(m, drags, cal=False):
    public(m, COUNTS + (" dragsEvidence" if cal else ""))
    for k in COUNTS.split():
        check(type(m[k]) is int and 0 <= m[k] < 10**7, "counts")
    drag(drags)
    check(
        m["drags"] == len(drags)
        and m["library"] <= m["concurrent"]
        and m["library"] >= 1
        and min(m["prefetch"], m["readOverlap"], m["fulls"]) >= m["library"],
        "gallery",
    )
    check(
        m["maxReads"] <= 3 and m["maxEmbedded"] <= 2 and m["reads"] >= m["library"],
        "catalog",
    )
    check(m["wrong"] == m["guard"] == 0 and m["urls"] == m["releases"], "lifetime")
    check(
        m["switches"] >= 6
        and m["history"] >= 2
        and m["aborted"] >= 1
        and m["overlap"] >= 4,
        "exercise",
    )
    check(m["observed"] > 0 and m["requests"] > 0, "desktop")
    if all(row[4] for row in drags):
        check(m["globalWrites"] == 0, "global updates")
    if cal:
        check(
            m["edgePeak"] <= 65535 and bool(m["edgePeak"]) == bool(m["edgeChannels"]),
            "edge",
        )
        check(
            m["comparisons"] >= 16
            and m["edgeTransitions"] == 3
            and m["embedded"]
            and m["cold"]
            and m["discards"] >= 4,
            "controls",
        )


def sample(row, extra=""):
    public(row, " ".join(SAMPLE) + extra)
    for k in SAMPLE:
        number(row[k])
    check(
        row["webview_count"] >= 2
        and row["adapter_vram_pct"] <= 85
        and row["gpu_temp_max_c"] < 85,
        "device",
    )
    check(
        all(row[k + "_private_mib"] > 0 and row[k + "_handles"] > 0 for k in NAMES),
        "memory",
    )


def trend(times, values):
    times = [F(str(x)) for x in times]
    values = [F(str(x)) for x in values]
    slopes = [
        3600 * (b - a) / (times[j] - times[i])
        for i, a in enumerate(values)
        for j, b in enumerate(values)
        if j > i
    ]
    xbar = sum(times) / len(times)
    ols = (
        3600
        * sum((x - xbar) * v for x, v in zip(times, values, strict=True))
        / sum((x - xbar) ** 2 for x in times)
    )
    return [median(slopes), ols, median(values[-3:]) - median(values[:3])]


def evaluate(points, samples, events, end):
    """Frozen gates. Exceedances are results, not a reason to delete slow observations."""
    failed = []

    def gate(ok, name):
        if not ok:
            failed.append(name)

    times = [r["t_s"] for r in points]
    m = end["metrics"]
    gate(
        300 <= points[0]["warmup"]["duration_s"] <= 600
        and points[0]["warmup"]["cycles"] >= 3,
        "warmup",
    )
    gate(points[-1]["active_s"] >= 3600 and end["active_s"] >= 3600, "active")
    gate(
        m["edits"] >= 360
        and m["switches"] >= 30
        and m["history"] >= 60
        and m["library"] >= 12,
        "activity",
    )
    gate(end["maxGap"] <= 5000, "gap")
    gate(
        all(300 <= b["active_s"] - a["active_s"] < 350 for a, b in pairwise(points)),
        "interval",
    )
    period = [
        points[0],
        *[s for s in samples if s["wall_s"] < points[-1]["wall_s"]],
        points[-1],
    ]
    gaps = [b["wall_s"] - a["wall_s"] for a, b in pairwise(period)]
    gate(0 < min(gaps) and max(gaps) <= 5, "sampling")
    stats = {}
    for key, limit, delta, peak, cap in [
        ("desktop_private_mib", 2, 16, 128, 512),
        ("host_private_mib", 16, 64, 512, None),
        ("webview2_private_mib", 24, 48, 384, 1536),
        ("host_vram_mib", 32, 64, None, None),
        ("js_heap_mib", 16, 32, None, None),
        ("desktop_handles", None, 64, None, None),
        ("desktop_gdi_user", None, 32, None, None),
        ("host_handles", None, 64, None, None),
    ]:
        values = [r[key] for r in points]
        if key == "js_heap_mib" and all(v is None for v in values):
            stats[key] = None
            continue
        check(None not in values, "partial observation")
        ts, ols, net = trend(times, values)
        top = max([*values, *(s[key] for s in samples if key in s)])
        stats[key] = [values[0], values[-1], top, float(ts), float(ols), float(net)]
        gate(net <= delta, key + "/delta")
        if limit is not None:
            gate(ts <= limit, key + "/slope")
        if key == "desktop_private_mib":
            gate(ols <= limit, key + "/ols")
        if peak is not None:
            gate(top <= values[0] + peak and (cap is None or top <= cap), key + "/peak")
    drains = sorted(r["drain_ms"] for r in points)
    tail = drains[math.ceil(len(drains) * 0.95) - 1]
    gate(median(drains) <= 2000 and tail <= 4000 and max(drains) < 15000, "drain")
    first = [e for e in events if e[0] < 600000]
    last = [e for e in events if e[0] >= times[-1] * 1000 - 600000]
    check(first and last, "time coverage")
    drift = []
    for tier in (1, 2):
        a, b = [median(e[tier] for e in rows) for rows in (first, last)]
        gate(a > 0 and b * 4 <= a * 5, f"drift{tier}")
        drift.append([a / 1000, b / 1000])
    spikes = sum(e[1] >= 500000 for e in events)
    worst = max(e[2] for e in events)
    gate(spikes * 100 <= len(events) and worst <= 5000000, "long stall")
    return {
        "failed": failed,
        "trend": stats,
        "drain_ms": [median(drains), tail, max(drains)],
        "performance": [len(events), spikes, worst / 1000, drift],
        "max_interval": max(gaps),
    }


def replay(rows, phase):
    check(phase in ("synthetic", "pilot", "soak", "sync"), "phase")
    long = phase in ("soak", "sync")
    public(rows[0], "initial")
    sample(rows[0]["initial"], " host_vram_mib")
    number(rows[0]["initial"]["host_vram_mib"])
    points, samples, events = [], [], []
    tick = rows[0]["initial"]["wall_s"]
    cal = end = None
    for row in rows[1:]:
        if "sample" in row:
            public(row, "sample")
            s = row["sample"]
            sample(s)
            check(s["wall_s"] > tick, "monotonic samples")
            tick = s["wall_s"]
            if points:
                samples.append(s)
        elif "calibration" in row:
            public(row, "calibration")
            r = row["calibration"]
            public(r, SUMMARY)
            check(
                cal is None and not points and r["faults"] == r["maxGap"] == 0,
                "calibration",
            )
            cal = r["cal"]
            check(
                cal["dragsEvidence"] == r["drags"]
                and cal == dict(r["metrics"], dragsEvidence=r["drags"]),
                "duplicate",
            )
            counts(cal, r["drags"], True)
        elif "point" in row:
            public(row, "point")
            p = row["point"]
            check(cal is not None and end is None, "point order")
            number(p["wall_s"])
            check(p["wall_s"] > tick, "point clock")
            tick = p["wall_s"]
            sample(
                p,
                " host_vram_mib "
                + POINT
                + (" blocking" if phase == "sync" else "")
                + (" " + SUMMARY + " latencies" if points else " warmup"),
            )
            for key in ("host_vram_mib " + POINT).split():
                if key == "idle_after_drain" or (
                    key == "js_heap_mib" and p[key] is None
                ):
                    continue
                number(p[key])
            check(p["host_vram_mib"] > 0 and p["host_active_sessions"] == 1, "host")
            check(
                p["active_peak"] == 1
                and p["pending_peak"] <= 1
                and p["idle_after_drain"] is True,
                "lane",
            )
            check(
                p["active"]
                == p["pending"]
                == p["queue"]
                == p["lane_errors"]
                == p["stale_presentations"]
                == 0,
                "drain",
            )
            check(
                p["live_print_urls"] <= p["visited_photos"] == 4
                and p["stale_urls"] == p["revoked_urls"],
                "url",
            )
            check(p["display_cache_mib"] <= 128 and p["library_thumbs"] <= 192, "cache")
            check(
                p["submitted"] == p["completed"] + p["discarded"]
                and 0 < p["completed"] <= p["started"] <= p["submitted"],
                "balance",
            )
            if phase == "sync":
                check(
                    p["blocking"] == [0, p["submitted"], 0]
                    and all(type(v) is int for v in p["blocking"]),
                    "sync",
                )
            if not points:
                public(p["warmup"], "duration_s cycles drained")
                check(
                    p["t_s"] == p["active_s"] == 0 and p["warmup"]["drained"] is True,
                    "start",
                )
                number(p["warmup"]["cycles"])
                number(p["warmup"]["duration_s"])
                check(p["warmup"]["duration_s"] <= tick + 0.001, "warmup clock")
            else:
                check(
                    p["cal"] == cal
                    and p["faults"] == 0
                    and p["t_s"] > points[-1]["t_s"],
                    "point",
                )
                counts(p["metrics"], p["drags"])
                number(p["maxGap"])
                prev = points[-1]
                elapsed = p["t_s"] - prev["t_s"]
                active = p["active_s"] - prev["active_s"]
                check(
                    0 < active <= elapsed
                    and abs(tick - points[0]["wall_s"] - p["t_s"]) < 5,
                    "clocks",
                )
                check(
                    all(
                        p[k] >= prev[k]
                        for k in (
                            "submitted",
                            "started",
                            "completed",
                            "discarded",
                            "stale_urls",
                        )
                    ),
                    "lane rollback",
                )
                m = p["metrics"]
                k = len(points)
                check(
                    m["switches"] == 6 * k
                    and m["aborted"] == m["drags"] == m["library"] == k
                    and m["history"] == (6 if long else 2) * k
                    and m["overlap"] == (8 if long else 4) * k,
                    "rounds",
                )
                if k > 1:
                    check(
                        p["maxGap"] >= prev["maxGap"]
                        and p["drags"][:-1] == prev["drags"]
                        and all(m[key] >= prev["metrics"][key] for key in m),
                        "rollback",
                    )
                check(
                    0 < len(p["latencies"]) and len(p["latencies"]) % 6 == 0, "traces"
                )
                old = prev["metrics"] if k > 1 else dict.fromkeys(m, 0)
                check(
                    min(m[key] - old[key] for key in ("prefetch", "readOverlap")) >= 1
                    and m["fulls"] - old["fulls"] > len(p["latencies"])
                    and (
                        not p["drags"][-1][4]
                        or m["globalWrites"] == old["globalWrites"]
                    )
                    and p["submitted"] - prev["submitted"] >= m["edits"] - old["edits"]
                    and p["started"] - prev["started"] >= len(p["latencies"])
                    and p["completed"] - prev["completed"] >= len(p["latencies"])
                    and m["hits"] - old["hits"] <= 6
                    and p["discarded"] - prev["discarded"]
                    >= m["history"] - old["history"],
                    "per-round work",
                )
                for event in p["latencies"]:
                    check(
                        type(event) is list
                        and len(event) == 3
                        and all(type(n) is int for n in event),
                        "trace",
                    )
                    t, live, full = event
                    check(
                        (not events or t > events[-1][0])
                        and prev["t_s"] * 1000 <= t <= p["t_s"] * 1000
                        and t + full / 1000 <= p["t_s"] * 1000 - 4999
                        and 0 < live < full < 15000000,
                        "trace time",
                    )
                    events.append(event)
                check(m["edits"] == (6 if long else 4) * k + len(events), "edit count")
                check(
                    p["submitted"] - points[0]["submitted"] >= m["edits"]
                    and p["discarded"] - points[0]["discarded"] >= m["history"],
                    "work balance",
                )
            points.append(p)
        else:
            public(row, "end")
            end = row["end"]
            public(end, SUMMARY + " active_s wall_s")
            check(
                all(end[k] == points[-1][k] for k in SUMMARY.split() + ["active_s"]),
                "end",
            )
            number(end["wall_s"])
            check(
                points[-1]["t_s"] <= end["wall_s"] <= points[-1]["t_s"] + 5, "end time"
            )
            break
    check(end and len(points) == (13 if long else 2) and samples, "coverage")
    after = rows.index({"end": end}) + 1
    public(rows[after], "finished exit_code orphan_processes")
    number(rows[after]["finished"])
    check(rows[after]["finished"] >= tick, "early close")
    check(rows[after]["exit_code"] == rows[after]["orphan_processes"] == 0, "exit")
    check(
        rows[after + 1 :]
        == ([{"inventory": True}] if phase != "synthetic" else []) + [{"empty": True}],
        "cleanup",
    )
    result = {
        "phase": phase,
        "samples": len(samples),
        "duration": end["wall_s"],
        "active": end["active_s"],
        "metrics": end["metrics"],
        "cal": cal,
        "checks": len(points),
        "gap": end["maxGap"],
    }
    if long:
        window = [s for s in samples if s["wall_s"] < points[-1]["wall_s"]]
        result["extra_samples"] = len(samples) - len(window)
        result.update(evaluate(points, samples, events, end))
    return result


if __name__ == "__main__":
    print(
        json.dumps(
            replay(read_records(Path(sys.argv[1])), sys.argv[2]), allow_nan=False
        )
    )
