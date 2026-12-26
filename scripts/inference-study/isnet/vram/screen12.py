"""Fail-closed DIR-12 lead-in. One terminal record, no per-poll filesystem writes."""
import json
import os
from pathlib import Path
from statistics import median
import tempfile
import time

import quiet_cont1
from ladder import check, number

NS = 10**9


def publish(path, value):
    """Link an already closed, flushed sibling. Never replace a prior attempt."""
    path = Path(path)
    payload = json.dumps(value, allow_nan=False, separators=(",", ":")).encode()
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    source = Path(tmp.name)
    errors = []

    def attempt(action):
        try:
            action()
        except BaseException as exc:
            errors.append(exc)

    def store():
        tmp.write(payload)
        tmp.flush()
        if isinstance(value, dict) and value.get("state") == "failed":
            os.fsync(tmp.fileno())

    attempt(store)
    attempt(tmp.close)
    if not errors:
        attempt(lambda: os.link(source, path))
    if not errors:
        attempt(lambda: check(path.read_bytes() == payload, "publication"))
    attempt(source.unlink)
    if errors:
        first, *cleanup = errors
        first.secondary = (*getattr(first, "secondary", ()), *cleanup)
        raise first


def record(read, path, *, floor=None, clock=time.monotonic_ns, pause=time.sleep,
           write=publish):
    """Dense with original cadence or triplet + two stricter transition points."""
    start = None
    rows = []
    data = dict(rows=rows, state="pending")
    stage = "start"
    try:
        start = clock()
        while True:
            stage = "query"
            sample = list(read())
            stage = "clock"
            elapsed = clock()-start
            rows.append([elapsed, *sample])
            stage = "validate"
            if floor is None:
                state = quiet_cont1.dense(rows)
            else:
                state = transition(rows, floor)[0]
            if state != "pending":
                data.update(state=state)
                break
            stage = "wait"
            pause(.55 if floor is None else 5)
    except BaseException as first:
        secondary = []
        stamp = rows[-1][0] if stage == "validate" else None
        if start is not None and stage in ("query", "wait"):
            try:
                stamp = clock()-start
            except BaseException as exc:
                secondary.append(exc)
        data.update(state="failed", stage=stage, error=type(first).__name__, ns=stamp)
        first.screen = data
        try:
            write(path, data)
        except BaseException as exc:
            secondary.extend((exc, *getattr(exc, "secondary", ())))
            first.quarantine = True
        first.secondary = (*getattr(first, "secondary", ()), *secondary)
        raise
    try:
        write(path, data)
    except BaseException as exc:
        exc.screen = data
        exc.quarantine = True
        raise
    return data


def transition(rows, floor):
    """Return verdict and end of the original 3-check screen on a single axis."""
    start = None
    state = "pending"
    prev = 0
    for i, (ns, free, gpu, temp, ac, disk, clear, cpu, lock) in enumerate(rows):
        check(state == "pending", "post-terminal")
        number(ns, prev + (5*NS if i else 0), prev+7*NS, True)
        number(free, 0, 8192, True)
        number(gpu, 0, 100, True)
        number(temp, 0, 150, True)
        number(cpu, 0, 100)
        check(all(type(x) is bool for x in (ac, disk, clear, lock)), "flags")
        prev = ns
        if start is None:
            if i >= 2 and all(f >= floor and g < 30 and 0 < t < 85 and a and d
                              and c and u < 40 and l
                              for _, f, g, t, a, d, c, u, l in rows[i-2:i+1]):
                start = i-2
            elif ns >= 180*NS:
                state = "unadmitted"
        if start is not None:
            tail = rows[start:i+1]
            levels = [row[1] for row in tail]
            if not (free >= floor and gpu < 30 and 0 < temp < 85 and ac and disk and
                    clear and lock and max(row[7] for row in tail) < 30 and
                    max(levels)-min(levels) <= 256):
                state = "transition"
            elif len(tail) == 5:
                state = "eligible"
    return state, len(rows) if start is None else start+3


def screen(base, device, out, label, floor):
    def read():
        base.must(not (base.here/"STOP").exists() and base.budget(base.target)[0] > 0, "stop")
        return [*base.admission.observe(device, base.stop, base.c.tm)(), base.locks()]

    lead = record(read, base.root/(label+".lead"))
    out["dense"] = lead["rows"]
    if lead["state"] != "eligible":
        out["state"] = "unadmitted"
        return False
    triplet = record(read, base.root/(label+".handoff"), floor=floor)
    state, count = transition(triplet["rows"], floor)
    out["points"] = [[t//10**6, *x] for t, *x in triplet["rows"][:count]]
    if state == "transition":
        raise RuntimeError("transition")
    if state != "eligible":
        out["state"] = "unadmitted"
    return state == "eligible"


def cost(blocks):
    check(type(blocks) is list and len(blocks) == 8, "blocks")
    for arm, row in zip("ABBABAAB", blocks):
        check(set(row) == {"role", "ns"} and row["role"] == arm and
              len(row["ns"]) == 16, "iteration")
        for value in row["ns"]:
            number(value, 1, 240*NS, True)
    pairs = [(0, 1), (3, 2), (5, 4), (6, 7)]
    samples = [r["ns"] for r in blocks]
    delta = [median(samples[b])-median(samples[a]) for a, b in pairs]
    maxima = [max(max(samples[i]) for i in side) for side in zip(*pairs)]
    warnings = [sum(max(samples[i]) > NS//4 for i in side) for side in zip(*pairs)]
    check(max(map(abs, delta)) <= 5_000_000 and abs(maxima[1]-maxima[0]) <= 25_000_000
          and warnings[0] == warnings[1], "perturbation")
    return dict(deltaNs=delta, maximaNs=maxima, warningBlocks=warnings)


def benchmark(folder):
    blocks = []
    for i, arm in enumerate("ABBABAAB"):
        durations = []
        for j in range(16):
            path = folder/f"trial-{i}-{j}"
            ticks = iter(n*1_100_000_000 for n in range(13))
            read = lambda: [5000, 1, 55, True, True, True, 10, True]
            before = time.perf_counter_ns()
            if arm == "A":
                rows = []
                start = next(ticks)
                while True:
                    values = read()
                    rows.append([next(ticks)-start, *values])
                    state = quiet_cont1.dense(rows)
                    if state != "pending":
                        break
            else:
                result = record(read, path, clock=ticks.__next__, pause=lambda _: None)
                rows, state = result["rows"], result["state"]
            durations.append(time.perf_counter_ns()-before)
            check(state == "eligible" and len(rows) == 12, "sample")
        blocks.append(dict(role=arm, ns=durations))
    return blocks
