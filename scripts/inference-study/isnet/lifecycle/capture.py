"""Local Windows collector. Inputs, coverage and RPC frames stay in memory or private scratch."""
from contextlib import contextmanager, nullcontext
import hashlib
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dml"))
import host
import telemetry as tm
import trial

clock = time.perf_counter
KEEP = "CLEARROLL_AI_KEEP_SEGMENTER"
TIMES = re.compile(rb"subject provider=(\w+) prepare_ms=([\d.]+) inference_ms=([\d.]+) release_ms=([\d.]+)")
ORDERS = ("AB", "BA", "BA", "AB")
SUBJECT = dict(localAdjustments=[dict(kind="subject", invert=False, feather=.35, exposure=1.)])


def require(condition, code):
    if not condition:
        raise RuntimeError(code)


def ms(start):
    return (clock() - start) * 1000


def generated(folder):
    photos = []
    for i in (0, 1):
        a = np.fromfile(folder / f"{i}.f32", dtype="<f4").reshape(1024, 1024, 3)
        require(np.isfinite(a).all() and 0 <= a.min() < a.max() <= 1, "scene")
        photos.append(np.uint8(255 * a ** (1 / 2.2)))
    return [np.rot90(photos[i % 2], i // 2) for i in range(8)]


def sheet(work, photos):
    """Single open. Eight separate native crop requests. No private file metadata."""
    require(len(photos) == 8, "count")
    canvas = np.zeros((2048, 4096, 3), dtype=np.uint8)
    crops = []
    for i, a in enumerate(photos):
        h, w, c = a.shape
        require(a.dtype == np.uint8 and c == 3 and 0 < min(h, w) <= max(h, w) <= 1024, "shape")
        x, y = i % 4 * 1024, i // 4 * 1024
        canvas[y:y+h, x:x+w] = a
        crops.append(dict(crop=dict(x=x/4096, y=y/2048, width=w/4096, height=h/2048)))
    path = work / "board.png"
    with path.open("xb") as out:
        Image.fromarray(canvas).save(out, format="PNG", compress_level=1)
    return path, crops


def status(h):
    ai = h.rpc("ai_runtime_status")[0]
    task = ai["tasks"]["subject-segmentation"]
    return ai["idle_timeout_secs"], task["loaded"], task["provider"]


def coverage(h, geometry=None, **extra):
    reply, mask, latency = h.rpc("mask_preview", session=h.sid, width=256, height=256,
                                 geometry=geometry or {}, no_film=True,
                                 adjustments=SUBJECT, **extra)
    require(reply["width"] == reply["height"] == 256 and len(mask) == 65536
            and min(mask) < max(mask), "coverage")
    return hashlib.sha256(mask).digest(), latency


def stages(h, count, ep=b"DirectML"):
    rows = TIMES.findall(h.log)
    require(len(rows) == count and all(row[0] == ep for row in rows)
            and not any(token in h.log for token in (
                b"prediction cache hit", b"retrying on CPU", b"falling back",
                b"VK_ERROR_DEVICE_LOST", b"DXGI_ERROR_DEVICE_REMOVED")), "provider")
    return [[float(t) for t in row[1:]] for row in rows]


def busy_pct(last, sample, own=True):
    dt = sample[1] - last[1]
    require(dt > 0, "system-clock")
    return max(0, 100 * (dt - sample[2] + last[2] - (sample[3] - last[3] if own else 0)) / dt)


def current_ws(proc):
    import ctypes as c
    memory = (c.c_uint64 * 10)()
    tm.launch.checked(c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(proc._handle), memory, c.sizeof(memory)))
    return memory[2] / tm.MiB


class Observer:
    """Keep in-load and external PDH queries disjoint. Never poll the host via RPC."""
    def __init__(self, monitor, stop):
        self.monitor, self.stop = monitor, stop
        self.samples, self.load, self.gpu = [], [], []
        self.end = clock() + 3600
        self.devices = set()
        self.failed = None

    def guard(self, *allowed):
        require(clock() < self.end and not self.stop.exists(), "deadline")
        tm.exclusive(*allowed)

    def observe(self, h, done, gpu):
        cpu = time.thread_time()
        try:
            self.monitor.perf.collect()
            prev = tm.launch.sample(h.proc)
            while not done.wait(.11 if gpu else .25):
                if h.proc.poll() is not None:
                    break
                row = tm.launch.sample(h.proc)
                require(row[-1] == 1 and row[4] <= 6144 * tm.MiB, "power-memory")
                if gpu:
                    values = tm.readings(self.monitor.query, [h.proc.pid])[h.proc.pid]
                    for device, stat in values.items():
                        if stat.get("local", 0) > 0:
                            self.devices.add(device)
                            self.gpu.append((clock(), stat["local"], stat.get("shared"),
                                             row[4]/tm.MiB, current_ws(h.proc)))
                            require(stat["local"] <= 6144, "gpu-budget")
                if row[0] - prev[0] >= .49:
                    self.guard(h.proc.pid)
                    self.load.append(busy_pct(prev, row))
                    require(len(self.load) < 10 or sum(self.load[-10:]) < 400, "external-load")
                    prev = row
                    value = self.monitor.perf.collect()["percentPerformance"]
                    self.samples.append([ms(h.start), value])
        except Exception as exc:
            self.failed = exc
            if h.proc.poll() is None:
                h.proc.kill()
        finally:
            self.cpu = (time.thread_time() - cpu) * 1000

    @contextmanager
    def watch(self, h, gpu=False):
        self.samples, self.gpu, self.load = [], [], []
        self.failed = None
        done = threading.Event()
        t = threading.Thread(target=self.observe, args=(h, done, gpu), daemon=True)
        t.start()
        try:
            yield
        finally:
            done.set()
            t.join(3)
            require(not t.is_alive(), "observer")
            if self.failed:
                raise self.failed

    def bracket(self):
        self.guard()
        start = clock()
        self.monitor.perf.collect()
        samples = []
        from types import SimpleNamespace
        handle = SimpleNamespace(_handle=tm.launch.k.GetCurrentProcess())
        prev = tm.launch.sample(handle)
        busy = []
        for _ in range(6):
            time.sleep(.42)
            self.guard()
            value = self.monitor.perf.collect()["percentPerformance"]
            samples.append([ms(start), value])
            row = tm.launch.sample(handle)
            require(row[-1] == 1, "power")
            busy.append(busy_pct(prev, row, False))
            prev = row
        return dict(state=tm.group.classify(samples), elapsed=ms(start), samples=samples,
                    busy=sum(busy)/len(busy))


class Study:
    def __init__(self, work, build, ort, stop):
        trial.pins(ort)
        require(KEEP not in os.environ, "parent")
        self.work, self.build, self.ort, self.stop = work, build, ort, stop
        self.obs = Observer(tm.Monitor(), stop)
        self.device = None

    def close(self):
        self.obs.monitor.close()

    def start(self, scratch, arm, ep="auto"):
        self.obs.guard()
        require(arm in "AB" and len(arm) == 1 and KEEP not in os.environ, "environment")
        env = tm.env(scratch)
        require("CLEARROLL_RETOUCH_CACHE_DIR" not in env and KEEP not in env, "cache-env")
        if arm == "B":
            env[KEEP] = "1"
        # The upstream constructor generates a fresh child dictionary. Only replace
        # that factory during launch in this single-owner process, never os.environ.
        with patch.object(tm, "env", return_value=env):
            return host.Host(self.build, scratch, self.ort, trial.MODEL, self.stop, ep)

    def identity(self, h, dml=True):
        tm.check_modules(h.proc, self.ort, dml)
        if self.device is None:
            self.device = h.gpu
        require(h.gpu == self.device, "changed-device")

    def stock(self, path, crops, order, arm, observed=True, cache=False, ep="auto"):
        obs = self.obs
        with tempfile.TemporaryDirectory(dir=self.work) as scratch:
            h = self.start(Path(scratch), arm, ep)
            calls, outputs, loaded = [], [], []
            with h:
                with obs.watch(h) if observed else nullcontext():
                    opened = h.open(path)
                    startup = ms(h.start)
                    for i in order:
                        digest, t = coverage(h, crops[i])
                        calls.append(t)
                        outputs.append(digest)
                        ttl, live, provider = status(h)
                        require(ttl == 90 and live == (arm == "B" or ep == "cpu")
                                and (not live or provider == ("CPU" if ep == "cpu" else "DirectML")),
                                "retention")
                        loaded.append(live)
                    if cache:
                        again, cache_ms = coverage(h, crops[order[-1]])
                        require(again == outputs[-1], "cache-drift")
                    self.identity(h, ep != "cpu")
                    before_close = ms(h.start)
            outer = ms(h.start)
            final = tm.launch.sample(h.proc)
            require(final[-1] == 1 and final[4] <= 6144 * tm.MiB and outer <= 240000, "resources")
            times = stages(h, len(order), b"CPU" if ep == "cpu" else b"DirectML")
            require(len(set(outputs)) == len(order), "duplicate-output")
            result = dict(open=opened, startup=startup, calls=calls, phases=times,
                          loaded=sum(loaded), outer=outer, teardown=outer-before_close,
                          other=before_close-startup-sum(calls), peak=final[4]/tm.MiB,
                          cpu=final[3]/10000, cache=cache_ms if cache else None)
            if observed:
                result.update(samples=obs.samples, state=tm.group.classify(obs.samples),
                              obsCpu=obs.cpu, busy=max((sum(obs.load[j:j+10])/10
                                                       for j in range(len(obs.load)-9)), default=None))
            return result, outputs
