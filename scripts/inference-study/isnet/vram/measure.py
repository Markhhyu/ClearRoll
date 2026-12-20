"""Windows single-open ISNet memory study. The CLI generates synthetic inputs only."""

import argparse
import ctypes as c
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from statistics import median

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lifecycle"))
from capture import KEEP, SUBJECT, current_ws, host, require, stages, status, tm, trial

clock = time.perf_counter
ORDERS = ("ABR", "BRA", "RAB", "RBA", "ARB", "BAR")


class Device:
    """NVML free memory is a machine-wide guard, never a per-session measurement."""

    def __init__(self):
        self.dll = c.WinDLL(str(Path(os.environ["SystemRoot"]) / "System32/nvml.dll"))
        count = c.c_uint()
        self.handle = c.c_void_p()
        require(self.dll.nvmlInit_v2() == 0, "nvml-init")
        require(self.dll.nvmlDeviceGetCount_v2(c.byref(count)) == 0 and count.value == 1, "device-count")
        require(self.dll.nvmlDeviceGetHandleByIndex_v2(0, c.byref(self.handle)) == 0, "nvml-index")

    def free(self):
        mem = (c.c_uint64 * 3)()
        require(self.dll.nvmlDeviceGetMemoryInfo(self.handle, c.byref(mem)) == 0, "nvml-memory")
        return mem[1] // tm.MiB

    def close(self):
        self.dll.nvmlShutdown()


class Samples:
    def __init__(self, mon, device, h, background):
        self.mon, self.device, self.h = mon, device, h
        self.background = background
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)
        self.rows, self.adapters = [], set()
        self.min_free = device.free()
        self.failure = None

    def sample(self):
        try:
            last_check = 0
            pid = self.h.proc.pid
            while not self.done.wait(0.08):
                if self.h.proc.poll() is not None:
                    break
                if clock() - last_check > 0.5:
                    tm.exclusive(pid, *self.background)
                    last_check = clock()
                self.min_free = min(self.min_free, self.device.free())
                require(self.min_free >= 1024, "free-memory")
                values = tm.readings(self.mon.query, [pid])[pid]
                for adapter, stat in values.items():
                    if stat.get("local", 0) > 0:
                        self.adapters.add(adapter)
                        require(len(self.adapters) == 1 and stat["local"] <= 6144, "local-budget")
                        require(0 <= stat["shared"] <= 2048, "shared-budget")
                        self.rows.append((clock(), stat["local"], stat["shared"], current_ws(self.h.proc)))
        except Exception as error:  # noqa: BLE001 - any lost counter invalidates the entire run
            self.failure = error
            if self.h.proc.poll() is None:
                self.h.proc.kill()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        self.thread.join(4)
        require(not self.thread.is_alive(), "sampler")
        if self.failure:
            raise self.failure

    def settled(self):
        time.sleep(1.45)
        now = clock()
        rows = [r for r in self.rows if now - 1 <= r[0] <= now]
        require(len(rows) >= 5 and rows[-1][0] - rows[0][0] >= 0.55, "short-window")
        return round(median(r[1] for r in rows), 2)

    def peak(self, start):
        return round(max(r[1] for r in self.rows if r[0] >= start), 2)


def segment(h):
    args = {"session": h.sid, "width": 256, "height": 256, "no_film": True, "adjustments": SUBJECT}
    result, mask, _ = h.rpc("mask_preview", **args)
    ai = result["subject_ai"]
    require(ai["source"] == "ai" and ai["model"] == "isnet" and ai["provider"] == "DirectML", "model")
    require(ai["inferred"] is True and ai["cache"] == "none" and not ai["cpu_fallback"], "execution")
    require(len(mask) == 65536 and min(mask) < max(mask), "mask")
    return hashlib.sha256(mask).digest()


def release(h, expected):
    reply = h.rpc("ai_unload", task="subject-segmentation")[0]
    require(reply["unloaded"] == int(expected) and not status(h)[1], "unload")


