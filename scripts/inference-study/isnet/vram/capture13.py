"""Owner-only hooks for isolated synthetic DIR-13 hosts. No device access on import."""
from contextlib import contextmanager
import ctypes as ct
import os
import shutil
import sys
import time
from unittest.mock import patch

from ladder import check
import probe13


def sensors(device, root, index):
    def query(name, *args):
        value = ct.c_uint()
        fn = getattr(device.dll, "nvmlDeviceGet"+name, None)
        if fn is None or fn(device.handle, *args, ct.byref(value)) != 0:
            return None
        return value.value or None

    return [index, query("ClockInfo", 0), query("PowerUsage"), shutil.disk_usage(root).free]


def benchmark(device, root):
    blocks = []
    clock = time.perf_counter_ns
    for role in "ABBABAAB":
        points, records, times = [], [], []
        for j in range(16):
            before = clock()
            free = device.free()
            if role == "B":
                records.append([1, j+1, clock()-before, free, None])
                points.append(sensors(device, root, j+1))
            times.append(clock()-before)
            check(free >= 1536 and not (root/"STOP").exists(), "guard")
        check(len(records) == len(points) == (16 if role == "B" else 0), "points")
        blocks.append(dict(role=role, ns=times))
    return blocks


def poll(log, pair, seq, origin, floor, exclusive, stopped, query, clock=time.perf_counter_ns):
    failure, value = "exclusive", None
    try:
        exclusive()
        failure = "stop"
        if stopped():
            raise RuntimeError("stop")
        failure = "query"
        value = query()
        failure = "interim-free"
        if value < floor:
            raise RuntimeError(failure)
        failure = None
    finally:
        primary = sys.exc_info()[1]
        try:
            stamp = clock()-origin
        except BaseException as err:
            log.append([pair, seq, None, value, failure or "clock"])
            if primary is None:
                raise
            primary.secondary = (*getattr(primary, "secondary", ()), err)
        else:
            log.append([pair, seq, stamp, value, failure])


def guard_type(parent, base):
    class Guard(parent):
        def __init__(self, *args):
            super().__init__(*args)
            self.origin_ns = time.perf_counter_ns()
            self.extras = dict(interim=[], sensors=[])

        def check(self):
            super().check()
            self.extras["sensors"].append(sensors(self.device, base.root, len(self.points)))

        def stable(self):
            # Keep TimedGuard's two sets of 20 deadline-based waits and live guards.
            clock = base.c.clock
            for pair in range(3):
                if pair:
                    start = clock()
                    for seq in range(1, 21):
                        time.sleep(max(0, start+seq*.25-clock()))
                        poll(self.extras["interim"], pair, seq, self.origin_ns, self.floor,
                             base.c.tm.exclusive,
                             lambda: self.stop.exists() or (base.here/"STOP").exists(),
                             self.device.free)
                self.check()
            base.must(all(5000 <= b[0]-a[0] <= 7000 for a,b in zip(self.points,self.points[1:])),
                      "cadence")
    return Guard


@contextmanager
def instrument(enabled, extra):
    import dir_capture as dc
    host, tm = dc.pc.m.host.Host, dc.pc.tm
    env, original = tm.env, host.segment_times
    check(probe13.FLAG not in os.environ, "parent")

    def prepare(root):
        child = env(root)
        check(probe13.FLAG not in child, "child")
        if enabled:
            child[probe13.FLAG] = "1"
        return child

    def observe(h, ep):
        ai = original(h, ep)
        stamps = probe13.parse(bytes(h.log), enabled)
        if enabled:
            probe13.split(stamps, ai)
        extra["stamps"] = stamps
        return ai

    with patch.object(tm, "env", prepare), patch.object(host, "segment_times", observe):
        yield


@contextmanager
def dual(order, extra):
    """Preserve the first export's inherited metrics. Isolate second RPC and pressure."""
    import dir_capture as dc
    c = dc.pc.c
    rpc, export = dc.pc.m.host.Host.rpc, c.export
    check(order in ("AB", "BA"), "order")

    def pair(h, path, dims, photo, recipe):
        check(recipe["exposure_compensation_ev"] == -.125, "exposure")
        values = {"A":recipe, "B":dict(recipe, exposure_compensation_ev=-.25)}
        first = export(h, path, dims, photo, values[order[0]])

        def separate(method, **kwargs):
            check(method == "export_frame", "method")
            result = rpc(h, method, **kwargs)
            check(result[0]["print_cached"] is False, "repeat-cache")
            return result

        with patch.object(h, "rpc", separate):
            second = export(h, path.with_name("second.tif"), dims, photo, values[order[1]])
        pressure = rpc(h, "memory_report")[0]["pressure"]
        check(not pressure["critical_pending"] and not pressure["critical_events"], "pressure")
        check(first[0][0] != second[0][0] and first[0][1] == second[0][1], "stale")
        extra["repeat"] = dict(order=order, uncached=True, distinct=True, rpc=second[1],
                               print=second[2], encode=second[3])
        # The original caller compares this signature across processes.
        return (tuple(x[0] for x in ((first, second) if order == "AB" else (second, first))),
                *first[1:])

    with patch.object(c, "export", pair):
        yield
