"""Local aggregate checks only. Compare native outputs, not interpolated previews."""
import math
from pathlib import Path

import numpy as np


def check(ok):
    if not ok:
        raise ValueError("invalid-output")


def read(folder, i, shape):
    def get(suffix, dtype, dims):
        path = Path(folder) / f"{i}.{suffix}"
        check(path.stat().st_size == math.prod(dims) * np.dtype(dtype).itemsize)
        a = np.fromfile(path, dtype=dtype).reshape(dims)
        check(np.isfinite(a).all())
        return a
    p = get("prob", "<f4", (1024, 1024))
    m = get("mask", "u1", shape)
    s = get("sdf", "<f4", shape)
    check(0 <= p.min() < 0.5 <= p.max() <= 1 and m.min() == 0 and m.max() == 1)
    check(s.min() < 0 < s.max() and (s != 0).all())
    return p, m, s


def components(mask):
    """8-connected components, count retained subjects at least 20% of largest."""
    # Scan runs and join overlapping spans from adjacent rows.
    parent, sizes = [], []

    def root(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    prev = []
    for row in mask:
        current = []
        edges = np.flatnonzero(np.diff(row, prepend=False, append=False))
        for left, right in edges.reshape(-1, 2):
            idx = len(parent)
            sizes.append(int(right - left))
            parent.append(idx)
            for a, b, k in prev:
                if a <= right and b >= left:
                    old = root(k)
                    if old != idx:
                        sizes[idx] += sizes[old]
                        parent[old] = idx
                        sizes[old] = 0
            current.append((left, right, idx))
        prev = current
    largest = max(sizes, default=0)
    return sum(v * 5 >= largest for v in sizes)


def gradient(image):
    padded = np.pad(image.astype(float), 1, mode="edge")
    return .5 * np.maximum(abs(padded[2:, 1:-1] - padded[:-2, 1:-1]),
                           abs(padded[1:-1, 2:] - padded[1:-1, :-2]))


def pctl(a, pct):
    check(a.size > 0)
    return float(np.quantile(a, pct / 100, method="inverted_cdf"))


def compare(cpu, dml, rgb, real):
    p, pre, s = cpu
    q, second, t = dml
    short = min(s.shape)
    # Product stores signed chamfer distance divided by the shorter side.
    a, b = s > 0, t > 0
    band = ((p > .05) & (p < .95)) | (gradient(p) >= .1)
    boundary = abs(s.astype(float)) <= 4 / short
    delta = abs(q.astype(float) - p)
    diff = abs(t.astype(float) - s) * short
    flips = (p >= .5) != (q >= .5)
    fg = p >= .5
    # Whole-image proportions are only used for strata, never exported per image.
    area = float(fg.mean())
    small = a.mean() < .02
    check(band.any() and boundary.any() and a.any() and b.any())
    result, failures = {}, []

    def metric(name, value, easy, hard, lower=False):
        limit = hard if real else easy
        check(math.isfinite(value))
        result[name] = float(value)
        if (value < limit if lower else value > limit):
            failures.append(name)

    metric("max", delta.max(), .0005, .002)
    metric("p99", pctl(delta, 99), .00005, .0002)
    metric("mean", delta.mean(), .00001, .00005)
    metric("flip", flips.mean(), .00001, .0005)
    metric("confident", np.count_nonzero(flips & (abs(p - .5) > .05)), 0, 0)
    metric("pre", (pre != second).mean(), .0001, .001)
    metric("iou", (a & b).sum() / (a | b).sum(), .99 if small else .998,
           .985 if small else .995, True)
    metric("area", abs(int(b.sum()) - int(a.sum())) / a.sum(),
           .01 if small else .002, .015 if small else .005)
    metric("lost", int(components(a) != components(b)), 0, 0)
    metric("sdfMaxPx", diff.max(), 1.5, 2.5)
    metric("sdf99Px", pctl(diff, 99), .5, 1)
    metric("sdfMeanPx", diff.mean(), .05, .15)
    metric("sign", (a != b).mean(), .0005, .002)
    metric("bandMax", delta[band].max(), .001, .005)
    metric("band95", pctl(delta[band], 95), .0002, .001)
    metric("bandMean", delta[band].mean(), .00005, .0003)
    metric("bandFlip", flips[band].mean(), .005, .015)
    metric("boundaryIoU", (a & b & boundary).sum() / ((a | b) & boundary).sum(),
           .98, .96, True)
    metric("boundary95Px", pctl(diff[boundary], 95), 1, 1.5)
    metric("far", np.count_nonzero((a != b) & (abs(s.astype(float)) > 6 / short)), 0, 0)
    metric("farProb", np.count_nonzero(((p <= .02) | (p >= .98)) & (delta > .02)), 0, 0)

    # Extra descriptive proxies, no ground truth. Local high-gradient luminance
    # near the CPU boundary and foreground of width <= 5 in either axis.
    y = rgb @ np.array([.2126, .7152, .0722], dtype=np.float32)
    xidx = ((np.arange(1024) + .5) * y.shape[1] / 1024).astype(int)
    yidx = ((np.arange(1024) + .5) * y.shape[0] / 1024).astype(int)
    contrast = gradient(y)[np.ix_(yidx, xidx)]
    edge = gradient(fg.astype(float)) > 0
    check(edge.any())
    texture = edge & (contrast >= pctl(contrast[edge], 75))
    z = np.pad(fg, 3, mode="edge")
    thin = fg & ((~z[3:-3, :-6] & ~z[3:-3, 6:]) | (~z[:-6, 3:-3] & ~z[6:, 3:-3]))
    thin[512:] = False
    for name, region in (("thin", thin), ("texture", texture)):
        if region.any():
            result[name + "Max"] = float(delta[region].max())
            result[name + "Flip"] = float(flips[region].mean())
    return ("small" if area < .1 else "medium" if area <= .5 else "large",
            result, failures)
