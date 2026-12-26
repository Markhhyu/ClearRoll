"""Windows-only when bound. No inputs or hardware are opened at import."""
from contextlib import contextmanager
import ctypes as ct
import hashlib
import threading
import time


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


@contextmanager
def checked_close(kernel):
    """Keep the original Python loop. Also reject an unsuccessful CloseHandle."""
    close = kernel.CloseHandle
    require(close.errcheck is None, "unexpected-hook")

    def check(value, _function, _args):
        require(value, "close")
        return value

    close.errcheck = check
    try:
        yield
    finally:
        del close.errcheck


class CheckedQuery:
    """The original readings() can skip a failed array. Stop instead."""

    def __init__(self, query):
        self.query = query

    def collect(self):
        require(self.query.collect() is None, "collect")

    def read_array(self, key):
        values, error = self.query.read_array(key)
        require(error is None and bool(values), "array")
        return values, None


def bind(path, digest):
    require(path.name == "census08.dll" and not path.is_symlink()
            and hashlib.sha256(path.read_bytes()).digest() == digest, "identity")
    frequency = ct.c_longlong()
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    require(kernel.QueryPerformanceFrequency(ct.byref(frequency)) and frequency.value > 0, "clock")
    measured = ct.CDLL(str(path.resolve())).split08
    measured.argtypes = [ct.POINTER(ct.c_longlong)]
    measured.restype = ct.c_int

    def fine():
        ticks = (ct.c_longlong * 3)()
        status = measured(ticks)
        require(status == 0, {1: "external-load", -2: "clock"}.get(status, "census"))
        return list(ticks)

    return fine, frequency.value


def validate_call(arm, parts, outer_ns, hz):
    if arm != "I":
        require(parts is None, "clock")
        return
    require(type(parts) is list and len(parts) == 3
            and all(type(x) is int and x >= 0 for x in parts)
            and type(hz) is int and hz > 0, "clock")
    require(sum(parts)*1_000_000_000 <= (outer_ns+1000)*hz, "clock")


def block(arm, census, guard, read, health, failure, *, hz=None, archive=None,
          now=time.perf_counter_ns,
          cpu=time.thread_time_ns, event=None):
    """One arm, same outer clock for P/N/I. Raw offsets in ns, inner counts in QPC ticks."""
    event = threading.Event() if event is None else event
    failure.update(tick=0, stage="clock")
    rows = [] if archive is None else archive
    require(not rows, "archive")
    last = None
    origin = previous = now()
    for index in range(16):
        failure.update(tick=index, stage="clock")
        begin_cpu = cpu()
        start = now()
        failure["stage"] = "wait"
        require(not event.wait(.08), "wait")
        failure["stage"] = "clock"
        wake = now()
        extra = None
        if last is None or wake - last > 500_000_000:
            extra_start = now()
            failure["stage"] = "extra"
            values = census()
            failure["stage"] = "clock"
            last = now()
            validate_call(arm, values, last-extra_start, hz)
            extra = [extra_start-origin, last-origin, values]
        regular = now()
        failure["stage"] = "regular"
        parts = census()
        failure["stage"] = "clock"
        finish = now()
        validate_call(arm, parts, finish-regular, hz)
        before_free = now()
        failure["stage"] = "free"
        guard.free()
        failure["stage"] = "clock"
        after_free = now()
        before_read = now()
        failure["stage"] = "pdh"
        read()
        failure["stage"] = "clock"
        end = now()
        thread = cpu() - begin_cpu
        require(previous <= start < wake <= regular < finish <= before_free < after_free
                <= before_read < end and thread >= 0, "clock")
        require(extra is None or wake <= extra_start < last <= regular, "extra-clock")
        require(end - previous <= 1_000_000_000, "gap")
        previous = end
        failure["stage"] = "health"
        health()
        rows.append([start-origin, wake-origin, extra, [regular-origin, finish-origin, parts],
                     before_free-origin, after_free-origin, before_read-origin, end-origin, thread])
    return dict(arm=arm, rows=rows)


def checked_monitor(tm, stack):
    """Single owner, monitor and query disposed before the original dual lock exits."""
    stack.enter_context(checked_close(tm.launch.k))
    keys = ("local", "shared")
    require(tuple(tm.GPU) == keys, "mapping")
    monitor = tm.Monitor()
    stack.callback(monitor.close)
    q = monitor.query
    require(not q.error and not q.prime_error and not q.errors and tuple(q.counters) == keys,
            "initialization")
    query = CheckedQuery(q)

    def read():
        require(tuple(tm.GPU) == keys, "mapping")
        tm.readings(query, [])

    return read


def run_locked(tm, cap, guard, native, fine, frequency, snapshot, external_cpu,
               evidence, failure, partial):
    """Called after preselection. No disk writes or external dispatches in this loop."""
    from contextlib import ExitStack
    from statistics import mean

    failure.update(stage="locks")
    with ExitStack() as stack:
        stack.enter_context(cap.exclusive())
        failure.update(stage="monitor")
        read = checked_monitor(tm, stack)
        functions = {"P": tm.exclusive, "N": native, "I": fine}

        def parity():
            for arm, check in functions.items():
                start = time.perf_counter_ns()
                parts = check()
                validate_call(arm, parts, time.perf_counter_ns()-start, frequency)

        failure.update(stage="parity")
        parity()
        failure.update(stage="admission")
        guard.stable()
        guard.admit(4096)
        previous = snapshot()
        require(previous[-1] == 1, "ac")
        load = []

        def health():
            nonlocal previous
            if time.perf_counter()-previous[0] >= .49:
                sample = snapshot()
                require(sample[-1] == 1 and sample[4] <= 6144*tm.MiB, "ac")
                pct = external_cpu(previous, sample)
                require(0 <= pct <= 100, "external-load")
                load.append(pct)
                require(len(load) < 10 or mean(load[-10:]) < 40, "external-load")
                previous = sample

        for factor in ("PN", "NI"):
            evidence[factor] = []
            for j, tag in enumerate("ABBABAAB"):
                arm = factor[int(tag == "B")]
                failure.update(factor=factor, index=j)
                partial["rows"] = []
                evidence[factor].append(block(arm, functions[arm], guard, read, health, failure,
                                              hz=frequency, archive=partial["rows"]))
                partial.clear()
        failure.clear()
        failure.update(stage="drain")
        parity()
        guard.free()
        elapsed = time.perf_counter()-guard.start
        require(len(load) >= 10 and elapsed < 900 and time.perf_counter() < guard.deadline, "deadline")
    return dict(checks=guard.points, pre=guard.pre, low=guard.low,
                blocks=evidence, hz=frequency, cpu=load, elapsed=elapsed)
