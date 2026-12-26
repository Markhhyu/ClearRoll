"""Single-factor timing arm on the locked stock deployment, synthetic only."""
from contextlib import contextmanager
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

import replay09 as replay
from ladder import check, number
import test_oracle09c1 as oracle


def read_gpu(device):
    # Query the same initialized adapter. Sampling is optional, admission never is.
    import ctypes as ct
    result = []
    for name, args in (("nvmlDeviceGetClockInfo", (0,)), ("nvmlDeviceGetPowerUsage", ())):
        value = ct.c_uint()
        query = getattr(device.dll, name, None)
        code = 3 if query is None else query(device.handle, *args, ct.byref(value))
        check(code in (0, 3), "NVML telemetry")  # NVML_ERROR_NOT_SUPPORTED = 3
        if code == 3 or not value.value:
            result.append(None)
        else:
            result.append(value.value)
    return result


def one(context, guard, image, dims, tag, kind, basic, native, started, *, linear=None):
    import capture09 as source
    import capture07 as meter
    pc = meter.pc
    check(dims == oracle.SMALL and tag == "D" and kind == "diagnostic"
          and linear is None, "scope")
    args = (context, guard, image, dims, tag, kind, basic, native, started)
    if not started.detailed:
        return source.one(*args)

    # Infer covers mask_preview RPC, verified includes TIFF and ICC checks.
    # Scheduler latency cannot be inferred from coarse thread CPU counters.
    parent, rpc, export = source.timeline, pc.m.host.Host.rpc, pc.c.export
    extra, infer, verified = [], [], []

    @contextmanager
    def augmented(detail, enabled):
        check(enabled, "detail")
        zero = perf_counter_ns()
        read = pc.tm.readings

        def measured(*params):
            tick = detail["ticks"][-1]
            if len(tick) == 9:  # duplicate check executed before this PDH call
                extra.append([len(detail["ticks"])-1, perf_counter_ns()-zero, *read_gpu(guard.device)])
            return read(*params)

        def timed(h, method, **kw):
            if method != "mask_preview":
                return rpc(h, method, **kw)
            infer.append(perf_counter_ns()-zero)
            result = rpc(h, method, **kw)
            infer.append(perf_counter_ns()-zero)
            return result

        def checked(*params):
            result = export(*params)
            verified.append(perf_counter_ns()-zero)
            return result

        first = True

        def clock():
            nonlocal first
            if first:
                first = False
                return zero
            return perf_counter_ns()

        with (patch.object(source, "perf_counter_ns", clock),
              patch.object(pc.m.host.Host, "rpc", timed), patch.object(pc.c, "export", checked),
              patch.object(pc.tm, "readings", measured), parent(detail, enabled)):
            yield
        detail.update(infer=infer, verified=verified, telemetry=extra)

    with patch.object(source, "timeline", augmented):
        return source.one(*args)


def arm(record, role):
    d = record["detail"]
    base = dict(d)
    if role == "B":
        infer, done, queries = (base.pop(k) for k in ("infer","verified","telemetry"))
    replay.arm(dict(record, detail=base), role, oracle.SMALL, "diagnostic", 4096)
    row = record["entry"]["sample"]["row"]
    if role == "A":
        return
    start, end = infer
    verified, = done
    for t in (start, end, verified):
        number(t, 0, 900000000000, True)
    check(d["ticks"][0][0][0] <= start < end < d["export"][0] < d["export"][1] < verified <= d["ends"][-1],
          "marks")
    check(0 <= end-start-row["rpcMs"]["mask_preview"]*1e6+2 <= 5000000, "mask timing")
    expected = [i for i,t in enumerate(d["ticks"]) if len(t)==10]
    check([q[0] for q in queries] == expected, "coverage")
    for i, stamp, mhz, mw in queries:
        number(i, 0, len(d["ticks"])-1, True)
        number(stamp, d["ticks"][i][-2][0], d["ticks"][i][-1][0], True)
        for value in (mhz, mw):
            if value is not None:
                number(value, 1, 2**32-1, True)
    sections = record["diagnostic"]["segments"]
    n = 0
    for key in replay.WINDOWS:
        segment = sections[key]
        stop = n + segment["samples"] + sum(segment["invalid"].values())
        if key == "mask":
            check(d["ends"][n-1] <= start < end <= d["ends"][stop-1], "mask")
        if key == "export":
            check(verified <= d["ends"][stop-1], "verification")
        n = stop


def assess(g):
    check(set(g) == {"batch","state","floor","raw","hosts","done","clean","dense",
                     "points","entries","elapsed","match","float"} and g["match"] is True
          and g["float"] is None and g["state"] == "passed", "group")
    records = g["entries"]
    for count in (g["hosts"], g["done"], len(records)):
        number(count, 8, 8, True)
    number(g["elapsed"], .001, 900)
    rows = [rec["entry"]["sample"]["row"] for rec in records]
    check(sum(x["elapsedSec"] for x in rows) <= g["elapsed"]+.008 and g["elapsed"] < 900, "time")
    order = oracle.ORDERS["diagnostic"]
    for rec,role in zip(records,order):
        arm(rec,role)
    sides = [[i for i,t in enumerate(order) if t==name] for name in "AB"]
    cycles = [rec["detail"]["cycles"] for rec in records]
    differences = [median(cycles[b])-median(cycles[a]) for a,b in zip(*sides)]
    slowest = [max(max(cycles[i]) for i in side) for side in sides]
    warnings = [sum(rows[i]["gapMs"] > 250 for i in side) for side in sides]
    stable = (max(map(abs, differences)) <= 5000000 and
              abs(slowest[0]-slowest[1]) <= 25000000 and warnings[0] == warnings[1])
    return dict(accepted=8, deltaNs=differences, maximaNs=slowest,
                stable=stable, warnings=warnings, causal=False)
