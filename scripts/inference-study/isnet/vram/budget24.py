"""DIR-24 offline forecast. All predictions in bytes, admission in whole MiB."""
from math import ceil, prod

import ladder as L
import phase
from ladder import check

M = 1 << 20
SIZES = ((6000, 4000), (6240, 4160), (6480, 4320), (6594, 4396), L.TARGET)
ORDER = ("DT", "TD", "DT", "TD")
BASE = 2813 * M
N = prod(SIZES[0])
EXTERNAL = ("peak", "drop", "inferPeak", "renderPeak", "exportPeak",
            "maskDrop", "renderDrop", "exportDrop")
ENGINE = ("heapPeak",) + tuple(stage + k for stage in phase.STAGES
                               for k in ("Req", "Cap", "Res"))
KEYS = EXTERNAL + ENGINE


def up(n, d):
    return (n + d - 1) // d


def scaled(value, dims, source):
    return up(value * prod(dims), prod(source))


def predict(previous, index):
    """Holdouts never enter training. Even a higher observation only raises safety."""
    check(type(index) is int and len(previous) == index and 0 <= index <= 4, "order")
    dst = SIZES[index]
    for obs in previous:
        check(set(obs) == set(KEYS) and all(type(x) is int and x >= 0 for x in obs.values()),
              "observation")
    pressure = scaled(BASE, dst, SIZES[0])
    limits = dict.fromkeys(KEYS, pressure)
    if index >= 2:
        for k in KEYS:
            limits[k] = max(scaled(previous[i][k], dst, SIZES[i]) for i in (0, 1))
            limits[k] += (64 if k in ENGINE else 128) * M
    for i, obs in enumerate(previous):
        pressure = max(pressure, scaled(max(obs["peak"], obs["drop"]), dst, SIZES[i]))
    floor = max(5630 if index == 4 else 4507,
                1792 + up(max(pressure, *limits.values()), M))
    return floor, limits


def envelope(samples):
    obs = {}
    for s in samples:
        r = s["row"]
        for k in ("peak", "heapPeak", "inferPeak", "renderPeak", "exportPeak"):
            obs[k] = max(obs.get(k, 0), ceil(r[k] * M))
        for k, free in zip(("drop", "maskDrop", "renderDrop", "exportDrop"),
                           [r["free"], *s["free"]], strict=True):
            obs[k] = max(obs.get(k, 0), (r["preflightFree"] - free) * M)
        for e in s["trace"]:
            for key, value in zip(("Req", "Cap", "Res"), e["peaks"][1:], strict=True):
                obs[e["stage"] + key] = value
    check(set(obs) == set(KEYS), "coverage")
    return obs


def errors(obs, bound):
    check(set(obs) == set(bound) == set(KEYS), "coverage")
    return {k: obs[k] - bound[k] for k in KEYS}


def replay(groups):
    previous = []
    for i, group in enumerate(groups):
        floor, bound = predict(previous, i)
        check(i < 4 and group["index"] == i and group["floor"] == floor, "sequence")
        check(group["match"] is True and group["hosts"] == 2 and group["passed"] is True,
              "incomplete")
        samples = group["samples"]
        for mode, s in zip(ORDER[i], samples, strict=True):
            phase.validate(s, mode, SIZES[i], floor)
        phase.paired(*samples)
        obs = envelope(samples)
        delta = errors(obs, bound)
        check(max(delta.values()) <= 0, "underestimate")
        previous.append(obs)
    return previous
