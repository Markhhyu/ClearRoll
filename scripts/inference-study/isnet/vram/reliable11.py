"""Opt-in research host cleanup. No new counter queries or waits during imaging."""
import sys
from math import isfinite
import time
from contextlib import contextmanager
from unittest.mock import patch


MODES = {f"{mode}{size}": mode for size in (12, 24) for mode in ("default", "sync", "budget")}


def attempt(errors, op, *args, **kwargs):
    try:
        return op(*args, **kwargs)
    except BaseException as exc:
        errors.append(exc)


def finish(primary, errors, uncertain=False):
    if not errors and primary is None:
        return
    first = primary if primary is not None else errors.pop(0)
    first.secondary = (*getattr(first, "secondary", ()), *errors)
    first.quarantine = uncertain or getattr(first, "quarantine", False)
    if primary is None:
        raise first


def sampler_exit(obs, typ, primary, tb):
    errors = []
    prior = obs.failure
    attempt(errors, obs.done.set)
    attempt(errors, obs.thread.join, 4)
    alive = attempt(errors, obs.thread.is_alive) is not False
    if alive:
        errors.append(RuntimeError("sampler"))
    if prior is not None and prior is not primary:
        # The sampler sets failure before killing a host blocked in an RPC.
        if primary is not None and primary is not obs.failure:
            errors.insert(0, primary)
        errors.insert(0, obs.failure)
        primary = None
    elif prior is None and obs.failure is not None:
        errors.append(obs.failure)
    finish(primary, errors, alive)


def host_exit(h, typ, primary, tb):
    p = h.proc
    errors = []
    if primary is None:
        try:
            if h.sid is not None:
                h.rpc("close", session=h.sid)
            h.rpc("shutdown")
            if p.wait(timeout=10) != 0 or p.stdout.read(1):
                raise RuntimeError("shutdown")
        except BaseException as exc:
            errors.append(exc)
    if attempt(errors, p.poll) is None:
        attempt(errors, p.kill)
        attempt(errors, p.wait, timeout=5)
    uncertain = type(attempt(errors, p.poll)) is not int
    for thread in (h.reader, h.watch):
        attempt(errors, thread.join, 2)
        uncertain |= attempt(errors, thread.is_alive) is not False
    for stream in (p.stdin, p.stdout, p.stderr):
        attempt(errors, stream.close)
        uncertain |= attempt(errors, getattr, stream, "closed", False) is not True
    if uncertain:
        errors.append(RuntimeError("drain"))
    finish(primary, errors, uncertain)


def registration(ticks, start, end, decision):
    # Timestamps and reasons already captured by capture07. Work only after
    # the sampler has stopped. Never infer a missing zero or extend a window.
    first = None
    missing = {"no-instance": 0, "no-positive-local": 0}
    for t, why, _ in ticks:
        if not isfinite(t) or not isfinite(start) or not isfinite(end) or t <= start:
            raise ValueError("clock")
        if t > end:
            break
        if why is None:
            first = (t-start)*1000
            break
        missing[why] += 1
    # A row may have been appended just after rows.copy(). The decision
    # snapshot wins even when its timestamp ties the final poll.
    matched = first == decision
    first = decision
    return dict(firstMs=first, before=missing, matched=matched,
                state="absent" if first is None else "late" if first > 1000 else "on-time")


def record_snapshot(*args):
    primary = sys.exc_info()[1]
    errors = []
    result = attempt(errors, registration, *args)
    if result is not None and not result["matched"]:
        errors.append(ValueError("registration snapshot"))
    finish(primary, errors)
    return result


@contextmanager
def protected(guard):
    import capture07 as cap
    import dir_ready
    host, samples = cap.pc.m.host.Host, cap.pc.cap.Samples
    init, summarize = host.__init__, cap.meter.summarize
    guard.first_poll = None
    launched = []

    def start(h, *args, **kwargs):
        try:
            init(h, *args, **kwargs)
        except BaseException as exc:
            if hasattr(h, "proc"):
                errors = []
                attempt(errors, h.proc.kill)
                attempt(errors, h.proc.wait, timeout=5)
                for name in ("reader", "watch"):
                    if hasattr(h, name):
                        attempt(errors, getattr(h, name).join, 2)
                for stream in (h.proc.stdin, h.proc.stdout, h.proc.stderr):
                    attempt(errors, stream.close)
                finish(exc, errors, True)
            raise
        launched.append(h.start)

    def record(rows, ticks, ends, reg, win):
        if launched and "registration" in ends:
            guard.first_poll = record_snapshot(ticks, launched[0], guard.cutoff, reg[0])
        return summarize(rows, ticks, ends, reg, win)

    with (patch.object(host, "__init__", start), patch.object(host, "__exit__", host_exit),
          patch.object(samples, "__exit__", sampler_exit),
          patch.object(dir_ready, "one", readiness_snapshot),
          patch.object(cap.meter, "summarize", record)):
        yield


# Same pre-open observation as dir_ready.one, retaining the original cutoff.
def readiness_snapshot(context, guard, image, dims, variant, execution="default", timing=True):
    from dir_ready import capture
    pc = capture.pc
    host = pc.m.host.Host
    original = host.rpc
    watched = []
    readiness = []

    class Observed(pc.cap.Samples):
        def __init__(self, *args):
            super().__init__(*args)
            watched.append(self)

    def measured(h, method, **kwargs):
        result = original(h, method, **kwargs)
        if method == "hello":
            pc.c.require(len(watched) == 1 and not readiness, "telemetry")
            obs = watched[0]
            time.sleep(2)
            now = pc.c.clock()
            rows = obs.rows.copy()
            window = [s for s in rows if now - 1 <= s[0] <= now]
            first = (rows[0][0] - h.start) * 1000 if rows else None
            span = (window[-1][0] - window[0][0]) * 1000 if window else 0
            readiness.extend([first, len(window), span, max((s[1] for s in rows), default=0)])
            guard.registration = readiness
            guard.cutoff = now
            pc.c.require(first is not None and 0 < first <= 1000 and len(window) >= 5
                         and span >= 550 and readiness[3] > 0 and obs.min_free >= 1536
                         and obs.adapters == {guard.adapter}, "registration")
        return result

    with patch.object(pc.cap, "Samples", Observed), patch.object(host, "rpc", measured):
        entry, signature = capture.one(context, guard, image, dims, variant, execution, timing)
    pc.c.require(len(readiness) == 4, "telemetry")
    row = entry["sample"]["row"]
    if dims == (2400, 1668):
        pc.c.require(row["gapMs"] <= 250 and readiness[3] < row["open"], "calibration")
    entry["ready"] = readiness
    return entry, signature
