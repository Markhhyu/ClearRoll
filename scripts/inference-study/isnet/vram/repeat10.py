"""Reuse a live D process for exactly one more identical open, infer and export.

Keep the sampler, parent watchdog, PID checks and budget live throughout.
The original first-session telemetry remains separate. The second set of
windows lies inside its measured tail. No sampler is restarted.
"""
from contextlib import contextmanager
from hashlib import sha256
from statistics import median
from time import sleep
from types import SimpleNamespace
from unittest.mock import patch

import ladder as L
from ladder import check, number


def recheck(c, guard, h):
    import admission
    tm = c.tm
    scoped = SimpleNamespace(launch=tm.launch, exclusive=lambda: tm.exclusive(h.proc.pid))
    points = []
    for i in range(4):
        if i in (1, 2):
            for _ in range(20):
                sleep(.25)
                scoped.exclusive()
                check(not guard.stop.exists() and c.clock() < guard.deadline, "stop")
                check(guard.device.free() >= guard.floor, "interim-free")
        point = admission.observe(guard.device, guard.stop, scoped)()
        free, gpu, temp, ac, disk, clear, cpu = point
        check(free >= guard.floor and gpu < 30 and 0 < temp < 85 and ac and disk and clear
              and 0 <= cpu < 40 and c.clock() < guard.deadline, "readmission")
        points.append([round(1000*(c.clock()-guard.start)), *point])
    L.prechecks(points, guard.floor)
    check(max(p[1] for p in points)-min(p[1] for p in points) <= 256, "jitter")
    last = admission.observe(guard.device, guard.stop, scoped)()
    check(last[0] >= guard.floor and last[1] < 30 and 0 < last[2] < 85
          and all(last[3:6]) and 0 <= last[6] < 40 and c.clock() < guard.deadline, "readmission")
    return points, last


@contextmanager
def second_session(guard, image, extra):
    import capture2 as c
    from dir_windows import settled_window
    from render import export
    process = c.process
    host = c.m.host.Host
    rpc = host.rpc
    sessions = []

    def note(h, method, **kwargs):
        result = rpc(h, method, **kwargs)
        if method == "open":
            sessions.append(result[0]["session"])
        return result

    def observe_times(h, ep):
        check(ep == "auto", "provider")
        first, second = c.m.stages(h, 2)
        extra["aiMs"] = second
        return first

    @contextmanager
    def two(*args):
        row = args[-1]
        with process(*args) as (h, obs, folder):
            yield h, obs, folder
            check(h.sid is None and h.proc.poll() is None, "session")
            extra["checks"], extra["final"] = recheck(c, guard, h)
            validate_checks(extra)
            origin = h.proc.pid
            marks = extra["marks"] = []
            windows, timings, signature = [], {}, {}

            def settled(wait=1.45):
                sleep(wait)
                end = c.clock()
                rows = [r for r in obs.rows.copy() if t <= r[0] <= end]
                marks.append([end-t, len(rows)])
                if not windows:
                    extra["ready"] = [(rows[0][0]-t)*1000, max(r[1] for r in rows), guard.low]
                    check(0 < extra["ready"][0] <= 1000 and extra["ready"][1] > 0 and
                          guard.low >= 1536 and obs.adapters == {guard.adapter}, "registration")
                point = settled_window(rows, end)
                check(not point["insufficientCount"] and not point["insufficientSpan"], "second window")
                windows.append([point["count"], point["spanMs"]])
                return median(r[1] for r in rows if end-1 <= r[0] <= end)

            def call(method, **kwargs):
                reply = note(h, method, **kwargs)
                if method == "hello":
                    settled(2)
                if method in ("open", "mask_preview", "render_view", "export_frame"):
                    check(method not in timings, "duplicate RPC")
                    timings[method] = reply[2]
                if method in ("mask_preview", "render_view"):
                    signature[method] = sha256(reply[1]).digest()
                if method == "export_frame":
                    report = rpc(h, "memory_report")[0]
                    pressure = report["pressure"]
                    check(not pressure["critical_pending"] and not pressure["critical_events"], "pressure")
                    extra["heapPeak"] = report["peak_vram_bytes"] / c.tm.MiB
                    check((reply[0]["width"], reply[0]["height"]) == (4000, 3000), "dimensions")
                return reply

            def write(*params):
                result = export(*params)
                signature["rgbIcc"] = result[0]
                return result

            def peak(start):
                return max(r[1] for r in obs.rows if r[0] >= start)

            again = folder / "second"
            again.mkdir()

            @contextmanager
            def same(*params):
                yield h, SimpleNamespace(peak=peak, settled=settled), again

            t = c.clock()
            with (patch.object(h, "rpc", call), patch.object(c, "process", same),
                  patch.object(c, "export", write)):
                second, = c.single(args[:5], image, "A", False, True, guard.floor)
            check(h.sid is None and h.proc.poll() is None, "session")
            check(len(sessions) == 2 and sessions[0] != sessions[1] and h.proc.pid == origin, "sessions")
            extra.update(distinctSessions=True, windows=windows, row=second, rpcMs=timings, signature=signature,
                         seconds=c.clock()-t)
            row.update(opens=2, rounds=[1, 2])
        row.pop("rounds")

    with (patch.object(host, "rpc", note), patch.object(c, "process", two), patch.object(host, "segment_times", observe_times),
          patch.dict(L.COUNTS, dict(opens=2, directmlInferences=2))):
        yield


