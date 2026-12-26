"""Single-owner synthetic metrology. Keep the old guard on every observation."""
import statistics
import time
from unittest.mock import patch

import dir_ready
import dir_windows
import meter07 as meter

pc = dir_ready.capture.pc
tm, c = pc.tm, pc.c


def one(context, guard, image, dims, variant, *, duplicate=True):
    """DIR-06 collector plus in-memory timing. No file discovery or extra device queries."""
    ends, ticks, watched = {}, [], []
    guard.diagnostic = guard.registration = guard.registration_low = None
    guard.observed_open = guard.sampler_error = guard.failed_cycle = None
    host = pc.m.host.Host
    window, rpc = dir_windows.settled_window, host.rpc

    def mark(rows, end):
        ends[meter.STAGES[len(guard.windows)]] = end
        if not guard.windows:
            samples = [r[1] for r in rows if end-1 <= r[0] <= end]
            guard.observed_open = statistics.median(samples) if samples else None
        return window(rows, end)

    def record(h, method, **kw):
        if method == "open":
            ends["registration"] = c.clock()
            guard.registration_low = guard.low
        return rpc(h, method, **kw)

    class Meter(pc.cap.Samples):
        def __init__(self, *args):
            super().__init__(*args)
            watched.append(self)

        def sample(self):
            # Same 80 ms wait, mandatory Samples.free() (exclusive, reserve, load,
            # deadline and gap checks), PDH, budgets and kill path as measure.py.
            last_check = 0
            pid = self.h.proc.pid
            failure_stage = "wait"
            try:
                previous = c.clock()
                while True:
                    wake = base = measured = read = None
                    start = c.clock()
                    cpu = time.thread_time()
                    if self.done.wait(.08):
                        break
                    wake = c.clock()
                    if self.h.proc.poll() is not None:
                        break
                    failure_stage = "duplicate"
                    if duplicate and c.clock()-last_check > .5:
                        tm.exclusive(pid, *self.background)
                        last_check = c.clock()
                    base = c.clock()
                    failure_stage = "guard"
                    self.min_free = min(self.min_free, self.device.free())
                    c.require(self.min_free >= 1024, "free-memory")
                    measured = c.clock()
                    failure_stage = "pdh"
                    values = tm.readings(self.mon.query, [pid])[pid]
                    read = c.clock()
                    failure_stage = "process"
                    reason = "no-instance" if not values else "no-positive-local"
                    for adapter, stat in values.items():
                        if stat.get("local", 0) > 0:
                            self.adapters.add(adapter)
                            c.require(len(self.adapters) == 1 and adapter == guard.adapter
                                      and stat["local"] <= 6144, "local-budget")
                            c.require(0 <= stat["shared"] <= 2048, "shared-budget")
                            self.rows.append((c.clock(), stat["local"], stat["shared"],
                                              pc.m.current_ws(self.h.proc)))
                            reason = None
                    stamp = read if reason else self.rows[-1][0]
                    # Guard.free starts immediately after the mandatory per-tick census.
                    split = self.guard_started
                    ticks.append((stamp, reason, [1000*d for d in
                        (stamp-previous, wake-start, base-wake, split-base, measured-split,
                         read-measured, time.thread_time()-cpu)]))
                    previous = stamp
                    failure_stage = "wait"
            except Exception as exc:
                self.failure = exc
                guard.sampler_error = failure_stage
                # Record only completed intervals. A failing call may have blocked
                # for part of elapsedMs, but it did not yield an observation.
                try:
                    guard.failed_cycle = meter.partial(failure_stage, c.clock(), dict(
                        start=start, wake=wake, base=base, measured=measured, read=read))
                finally:
                    if self.h.proc.poll() is None:
                        self.h.proc.kill()

    original_free = guard.free

    def timed_free():
        if watched:
            watched[0].guard_started = c.clock()
        return original_free()

    try:
        with (patch.object(pc.cap, "Samples", Meter), patch.object(dir_windows, "settled_window", mark),
              patch.object(host, "rpc", record), patch.object(guard, "free", timed_free)):
            result = dir_windows.one_diagnostic(context, guard, image, dims, variant,
                                                 timing=dims != (2400, 1668))
        return result
    finally:
        if watched:
            obs = watched[0]
            reg = getattr(guard, "registration", None)
            if reg is not None and "registration" not in ends:
                ends["registration"] = c.clock()
            ends["tail"] = c.clock()
            if reg is not None and reg[0] is None:
                reg = [None, reg[1], reg[2], None]
            info = meter.summarize(obs.rows, ticks, ends, reg, guard.windows)
            info.update(registration=reg, calibration=guard.calibration,
                        observedOpenMiB=getattr(guard, "observed_open", None),
                        preOpenMinFree=getattr(guard, "registration_low", None),
                        preOpenSec=ends["registration"]-obs.h.start if "registration" in ends else None,
                        samplerError=guard.sampler_error, failedCycle=guard.failed_cycle)
            guard.diagnostic = info
