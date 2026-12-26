"""Recompute the RAW-03B paired contrasts from anonymous RAW-02D metrics.

Fixed, pre-registered schedule. One frame per proxy group in this collection.
Only the whitelisted scalar columns are serializable. No candidate selection.
"""
import csv
import math
from pathlib import Path
import statistics
import sys

import diagnostics
from reference import IDS


def schedule():
    for frame in IDS:
        for mode in ("ref", "flat", "none", "pos", "neg", "fz", "film"):
            if mode == "flat" and frame != "S01":
                continue
            if mode == "neg" and frame not in ("S01", "S02", "S09", "S10"):
                continue
            for arm in ("A" if mode in ("ref", "flat", "fz") else "ABCD"):
                yield frame, mode, arm


def fields():
    yield from ("pixels b0 black kept lifted lift95 lift_max new zero_any "
                "clip clip_all clip_new clip_cleared iqr span").split()
    yield from ("percentiles." + str(v) for v in diagnostics.QUANTILES)
    for name, length in (("bins", 4), ("clip_rgb", 3), ("warm.rgb", 3)):
        for i in range(length):
            yield f"{name}.{i}"
    for roi in ("detail", "warm", "light", "dark", "contrast"):
        for key in "mean std gradient residual p95 p99 black".split():
            yield f"{roi}.{key}"
    for key in "light chroma hue vs_a vs_zero chroma_ratio bottom top bottom_new top_new".split():
        yield "warm." + key


HEADER = ["frame", "mode", "arm", *fields()]


def value(row, column):
    for key in column.split("."):
        row = row[int(key) if isinstance(row, list) else key]
    if row is not None and (type(row) not in (int, float) or not math.isfinite(row) or abs(row) >= 1e9):
        raise ValueError("scalar required")
    return row


def write(frames, stream, *, plan=schedule):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(HEADER)
    for frame, mode, arm in plan():
        row = frames[frame][mode][arm]
        writer.writerow([frame, mode, arm, *[value(row, name) for name in HEADER[3:]]])


def read(stream, *, plan=schedule):
    reader = csv.reader(stream)
    if next(reader, None) != HEADER:
        raise ValueError("unexpected columns")
    out = {}
    for triple, record in zip(plan(), reader, strict=True):
        if tuple(record[:3]) != triple:
            raise ValueError("unexpected frame, mode or arm")
        row = out[triple] = {}
        for col, raw in zip(HEADER[3:], record[3:], strict=True):
            path = col.split(".")
            parent = row
            for key in path[:-1]:
                parent = parent.setdefault(key, {})
            parent[path[-1]] = float(raw) if raw else None
            if value(row, col) is None and col not in (
                    "lift95", "lift_max", "warm.hue", "warm.vs_a", "warm.vs_zero", "warm.chroma_ratio"):
                raise ValueError("missing metric")
        if (not row["pixels"] > 0 or row["black"] != row["new"] + row["kept"]
                or row["b0"] != row["kept"] + row["lifted"]
                or any(not 0 <= row[k] <= row["pixels"] for k in
                       ("new", "kept", "lifted", "black", "b0", "clip", "clip_new", "clip_cleared"))
                or (row["lifted"] > 0) != (row["lift95"] is not None)):
            raise ValueError("inconsistent endpoint counts")
        frame, mode, _ = triple
        zero = "fz" if mode in ("fz", "film") else "ref"
        a, ref = out[frame, mode, "A"], out[frame, zero, "A"]
        if (row["pixels"] != ref["pixels"] or row["b0"] != ref["black"]
                or row["clip"] != a["clip"] + row["clip_new"] - row["clip_cleared"]):
            raise ValueError("inconsistent pairing")
    return out


def grouped(rows):
    for mode in ("none", "pos", "film", "neg"):
        for split, subset in (("explore", IDS[:8]), ("holdout", IDS[8:])):
            frames = [k for k in subset if (k, mode, "A") in rows]
            for arm in "ABCD":
                values, failures = [], {}
                reduced = 0
                for k in frames:
                    a, row = rows[k, mode, "A"], rows[k, mode, arm]
                    values.append(row["new"] / row["pixels"])
                    reduced += row["new"] < a["new"]
                    if arm != "A":
                        for reason in diagnostics.flags(row, a, k == "S01" and mode == "none"):
                            failures.setdefault(reason, []).append(k)
                yield mode, split, arm, len(values), statistics.fmean(values), reduced, failures


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="ascii", newline="") as fp:
        for group in grouped(read(fp)):
            print(*group)
