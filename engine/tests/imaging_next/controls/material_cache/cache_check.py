"""Check the host table and patch densities against fresh target and wrong-table controls."""

from __future__ import annotations

import itertools
import stat
from pathlib import Path

import numpy as np
from cache_fixture import light, name, parse, require

MODES = ("11", "10", "01", "00")
BASES = ("A", "B", "ACA", "AABA", "BBAB")
WIDTHS = {
    "sensitivity": 243,
    "weights": 243,
    "matrix": 9,
    "direct": 110592,
    "cached": 110592,
    "rgb": 375,
    "direct_cmy": 375,
    "cached_cmy": 375,
    "prior_cmy": 375,
}
LEVELS = (0.01, 0.04, 0.18, 0.5, 0.9)
CHART = np.array(list(itertools.product(LEVELS, repeat=3)), dtype="<f8").ravel()
WORDS = sum(WIDTHS.values())


def sequences():
    # All cold identities first, then two-way independent prior-table anchors.
    yield from ((cell, tag) for tag in BASES for cell in MODES)
    yield ("11", "ACDEFB")


def exact(left, right):
    return (
        left.dtype == right.dtype == np.dtype("<f8")
        and left.shape == right.shape
        and np.array_equal(left.view("<u8"), right.view("<u8"))
    )


def measure(left, right):
    require(
        left.dtype == right.dtype == np.dtype("<f8")
        and left.shape == right.shape
        and left.ndim == 1
        and left.size > 0
        and left.size % 3 == 0,
        "shape",
    )
    mask = left.view("<u8") != right.view("<u8")
    indices = np.flatnonzero(mask)
    with np.errstate(over="ignore", invalid="ignore"):
        d = np.abs(left - right)
    require(np.all(np.isfinite(d)), "nonfinite delta")
    return {
        "elements": int(mask.sum()),
        "triples": int(mask.reshape(-1, 3).any(axis=1).sum()),
        "first": int(indices[0]) if indices.size else None,
        "peak_index": int(d.argmax()) if indices.size else None,
        "peak": float(d.max()),
        "mean": float(d.mean()),
        "p95": float(np.percentile(d, 95, method="linear")),
    }


def plain(path, is_dir=False):
    info = path.lstat()
    active = stat.S_ISDIR if is_dir else stat.S_ISREG
    require(
        active(info.st_mode)
        and path.absolute() == path.resolve(strict=True)
        and not getattr(info, "st_file_attributes", 0) & 0x400,
        "not plain",
    )


def read(folder, index):
    meta = folder / f"{index}.json"
    data = folder / f"{index}.bin"
    plain(meta)
    plain(data)
    require(meta.stat().st_size < 2048 and data.stat().st_size == 8 * WORDS, "length")
    row = parse(meta.read_bytes())
    x = np.frombuffer(data.read_bytes(), dtype="<f8")
    require(x.size == WORDS and np.isfinite(x).all(), "payload")
    start = 0
    buf = {}
    for k, n in WIDTHS.items():
        buf[k] = x[start : start + n]
        start += n
    return row, buf


def classify(same, hit):
    if same:
        return "shared" if hit else "separate"
    return "stale_hit" if hit else "correct_miss"


def fields(cell, tag, hits, misses):
    return {
        "id": tag,
        "stock": name(tag),
        "light": light(tag),
        "window": cell[0] == "1",
        "compress": cell[1] == "1",
        "hits": hits,
        "misses": misses,
        "entries": min(4, misses),
    }


def transition(cell, ids, i, row, previous):
    target = ids[i]
    require(isinstance(row, dict) and type(row.get("hits")) is int, "counter")
    hit = row["hits"] == previous + 1
    expected = fields(cell, target, previous + int(hit), i + 1 - previous - int(hit))
    require(expected == row and all(type(row[k]) is type(v) for k, v in expected.items()), "metadata")
    swap = ids in ("AABA", "BBAB") and i == 2
    if not swap:
        expect = (ids == "ACA" and i == 2) or (ids in ("AABA", "BBAB") and i in (1, 3))
        require(expect == hit, "trace")
    return hit, swap


