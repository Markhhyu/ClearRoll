"""No-render arms. Only the caller owns the monitor, device and dual locks."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes as ct
import hashlib
from statistics import mean
import threading
import time

import capture08 as base
from capture08 import require

SECOND = 10**9
now = time.perf_counter_ns


class ClockTable:
    def __init__(self, path, digest):
        require(path.name == "census_cont1.dll" and not path.is_symlink()
                and hashlib.sha256(path.read_bytes()).digest() == digest, "identity")
        hz = ct.c_longlong()
        require(ct.WinDLL("kernel32").QueryPerformanceFrequency(ct.byref(hz))
                and 0 < hz.value <= 10**10, "clock")
        self.hz = hz.value
        dll = ct.CDLL(str(path.resolve(strict=True)))
        self.collect = dll.collect_cont1
        self.collect.argtypes = []
        self.collect.restype = ct.c_longlong
        self.drain = dll.drain_cont1
        self.drain.argtypes = [ct.POINTER(ct.c_longlong), ct.c_uint]
        self.drain.restype = ct.c_int

    def check(self):
        ticks = self.collect()
        if ticks < 0:
            raise RuntimeError({-4: "external-load", -2: "clock"}.get(ticks, "census"))
        return ticks

    def read(self, calls):
        count = len(calls)
        require(1 <= count <= 32, "count")
        raw = (ct.c_longlong * (3*count))()
        require(self.drain(raw, count) == 0, "drain")
        for i, call in enumerate(calls):
            parts = raw[3*i:3*i+3]
            base.validate_call("I", parts, call[1]-call[0], self.hz)
            require(sum(parts) == call[2], "clock")
            call[2] = parts


class Channel:
    """No speculative check or read. A timeout aborts and joins inside both locks."""
    def __init__(self, native):
        self.native = native
        self.owner = threading.current_thread()
        self.worker = None
        self.acks = []
        self.pool = ThreadPoolExecutor(max_workers=1)

    def work(self, seq, limit):
        begin = now()
        require(begin < limit and threading.current_thread() is not self.owner, "late")
        if self.worker is None:
            self.worker = threading.current_thread()
        require(self.worker is threading.current_thread(), "worker")
        require(self.native() is None, "census")
        return seq, begin, now()

    def check(self, origin, limit):
        seq = len(self.acks) + 1
        start = now()
        require(threading.current_thread() is self.owner and start < limit and seq <= 32, "late")
        reply = self.pool.submit(self.work, seq, limit)
        key, begin, end = reply.result(timeout=max(0, (limit-now())/SECOND))
        require(type(key) is int and key == seq and start <= begin < end <= now() <= limit, "ack")
        self.acks.append([seq, begin-origin, end-origin])

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
        require(self.worker is None or not self.worker.is_alive(), "drain")


def block(arm, native, table, guard, read, health, failure, partial, *, wait=None):
    require(arm in ("N", "L", "S"), "arm")
    wait = threading.Event().wait if wait is None else wait
    failure.update(tick=0, stage="setup")
    rows = partial["rows"] = []
    output = dict(arm=arm, rows=rows)
    begin = now()
    channel = Channel(native) if arm == "S" else None
    group_limit = int(guard.deadline * SECOND)
    last = None
    try:
        origin = previous = now()

        def invoke(kind, earliest):
            failure["stage"] = kind
            a = now()
            require(earliest <= a < limit, "late")
            if channel:
                value = channel.check(origin, limit)
            elif arm == "L":
                value = table.check()
            else:
                value = native()
            b = now()
            require(a < b <= limit, "late")
            if arm == "L":
                require(type(value) is int and 0 <= value*SECOND <= (b-a+1000)*table.hz, "clock")
            else:
                require(value is None, "census")
            return [a-origin, b-origin, value]

        for i in range(16):
            failure.update(tick=i, stage="wait")
            limit = min(previous+SECOND, group_limit-1)
            cpu = time.thread_time_ns()
            start = now()
            require(previous <= start < limit and not wait(.08), "wait")
            wake = now()
            require(start < wake, "clock")
            extra = None
            if last is None or wake-last > 500_000_000:
                extra = invoke("extra", wake)
                last = origin+extra[1]
            main = invoke("regular", last if extra else wake)
            failure["stage"] = "free"
            g0 = now()
            require(origin+main[1] <= g0 < limit, "late")
            guard.free()
            g1 = now()
            failure["stage"] = "pdh"
            p0 = now()
            require(g0 < g1 <= p0 < limit, "late")
            read()
            end = now()
            cpu = time.thread_time_ns()-cpu
            failure["stage"] = "clock"
            require(previous <= start < wake <= origin+main[0] < origin+main[1] <= g0 < g1 <= p0 < end <= limit
                    and cpu >= 0, "gap")
            require(extra is None or wake-origin <= extra[0] < extra[1] <= main[0], "clock")
            previous = end
            failure["stage"] = "health"
            health()
            rows.append([start-origin, wake-origin, extra, main, g0-origin, g1-origin,
                         p0-origin, end-origin, cpu])
        failure["stage"] = "drain"
    finally:
        if channel:
            channel.close()
    calls = [entry for row in rows for entry in row[2:4] if entry is not None]
    if arm == "L":
        table.read(calls)
    if channel:
        require(len(channel.acks) == len(calls), "count")
        output.update(acks=channel.acks, drained=True)
    finish = now()
    require(finish < group_limit, "deadline")
    return output, [origin-begin, finish-previous]


class Basic:
    """Each check returns a status only, plus three durations on H."""
    def __init__(self, path, digest):
        require(path.name == "basic_cont1.dll" and not path.is_symlink()
                and hashlib.sha256(path.read_bytes()).digest() == digest, "identity")
        hz = ct.c_longlong()
        require(ct.WinDLL("kernel32").QueryPerformanceFrequency(ct.byref(hz))
                and 0 < hz.value <= 10**10, "clock")
        self.hz = hz.value
        self.probe = ct.CDLL(str(path.resolve(strict=True))).check_basic
        self.probe.argtypes = [ct.c_ulong, ct.POINTER(ct.c_longlong)]
        self.probe.restype = ct.c_int
        self.rows = []

    def plain(self):
        self.validate(self.probe(0, None))

    @staticmethod
    def validate(status):
        require(status == 0, {1: "external-load", -2: "clock"}.get(status, "basic"))

    def check(self):
        require(len(self.rows) < 32, "count")
        dest = (ct.c_longlong * 3)()
        self.validate(self.probe(0, dest))
        parts = list(dest)
        require(all(x >= 0 for x in parts), "clock")
        self.rows.append(parts)
        return sum(parts)

    def read(self, calls):
        require(0 < len(calls) == len(self.rows), "count")
        for call, parts in zip(calls, self.rows, strict=True):
            require(sum(parts) == call[2], "clock")
            base.validate_call("I", parts, call[1]-call[0], self.hz)
            call[2] = parts
        self.rows.clear()


def run_locked(tm, cap, guard, native, table, snapshot, external_cpu, contrast, blocks,
               failure, partial):
    require(contrast in ("NL", "NS", "basic"), "design")
    basic = contrast == "basic"
    parity_log = []
    failure.update(stage="locks")
    with ExitStack() as stack:
        stack.enter_context(cap.exclusive())
        failure.update(stage="monitor")
        read = base.checked_monitor(tm, stack)

        def parity():
            tm.exclusive()
            native()
            if basic:
                table.plain()
            if contrast == "NL" or basic:
                start = now()
                ticks = table.check()
                table.read([[start, now(), ticks]])
            if basic:
                parity_log.append(dict(P=True, N=True, B=True, H=True))

        failure.update(stage="parity")
        parity()
        failure.update(stage="admission")
        guard.stable()
        guard.admit(4096)
        last = snapshot()
        require(last[-1] == 1, "ac")
        load, overhead = [], []

        def health():
            nonlocal last
            if time.perf_counter()-last[0] >= .49:
                row = snapshot()
                require(row[-1] == 1 and 0 < row[4] <= 6144*tm.MiB, "ac")
                load.append(external_cpu(last, row))
                require(0 <= load[-1] <= 100 and (len(load) < 10 or mean(load[-10:]) < 40),
                        "external-load")
                last = row

        for pair in (("NB", "BH") if basic else (contrast,)):
            if basic:
                blocks[pair] = []
                failure.update(contrast=pair)
            for index, letter in enumerate("ABBABAAB"):
                failure.update(index=index)
                arm = pair[int(letter == "B")]
                implementation = {"B": "N", "H": "L"}.get(arm, arm)
                census = table.plain if arm == "B" else native
                data, extra = block(implementation, census, table, guard, read, health,
                                    failure, partial)
                data["arm"] = arm
                (blocks[pair] if basic else blocks).append(data)
                overhead.append(extra)
                partial.clear()
        failure.clear()
        failure.update(stage="exit")
        parity()
        guard.free()
        health()
        require(len(load) >= 10 and time.perf_counter() < guard.deadline, "deadline")
    elapsed = now() - int(guard.start*SECOND)
    require(0 < elapsed < 900*SECOND, "deadline")
    return dict(checks=guard.points, pre=guard.pre, low=guard.low,
                blocks=blocks, hz=table.hz, cpu=load, elapsed=elapsed,
                overhead=overhead, **({"parity": parity_log} if basic else {}))


def supervised(driver, build, label):
    """Entry inside the unified gate. The single child owns both project locks.

    On timeout, run() kills and reaps only our isolated child. Its nested
    kill-on-close job contains any helper. The outer gate tracks all descendants.
    """
    import os
    import subprocess
    import sys

    drivers = {"C1-low01": "driver.py", "C1-split01": "driver.py",
               "C1-split02": "driver_v2.py", "C1-basic01": "driver_basic.py",
               "C1-basic02": "driver_dense.py"}
    require(label in drivers
            and os.environ.get("ORCA_EXPERIMENT_ACTIVE") == "DIR08-CONT1-"+label, "gate")
    marker = driver.parent/"CONT1.quarantine"
    require(not marker.exists() and driver.name == drivers[label], "quarantine")
    try:
        result = subprocess.run([sys.executable, "-B", str(driver), build, label],
                                timeout=880, check=False)
        require(result.returncode in (0, 2) and (driver.parent/(label+".json")).is_file(),
                "unexpected exit")
        return result.returncode
    except BaseException:
        with marker.open("x", encoding="ascii") as log:
            log.write(label)
        raise
