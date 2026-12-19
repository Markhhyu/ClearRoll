"""Private numerical checks. Only counts and worst-case errors leave this function."""
from collections import Counter
import hashlib
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dml"))
import quality


def signatures(triple):
    p, _, sdf = triple
    return tuple(hashlib.sha256(x.tobytes()).digest() for x in (p, sdf > 0, sdf))


def compare(images, cpu, release, keep, real):
    n = len(images)
    quality.check(n == len(cpu) == len(release) == len(keep) and n >= 2)
    strata, tests = Counter(), {}
    for name, refs, measurements in (("cpuA", cpu, release), ("cpuB", cpu, keep),
                                     ("ab", release, keep)):
        failures, counts, worst = Counter(), Counter(), {}
        distinct = [set(), set(), set()]
        windows = 0
        for i, (image, x, y) in enumerate(zip(images, refs, measurements)):
            layer, metrics, errors = quality.compare(x, y, image, real)
            if name == "cpuA":
                strata[layer] += 1
            for seen, token in zip(distinct, signatures(y)):
                quality.check(token not in seen)
                seen.add(token)
            if name == "ab":
                if (metrics["max"] > .0001 or metrics["mean"] > .00001 or
                        metrics["flip"] > .00001 or metrics["iou"] < .999 or
                        metrics["sdfMaxPx"] > .5):
                    errors.append("drift")
                if i:
                    previous = keep[i-1][0]
                    region = (previous >= .8) & (x[0] <= .1)
                    if region.any():
                        windows += 1
                        metrics["bleed"] = float(abs(y[0][region] - x[0][region]).max())
                        if metrics["bleed"] > .001 or (y[0][region] >= .5).any():
                            errors.append("bleed")
            for key, value in metrics.items():
                fn = min if key in ("iou", "boundaryIoU") else max
                worst[key] = fn(worst.get(key, value), value)
                counts[key] += 1
            failures.update(errors)
        tests[name] = dict(worst=worst, counts=dict(counts), failures=dict(failures),
                           distinct=[len(group) for group in distinct], bleedRegions=windows)
    return dict(n=n, strata=dict(strata), comparisons=tests)
