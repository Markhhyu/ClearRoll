"""CPU verdicts for ordinary PV2 RAW strokes. No image or metadata serialization."""

import math
import struct

import composition as base
import numpy as np
import raw_replay


class Reject(ValueError):
    """Only static gate names and explicitly selected numeric measurements are public."""

    def __init__(self, gate, **numbers):
        super().__init__(gate)
        self.numbers = numbers


class Blind(Reject):
    pass


def check(ok, gate, **numbers):
    if not ok:
        raise Reject(gate, **numbers)


def fit(size, edge):
    scale = min(1, edge / max(size))
    return tuple(max(1, math.floor(n * scale + 0.5)) for n in size)


def crop(size):
    return tuple(math.floor(n * 0.6 + 0.5) for n in size)


def decode_tiff(path, size):
    # Audit strip sizes, offsets, encoding, orientation and ICC before decoding.
    w, h = size
    digest, profile = raw_replay.rgb_digest(path, w, h)
    raw = path.read_bytes()
    start = struct.unpack_from("<I", raw, 4)[0]
    count = struct.unpack_from("<H", raw, start)[0]
    fields = {}
    for index in range(count):
        tag, kind, n, value = struct.unpack_from("<HHII", raw, start + 2 + index * 12)
        fields[tag] = kind, n, value
    rows = max(1, min(h, (1 << 20) // (6 * w)))
    strips = math.ceil(h / rows)
    check(fields[278] == (4, 1, rows) and fields[273][:2] == (4, strips), "strip layout")
    value = fields[273][2]
    offsets = struct.unpack_from(f"<{strips}I", raw, value) if strips > 1 else (value,)
    check(all(off == offsets[0] + i * rows * w * 6 for i, off in enumerate(offsets)), "strip order")
    data = memoryview(raw)[offsets[0] : offsets[0] + w * h * 6]
    check(base.digest(data) == digest, "strip decode")
    return np.frombuffer(data, "<u2").reshape(h, w, 3), profile, strips


def receipt(hit, optical, arm, index, size):
    active = arm != "blank"
    upload = active and index == 0
    expected_hit = index == 1 or (index > 0 and not active)
    w, h = size if active else (0, 0)
    check(
        hit is expected_hit and optical["uploaded"] is upload and optical["active"] is active,
        "cache",
        hit=int(hit),
        upload=int(optical["uploaded"]),
    )
    check((optical["width"], optical["height"], optical["bytes"]) == (w, h, 4 * w * h), "grid size")
    ms = optical["ms"]
    check(type(ms) in (int, float) and math.isfinite(ms) and ms >= 0 and (upload or ms == 0), "raster")


def distance(x, y, aspect):
    # In local_adjust.cpp brush radii are fractions of width.
    dx, dy = x - 0.22, (y - 0.28) * aspect
    vx, vy = 0.04, 0.02 * aspect
    t = np.clip((dx * vx + dy * vy) / (vx * vx + vy * vy), 0, 1)
    return np.hypot(dx - vx * t, dy - vy * t)


def coverage(plane, mask, mirror):
    check(plane.shape == mask.shape and plane.min() == 0 and plane.max() == 1.5, "grid range")
    x, y = base.location(plane)
    err = float(np.abs(plane.astype(float) * 170 - mask).max())
    check(
        abs(x - (0.76 if mirror else 0.24)) <= 0.005 and abs(y - 0.29) <= 0.005 and err <= 0.5001,
        "grid coverage",
        x=x,
        y=y,
        error=err,
    )
    return [x, y, err]


def weights(a, b):
    check(a.shape == b.shape and a.dtype == b.dtype and a.shape[2] == 3, "RGB layout")
    return np.abs(a.astype(np.int32) - b).max(axis=2)


def stroke(rgb, blank, mirror=False):
    weight = weights(rgb, blank)
    h, w = weight.shape
    peak, nz = int(weight.max()), int(np.count_nonzero(weight))
    x = (np.arange(w) + 0.5) / w
    y = (np.arange(h) + 0.5)[:, None] / h
    field = distance(1 - x if mirror else x, y, h / w)
    far = int(weight[field > 0.08 + max(0.04, 6 / min(w, h))].max())
    check(far == 0, "far", far=far, peak=peak, nz=nz)
    if peak < (4 if rgb.itemsize == 1 else 256) or nz < 64:
        raise Blind("low signal", peak=peak, nz=nz)
    cx, cy = base.location(weight)
    d = float(distance(1 - cx if mirror else cx, cy, h / w))
    check(d <= 0.08, "stroke center", x=cx, y=cy, d=d)
    return {"center": [cx, cy], "d": d, "peak": peak, "nz": nz, "far": far}


def compare(a, b, grid, other):
    check(a.shape == b.shape and a.dtype == b.dtype, "shape")
    delta = np.abs(a.astype(np.int32) - b)
    return {"max": int(delta.max()), "unequal": int(np.count_nonzero(delta)), "grid_equal": grid == other}


def exact(result):
    return result["max"] == result["unequal"] == 0 and result["grid_equal"] is True


def must_reject(fn, *args):
    try:
        fn(*args)
    except Reject:
        return
    raise Reject("negative accepted")


def controls(brush, blank, mirror, grid, wrong, size):
    """Only project the signed old stroke. Keep each *target* background fixed."""
    p = brush[0]
    h, w = p.shape[:2]
    hi = np.iinfo(p.dtype).max
    residual = p.astype(np.int32) - blank[0]
    flip = np.clip(blank[1] + residual[:, ::-1], 0, hi).astype(p.dtype)
    moved = blank[2].copy()
    dx, dy = round(w / 3), round(h / 6)
    dst = moved[:-dy, :-dx]
    dst[:] = np.clip(dst + residual[dy:, dx:], 0, hi)
    left = base.location(weights(p, blank[0]))
    flipped = base.location(weights(flip, blank[1]))
    clipped = base.location(weights(moved, blank[2]))
    if flipped is None or clipped is None:
        raise Blind(
            "invisible projection",
            flip_visible=int(flipped is not None),
            crop_visible=int(clipped is not None),
        )
    check(left and flipped and flipped[0] >= 0.68 and flipped[0] - left[0] >= 0.35, "stale flip")
    check(clipped and clipped[0] < 0.03, "stale crop", residual=int(clipped is not None))
    changed = p.copy()
    changed[0, 0, 0] ^= 2
    negatives = [
        compare(brush[1], flip, grid, grid),
        compare(brush[2], moved, grid, grid),
        compare(p, p, grid, wrong),
        compare(p, mirror, grid, grid),
        compare(p, changed, grid, grid),
    ]
    check(
        all(not exact(row) for row in negatives)
        and negatives[-1]["max"] == 2
        and negatives[-1]["unequal"] == 1,
        "negative accepted",
    )
    gw, gh = size
    opt = {"active": True, "uploaded": False, "ms": 0, "width": gw, "height": gh, "bytes": 4 * gw * gh}
    receipt(False, opt, "brush", 2, size)
    must_reject(receipt, True, opt, "brush", 2, size)
    must_reject(receipt, False, dict(opt, width=gw + 1), "brush", 2, size)
    empty = {"active": False, "uploaded": False, "ms": 0, "width": 0, "height": 0, "bytes": 0}
    receipt(True, empty, "blank", 2, size)
    must_reject(receipt, False, empty, "blank", 2, size)
    must_reject(receipt, False, opt, "brush", 1, size)
    must_reject(receipt, False, dict(opt, uploaded=True), "brush", 2, size)
    must_reject(receipt, False, dict(opt, ms=1), "brush", 2, size)
    return {"flip": flipped, "crop": clipped, "substitutions": negatives, "rejected": 11}
