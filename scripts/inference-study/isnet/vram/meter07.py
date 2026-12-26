"""DIR-07, timing primitives. Synthetic research only, no device access on import."""
from statistics import median
import threading
import time

import dir_windows as windows
from ladder import check

ORDER = "ABBABAAB"
STAGES = ("open", "mask", "beforeView", "render", "export", "released", "closed")
FIELDS = ("cycle", "wait", "duplicate", "exclusive", "free", "pdh", "cpu")
clock = time.perf_counter


def span(values):
    return [round(x, 4) for x in (min(values), median(values), max(values))]


def dry_block(tm, guard, query, health, *, duplicate, detail):
    """16 no-host cycles. Wall and thread time overlap. Never skip the per-tick guard."""
    done = threading.Event()
    times, splits = [], []
    last = 0
    start = clock()
    for _ in range(16):
        if detail:
            cpu = time.thread_time()
            t0 = clock()
        done.wait(.08)
        now = clock()
        if duplicate and now - last > .5:
            tm.exclusive()
            last = clock()
        if detail:
            t1 = clock()
        tm.exclusive()
        if detail:
            t2 = clock()
        guard.free()
        if detail:
            t3 = clock()
        tm.readings(query, [])
        end = clock()
        if detail:
            splits.append([1000*d for d in (now-t0, t1-now, t2-t1, t3-t2, end-t3,
                                             time.thread_time()-cpu)])
        times.append(end)
        check(end - (times[-2] if len(times) > 1 else start) <= 1, "sampling")
        health()
    gaps = [(b-a)*1000 for a, b in zip([start]+times, times)]
    tail = windows.settled_window([(t,) for t in times], times[-1])
    return dict(cycles=gaps, components=splits, count=tail["count"], spanMs=tail["spanMs"])


def missing(count_bad, span_bad):
    return ("none", "count", "span", "both")[int(count_bad)+2*int(span_bad)]


def summarize(rows, intervals, ends, registration, win):
    """Use actual observation timestamps. Never carry a value across missing polls."""
    detail = {}
    last = None
    stamps = [(b[0], (b[0]-a[0])*1000) for a, b in zip(rows, rows[1:])]
    for i, key in enumerate(("registration", *STAGES, "tail")):
        d = dict(gapMs=None, samples=None, invalid=None, count=None, spanMs=None,
                 missingCause="unreached", settledMiB=None)
        detail[key] = d
        if key not in ends:
            continue
        end = ends[key]
        inside = lambda t: (last is None or t > last) and t <= end
        gaps = [g for t, g in stamps if inside(t)]
        reasons = [r for t, r, _ in intervals if inside(t) and r]
        d.update(gapMs=max(gaps, default=None), samples=sum(inside(r[0]) for r in rows),
                 invalid={reason: reasons.count(reason) for reason in sorted(set(reasons))})
        if key == "registration" and registration:
            _, count, width, _ = registration
            d.update(count=count, spanMs=width, missingCause=missing(count < 5, width < 550))
        elif key == "tail":
            d["missingCause"] = "no-window"
        elif 0 < i <= len(win):
            w = win[i-1]
            d.update(count=w["count"], spanMs=w["spanMs"], settledMiB=w.get("settledMiB"),
                     missingCause=missing(w["insufficientCount"], w["insufficientSpan"]))
        last = end
    timings = [v for _, _, v in intervals]
    return dict(segments=detail, gapMs=max((g for _, g in stamps), default=None),
                costs={k: span(col) for k, col in zip(FIELDS, zip(*timings))},
                slowest=max(timings, key=lambda v: v[0], default=None))


def partial(stage, now, stamps):
    """Discard unfinished timestamps (including stale values from previous ticks)."""
    complete = ("wait", "duplicate", "guard", "pdh", "process").index(stage)
    keys = ("start", "wake", "base", "measured", "read")
    elapsed = (now - stamps["start"])*1000 if "start" in stamps else None
    parts = [(stamps[b] - stamps[a])*1000 if i < complete else None
             for i, (a, b) in enumerate(zip(keys, keys[1:]))]
    # The guard interval combines per-tick census, free and other safety checks.
    return dict(elapsedMs=elapsed, completedMs=parts)
