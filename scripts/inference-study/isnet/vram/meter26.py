"""Opt-in DIR-26 acquisition. No device imports until a real sample."""
from math import isfinite
from pathlib import Path
from time import perf_counter

from host_cont1 import Owner as Legacy, require


class Owner(Legacy):
    """Pin the process object and preserve the first failed step without identifiers."""

    failure = None
    bound = None

    def run(self, phase, operation, *args):
        try:
            return operation(*args)
        except BaseException as error:
            if self.failure is None:
                self.failure = phase
            raise RuntimeError("ownership-" + phase) from error

    def verify(self, pid, phase="direct"):
        def test(name, predicate):
            self.run(phase + "-" + name, lambda: require(predicate(), "invalid"))

        proc = self.child
        test("child", lambda: proc is not None and
             (self.bound is None or self.bound is proc))
        if self.bound is None:
            self.bound = proc
            self.bound_pid = proc.pid
            self.handle = getattr(proc, "_handle", None)
        test("pid", lambda: type(pid) is int and 0 < pid <= 0xffffffff
             and type(proc.pid) is int and pid == proc.pid == self.bound_pid)
        test("alive", lambda: proc.poll() is None)
        test("image", lambda: self.executable == Path(proc.args[0]))
        test("handle", lambda: getattr(proc, "_handle", None) == self.handle
             and self.identify(proc) == pid)
        test("binding", lambda: proc is self.child)

    def guard(self, *allowed):
        if not allowed:
            return self.run("plain", super().guard)
        self.run("arity", require, len(allowed) == 1, "ownership")
        pid, = allowed
        self.verify(pid, "before")
        value = self.run("probe", self.basic.probe, pid, None)
        self.run("validate", self.basic.validate, value)
        self.verify(pid, "after")
        self.count += 1


def gaps(points, end):
    """All timestamps are unrounded elapsed seconds, starting at Popen."""
    require(len(points) >= 2, "short")
    result = (points[0], max(b - a for a, b in zip(points, points[1:])), end - points[-1])
    require(all(type(t) in (int, float) and isfinite(t) and 0 < t - s <= 1
                for s, t in zip([0, *points], [*points, end], strict=True)), "coverage")
    return [1000 * x for x in result], [x > .25 for x in result]


def reading(values, adapter, seen):
    require(not values or set(values) == {adapter}, "adapter")
    for stat in values.values():
        require(all(k in stat and type(stat[k]) in (int, float) and
                    isfinite(stat[k]) and stat[k] >= 0 for k in ("local", "shared"))
                and stat["shared"] <= 2048, "invalid-counter")
    positives = [(a, s) for a, s in values.items() if s.get("local", 0) > 0]
    if not positives:
        require(not seen, "missing-after-first")
        return "no-positive-local" if values else "no-instance"
    require(len(positives) == 1 and positives[0][0] == adapter, "adapter")
    stat = positives[0][1]
    require(0 < stat["local"] <= 6144 and 0 <= stat["shared"] <= 2048, "budget")
    return stat["local"], stat["shared"]


class Acquisition:
    """Mix into ladder_capture.Samples. Its free() still checks ownership every tick."""

    def sample(self):
        import measure as m
        last = 0
        h = self.h
        log = self.guard.acquisition
        ticks = log["ticks"] = []
        try:
            while not self.done.is_set():
                require(h.proc.poll() is None, "premature-exit")
                if perf_counter() - last > .5:
                    m.tm.exclusive(h.proc.pid, *self.background)
                    last = perf_counter()
                self.min_free = min(self.min_free, self.device.free())
                require(self.min_free >= self.guard.reserve, "free-memory")
                tick = [perf_counter() - h.start]
                ticks.append(tick)
                values = m.tm.readings(self.mon.query, [h.proc.pid])[h.proc.pid]
                tick.extend([perf_counter() - h.start, bool(values)])
                if values:
                    log.setdefault("instance", tick[1])
                value = reading(values, self.guard.adapter, bool(self.rows))
                if isinstance(value, str):
                    tick.append(value)
                else:
                    ws = m.current_ws(h.proc)
                    self.adapters.add(self.guard.adapter)
                    now = perf_counter()
                    tick.extend(["valid", now - h.start])
                    self.rows.append((now, *value, ws))
                    log.setdefault("positive", tick[-1])
                if self.rows:
                    require(log["positive"] <= 1, "late-first")
                else:
                    require(tick[1] <= 1, "missing-first")
                if self.done.wait(.08 if self.rows else .02):
                    break
        except BaseException as error:
            self.failure = error
            log["failure"] = type(error).__name__
            if h.proc.poll() is None:
                h.proc.kill()

    def __exit__(self, *exc):
        super().__exit__(*exc)
        if exc[0] is None:
            self.guard.acquisition["joined"] = perf_counter() - self.h.start
            require(self.h.proc.poll() is None and not self.thread.is_alive(), "early-exit")
            self.guard.token.verify(self.h.proc.pid, "handoff")

    def summary(self):
        h = self.h
        log = self.guard.acquisition
        require(h.proc.poll() == 0 and log["joined"] <= log["shutdown"] <= log["exit"],
                "exit-order")
        points = [r[0] - h.start for r in self.rows]
        log["coverageMs"], log["warnings"] = gaps(points, log["exit"])
        require(len(log["ticks"]) == len(self.device_rows) - 1 and
                points == [t[4] for t in log["ticks"] if t[3] == "valid"], "accounting")
        return super().summary()


def instrument(host, guard, token, log):
    """Wrap the existing protected host without replacing its cleanup."""
    from contextlib import ExitStack, contextmanager
    from unittest.mock import patch

    @contextmanager
    def scope():
        guard.acquisition, guard.token = log, token
        init, rpc = host.__init__, host.rpc

        def started(h, *args, **kwargs):
            init(h, *args, **kwargs)
            log["created"] = perf_counter() - h.start

        def traced(h, method, **kwargs):
            if method == "shutdown":
                require("joined" in log, "sampler-running")
                token.verify(h.proc.pid, "shutdown")
                log["shutdown"] = perf_counter() - h.start
                wait = h.proc.wait

                def finish(*args, **kw):
                    result = wait(*args, **kw)
                    if kw.get("timeout") == 10:
                        log["exit"] = perf_counter() - h.start
                    return result

                stack.enter_context(patch.object(h.proc, "wait", finish))
            reply = rpc(h, method, **kwargs)
            if method in ("hello", "close"):
                log[method] = perf_counter() - h.start
            return reply

        with ExitStack() as stack:
            stack.enter_context(patch.object(host, "__init__", started))
            stack.enter_context(patch.object(host, "rpc", traced))
            try:
                yield
            finally:
                log["ownerFailure"] = token.failure
    return scope()

class StrictQuery:
    """Reject invalid target counters before telemetry.readings can skip them."""

    def __init__(self, checked, token, adapter, instance):
        self.query, self.token = checked, token
        self.adapter, self.instance = adapter, instance

    def collect(self):
        return self.query.collect()

    def read_array(self, key):
        values, error = self.query.read_array(key)
        for name, value in values.items():
            match = self.instance.match(name)
            if match and int(match[1]) == self.token.child.pid:
                adapter = (int(match[2], 16) << 32) | int(match[3], 16)
                require(adapter == self.adapter and type(value) in (int, float)
                        and isfinite(value) and value >= 0, "invalid-target")
        return values, error