class Result:
    def __init__(self):
        self.cold = {}
        self.cross = {}
        self.reference = {}
        self.traces = {}
        self.details = {}
        self.cells = {}
        self.stale = []

    def step(self, cell, ids, index, metadata, buf, prior, previous_hits):
        key = f"{cell}-{ids}"
        tag = ids[index]
        source = light(tag)
        target = (cell, source)
        hit, swap = transition(cell, ids, index, metadata, previous_hits)
        require(exact(buf["rgb"], CHART), "stimulus")
        for k, identity in (("sensitivity", ()), ("matrix", (source,)), ("weights", (cell[0], source))):
            anchor = self.reference.setdefault((k, *identity), buf[k])
            require(exact(buf[k], anchor), "identity " + k)
        if cell[0] == "0":
            require(exact(buf["weights"], buf["sensitivity"]), "window bypass")
        if len(ids) == 1:
            require(target not in self.cold, "duplicate cold")
            self.cold[target] = buf
        ref = self.cold[target]
        for k in ("direct", "direct_cmy", "weights", "matrix", "sensitivity"):
            require(exact(ref[k], buf[k]), "target " + k)
        if ids == "ACA" and index > 0:
            self.cross[target] = buf["prior_cmy"]
        other = prior is not None and not exact(prior, buf["direct"])
        if other:
            require(target in self.cross, "missing anchor")
        want_prior = self.cross[target] if other else buf["direct_cmy"]
        require(exact(want_prior, buf["prior_cmy"]), "prior cmy")
        status = "current"
        if swap:
            same = not self.cells[cell]["separable"]
            require(same is not other, "transition")
            status = classify(same, hit)
        wrong = status == "stale_hit"
        if wrong:
            require(not exact(prior, buf["direct"]), "indistinguishable")
            self.stale.append([key, index])
        require(exact(buf["cached"], prior if wrong else buf["direct"]), "unattributed table")
        require(
            exact(buf["cached_cmy"], want_prior if wrong else buf["direct_cmy"]), "unattributed density"
        )
        self.details[(key, index)] = dict(
            **metadata,
            table=measure(buf["direct"], buf["cached"]),
            density=measure(buf["direct_cmy"], buf["cached_cmy"]),
            hit=hit,
            status=status,
        )

    def series(self, cell, ids, reader):
        require((cell, ids) in set(sequences()), "sequence")
        key = f"{cell}-{ids}"
        require(key not in self.traces, "repeated sequence")
        count = 0
        prior = None
        events = ""
        for i in range(len(ids)):
            row, buf = reader(i)
            self.step(cell, ids, i, row, buf, prior, count)
            prior = buf["cached"]
            events += "H" if row["hits"] > count else "M"
            count = row["hits"]
        self.traces[key] = events
        if ids == "B":
            a, b = [self.cold[(cell, ill)] for ill in ("D55", "D65")]
            require(not exact(a["matrix"], b["matrix"]), "same matrix")
            same = exact(a["direct"], b["direct"])
            require(cell != "11" or not same, "no primary separation")
            require(cell != "00" or same, "negative control")
            self.cells[cell] = {
                "separable": not same,
                "weights": not exact(a["weights"], b["weights"]),
                "table": measure(a["direct"], b["direct"]),
                "density": measure(a["direct_cmy"], b["direct_cmy"]),
            }

    def add(self, root, cell, ids):
        folder = root / f"{cell}-{ids}"
        plain(folder, True)
        require(
            {p.name for p in folder.iterdir()}
            == {f"{i}.{ext}" for i in range(len(ids)) for ext in ("bin", "json")},
            "items",
        )
        self.series(cell, ids, lambda i: read(folder, i))

    def report(self):
        require(
            len(self.details) == 58
            and set(self.traces) == {f"{a}-{b}" for a, b in sequences()}
            and len(self.cold) == 8
            and len(self.cross) == 8
            and set(self.cells) == set(MODES),
            "coverage",
        )
        return {
            "business": "stale_hit" if self.stale else "pass",
            "sequences": self.traces,
            "cells": self.cells,
            "stale": self.stale,
            "rows": [dict(sequence=key, index=i, **v) for (key, i), v in self.details.items()],
        }


def check(root: Path):
    plain(root, True)
    require({p.name for p in root.iterdir()} == {f"{a}-{b}" for a, b in sequences()}, "manifest")
    result = Result()
    for cell, ids in sequences():
        result.add(root, cell, ids)
    return result.report()
