"""Compare independent process results to reopens and to absolute upstream anchors."""

from __future__ import annotations

from pathlib import Path

import cache_check as upstream
import numpy as np
from cache_fixture import require

WIDTHS = {
    "header": 3,
    "lut": 110592,
    "matrix": 9,
    "chd": 243,
    "base": 81,
    "ixs": 243,
    "xy": 2,
    "curves": 768,
    "x": 768,
    "inv": 765,
    "y": 768,
    "u": 768,
    "layers": 6144,
    "lo": 3,
    "scale": 3,
    "gamma": 3,
    "neutral": 3,
    "map": 51200,
    "stats": 4,
    "to_d65": 9,
    "from_d65": 9,
    "gamut": 5760,
    "bounds": 2,
}
WORDS = sum(WIDTHS.values())
SINGLES = "ABXYGP"
SERIES = (*SINGLES, "AABBA", "AXBYAGAPA", "BYAXBPGB")
LENS = ("x", "inv", "y", "u", "layers", "lo", "scale", "gamma")
PAPER = ("ixs", "xy", "to_d65", "from_d65", "gamut", "bounds")
MAP = ("neutral", "map", "stats")
PAIRS = ("AX", "BY", "BX", "AY", "AB", "AG")


def unpack(raw, letter, index):
    require(len(raw) == WORDS * 8, "length")
    b = np.frombuffer(raw, dtype="<f8")
    require(np.isfinite(b).all(), "finite")
    pos = 0
    result = {}
    for name, width in WIDTHS.items():
        result[name] = b[pos : pos + width]
        pos += width
    ident = np.array([ord(letter), index, 1.1 if letter == "G" else 1], dtype="<f8")
    require(upstream.exact(result["header"], ident), "identity")
    n, filled, rms, worst = result["stats"]
    require(
        n == 10081
        and 0 <= filled < 160**2
        and n.is_integer()
        and filled.is_integer()
        and 0 <= rms <= worst + 1e-10,
        "coverage",
    )
    require(result["bounds"][0] < result["bounds"][1], "bounds")
    return result


def metrics(a, b):
    changes = a.view("<u8") != b.view("<u8")
    sites = np.flatnonzero(changes)
    with np.errstate(over="ignore", invalid="ignore"):
        v = np.abs(a - b)
    require(np.isfinite(v).all(), "finite differences")
    return {
        "elements": len(sites),
        "points": int(changes.reshape(-1, 2).any(axis=1).sum()),
        "first": int(sites[0]) if sites.size else None,
        "peak_index": int(v.argmax()) if sites.size else None,
        "mean": float(v.mean()),
        "p95": float(np.percentile(v, 95, method="linear")),
        "peak": float(v.max()),
    }


def anchors(old):
    upstream.plain(old, True)
    ref = {}
    for k in "AB":
        tag = "11-" + k
        passed = upstream.Result()
        passed.add(old, "11", "A")
        if k == "B":
            passed.add(old, "11", "B")
        row, d = upstream.read(old / tag, 0)
        require(row["id"] == k and upstream.exact(d["direct"], d["cached"]), "cold identity")
        ref[k] = (d["direct"], d["matrix"])
    for i in (0, 1):
        require(not upstream.exact(ref["A"][i], ref["B"][i]), "anchor collapse")
    return ref


def group_eq(current, anchor, keys):
    for name in keys:
        require(upstream.exact(current[name], anchor[name]), "drift " + name)


class Checker:
    def __init__(self, reference):
        self.ref = reference
        self.cold = {}
        self.completed = []
        self.rows = 0

    def accept(self, c, index, raw):
        row = unpack(raw, c, index)
        lut = "B" if c in "BY" else "A"
        mat = "B" if c in "BX" else "A"
        require(upstream.exact(row["lut"], self.ref[lut][0]), "table")
        require(upstream.exact(row["matrix"], self.ref[mat][1]), "matrix")
        if c in self.cold:
            group_eq(row, self.cold[c], set(WIDTHS) - {"header"})
        else:
            if c != "A":
                a = self.cold["A"]
                group_eq(row, a, ("chd", "base", "curves"))
                if c == "P":
                    group_eq(row, a, MAP)
                    for key in ("ixs", "xy", "to_d65"):
                        require(not upstream.exact(row[key], a[key]), "scan control")
                else:
                    group_eq(row, a, PAPER)
                if c == "G":
                    for key in ("y", "layers"):
                        require(not upstream.exact(row[key], a[key]), "density control")
                else:
                    group_eq(row, a, LENS)
            self.cold[c] = row
        self.rows += 1

    def add(self, folder, sequence):
        require(tuple(self.completed + [sequence]) == SERIES[: len(self.completed) + 1], "order")
        d = folder / sequence
        upstream.plain(d, True)
        require({p.name for p in d.iterdir()} == {f"{i}.bin" for i in range(len(sequence))}, "binaries")
        for i, c in enumerate(sequence):
            p = d / f"{i}.bin"
            upstream.plain(p)
            require(p.stat().st_size == WORDS * 8, "size")
            self.accept(c, i, p.read_bytes())
        self.completed.append(sequence)

    def finish(self):
        require(tuple(self.completed) == SERIES and self.rows == 28, "coverage")
        pairs = {k: metrics(self.cold[k[0]]["map"], self.cold[k[1]]["map"]) for k in PAIRS}
        ab = metrics(self.cold["A"]["gamut"], self.cold["P"]["gamut"])
        return {"rows": self.rows, "pairs": pairs, "AP": {k: ab[k] for k in ("elements", "peak")}}


def check(folder: Path, old: Path):
    upstream.plain(folder, True)
    require({p.name for p in folder.iterdir()} == set(SERIES), "sequences")
    inspector = Checker(anchors(old))
    for seq in SERIES:
        inspector.add(folder, seq)
    return inspector.finish()
