"""G6 grading contracts plus paired changes in the recovered line."""
from collections import Counter
from hashlib import sha256
import numpy as np

from signal_color import chart, ARMS, restore
from panels import wings
from assessment import comparisons
from edge_score import crop
from gap_study import measure, violations
from joint_study import detail
from metrics import EPS, require


def summary(now, previous):
    active, prior = set(map(tuple, now)), set(map(tuple, previous))
    return dict(count=len(active), added=len(active-prior), removed=len(prior-active),
                types=dict(Counter(x[-1] for x in sorted(active))))


def differences(values, prior):
    diff = np.asarray(values)-prior
    return [float(np.mean(values)), int((diff < -EPS).sum()), int((diff > EPS).sum())]


def score(raw, phase, entries, inputs, params, *, wing=False):
    o, _, f = inputs
    labels = [wings.CASES[i//3 % 3] if wing else row[0] for i, row in enumerate(entries)]
    images = [f.copy() for _ in ARMS]
    g3 = f.copy()
    errors, spill, factors = [], {k: [] for k in ARMS}, []
    for i, label in enumerate(labels):
        def tile(x):
            return chart.tile(x, i)[chart.ROI]
        args = tile(raw), phase, tile(f)
        result, (old, _, sign, weight, loss) = restore(*args)
        tile(g3)[:] = old
        for image, v in zip(images, result, strict=True):
            tile(image)[:] = v
        g = params[i//9]
        if wing:
            desired = wings.color(g) if label == "through" else 0
            if not desired:
                off = restore(*args, disable_crossing=True)[0]
                for key, a, b in zip(ARMS, result, off, strict=True):
                    if not np.array_equal(a, b):
                        spill[key].append(i)
        else:
            desired = (1 if label == "red" else -1) if len(g) == 13 else 0
        if sign != desired:
            errors.append(i)
        factors.append([weight, loss])
    ref = detail(f, entries, params, phase, raw)
    arms = {}
    anchor = {}
    for name, image in zip(ARMS, images, strict=True):
        change = float(abs(image.astype(float)-f).max())
        dy = (image.astype(float)-o) @ chart.LUMA
        peak = float(abs(dy).max())
        outside = max(float(abs(crop(dy, i)[~e[3]["W"]]).max()) for i, e in enumerate(entries))
        require(0 < image.min() < image.max() < 1 and change <= .060+EPS and peak <= 2e-6, "bounds")
        rows = measure([f, g3, image], entries, [0]*72)
        metrics = detail(image, entries, params, phase, raw)
        groups, misses = comparisons(rows, ref, metrics, labels, wing)
        orig = violations(rows, "F")
        extra = [[i, k] for i, d in enumerate(metrics) for k, v in d["extra"].items()
                 if v > ref[i]["extra"][k]+EPS]
        wrong = sum(d["wrong"] for d in metrics)
        rgb = [r["regions"]["D"]["G4"]["mae"] for r in rows]
        values = dict(rgb=rgb, **{k: [r["extra"][k] for r in metrics]
                                 for k in ("purple_mae", "cross_mae", "y_mae")})
        if name == "C":
            anchor = dict(original=orig, extra=extra, values=values)
        strata = {}
        for bucket, select in (("all", lambda g: True), ("weak", lambda g: g[5] <= .05),
                               ("single", lambda g: not g[8])):
            ids = [i for i in range(72) if select(params[i//9])]
            if ids:
                strata[bucket] = dict(n=len(ids), **{k: differences(np.array(v)[ids], np.array(anchor["values"][k])[ids])
                                                       for k, v in values.items()})
        arms[name] = dict(digest=sha256(image.tobytes()).hexdigest(), misses=misses, errors=errors,
                          spill=spill[name], wrong=wrong, original=summary(orig, anchor["original"]),
                          extra=summary(extra, anchor["extra"]), groups=groups, strata=strata,
                          dy=peak, outside=outside, change=change, native=max(d["native"] for d in metrics),
                          passed=not (orig or extra or misses or errors or wrong or spill[name]),
                          raw_checks=dict(original=orig, extra=extra, values=values))
    return dict(arms=arms, factors=factors, classifier=dict(errors=errors, wrong=arms["H"]["wrong"]),
                switch_pass=arms["H"]["passed"])


def compact(result):
    return {key: {k: v for k, v in arm.items() if k != "raw_checks"}
            for key, arm in result["arms"].items()}
