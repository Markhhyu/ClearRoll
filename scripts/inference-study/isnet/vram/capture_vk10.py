"""Owner-only isolated Windows child. No discovery, builds or experiment CLI."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch
import subprocess
import threading
import time

import component10 as model
import ladder as L
from ladder import check


def compare_stats(raw, mode, strip):
    check(raw["mode"] == mode and raw["result"] == "ok" and raw["fused_fma"] is True and
          raw["vendor_id"] == 0x10de and raw["active_mask"] == 7 and
          (raw["width"], raw["height"], raw["strip_rows"], raw["strip_count"]) ==
          (model.WIDTH, model.HEIGHT, strip, model.costs(strip)["strips"]), "backend")
    allocs = raw["allocs"]
    check(len(allocs) == raw["allocation_count"] and len(allocs) > 0, "allocations")
    records = [[a["requested_bytes"], a["allocation_bytes"], a["device_local"]] for a in allocs]
    return dict(local=raw["device_local_peak_bytes"], total=raw["device_memory_peak_bytes"],
                heaps=[h["heap_usage_bytes"] for h in raw["heaps"] if h["device_local"]],
                submitMs=raw["timing"]["elapsed_ms"], allocations=records)


def gate(rows, now, guard, obs):
    check(not obs.failure and not guard.stop.exists() and now < guard.deadline and
          obs.adapters == {guard.adapter} and guard.low >= 1536 and
          rows and 0 <= now - rows[-1][0] <= 1 and
          all(0 < b[0]-a[0] <= 1 for a,b in zip(rows, rows[1:])), "continuity")
    window = [p for p in rows if now-1 <= p[0] <= now]
    check(len(window) >= 5 and window[-1][0]-window[0][0] >= .55, "window")
    return [len(window), 1000*(window[-1][0]-window[0][0])]


def run_one(exe, case, folder, basic, native, guard, mode, strip, count):
    import host_cont1 as owner
    import ladder_capture as cap
    c, tm = cap.c, cap.tm
    monitor = tm.Monitor()
    try:
        q = monitor.query
        check(not q.error and not q.prime_error and not q.errors and
              tuple(q.counters) == tuple(tm.GPU) == ("local", "shared"), "initialization")
        check(exe.name == "probe.exe" and not exe.is_symlink(), "probe")
        output, stats = folder/"out.bin", folder/"stats.json"
        args = [exe, mode, "--input", case/"input.bin", "--output", output,
                "--spv-dir", exe.parent, "--stats", stats]
        token = owner.Owner(basic, tm.exclusive, exe)
        env = tm.env(folder)
        with ExitStack() as stack:
            stack.enter_context(owner.checked_close(tm.launch.k))
            stack.enter_context(patch.object(tm, "exclusive", token.guard))
            stack.enter_context(patch.object(monitor, "query", owner.CheckedQuery(q)))
            stack.enter_context(patch.object(c.m, "current_ws", cap.f.checked_working_set))
            native()
            guard.stable()
            guard.admit(4096)
            stderr = stack.enter_context((folder/"stderr").open("xb"))
            h = SimpleNamespace(start=c.clock())
            proc = token.child = h.proc = stack.enter_context(subprocess.Popen(
                args, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                env=env, creationflags=subprocess.CREATE_NO_WINDOW))
            def kill():
                if proc.poll() is None:
                    proc.kill()

            stack.callback(kill)
            limit = min(100, guard.deadline-c.clock())
            alarm = threading.Timer(limit, kill)
            alarm.start()
            def disarm():
                alarm.cancel()
                alarm.join(4)
                check(not alarm.is_alive(), "timer")

            stack.callback(disarm)
            count()
            with cap.Samples(monitor, guard, h) as obs:
                check(proc.stdout.readline().strip() == b"DIR10_READY", "load")
                time.sleep(6)

                first = 1000*(obs.rows[0][0]-h.start)
                check(0 < first <= 1000 and obs.adapters == {guard.adapter} and
                      guard.low >= 1536 and not obs.failure, "registration")
                token.verify(proc.pid)
                before = gate(obs.rows.copy(), c.clock(), guard, obs)
                start = c.clock()
                proc.stdin.write(b"G")
                proc.stdin.flush()
                check(proc.stdout.readline().strip() == b"DIR10_DRAINED", "drain")
                wall = 1000*(c.clock()-start)
                time.sleep(1.45)
                token.verify(proc.pid)
                after = gate(obs.rows.copy(), c.clock(), guard, obs)
                proc.stdin.write(b"X")
                proc.stdin.flush()
                check(proc.wait(timeout=10) == 0, "exit")
            check(stderr.tell() == 0, "child")
            token.guard()
            native()
            guard.free()
            sample = obs.summary()
            ticks = len(obs.device_rows)-1
            check(ticks + 2 <= token.count <= 2*ticks+1 and ticks >= sample["samples"], "coverage")
            result = compare_stats(L.read(stats), mode, strip)
            mismatch = model.compare((case/(mode+".bin")).read_bytes(),
                                     output.read_bytes(), mode, strip)
            result.update(mode=mode, rows=strip, checks=guard.points, first=first, sample=sample,
                          coverage=[ticks,token.count], windows=[before,after], wallMs=wall)
            return result, mismatch
    finally:
        monitor.close()
