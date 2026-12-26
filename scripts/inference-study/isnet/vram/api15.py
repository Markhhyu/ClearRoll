"""Owner-only no-image probe and strict synthetic Run with common admission."""
from contextlib import ExitStack
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from ladder import check, number, read

from api14 import continuity, durations, events

ORDER = "FENKKNEF"
NS = 10**9


def split(clocks, role, step):
    check(role in tuple(ORDER) and type(step) is int and 0 <= step < 3, "arm")
    wall, cpu = durations(clocks, 9)
    skip_env = step == 1 and role != "F"
    skip_device = role in ("F", "E") or (step == 1 and role == "K")
    for i in range(8):
        if (i == 0 and skip_env) or (i == 2 and skip_device):
            check(wall[i] == cpu[i] == 0, "reuse")
        else:
            check(wall[i] > 0, "empty interval")
    return wall, cpu


def run(exe, work, ort, model, basic, native, guard, monitor, result, role, reference=None):
    if reference is not None:
        import infer15
    import host_cont1 as owner
    import ladder_capture as cap
    import capture_vk10
    import reliable11
    c, tm = cap.c, cap.tm
    token = owner.Owner(basic, tm.exclusive, exe)
    q = monitor.query
    check(not q.error and not q.prime_error and not q.errors
          and tuple(q.counters) == tuple(tm.GPU) == ("local", "shared"), "init")
    order = ORDER if reference is None else infer15.ORDER
    check(role in tuple(order) and guard.floor == 4096 and guard.reserve == 1536, "plan")
    for index in range(3):
        (work/str(index)).mkdir()
    args = [exe, ort/"onnxruntime.dll", model, role, str(guard.adapter)]
    env = tm.env(work)
    with ExitStack() as stack:
        stack.enter_context(owner.checked_close(tm.launch.k))
        stack.enter_context(patch.object(tm, "exclusive", token.guard))
        stack.enter_context(patch.object(monitor, "query", owner.CheckedQuery(q)))
        stack.enter_context(patch.object(c.m, "current_ws", cap.f.checked_working_set))
        stack.enter_context(patch.object(cap.Samples, "__exit__", reliable11.sampler_exit))
        native()
        guard.stable()
        guard.admit(4096)
        stderr = stack.enter_context((work/"stderr").open("xb"))
        h = SimpleNamespace(start=c.clock())
        cpu = time.thread_time_ns()
        proc = token.child = h.proc = stack.enter_context(subprocess.Popen(
            args, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
            env=env, creationflags=subprocess.CREATE_NO_WINDOW))
        def kill():
            if proc.poll() is None:
                proc.kill()

        stack.callback(kill)
        result["spawn"] = [round(NS*(c.clock()-h.start)), time.thread_time_ns()-cpu]
        alarm = threading.Timer(min(guard.deadline, h.start+100)-c.clock(), kill)
        alarm.start()

        def disarm():
            alarm.cancel()
            alarm.join(4)
            check(not alarm.is_alive(), "timer")

        stack.callback(disarm)

        def line(key, count):
            parts = proc.stdout.readline(1024).split()
            check(parts and parts[0] == key.encode(), "protocol")
            values = list(map(int, parts[1:]))
            durations(values, count, key if key == "L" else None)
            return values

        with cap.Samples(monitor, guard, h) as obs:
            done = threading.Event()

            def prefix(required):
                times = [r[0] for r in obs.rows.copy()]
                continuity(h.start, times, c.clock(), required)
                check(not obs.adapters or obs.adapters == {guard.adapter}, "adapter")
                check(not obs.failure and not guard.stop.exists(), "sample")

            def watchdog():
                while not done.wait(.01):
                    try:
                        prefix(False)
                    except BaseException as failure:
                        result["halt"] = str(failure) if str(failure) in (
                            "registration", "gap", "adapter") else "sample"
                        kill()
                        return

            watch = threading.Thread(target=watchdog)
            watch.start()

            def stop():
                done.set()
                watch.join(4)
                check(not watch.is_alive(), "timer")

            stack.callback(stop)

            def send(signal):
                token.guard(proc.pid)
                check(tm.launch.sample(proc)[-1] == 1, "power")
                check(obs.thread.is_alive() and not obs.failure and guard.free() >= 1536, "sample")
                prefix(signal != b"L")
                check("halt" not in result, "halt")
                proc.stdin.write(signal)
                proc.stdin.flush()

            send(b"L")
            result["startup"] = line("L", 6)
            tm.check_modules(proc, ort, True)
            time.sleep(6)
            result["first"] = 1000*(obs.rows[0][0]-h.start) if obs.rows else None
            check(obs.rows and 0 < result["first"] <= 1000, "registration")
            def hold():
                from statistics import median
                rows = obs.rows.copy()
                stamp = c.clock()
                window = capture_vk10.gate(rows, stamp, guard, obs)
                return [*window, median(r[1] for r in rows if stamp-1 <= r[0] <= stamp)]

            result["before"] = hold()
            result["arms"] = []
            for i in range(3):
                send(b"G")
                check(proc.stdout.readline(32).strip() == b"RELEASE", "create")
                tm.check_modules(proc, ort, True)
                time.sleep(1.45)
                live = hold()
                send(b"R")
                if reference is not None:
                    clocks = line(role, 8)
                    stamps = infer15.collect(work, proc.pid, role, i, clocks, result["arms"], reference)
                else:
                    clocks = line(role, 9)
                    create = split(clocks, role, i)[0][4]
                    file, = (work/str(i)).iterdir()
                    check(file.is_file() and not file.is_symlink() and file.name.startswith("ort_")
                          and file.suffix == ".json" and file.stat().st_size < 1 << 20, "profile file")
                    stamps = events(read(file), "F", proc.pid, create)
                time.sleep(1.45)
                result["arms"].append(dict(role=role, step=i, clocks=clocks,
                                           events=stamps, live=live, after=hold()))
            send(b"X")
            stop()
            check(proc.wait(timeout=10) == 0 and not proc.stdout.read(1), "exit")
        check(stderr.tell() == 0, "child")
        token.guard()
        native()
        guard.free()
        sample = result["sample"] = obs.summary()
        ticks = len(obs.device_rows)-1
        result["coverage"] = [ticks, token.count, 8]
        check(ticks + 2 <= token.count-8 <= 2*ticks+1 and ticks >= sample["samples"]
              and sample["elapsedSec"] <= 100, "coverage")
