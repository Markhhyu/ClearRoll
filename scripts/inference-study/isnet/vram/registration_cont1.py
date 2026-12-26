"""One hello with the original pre-open observation. No image or render."""
from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch

from capture08 import CheckedQuery, checked_close, require
from host_cont1 import Owner


class Finished(Exception):
    """Stop the measurement wrapper after the clean hello-only context exits."""


def run(context, guard, basic, native, timing, *, variant="D"):
    require(variant in ("D", "T") and context[0].name == variant, "scope")
    import capture07
    from replay_host_cont1 import chronology

    pc = capture07.pc
    tm, host = pc.tm, pc.m.host
    build, work, ort, monitor = context
    clock = time.perf_counter
    owner = Owner(basic, tm.exclusive, build/"engine/host/clearroll-host.exe")
    query = monitor.query
    require(not query.error and not query.prime_error and not query.errors
            and tuple(query.counters) == tuple(tm.GPU) == ("local", "shared"), "initialization")
    marks = {}
    polls = []
    original = host.Host.rpc
    readings = tm.readings
    samples = []

    def spawn(*args, **kwargs):
        marks["create"] = clock()
        child = subprocess.Popen(*args, **kwargs)
        marks["created"] = clock()
        return child

    def rpc(h, name, **kwargs):
        require(name in ("hello", "shutdown"), "scope")
        marks[name] = clock()
        result = original(h, name, **kwargs)
        marks[name+"End"] = clock()
        return result

    def exclusive(*args):
        if args and not owner.count:
            marks["check"] = clock()
            owner.guard(*args)
            marks["checked"] = clock()
        else:
            owner.guard(*args)

    def stamp():
        t = clock()
        if samples and threading.current_thread() is samples[0].thread:
            marks.setdefault("loop", t)
        elif threading.current_thread() is threading.main_thread() and "helloEnd" in marks:
            marks.setdefault("registered", t)
        return t

    def poll(q, ids):
        data = readings(q, ids)
        polls.append((clock(), any(s.get("local", 0) > 0 for s in data[ids[0]].values())))
        return data

    def single(ctx, photo, order, raw, full, floor):
        require(photo is None and order == "A" and not raw and full and floor == 4096, "scope")
        with tempfile.TemporaryDirectory(dir=work) as folder:
            env = tm.env(Path(folder))
            guard.admit(floor)
            with patch.object(tm, "env", return_value=env):
                h = host.Host(build, Path(folder), ort, pc.m.trial.MODEL, guard.stop)
            marks.update(start=h.start, constructed=clock())
            owner.child = h.proc
            with h:
                marks["init"] = clock()
                obs = pc.c.Observation(monitor, guard, h)
                samples.append(obs)
                marks["thread"] = clock()
                with obs:
                    answer = h.rpc("hello")[0]  # Includes the original 2 s registration gate.
                    guard.registration_low = guard.low
                    backend = answer["backend"]
                    require(backend["available"] and backend["api"] == "vulkan"
                            and backend["render_core"] == "native-vulkan"
                            and Path(answer["resources_dir"]).resolve() == h.resources.resolve()
                            and "mask_preview" in answer["methods"], "backend")
            marks["exit"] = clock()
            require(h.proc.returncode == 0 and not h.watch.is_alive() and not h.reader.is_alive(),
                    "shutdown")
            guard.free()
        raise Finished()

    api = SimpleNamespace(Popen=spawn, PIPE=subprocess.PIPE, CREATE_NO_WINDOW=subprocess.CREATE_NO_WINDOW,
                          TimeoutExpired=subprocess.TimeoutExpired)
    try:
        with (checked_close(tm.launch.k), patch.object(host, "subprocess", api),
              patch.object(host.Host, "rpc", rpc), patch.object(tm, "readings", poll),
              patch.object(tm, "exclusive", exclusive), patch.object(pc.c, "single", single),
              patch.object(pc.c, "clock", stamp), patch.object(monitor, "query", CheckedQuery(query))):
            native()
            try:
                dims = (2400, 1668) if variant == "D" else (4000, 3000)
                capture07.one(context, guard, None, dims, variant)
            except Finished:
                native()
                owner.guard()
            else:
                raise RuntimeError("scope")
    finally:
        if "start" in marks:
            ms = lambda t: (t-marks["start"])*1000
            timing.update(marks={key: ms(value) for key, value in marks.items()},
                          polls=[[ms(t), valid] for t, valid in polls], calls=owner.count,
                          points=[ms(row[0]) for row in samples[0].rows] if samples else [])
    require(len(polls)+2 <= owner.count <= 2*len(polls)+1, "coverage")
    require(guard.diagnostic["gapMs"] <= 250 and guard.low >= 1536, "sampling")
    chronology(timing, guard.registration, guard.diagnostic["gapMs"])
