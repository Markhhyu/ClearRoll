"""R-05. Short bounded CPU work and independent counters, only for the quality study."""
import hashlib
import threading
import time

from cell import check
from guarded import BUDGET_MIB  # also installs the local monitor import path
from resource_watch import cpu_times

ORDER = "ABCCBA"
THREADS = 16
SECONDS = .20


class Meter:
    """System-wide demand over contiguous intervals, independent of nvidia-smi."""
    def __init__(self):
        self.rows = []
        self.error = None
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        try:
            while not self.done.wait(.05):
                self.rows.append((time.monotonic(), *cpu_times()))
        except Exception as exc:
            self.error = exc

    def __enter__(self):
        self.rows.append((time.monotonic(), *cpu_times()))
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        self.thread.join(1)
        check(not self.thread.is_alive(), "meter_exit")
        if self.error is not None:
            raise self.error
        if time.monotonic() - self.rows[-1][0] >= .02:
            self.rows.append((time.monotonic(), *cpu_times()))
        list(intervals(self.rows))


class Pulse:
    """No subprocess, no disk I/O. Threads wait behind one release event."""
    def __init__(self):
        self.block = bytes(1024 * 1024)
        self.ready = threading.Barrier(THREADS + 1, timeout=3)
        self.go = threading.Event()
        self.work = []
        self.threads = [threading.Thread(target=self._one, daemon=True) for _ in range(THREADS)]
        for t in self.threads:
            t.start()
        self.ready.wait()

    def _one(self):
        self.ready.wait()
        if not self.go.wait(88):
            return
        start, before = time.monotonic(), time.thread_time()
        count = 0
        while time.monotonic() < self.deadline:
            hashlib.sha256(self.block).digest()
            count += 1
        self.work.append((start, time.monotonic(), time.thread_time() - before, count))

    def fire(self):
        check(not self.go.is_set(), "pulse_reuse")
        self.deadline = time.monotonic() + SECONDS
        self.go.set()

    def finish(self):
        for t in self.threads:
            t.join(.5)
            check(not t.is_alive(), "pulse_exit")
        check(len(self.work) == THREADS, "workers")
        return self.work


def intervals(rows):
    check(len(rows) >= 2, "meter_missing")
    for (a, idle, total), (b, i, t) in zip(rows, rows[1:]):
        check(0 < b - a <= 1 and t > total and 0 <= i - idle <= t - total, "meter")
        yield a, b, t - total - (i - idle), t - total


def second_bins(rows):
    """Nonoverlapping intervals >= 1 s, weighted by total system ticks. Drop final remainder."""
    start = rows[0][0]
    busy = ticks = 0
    for _, end, work, total in intervals(rows):
        busy += work
        ticks += total
        if end - start >= 1:
            yield 100 * busy / ticks
            start, busy, ticks = end, 0, 0


def exposure(work, meter, target):
    """Use only samples wholly inside both the work interval and the claimed window."""
    check(len(work) == THREADS and all(a < b and 0 <= cpu <= b - a + .04
                                     and type(n) is int and n > 0 for a, b, cpu, n in work), "work")
    first, last = min(x[0] for x in work), max(x[1] for x in work)
    cpu_s = sum(x[2] for x in work)
    check(0 < last - first <= .5 and 0 < cpu_s, "pulse_duration")
    check(meter[0][0] <= first and meter[-1][0] >= last, "pulse_meter")
    loads = [100 * busy / total for a, b, busy, total in intervals(meter)
             if max(first, target[0]) <= a < b <= min(last, target[1])]
    contained = target[0] <= first < last <= target[1]
    peak = max(loads, default=None)
    return dict(cpu_s=cpu_s, span=last - first, peak=peak, points=len(loads), contained=contained,
                hit=contained and peak is not None and peak >= 40)


def idle_summary(rows, meter):
    check(rows and all(r["stage"] == "idle" and r["budget_mib"] == BUDGET_MIB
                       and r["idle_cpu_limit_pct"] is None and not r["breach_flags"] for r in rows),
          "idle_trace")
    values = [r["cpu_load_pct"] for r in rows]
    bins = list(second_bins(meter))
    check(bins, "bins")
    return dict(points=len(values), peak=max(values), hits=sum(v >= 40 for v in values),
                bins=len(bins), sustained=sum(v >= 40 for v in bins), max_bin=max(bins))
