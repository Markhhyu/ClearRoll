"""Frozen inputs and offline gates for the #361 overlap experiment."""

import math
import random

import numpy as np
from raw_checks import check, weights

SEED = 12403
ARMS = ("S1", "D16", "O16", "D128", "O128", "L128")
RAMP = (1, 4, 16, 32, 64, 128)
BATCHES = {"plain": 16, "ticks": 8}
REPS = 20


def order(batch):
    """Each four-image cycle is followed by its exact reverse within image."""
    arms = list(ARMS)
    random.Random(SEED + batch % 4 + 4 * (batch // 8)).shuffle(arms)
    return arms[::-1] if batch // 4 % 2 else arms


def template(arm):
    k = int(arm[1:])
    long = arm.startswith("L")
    radius, length = (0.08, 0.18) if long else (0.022, 0.006)
    # Slot 45 is the #361 signal probe. Stride 39 is coprime to 140.
    strokes = []
    for i in range(k):
        slot = (45 + (39 * i if arm.startswith("D") else 0)) % 140
        x, y = 0.072 + 0.056 * (slot % 14), 0.044 + 0.082 * (slot // 14)
        points = [[round(x + length * (j / 63 - 0.5), 9), round(y, 9)] for j in range(64)]
        strokes.append({"points": points, "radius": radius, "feather": 1})
    return strokes


def zones(rgb, base, arm):
    """Exact horizontal capsules, evaluated in width units at pixel centers."""
    delta = weights(rgb, base)
    h, w = delta.shape
    margin = max(0.04, 6 / min(h, w))
    x = (np.arange(w) + 0.5) / w
    y = (np.arange(h) + 0.5) / h
    near = np.zeros_like(delta, bool)
    far = np.ones_like(near)
    for stroke in template(arm if arm.startswith("D") else arm[0] + "1"):
        (a, v), (b, _) = stroke["points"][0], stroke["points"][-1]
        r = stroke["radius"]
        pad = r + margin
        l, u = np.searchsorted(x, [a - pad, b + pad])
        t, z = np.searchsorted(y, [v - pad * w / h, v + pad * w / h])
        d2 = np.maximum(0, np.maximum(a - x[l:u], x[l:u] - b)) ** 2 + ((y[t:z, None] - v) * h / w) ** 2
        near[t:z, l:u] |= d2 <= r * r
        far[t:z, l:u] &= d2 > pad * pad
    peak, n = int(delta[near].max()), int(np.count_nonzero(delta[near]))
    check(peak >= 256 and n >= 64, "near", peak=peak, changed=n)
    check(far.any() and not delta[far].any(), "far")
    return [peak, n, int(near.sum()), int(far.sum())]


def route(path):
    check(all(path.get(k) is True for k in ("vulkan", "bound", "wire", "hit")), "binding")
    check(path.get("cpu") == [0] * 4 and path["grade"] > 0 and path["mask"] >= 0, "dispatch")


def tick(line, pixels, limit):
    work, bits, period, start, end, vendor, device = line.split()
    bits, period = int(bits), float(period)
    check(
        int(work) == pixels
        and 36 <= bits <= 64
        and math.isfinite(period)
        and (1 << bits) * period > 15e9
        and int(vendor) == 0x10DE,
        "query metadata",
    )
    us = round(((int(end) - int(start)) % (1 << bits)) * period / 1000)
    check(0 < us < limit, "device duration", us=us)
    return us, (bits, period, int(device))


def event_pair(records, prev, after):
    check(len(records) == 2 and after["count"] == prev["count"] + 2, "event count", n=len(records))
    for record, tier, fmt in zip(records, ("live", "full"), ("rgba8", "rgba16")):
        check(record["tier"] == tier and record["format"] == fmt, "tier")
        route(record["path"])
    a, b = records
    stale = int(a["status"] == "stale")
    check(
        after["dropped"] - prev["dropped"] == stale
        and b["status"] == "presented"
        and 0 < b["us"] < 15000000,
        "final",
    )
    check(
        (stale and a["us"] is None) or (a["status"] == "presented" and 0 < a["us"] <= b["us"]), "first"
    )
    return stale
