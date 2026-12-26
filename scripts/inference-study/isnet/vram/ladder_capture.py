"""Single-owner Windows measurements. No input discovery, CLI or identifying output."""

import ctypes as ct
import os
import struct
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from PIL import ImageDraw

import admission
import full_export as f

c, require = f.c, f.require
m, tm = c.m, c.tm


@contextmanager
def exclusive():
    """Enter both cooperating studies' mutexes, never wait on another owner."""
    k = tm.launch.k
    k.CreateMutexW.restype = ct.c_void_p
    held = []
    try:
        for label in ("Imaging-Next", "Inference-Study"):
            ct.set_last_error(0)
            handle = k.CreateMutexW(None, True, "Local\\ClearRoll-" + label + "-GPU")
            error = ct.get_last_error()
            if handle and error:
                k.CloseHandle(ct.c_void_p(handle))
            require(handle and not error, "mutex")
            held.append(ct.c_void_p(handle))
        tm.exclusive()
        yield
    finally:
        for handle in reversed(held):
            k.ReleaseMutex(handle)
            k.CloseHandle(handle)


def fixture(work, dims, bayer=False):
    """An ellipse on blue, no metadata from an external image."""
    w, h = dims
    path = work / ("input.dng" if bayer else "input.png")
    require(not path.exists(), "output")
    if not bayer:
        image = m.Image.new("RGB", dims, (30, 128, 198))
        ImageDraw.Draw(image).ellipse((w // 4, h // 8, 3 * w // 4, 7 * h // 8), fill=(232, 172, 78))
        image.save(path)
        return path

    # Reuse the smoke fixture's Bayer IFD, streaming a new single strip by row.
    with patch.object(sys, "path", sys.path.copy()):
        sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "engine/tests"))
        from host_smoke import write_dng_without_preview
    write_dng_without_preview(path, 8, 8)
    header = bytearray(path.read_bytes()[:-128])
    for pos in range(10, 10 + struct.unpack_from("<H", header, 8)[0] * 12, 12):
        tag, kind, count, offset = struct.unpack_from("<HHII", header, pos)
        if tag in (256, 257, 278, 279):
            require((kind, count) == (4, 1), "ifd")
            struct.pack_into("<I", header, pos + 8, {256: w, 257: h, 278: h, 279: 2*w*h}[tag])
        if tag == 50720:
            struct.pack_into("<II", header, offset, w, h)
        if tag == 273:
            require(offset == len(header), "ifd")
    x = m.np.arange(w)
    radius = ((x - w / 2) / (w / 4)) ** 2
    with path.open("wb") as stream:
        stream.write(header)
        for y in range(h):
            channel = (x & 1) + (y & 1)
            inside = radius + ((y - h / 2) / (3 * h / 8)) ** 2 <= 1
            row = m.np.where(inside, m.np.choose(channel, [49000, 26000, 8000]),
                             m.np.choose(channel, [4000, 15000, 33000]))
            stream.write(row.astype("<u2").tobytes())
    return path


class Guard(c.Guard):
    def __init__(self, device, stop, adapter, floor, reserve):
        super().__init__(device, stop)
        self.adapter, self.floor, self.reserve = adapter, floor, reserve
        self.jitter = 256
        self.points = []
        self.start = c.clock()

    def check(self):
        point = admission.observe(self.device, self.stop, tm)()
        self.points.append([round(1000 * (c.clock() - self.start)), *point])
        free, gpu, temp, ac, disk, clear, cpu = point
        self.pre = free
        require(free >= self.floor, "preflight-free")
        require(0 <= gpu < 30 and 0 < temp < 85 and ac and disk and clear and 0 <= cpu < 40, "load")
        require(c.clock() < self.deadline, "deadline")

    def stable(self):
        for i in range(3):
            if i:
                for _ in range(20):
                    time.sleep(0.25)
                    tm.exclusive()
                    require(not self.stop.exists(), "stop")
                    value = self.device.free()
                    require(value >= self.floor, "interim-free")
            self.check()
        require(all(5000 <= b[0]-a[0] <= 7000 for a, b in zip(self.points, self.points[1:])), "cadence")

    def admit(self, floor):
        require(floor == self.floor and len(self.points) == 3, "admission")
        self.check()
        require(0 < self.points[3][0] - self.points[2][0] <= 7000, "cadence")
        previous = self.pre
        super().admit(floor)
        self.pre = self.low = min(previous, self.pre)
        levels = [p[1] for p in self.points] + [self.pre]
        require(max(levels) - min(levels) <= self.jitter, "jitter")

    def free(self):
        value = super().free()
        require(value >= self.reserve, "ladder-reserve")
        return value


class Samples(f.Observation):
    def free(self):
        tm.exclusive(self.h.proc.pid)
        value = super().free()
        if self.rows:
            require(c.clock() - self.rows[-1][0] <= 1, "sampling")
        return value

    def summary(self):
        row = super().summary()
        require(row["peak"] <= 6144 and row["working"] <= 6144, "process-budget")
        return row


def one(build, work, ort, monitor, guard, image, dims, raw):
    """Reuse capture2.single's real DML, Vulkan, unload, TIFF and exit checks."""
    rpc = m.host.Host.rpc
    timings = {}
    metrics = {}

    def traced(host, method, **kwargs):
        reply = rpc(host, method, **kwargs)
        result, _, elapsed = reply
        if method in ("open", "mask_preview", "render_view", "export_frame"):
            require(method not in timings and elapsed > 0, "count")
            timings[method] = elapsed
        if method == "open":
            require((result["width"], result["height"]) == dims, "target")
        if method == "export_frame":
            report = rpc(host, "memory_report")[0]
            pressure = report["pressure"]
            require(not pressure["critical_pending"] and not pressure["critical_events"], "pressure")
            metrics["heapPeak"] = report["peak_vram_bytes"] / tm.MiB
            metrics["printMs"] = result["timings_ms"]["print"]
            metrics["encodeMs"] = result["timings_ms"]["encode_write"]
            with m.Image.open(kwargs["path"]) as tiff:
                require(tiff.size == dims and tiff.mode == "RGB"
                        and any(low < high for low, high in tiff.getextrema()), "export")
        return reply

    require(m.KEEP not in os.environ, "parent-env")
    guard.stable()
    with (patch.object(c, "Observation", Samples),
          patch.object(m, "current_ws", f.checked_working_set),
          patch.object(m.host.Host, "rpc", traced)):
        rows = c.single((build, work, ort, monitor, guard), image, "A", raw, True, guard.floor)
    require(len(timings) == 4 and len(rows) == 1, "count")
    tm.exclusive()
    row = rows[0]
    require(abs(row["peak"] - (row["preflightFree"] - row["free"])) <= 512
            and metrics["heapPeak"] <= row["peak"] + 512, "pid-counter")
    kind = "native" if guard.reserve == 1024 else ("dng" if raw else "png")
    return dict(rows[0], **metrics, rpcMs=timings, checks=guard.points, floor=guard.floor,
                dims=list(dims), printCached=False, verified=True, kind=kind,
                pidDedicatedSuspect=False, jitter=guard.jitter)
