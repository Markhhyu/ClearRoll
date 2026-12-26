"""Synthetic single-open collector. No control changes in the timing arm."""
from contextlib import ExitStack, contextmanager
from threading import current_thread
from time import perf_counter_ns, thread_time_ns
from unittest.mock import patch

from ladder import check


@contextmanager
def timeline(detail, enabled):
    """Wrap only the sampler's own operations. Both sides retain original cycles."""
    import capture07 as m
    import host_cont1 as host

    summary, tm = m.meter.summarize, m.tm

    def record(rows, ticks, *rest):
        result = summary(rows, ticks, *rest)
        detail["cycles"] = [round(parts[0]*1e6) for _, _, parts in ticks]
        detail["missing"] = [i for i, (_, why, _) in enumerate(ticks) if why]
        if enabled:
            detail["ends"] = [round(t*1e9)-zero for t, _, _ in ticks]
        return result

    with ExitStack() as stack:
        stack.enter_context(patch.object(m.meter, "summarize", record))
        if enabled:
            owner = host.Owner.guard
            readings = tm.readings
            rpc = m.pc.m.host.Host.rpc
            source = m.pc.cap.Samples
            zero = perf_counter_ns()
            records = detail["ticks"] = []
            export = detail["export"] = []
            worker = None

            def stamp():
                return [perf_counter_ns()-zero, thread_time_ns()]

            def rpc_clock(h, method, **params):
                if method != "export_frame":
                    return rpc(h, method, **params)
                export.append(perf_counter_ns()-zero)
                value = rpc(h, method, **params)
                export.append(perf_counter_ns()-zero)
                return value

            def timed(fn, *args):
                if current_thread() is not worker:
                    return fn(*args)
                records[-1].append(stamp())
                result = fn(*args)
                records[-1].append(stamp())
                return result

            def census(self, *args):
                return timed(owner, self, *args)

            class Measured(source):
                def __init__(self, *args):
                    nonlocal worker
                    super().__init__(*args)
                    worker = self.thread
                    wait = self.done.wait

                    def sleeping(seconds):
                        start = stamp()
                        done = wait(seconds)
                        if not done:
                            records.append([start, stamp()])
                        return done

                    self.done.wait = sleeping
                    free = self.guard.free
                    self.guard.free = lambda: timed(free)

            stack.enter_context(patch.object(host.Owner, "guard", census))
            stack.enter_context(patch.object(tm, "readings", lambda *args: timed(readings, *args)))
            stack.enter_context(patch.object(m.pc.cap, "Samples", Measured))
            stack.enter_context(patch.object(m.pc.m.host.Host, "rpc", rpc_clock))
        yield


def one(context, guard, image, dims, tag, kind, basic, native, started, *, linear=None):
    import dir_ready
    import host_cont1

    dc = dir_ready.capture
    c = dc.pc.c
    mode = kind if kind in ("sync", "budget") else "default"
    traced = kind in ("probe", "sync", "budget")
    check((tag in "TO") == traced and (linear is not None) == (kind == "float"), "scope")
    original, rpc, export = dc.one, dc.pc.m.host.Host.rpc, c.export
    extra = {}

    def select(ctx, g, photo, size, name, execution, timing):
        check(name == tag and execution == "default", "variant")
        return original(ctx, g, photo, size, name, mode, traced)

    def with_float(h, path, size, photo, recipe):
        result = export(h, path, size, photo, recipe)
        check(not linear.exists() and size == dims, "FP32 target")
        # Separate uncached render. Use the original RPC so no TIFF metrics are replaced.
        actual = c.params(h, -.25)
        report, body, elapsed = rpc(h, "export_frame", session=h.sid, path=str(linear),
                                    params=actual, process_version=2, format="exr",
                                    color_space="sRGB", source_path=str(photo), long_edge=0)
        check(not body and report["print_cached"] is False and report["encoding"] == "linear"
              and "source" not in report["timings_ms"] and report["color_space"] == "sRGB"
              and report["bytes"] == linear.stat().st_size
              and (report["width"], report["height"]) == dims, "FP32 export")
        pressure = rpc(h, "memory_report")[0]["pressure"]
        check(not pressure["critical_pending"] and not pressure["critical_events"], "pressure")
        extra.update(exrMs=elapsed, linear=report["encoding"] == "linear", uncached=not report["print_cached"])
        return result

    with ExitStack() as stack:
        stack.enter_context(patch.object(dc, "one", select))
        if linear is not None:
            stack.enter_context(patch.object(c, "export", with_float))
        if kind == "diagnostic":
            stack.enter_context(timeline(extra, started.detailed))
        return (*host_cont1.one(context, guard, image, dims, tag, basic, native, started), extra)
