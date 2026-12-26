"""Owner-only, no images or Run. Original loader identity and sample protection."""
from contextlib import ExitStack
import subprocess
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from ladder import check, number, read

ORDER = "FMMFMFFM"
NS = 10**9


def continuity(start, times, now, required):
    previous = start
    for current in times:
        check(previous < current <= previous+1, "registration" if previous == start else "gap")
        previous = current
    check((times or not required) and previous <= now <= previous+1,
          "gap" if times else "registration")


def durations(stamps, size, key=None):
    check(len(stamps) == 2*size and stamps[:2] == [0, 0], "timing")
    wall, thread = stamps[::2], stamps[1::2]
    for a, b in zip(wall, thread, strict=True):
        number(a, 0, 100*NS, True)
        number(b, 0, a+32_000_000, True)
        check(b % 100 == 0, "ticks")
    check(wall == sorted(wall) and thread == sorted(thread), "order")
    if key is not None:
        check(all(a < b or (key == "F" and i == 2)
                  for i, (a, b) in enumerate(zip(wall, wall[1:]))), "empty operation")
    return [[b-a for a, b in zip(t, t[1:])] for t in (wall, thread)]


def events(data, role, pid, create):
    number(pid, 1, 2**32-1, True)
    check(role in ("F", "M") and type(data) is list and len(data) == 2, "events")
    names = ["model_loading_uri" if role == "F" else "model_loading_array",
             "session_initialization"]
    values = []
    for name, event in zip(names, data, strict=True):
        check(event["cat"] == "Session" and event["ph"] == "X" and event["name"] == name
              and type(event["pid"]) is int and event["pid"] == pid, "profile")
        values.append([event["ts"], event["dur"]])
    validate_profile(values, create)
    return values


def validate_profile(values, create):
    check(len(values) == 2, "events")
    end = 0
    for start, length in values:
        number(start, end, create//1000, True)
        number(length, 1, create//1000, True)
        end = start + length
        check(1000*end <= create+2000, "profile clock")


def run(exe, work, ort, model, basic, native, guard, monitor, result):
    import host_cont1 as owner
    import ladder_capture as cap
    import capture_vk10
    import reliable11
    c, tm = cap.c, cap.tm
    token = owner.Owner(basic, tm.exclusive, exe)
    q = monitor.query
    check(not q.error and not q.prime_error and not q.errors
          and tuple(q.counters) == tuple(tm.GPU) == ("local", "shared"), "init")
    for index in range(8):
        (work/str(index)).mkdir()
    args = [exe, ort/"onnxruntime.dll", model]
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
            durations(values, count, key)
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
            result["startup"] = line("L", 5)
            tm.check_modules(proc, ort, True)
            time.sleep(6)
            result["first"] = 1000*(obs.rows[0][0]-h.start) if obs.rows else None
            check(obs.rows and 0 < result["first"] <= 1000, "registration")
            result["before"] = capture_vk10.gate(obs.rows.copy(), c.clock(), guard, obs)
            result["arms"] = []
            for i, role in enumerate(ORDER):
                send(b"G")
                check(proc.stdout.readline(32).strip() == b"RELEASE", "create")
                tm.check_modules(proc, ort, True)
                send(b"R")
                clocks = line(role, 8)
                create = clocks[8]-clocks[6]
                file, = (work/str(i)).iterdir()
                check(file.is_file() and not file.is_symlink() and file.name.startswith("ort_")
                      and file.suffix == ".json" and file.stat().st_size < 1 << 20, "profile file")
                stamps = events(read(file), role, proc.pid, create)
                result["arms"].append(dict(role=role, clocks=clocks, events=stamps))
            time.sleep(1.45)
            result["after"] = capture_vk10.gate(obs.rows.copy(), c.clock(), guard, obs)
            send(b"X")
            stop()
            check(proc.wait(timeout=10) == 0 and not proc.stdout.read(1), "exit")
        check(stderr.tell() == 0, "child")
        token.guard()
        native()
        guard.free()
        sample = result["sample"] = obs.summary()
        ticks = len(obs.device_rows)-1
        result["coverage"] = [ticks, token.count, 18]
        check(ticks + 2 <= token.count-18 <= 2*ticks+1 and ticks >= sample["samples"]
              and sample["elapsedSec"] <= 100, "coverage")
