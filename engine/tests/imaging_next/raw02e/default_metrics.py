"""RAW-02E: recompute paired effects in a single, explicitly encoded domain."""
import csv
import math
from statistics import mean
import sys

import numpy as np

GROUPS = dict(zip((f"S{i:02}" for i in range(1, 13)), (1, 8, 4, 1, 8, 6, 2, 7, 9, 8, 3, 1), strict=True))
MODES = ("D0", "E0", "N0", "B0", "PV1", "CaptureOne", "Lightroom", "DxO")
FIELDS = ("pixels", "black", "clip", "p05", "p50", "p95", "iqr", "rg", "bg")
HEADER = ("frame", "mode", *FIELDS)


def encoded_metrics(rgb):
    if rgb.ndim != 3 or rgb.shape[-1] != 3 or rgb.dtype != np.uint16 or not rgb.size:
        raise ValueError("expected RGB16")
    y = rgb @ np.array([.2126, .7152, .0722]) / 65535
    peak = rgb.max(axis=2)
    q = np.percentile(y, [5, 25, 50, 75, 95])
    r, g, b = rgb.mean(axis=(0, 1)) / 65535
    return dict(pixels=y.size, black=int(np.count_nonzero(peak == 0)),
                clip=int(np.count_nonzero(peak == 65535)), p05=float(q[0]), p50=float(q[2]),
                p95=float(q[4]), iqr=float(q[3] - q[1]), rg=float(r-g), bg=float(b-g))


def read_table(fp):
    records = csv.reader(fp)
    if tuple(next(records, ())) != HEADER:
        raise ValueError("columns")
    data = {}
    for frame, mode, *values in records:
        if frame not in GROUPS or mode not in MODES or (frame, mode) in data:
            raise ValueError("slot")
        row = dict(zip(FIELDS, map(float, values), strict=True))
        if not all(map(math.isfinite, row.values())):
            raise ValueError("non-finite")
        pixels = 7008*4672 if mode in MODES[5:] else 7028*4688
        if row["pixels"] != pixels or any(not row[k].is_integer() or row[k] < 0 for k in ("black", "clip")):
            raise ValueError("counts")
        if row["black"] + row["clip"] > pixels or not 0 <= row["p05"] <= row["p50"] <= row["p95"] <= 1:
            raise ValueError("domain")
        if not 0 <= row["iqr"] <= row["p95"] - row["p05"] + 1e-10 or max(abs(row["rg"]), abs(row["bg"])) > 1:
            raise ValueError("range")
        data[frame, mode] = row
    for f in GROUPS:
        if any((f, m) not in data for m in MODES):
            raise ValueError("incomplete")
        if data[f, "N0"] != data[f, "B0"]:
            raise ValueError("bypass drift")
    return data


def grouped(values):
    if set(values) != set(GROUPS):
        raise ValueError("groups")
    return mean(mean(values[f] for f, g in GROUPS.items() if g == group)
                for group in sorted(set(GROUPS.values())))


def effects(data):
    for k in FIELDS[3:]:
        for high, low in (("D0", "E0"), ("E0", "B0"), ("D0", "N0"), ("N0", "B0"),
                          *((m, "D0") for m in MODES[4:])):
            diffs = {f: data[f, high][k] - data[f, low][k] for f in GROUPS}
            yield k, high, low, grouped(diffs), sum(v > 0 for v in diffs.values())


def check_film_input(source, film_input, *, ev):
    """Bound the observed headroom transform. This cannot verify the source mask."""
    if (source.shape != film_input.shape or source.ndim != 2 or source.shape[1] != 3
            or source.dtype != np.float32 or film_input.dtype != np.float32 or not source.size
            or ev != 4 or not np.isfinite(source).all() or not np.isfinite(film_input).all()):
        raise ValueError("headroom inputs")
    same = np.all(source == film_input, axis=1)
    boosted = np.all(source * 16 == film_input, axis=1)
    if not np.all(same | boosted):
        raise ValueError("unexpected film input")
    return dict(samples=len(same), same=int(same.sum()), gain16=int((~same).sum()), unexplained=0)


def linear_summary(grid, domain):
    """Linear RGB luma only. Densities and XYZ intentionally have no RGB weights."""
    weights = {"ProPhoto": [.288, .7119, .0001], "sRGB": [.2126, .7152, .0722]}
    if domain not in weights or grid.ndim != 2 or grid.shape[1] != 3 or grid.dtype.kind != "f":
        raise ValueError("domain")
    if not np.isfinite(grid).all() or not grid.size:
        raise ValueError("invalid grid")
    return np.percentile(grid @ weights[domain], [5, 50, 95]).tolist()


def pack_check(target, codes):
    """Standard sRGB diagnostic, not a bit-exact emulator of the GPU."""
    if target.shape != codes.shape or codes.dtype != np.uint16:
        raise ValueError("layout")
    linear_summary(target, "sRGB")
    t = np.clip(target.astype(float), 0, 1)
    code = np.where(t <= .0031308, t * 12.92, 1.055 * t ** (1/2.4) - .055)
    return int(np.max(np.abs(np.rint(65535 * code) - codes)))


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf8", newline="") as stream:
        for result in effects(read_table(stream)):
            print(*result)
