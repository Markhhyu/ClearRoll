"""PLAN3 Windows acquisition. The public entry point accepts no photographs."""

import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import admission
import capture2 as c

require = c.require


class Guard(c.Guard):
    def __init__(self, device, stop):
        super().__init__(device, stop)
        self.started = c.clock()
        self.prechecks = []

    def read(self):
        # Start the half-second CPU interval after the preceding host has exited.
        return admission.observe(self.device, self.stop, c.tm)()

    def admit(self, floor):
        require(floor == admission.FLOOR, "floor")
        self.low = self.pre = None
        point = [int((c.clock() - self.started) * 1000), *self.read()]
        self.prechecks.append(point)
        self.pre = point[1]
        require(self.pre >= floor, "preflight-free")
        require(admission.eligible(point), "preflight")
        super().admit(floor)
        self.pre = self.low = min(self.pre, point[1])
        require(c.clock() < self.deadline and not self.stop.exists(), "stop")


class Observation(c.Observation):
    """Keep PDH precision through the per-photo comparison."""

    def settled(self):
        time.sleep(1.45)
        end = c.clock()
        rows = [row for row in self.rows if end - 1 <= row[0] <= end]
        require(len(rows) >= 5 and rows[-1][0] - rows[0][0] >= 0.55, "short-window")
        return statistics.median(row[1] for row in rows)

    def peak(self, start):
        return max(row[1] for row in self.rows if row[0] >= start)

    def summary(self):
        info = super().summary()
        info.update(
            gapMs=max(1000 * (b[0] - a[0]) for a, b in zip(self.rows, self.rows[1:])),
            shared=max(row[2] for row in self.rows),
            working=max(row[3] for row in self.rows),
        )
        return info


def checked_working_set(proc):
    value = _working_set(proc)
    require(0 < value <= 6144, "working-budget")
    return value


_working_set = c.m.current_ws


def confirm(guard):
    """After any wait or material preparation, re-establish stability before launch."""
    points = []
    for _ in range(3):
        if points:
            time.sleep(5)
        point = guard.read()
        guard.pre = point[0]
        require(point[0] >= admission.FLOOR, "preflight-free")
        points.append([int((c.clock() - guard.started) * 1000), *point])
        require(admission.eligible(points[-1]), "preflight")
    require(admission.stable(points), "unstable")
    return points


def collect(build, work, ort, monitor, guard, photos=None):
    """One serial group. Any exception discards all rows, including completed photos."""
    require(c.m.KEEP not in os.environ, "parent-env")
    raw = photos is not None
    if raw:
        require(len(photos) == 2 and len(set(photos)) == 2, "pair")
    else:
        photos = [c.m.synthetic(work)]
    context = build, work, ort, monitor, guard
    orders = ["ABR", "RBA"] if raw else ["ABR"]
    stability = confirm(guard)
    groups = []
    # Reuse the frozen RPC, TIFF, state, stderr and process-lifetime checks without
    # changing the two earlier collectors. Only one sampling thread runs at a time.
    with patch.object(c, "Observation", Observation), patch.object(c.m, "current_ws", checked_working_set):
        for photo, order in zip(photos, orders, strict=True):
            group = c.single(context, photo, order, raw, True, admission.FLOOR)
            groups.append(group)
    require(c.clock() < guard.deadline and not guard.stop.exists(), "stop")
    return dict(stability=stability, checks=guard.prechecks, groups=groups,
                duration=c.clock() - guard.started)


if __name__ == "__main__":
    build, ort, root = (Path(arg).resolve() for arg in sys.argv[1:])
    root.mkdir()
    c.tm.launch.contain()
    c.m.trial.pins(ort)
    device = c.m.Device()
    try:
        monitor = c.tm.Monitor()
        try:
            with tempfile.TemporaryDirectory(dir=root) as work:
                result = collect(build, Path(work), ort, monitor, Guard(device, root / "STOP"))
            print(json.dumps({"synthetic": result}, allow_nan=False))
        finally:
            monitor.close()
    finally:
        device.close()
