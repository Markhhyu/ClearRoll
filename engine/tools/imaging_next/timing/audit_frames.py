"""Audit a completed perf-scenes report. Print only aggregate timings and counts."""
import json
from math import ceil, isclose, isfinite
from pathlib import Path
import sys

SCENES = ("Post-develop exposure", "Film exposure", "Print exposure", "Zoom to 100%",
          "Pan at 100%", "Open and switch RAW")
PHASES = ("schedule_ms", "engine_ms", "transport_ms", "present_ms")
STAGES = ("film", "print", "view", "pack", "readback")


def require(ok):
    if not ok:
        raise ValueError("inconsistent frame evidence")


def valid(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def close(a, b):
    return valid(a) and valid(b) and isclose(a, b, rel_tol=1e-10, abs_tol=1e-6)


def key(frame, group=False):
    tier, w, h, fmt = (frame[k] for k in ("tier", "width", "height", "format"))
    require(tier in ("live", "full") and fmt in ("rgba8", "rgba16"))
    require(all(type(v) is int and v > 0 for v in (w, h)))
    if group:
        cache = frame["printCache"]
        require(cache in ("hit", "miss"))
    else:
        require(type(frame["reprinted"]) is bool)
        cache = "hit" if frame["reprinted"] else "miss"
    return tier, w, h, fmt, cache


def quantiles(values, expected):
    # Same nearest-rank convention as desktop/scripts/render-timing.mjs.
    require(values and all(map(valid, values)))
    readings = sorted(values)
    result = {f"p{p}_ms": readings[ceil(p * len(values) / 100) - 1] for p in (50, 95)}
    require(isinstance(expected, dict))
    require(type(expected["samples"]) is int and expected["samples"] == len(values))
    require(all(close(expected[k], v) for k, v in result.items()))
    return result


def audit(report):
    # These are already the per-scene deltas, NOT two rolling snapshots.
    # Never impute traces that were discarded before the report was made.
    scenes = report["perfMetrics"]["render_scenarios"]
    require([s["name"] for s in scenes] == list(SCENES))
    seen, results = set(), []
    for index, scene in enumerate(scenes):
        require(type(scene["drawCount"]) is int and scene["drawCount"] > 0)
        if index == 5:
            require(type(scene["opens"]) is int and scene["opens"] > 0)
        grouped, stale = {}, 0
        for f in scene["frames"]:
            trace = f["traceId"]
            require(isinstance(trace, str) and trace.strip() and trace not in seen)
            seen.add(trace)
            if f["status"] == "stale":
                stale += 1
                continue
            require(f["status"] == "presented")
            require(all(valid(f[p]) for p in PHASES) and valid(f["ms"]) and f["ms"] > 0)
            require(close(f["transport_ms"], max(0, f["ms"] - f["engine_ms"])))
            grouped.setdefault(key(f), []).append(f)
        require(type(scene["discarded"]) is int and stale == scene["discarded"])
        groups = []
        for old in scene["groups"]:
            identity = key(old, group=True)
            frames = grouped.pop(identity)
            require(type(old["presented"]) is int and len(frames) == old["presented"])
            phases = {p: quantiles([f[p] for f in frames], old["timings"][p]) for p in PHASES}
            stages = {k: quantiles([f["engine_stages_ms"][k] for f in frames], old["engineStages"][k])
                      for k in STAGES}
            total = quantiles([sum(f[p] for p in PHASES) for f in frames], old["total"])
            # A clipped remainder only gives a lower bound on time outside the
            # host. Report this separately and suppress the comparison.
            clipped = sum(f["ms"] < f["engine_ms"] for f in frames)
            groups.append(dict(key=identity, n=len(frames), clipped=clipped, total=total, phases=phases,
                               stages=stages, residual_gt_engine=None if clipped else
                               sum(f["transport_ms"] > f["engine_ms"] for f in frames)))
        require(not grouped)
        if index < 3:
            require(scene["edits"] == 20 and sum(g["n"] for g in groups if g["key"][0] == "live") >= 15)
        results.append(dict(scene=scene["name"], draws=scene["drawCount"], stale=stale, groups=groups))
    return results


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: audit_frames.py <local report.json>")
    try:
        summary = audit(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")))
        print(json.dumps(summary, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError) as e:
        sys.exit(f"frame audit rejected ({type(e).__name__})")
