"""Natural load only. No image access or rendering during admission."""

import json
import shutil
import subprocess
import time
from pathlib import Path

FLOOR = 5100
LIMIT_MS = 900_000


def band(free):
    return "blocked" if free < FLOOR else "tight" if free < 6144 else "wide"


def eligible(point):
    ms, free, gpu, temp, ac, disk, exclusive, cpu = point
    return (free >= FLOOR and 0 <= gpu < 30 and 0 < temp < 85 and ac is True
            and disk is True and exclusive is True and 0 <= cpu < 40)


def stable(points):
    tail = points[-3:]
    return (len(tail) == 3 and all(map(eligible, tail))
            and all(5000 <= b[0] - a[0] <= 7000 for a, b in zip(tail, tail[1:])))


def observe(device, stop, tm):
    """tm is the frozen study telemetry module. Measure total CPU before launch."""
    from types import SimpleNamespace

    me = SimpleNamespace(_handle=tm.launch.k.GetCurrentProcess())
    previous = tm.launch.sample(me)
    time.sleep(0.5)

    def read():
        nonlocal previous
        if stop.exists():
            raise RuntimeError("stop")
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free,utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"], timeout=10, text=True, stderr=subprocess.DEVNULL)
        free, gpu, temp = map(int, output.strip().split(","))
        free = min(free, device.free())
        try:
            tm.exclusive()
            exclusive = True
        except RuntimeError as error:
            if str(error) != "external-load":
                raise
            exclusive = False
        current = tm.launch.sample(me)
        dt = current[1] - previous[1]
        if dt <= 0:
            raise RuntimeError("system-clock")
        cpu = max(0, 100 * (dt - current[2] + previous[2]) / dt)
        previous = current
        if stop.exists():
            raise RuntimeError("stop")
        return [free, gpu, temp, current[-1] == 1, shutil.disk_usage(stop.parent).free > 6 << 30,
                exclusive, cpu]

    return read


def wait(read, log):
    points = []
    start = time.monotonic_ns()
    with log.open("x", encoding="ascii") as out:
        while True:
            values = read()
            ms = (time.monotonic_ns() - start) // 1_000_000
            point = [ms, *values]
            points.append(point)
            print(json.dumps(point, allow_nan=False), file=out, flush=True)
            if stable(points) or ms >= LIMIT_MS:
                return points
            time.sleep(5)


if __name__ == "__main__":
    import sys
    import capture2 as probe

    root = Path(sys.argv[1]).resolve(strict=True)
    probe.tm.launch.contain()
    gpu = probe.m.Device()
    try:
        series = wait(observe(gpu, root / "STOP", probe.tm), root / "window.jsonl")
        print("eligible" if stable(series) else "blocked", len(series), series[-1][0])
    finally:
        gpu.close()