def validate_checks(extra):
    L.prechecks(extra["checks"], 4096)
    levels = [p[1] for p in extra["checks"]]
    free, busy, temp, ac, disk, clear, cpu = extra["final"]
    number(free, 4096, 8192, True)
    number(busy, 0, 29, True)
    number(temp, 1, 84, True)
    number(cpu, 0, 40)
    check(ac is disk is clear is True and cpu < 40, "final")
    levels.append(min(free, levels[-1]))
    check(max(levels)-min(levels) <= 256, "second jitter")


def validate(extra, record):
    check(set(extra) == {"windows","checks","final","ready","marks","distinctSessions","row","rpcMs","heapPeak","seconds","aiMs"},
          "second schema")
    row = record["entry"]["sample"]["row"]
    validate_checks(extra)
    check(extra["distinctSessions"] is True and len(extra["marks"]) == 8, "second session")
    first, maximum, low = extra["ready"]
    number(first, .001, 1000)
    number(maximum, .001, row["peak"])
    number(low, row["free"], row["preflightFree"], True)
    elapsed = seen = 0
    for i, ((end, count), (n, span)) in enumerate(zip(extra["marks"], extra["windows"])):
        number(end, elapsed + (1.45 if i else 2), extra["seconds"])
        number(count, seen+n, record["diagnostic"]["segments"]["tail"]["samples"], True)
        elapsed, seen = end, count
    number(extra["seconds"], .001, row["elapsedSec"])
    number(extra["heapPeak"], .001, row["peak"]+512)
    check(len(extra["windows"]) == 8 and len(extra["aiMs"]) == 3, "second windows")
    for n, width in extra["windows"]:
        number(n, 5, row["samples"], True)
        number(width, 550, 1000)
    check(set(extra["rpcMs"]) == set(row["rpcMs"]), "second times")
    for value in [*extra["aiMs"], *extra["rpcMs"].values()]:
        number(value, 0, extra["seconds"]*1000)
    check(min(extra["rpcMs"].values()) > 0, "positive duration")
    check(sum(extra["rpcMs"].values()) <= extra["seconds"]*1000+1, "second elapsed")
    second = extra["row"]
    check(set(second) == L.LOCAL | {"opens"} and second["opens"] == 1, "second")
    for key in L.LOCAL:
        number(second[key], .001, row["peak"])
    for k in ("mask","render","export"):
        check(second[k] <= second["inferPeak" if k=="mask" else k+"Peak"], "second peak")
