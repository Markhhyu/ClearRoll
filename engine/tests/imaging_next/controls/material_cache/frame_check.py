"""Evaluate unlabelled-by-outcome, synthetic, full-resolution RGB buffers."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from cache_check import plain
from cache_fixture import require

W, H = 128, 96
FORMATS = {"linear": "<f4", "view": "<u2", "tiff": "<u2"}
HISTORIES = ("A", "B", "ACA", "BDB", "ACDEFB", "AABA", "BBAB")
VERSIONS = "RMW"
ORDER = tuple(v + h for v in VERSIONS for h in HISTORIES)


def pixels(payload, outlet):
    dtype = np.dtype(FORMATS[outlet])
    require(len(payload) == W * H * 3 * dtype.itemsize, "size")
    v = np.frombuffer(payload, dtype=dtype)
    require(np.isfinite(v).all(), "non-finite")
    return v


def mask(a, b):
    return a.view("<u4" if a.itemsize == 4 else "<u2") != b.view("<u4" if b.itemsize == 4 else "<u2")


def differences(a, b):
    d = np.abs(a.astype(np.float64) - b.astype(np.float64))
    changes = mask(a, b)
    positions = np.flatnonzero(changes)
    return {
        "elements": len(positions),
        "pixels": int(changes.reshape(-1, 3).any(axis=1).sum()),
        "first": int(positions[0]) if positions.size else None,
        "peak_index": int(d.argmax()) if positions.size else None,
        "mean": float(d.mean()),
        "p95": float(np.percentile(d, 95, method="linear")),
        "peak": float(d.max()),
    }


def identity(a, b):
    return not np.any(mask(a, b))


def target(c):
    require(c in tuple("ABCDEF"), "stock")
    return "B" if c in "BC" else "A"


class Frames:
    def __init__(self):
        self.cold = {}
        self.issues = []
        self.measurements = {}
        self.completed = []
        self.frames = 0

    def add(self, role, rows):
        require(tuple(self.completed + [role]) == ORDER[: len(self.completed) + 1], "role")
        arm = role[0]
        history = role[1:]
        require(len(rows) == len(history), "rows")
        for i, (letter, row) in enumerate(zip(history, rows, strict=True)):
            require(set(row) == set(FORMATS), "channels")
            goal = target(letter)
            for outlet in FORMATS:
                v = pixels(row[outlet], outlet)
                key = (arm, outlet, goal)
                path = arm + "/" + outlet + "/"
                if len(history) == 1:
                    self.cold[key] = v
                    if letter == "B":
                        AB = differences(self.cold[arm, outlet, "A"], v)
                        require(AB["elements"] > 0 and AB["peak"] > 0, "indistinct")
                        self.measurements[path + "AB"] = AB
                base = self.cold[key]
                if arm == "W":
                    require(identity(v, self.cold["R", outlet, goal]), "reference drift")
                if history in ("AABA", "BBAB") and i == 2:
                    hot = differences(v, base)
                    old = differences(v, self.cold[arm, outlet, history[0]])
                    self.measurements[path + history + "/target"] = hot
                    self.measurements[path + history + "/previous"] = old
                    if hot["elements"]:
                        require(arm != "W", "intervention failed")
                        category = "previous" if not old["elements"] else "different_from_both"
                        self.issues.append([arm, history, i, outlet, category])
                else:
                    require(identity(v, base), "control drift")
                self.frames += 1
        self.completed.append(role)

    def read(self, directory: Path, role):
        folder = directory / role[0] / role[1:]
        plain(folder, True)
        names = {f"{i}.{k}" for i in range(len(role) - 1) for k in FORMATS}
        require({p.name for p in folder.iterdir()} == names, "unexpected files")

        def get(i, k):
            file = folder / f"{i}.{k}"
            plain(file)
            require(
                file.stat().st_nlink == 1
                and file.stat().st_size == W * H * 3 * np.dtype(FORMATS[k]).itemsize,
                "file",
            )
            return file.read_bytes()

        self.add(role, [{k: get(i, k) for k in FORMATS} for i in range(len(role) - 1)])

    def finish(self):
        require(
            tuple(self.completed) == ORDER and self.frames == 198 and len(self.measurements) == 45,
            "incomplete",
        )
        return {"frames": self.frames, "measurements": self.measurements, "issues": self.issues}


def summary(directory: Path):
    plain(directory, True)
    require({p.name for p in directory.iterdir()} == set(VERSIONS), "versions")
    f = Frames()
    for v in VERSIONS:
        root = directory / v
        plain(root, True)
        require({p.name for p in root.iterdir()} == set(HISTORIES), "histories")
        for ids in HISTORIES:
            f.read(directory, v + ids)
    return f.finish()
