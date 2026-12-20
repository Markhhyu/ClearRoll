"""Windows VRAM2 probes. Only the synthetic CLI owns input selection here."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from statistics import mean
from unittest.mock import patch

import measure as m
from capture import busy_pct
from render import export, params

require, clock, tm = m.require, m.clock, m.tm


class Guard:
    """Also retains the failing sample when a process cannot be admitted or is killed."""

    def __init__(self, device, stop):
        self.device, self.stop = device, stop
        self.deadline = clock() + 900
        self.adapter = None
        self.pre = self.low = None

    def admit(self, floor):
        tm.exclusive()
        require(not self.stop.exists() and clock() < self.deadline, "stop")
        require(shutil.disk_usage(self.stop.parent).free > 6 << 30, "disk")
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=memory.free,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            timeout=10,
            text=True,
            stderr=subprocess.DEVNULL,
        )
        free, busy, temp = map(int, out.strip().split(","))
        self.pre = min(free, self.device.free())
        self.low = None
        require(self.pre >= floor, "preflight-free")
        require(0 <= busy < 30 and 0 < temp < 85, "gpu-load")
        self.low = self.pre

    def free(self):
        value = self.device.free()
        self.low = min(self.low, value)
        require(value >= 1024, "free-memory")
        require(clock() < self.deadline and not self.stop.exists(), "stop")
        return value


class Observation(m.Samples):
    def __init__(self, monitor, guard, h):
        self.guard = guard
        self.device_rows, self.cpu = [], []
        self.last = tm.launch.sample(h.proc)
        require(self.last[-1] == 1, "ac")
        super().__init__(monitor, self, h, ())

    def free(self):
        value = self.guard.free()
        self.device_rows.append((clock(), value))
        if clock() - self.last[0] >= 0.49:
            sample = tm.launch.sample(self.h.proc)
            require(sample[-1] == 1, "ac")
            self.cpu.append(busy_pct(self.last, sample))
            self.last = sample
            if len(self.cpu) >= 10:
                require(mean(self.cpu[-10:]) < 40, "external-load")
        return value

    def summary(self):
        require(len(self.adapters) == 1 and len(self.rows) >= 30 and len(self.cpu) >= 10, "sampling")
        (adapter,) = self.adapters
        require(self.guard.adapter in (None, adapter), "changed-device")
        self.guard.adapter = adapter
        gap = max(b[0] - a[0] for a, b in zip(self.rows, self.rows[1:]))
        elapsed = clock() - self.h.start
        require(0 < gap <= 1 and elapsed <= 240, "sampling")
        return {
            "preflightFree": self.guard.pre,
            "free": self.guard.low,
            "samples": len(self.rows),
            "peak": self.peak(0),
            "gapMs": round(gap * 1000, 3),
            "elapsedSec": round(elapsed, 3),
            "extCpuBusyPct": max(mean(self.cpu[i - 10 : i]) for i in range(10, len(self.cpu) + 1)),
            "shared": round(max(r[2] for r in self.rows), 2),
            "working": round(max(r[3] for r in self.rows), 2),
            "acPower": True,
            "adapters": 1,
        }


@contextmanager
def process(build, work, ort, monitor, guard, arm, floor, row):
    require(arm in ("A", "B", "R") and m.KEEP not in os.environ, "arm")
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        folder = Path(tmp)
        env = tm.env(folder)
        if arm != "A":
            env[m.KEEP] = "1"
        guard.admit(floor)
        with patch.object(tm, "env", return_value=env):
            h = m.host.Host(build, folder, ort, m.trial.MODEL, guard.stop)
        with h, Observation(monitor, guard, h) as obs:
            yield h, obs, folder
        guard.free()
        calls = m.stages(h, len(row.get("rounds", [None])))
        # The host deduplicates identical model status lines. stages counts each inference.
        require(
            h.proc.returncode == 0 and b"subject segmenter: isnet-general-use.onnx " in h.log, "model-log"
        )
        row.update(
            obs.summary(),
            arm=arm,
            raw=h.raw,
            directmlInferences=len(calls),
            exitCode=h.proc.returncode,
            cacheHits=0,
            cpuFallbacks=0,
            restarts=0,
        )


def open_image(h, photo, raw):
    h.open(photo)
    initial = h.rpc("ai_runtime_status")[0]
    task = initial["tasks"].get("subject-segmentation")
    require(h.raw is raw and (task is None or task["loaded"] is False), "input")
    require(initial["idle_timeout_secs"] == 90, "ttl")


def infer(h, ort, arm):
    mask = m.segment(h)
    tm.check_modules(h.proc, ort, True)
    require(m.status(h)[1] is (arm != "A"), "loaded")
    return mask


def close_image(h):
    h.rpc("close", session=h.sid)
    h.sid = None


def open_for_export(h, photo, raw):
    """Keep only the decoded dimensions discarded by the shared Host.open wrapper."""
    rpc = h.rpc
    decoded = []

    def observe(method, **kwargs):
        reply = rpc(method, **kwargs)
        if method == "open":
            decoded.append((reply[0]["width"], reply[0]["height"]))
        return reply

    with patch.object(h, "rpc", observe):
        open_image(h, photo, raw)
    require(len(decoded) == 1, "open-count")
    return decoded[0]


def single(context, photo, order, raw, full, floor):
    """Single-open crossovers. Output identities never leave the process."""
    rows = []
    reference = None
    for arm in order:
        row = {"opens": 1}
        with process(*context, arm, floor, row) as (h, obs, folder):
            if full:
                decoded = open_for_export(h, photo, raw)
            else:
                open_image(h, photo, raw)
            row["open"] = obs.settled()
            start = clock()
            mask = infer(h, context[2], arm)
            row["mask"] = obs.settled()
            row["inferPeak"] = obs.peak(start)
            if arm == "R":
                m.release(h, True)
            row["beforeView"] = obs.settled()
            require(m.status(h)[1] is (arm == "B"), "before-view")
            start = clock()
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
            require(
                result["generation"] == 1
                and im["format"] == "rgba16"
                and max(im["width"], im["height"]) == 1200
                and len(pixels) == im["width"] * im["height"] * 8,
                "preview",
            )
            row["render"] = obs.settled()
            row["renderPeak"] = obs.peak(start)
            require(m.status(h)[1] is (arm == "B"), "after-view")
            output = [mask, (im["width"], im["height"]), hashlib.sha256(pixels).digest()]
            if full:
                probe = h.rpc("probe", path=str(photo))[0]
                dims = probe["width"], probe["height"]
                require((probe["kind"] == "raw") is raw and min(dims) > 0, "dimensions")
                # Allow one pixel of rounding on the shorter preview edge.
                require(
                    decoded == dims and abs(im["width"] * dims[1] - im["height"] * dims[0]) <= max(dims),
                    "orientation",
                )
                recipe = params(h, -0.125)
                require(m.status(h)[1] is (arm == "B"), "before-export")
                start = clock()
                output.extend((dims, export(h, folder / "result.tif", dims, photo, recipe)[0]))
                row["export"] = obs.settled()
                row["exportPeak"] = obs.peak(start)
                require(m.status(h)[1] is (arm == "B"), "after-export")
            if reference is None:
                reference = output
            require(reference == output, "pair")
            m.release(h, arm == "B")
            row["released"] = obs.settled()
            close_image(h)
            row["closed"] = obs.settled()
        rows.append(row)
    return rows


def switch(context, photos, repeats):
    require(len(photos) == 4 and repeats in (1, 7), "design")
    for path in photos:
        with m.Image.open(path) as im:
            require(
                path.suffix == ".png" and im.format == "PNG" and im.mode == "RGB" and not im.info, "png"
            )
            im.verify()
    require(len({hashlib.sha256(p.read_bytes()).digest() for p in photos}) == 4, "duplicate")
    arms, masks = [], {}
    for arm in "AB":
        row = {"rounds": [], "timeoutSec": 240, "embeddedNoMetadata": repeats == 7}
        with process(*context, arm, 2500, row) as (h, obs, _):
            pid = h.proc.pid
            sessions = set()
            for index in list(range(4)) * repeats:
                start = clock()
                open_image(h, photos[index], False)
                require(h.sid not in sessions and h.proc.pid == pid and h.proc.poll() is None, "continuity")
                sessions.add(h.sid)
                mask = infer(h, context[2], arm)
                require(masks.setdefault(index, mask) == mask, "revisit")
                live = obs.settled()
                m.release(h, arm == "B")
                after = obs.settled()
                close_image(h)
                closed = obs.settled()
                row["rounds"].append(
                    {
                        "photoIdx": index,
                        "live": live,
                        "after": after,
                        "closed": closed,
                        "roundPeak": obs.peak(start),
                        "roundFree": min(v for t, v in obs.device_rows if t >= start),
                    }
                )
            require(len(sessions) == 4 * repeats and len(set(masks.values())) == 4, "distinct")
        require(repeats == 1 or row["elapsedSec"] >= 120, "duration")
        arms.append(row)
    return arms


def practice(context):
    photos = []
    folder = context[1]
    with m.Image.open(m.synthetic(folder)) as image:
        for i in range(4):
            path = folder / f"circle{i}.png"
            m.Image.fromarray(m.np.roll(m.np.asarray(image), 100 * i, axis=1)).save(path)
            photos.append(path)
    result = {
        "preview": single(context, photos[0], "ABR", False, False, 2500),
        "switch": switch(context, photos, 1),
    }
    try:
        result["export"] = single(context, photos[0], "ABR", False, True, 5100)
    except RuntimeError as exc:
        if str(exc) != "preflight-free":
            raise
        result["export"] = {"stopped": "preflight-free", "preflightFree": context[-1].pre}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("build", "ort", "work"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    tm.launch.contain()
    m.trial.pins(args.ort)
    args.work.mkdir(exist_ok=False)
    monitor, gpu = tm.Monitor(), m.Device()
    try:
        with tempfile.TemporaryDirectory(dir=args.work) as tmp:
            print(
                json.dumps(
                    practice(
                        (
                            args.build.resolve(),
                            Path(tmp).resolve(),
                            args.ort.resolve(),
                            monitor,
                            Guard(gpu, args.work / "STOP"),
                        )
                    )
                )
            )
    finally:
        monitor.close()
        gpu.close()
