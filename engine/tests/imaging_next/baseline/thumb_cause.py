"""Conditional timing bounds for the archived long04. No inference about the cause."""

import json
from itertools import pairwise
from pathlib import Path

import desktop_records as dr
import navigation_halt
import navigation_tables
import thumb_alignment
from raw_checks import check

KEYS = ("desktop_private_mib", "webview2_private_mib", "host_private_mib")
FIELDS = (*KEYS, "gpu_load", "adapter_vram_pct", "gpu_temp_max_c")


def ranks(values):
    """Nearest rank, including for even n."""
    v = sorted(values)
    n = len(v)
    check(n > 0, "empty peers")
    return [v[(n - 1) // 2], v[(95 * n - 1) // 100], v[-1]]


def transitions(points):
    # work() advances once per warmup cycle and once per six measured edits.
    # sequence() and undoRedo() are untimed and do not advance this counter.
    warm = points[0]["warmup"]["cycles"]
    check(type(warm) is int and warm >= 3, "cycles")
    count = 0
    for segment, point in enumerate(points[1:], 1):
        rows = point["latencies"]
        check(len(rows) % 6 == 0, "partial cycle")
        for i, ((t, live, full), (next_t, _, _)) in enumerate(pairwise(rows)):
            gap = next_t - t
            check(gap > 0 and 0 < live <= full <= gap * 1000 + 1000, "event order")
            yield {
                "index": count + i + 1,
                "segment": segment,
                "template": (warm + (count + i) // 6) % 3,
                "step": i % 6 + 1,
                "start": t,
                "live": live / 1000,
                "full": full / 1000,
                "post": max(0, gap * 1000 - full) / 1000,
                "gap": gap,
            }
        count += len(rows)


def covered(samples, offsets, event, extra):
    # No through in long04. The serial sampler must complete before the
    # following wall_s. Never invent an end time for the last observation.
    # JS start rounded to ms, full to us, OS to ms. No point synchronisation.
    start = max(offsets) + extra + (event["start"] + event["full"] + 0.5005) / 1000
    end = min(offsets) - extra + (event["start"] + event["gap"] - 0.5) / 1000
    return [
        [s["wall_s"], nxt["wall_s"], *(s[k] for k in FIELDS)]
        for s, nxt in pairwise(samples)
        if start < s["wall_s"] - 0.0005 < nxt["wall_s"] + 0.0005 < end
    ]


def peers(events, target, within):
    matches = [
        e
        for e in events
        if e["index"] != target["index"]
        and (not within or e["segment"] == target["segment"])
        and (e["template"], e["step"]) == (target["template"], target["step"])
    ]
    return {
        "n": len(matches),
        **{k: ranks(e[k] for e in matches) for k in ("full", "post", "gap")},
    }


def sensitivity(points, field):
    values = []
    for i in range(len(points)):
        subset = points[:i] + points[i + 1 :]
        rates = dr.er.trend([p["t_s"] for p in subset], [p[field] for p in subset])
        values.append(list(map(float, rates[:2])))
    return [[min(v), max(v)] for v in zip(*values, strict=True)]


def describe(rows):
    history = dr.audit(rows, "soak")
    points = [r["point"] for r in rows if "point" in r]
    samples = [
        r["sample"]
        for r in rows
        if "sample" in r and r["sample"]["wall_s"] >= points[0]["wall_s"]
    ]
    offsets = [p["wall_s"] - p["t_s"] for p in points]
    events = list(transitions(points))
    cases = [
        dict(
            e,
            segment_peers=peers(events, e, True),
            all_peers=peers(events, e, False),
            covered=[covered(samples, offsets, e, extra) for extra in (0.001, 1.001)],
        )
        for e in events
        if e["gap"] > 5000
    ]
    return {
        "original_failures": history["failed"],
        "adjacent": len(events),
        "cases": cases,
        "omit_one": {k: sensitivity(points, k) for k in KEYS},
    }


def controls(packed):
    """n02 uses 12 ms polling, not the long04 full-submit timestamp."""
    rows = navigation_halt.restore(packed)
    navigation_halt.halt(rows)
    result = {}
    for i, mode in enumerate(("O", "A")):
        data = rows[4 * i + 1]
        gaps = navigation_tables.series(data)["gaps"]
        check(len(gaps) == 53 and all(sum(g[2:5]) == g[5] for g in gaps), "intervals")
        result[mode] = {
            key: ranks(row[j] for row in gaps)
            for j, key in enumerate(("full_seen", "to_ready", "to_start", "gap"), 2)
        }
    return result


def archive():
    root = Path(__file__).parent
    packed = thumb_alignment._archive_records(
        root / "desktop_soak.jsonl", thumb_alignment.SOAK_SHA256
    )
    halted = thumb_alignment._archive_records(
        root / "desktop_halted.jsonl", thumb_alignment.HALTED_SHA256
    )
    return {"long04": describe(dr.unpack(packed, "soak")), "n02": controls(halted)}


if __name__ == "__main__":
    print(json.dumps(archive(), allow_nan=False))