def one(build, scratch, ort, photo, arm, monitor, device, stop, background, raw=False, full=False):
    require(arm in ("A", "B", "R", "I") and KEEP not in os.environ, "arm")
    tm.exclusive(*background)
    require(device.free() >= (5100 if full else 2304), "preflight-free")
    require(not stop.exists(), "stop")
    from unittest.mock import patch

    env = tm.env(scratch)
    if arm != "A":
        env[KEEP] = "1"
    with patch.object(tm, "env", return_value=env):
        h = host.Host(build, scratch, ort, trial.MODEL, stop)
    obs = Samples(monitor, device, h, background)
    row = {"arm": arm}
    with h, obs:
        if arm == "I":
            h.rpc("configure_ai_runtime", idle_timeout_secs=120)
        h.open(photo)
        initial = h.rpc("ai_runtime_status")[0]
        task = initial["tasks"].get("subject-segmentation")
        require(h.raw == raw and (task is None or task["loaded"] is False), "open")
        require(initial["idle_timeout_secs"] == (120 if arm == "I" else 90), "ttl")
        row["open"] = obs.settled()
        t0 = clock()
        mask = segment(h)
        end = clock()
        tm.check_modules(h.proc, ort, True)
        require(status(h)[1] == (arm != "A"), "initial-state")
        row["mask"] = obs.settled()
        row["inferPeak"] = obs.peak(t0)
        if arm == "I":
            # No RPCs while idle. The session can be evicted earlier under pressure.
            while b"idle AI unload:" not in h.log and clock() - end < 130:
                require(h.proc.poll() is None, "idle-host")
                time.sleep(0.1)
            require(b"idle AI unload:" in h.log and not status(h)[1], "idle")
            row["idleSeconds"] = round(clock() - end, 2)
        elif arm == "R":
            release(h, True)
        row["beforeView"] = obs.settled()
        require(status(h)[1] == (arm == "B"), "before-view")
        t1 = clock()
        # Keep the rendering recipe independent of segmentation so there is no second Run.
        result, pixels, _ = h.rpc(
            "render_view",
            session=h.sid,
            tier="preview",
            generation=1,
            long_edge=1200,
            format="rgba16",
            display="srgb",
        )
        im = result["image"]
        require(result["generation"] == 1 and im["format"] == "rgba16", "preview")
        require(
            max(im["width"], im["height"]) == 1200 and len(pixels) == im["width"] * im["height"] * 8,
            "dimensions",
        )
        output = [mask, hashlib.sha256(pixels).digest()]
        if full:
            from render import export, params

            probe = h.rpc("probe", path=str(photo))[0]
            dims = probe["width"], probe["height"]
            saved = export(h, scratch / "result.tif", dims, photo, params(h, -0.125))
            output.append(saved[0])
        row["render"] = obs.settled()
        row["renderPeak"] = obs.peak(t1)
        require(status(h)[1] == (arm == "B"), "after-view")
        release(h, arm == "B")
        row["released"] = obs.settled()
        h.rpc("close", session=h.sid)
        h.sid = None
        row["closed"] = obs.settled()
    stages(h, 1)
    require(h.proc.returncode == 0 and len(obs.adapters) == 1, "shutdown")
    row.update(
        peak=obs.peak(0),
        free=obs.min_free,
        shared=round(max(r[2] for r in obs.rows), 2),
        working=round(max(r[3] for r in obs.rows), 2),
        samples=len(obs.rows),
        gapMs=round(max(b[0] - a[0] for a, b in zip(obs.rows, obs.rows[1:])) * 1000, 2),
    )
    return row, output, obs.adapters


def synthetic(folder):
    y, x = np.indices((1080, 1620))
    image = np.empty((*x.shape, 3), dtype=np.uint8)
    image[:] = (30, 128, 198)
    image[(x - 765) ** 2 + (y - 490) ** 2 < 330**2] = (232, 172, 78)
    photo = folder / "fixture.png"
    Image.fromarray(image).save(photo)
    return photo


def group(build, work, ort, photo, order, monitor, device, stop, background=(), **options):
    reference = None
    rows = []
    for arm in order:
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            row, pixels, adapters = one(
                build, Path(tmp), ort, photo, arm, monitor, device, stop, background, **options
            )
            if reference is None:
                reference = pixels, adapters
            require(reference == (pixels, adapters), "pair")
            rows.append(row)
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("build", type=Path)
    ap.add_argument("ort", type=Path)
    ap.add_argument("work", type=Path)
    args = ap.parse_args()
    trial.pins(args.ort)
    args.work.mkdir(exist_ok=False)
    monitor, device = tm.Monitor(), Device()
    try:
        with tempfile.TemporaryDirectory(dir=args.work) as tmp:
            photo = synthetic(Path(tmp).resolve())
            rows = group(
                args.build.resolve(),
                args.work.resolve(),
                args.ort.resolve(),
                photo,
                "ABR",
                monitor,
                device,
                args.work / "STOP",
            )
            print(json.dumps(rows))
    finally:
        monitor.close()
        device.close()
