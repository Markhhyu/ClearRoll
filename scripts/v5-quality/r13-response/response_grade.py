"""G9 comparisons against G8 T, with native single-row strata."""
from hashlib import sha256
import numpy as np

from response import chart, ARMS, restore
from panels import wings
from assessment import comparisons
from edge_score import crop
from gap_study import measure, violations
from joint_study import detail
from metrics import EPS, require
from grading import summary, differences, compact


from weak_grade import diagonal


def score(raw, phase, entries, inputs, params, *, wing=False):
    o, _, f = inputs
    labels = [wings.CASES[i//3 % 3] if wing else row[0] for i, row in enumerate(entries)]
    images = [f.copy() for _ in ARMS]
    g3 = f.copy()
    errors, spill, factors = {k: [] for k in ARMS}, {k: [] for k in ARMS}, []
    for i, label in enumerate(labels):
        def tile(x):
            return chart.tile(x, i)[chart.ROI]
        args = tile(raw), phase, tile(f)
        trace = {}
        result, (old, _, sign, new) = restore(*args, trace=trace)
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
        for arm in ARMS:
            if (sign if arm == "T" else new) != desired:
                errors[arm].append(i)
        factors.append([sign, new, trace])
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
        if name == "T":
            anchor = dict(original=orig, extra=extra, values=values)
        strata = {}
        for bucket, select in (("all", lambda g: True), ("weak", lambda g: g[5] <= .05),
                               ("single", lambda g: not g[8]),
                               ("weak_single", lambda g: not g[8] and g[5] <= .05),
                               ("green", lambda g: diagonal(g, phase) == 1),
                               ("rb", lambda g: diagonal(g, phase) == -1)):
            ids = [i for i in range(72) if select(params[i//9])]
            if ids:
                strata[bucket] = dict(n=len(ids), **{k: differences(np.array(v)[ids], np.array(anchor["values"][k])[ids])
                                                       for k, v in values.items()})
        bounds = {}
        if wing:
            for case in ("left", "right"):
                for sign in (0, 1, -1):
                    batch = []
                    for i, (_, perturb, truth, masks) in enumerate(entries):
                        if labels[i] != case or perturb != sign:
                            continue
                        mask = masks["D"]
                        e = crop(image, i)[mask].astype(float)-truth[mask]
                        y = e @ chart.LUMA
                        # True gray and an intentional Y departure are diagnostics only.
                        limited = e-np.clip(y, -.002, .002)[:, None]
                        batch.append([rows[i]["regions"]["D"][k]["mae"] for k in ("F", "G4")]
                                     + [abs(y).mean(), abs(e-y[:, None]).mean(), abs(limited).mean()])
                    bounds[case+"/"+str(sign)] = np.mean(batch, axis=0).tolist()
        added = sorted(set(map(tuple, orig))-set(map(tuple, anchor["original"])))
        arms[name] = dict(bounds=bounds, new_noise=[list(a) for a in added if a[-1] in ("noise", "bias")],
                          digest=sha256(image.tobytes()).hexdigest(), misses=misses, errors=errors[name],
                          spill=spill[name], wrong=wrong, original=summary(orig, anchor["original"]),
                          extra=summary(extra, anchor["extra"]), groups=groups, strata=strata,
                          dy=peak, outside=outside, change=change, native=max(d["native"] for d in metrics),
                          passed=not (orig or extra or misses or errors[name] or wrong or spill[name]),
                          raw_checks=dict(original=orig, extra=extra, values=values))
    return dict(arms=arms, factors=factors, classifier=dict(errors=errors["P"], wrong=arms["P"]["wrong"]),
                switch_pass=arms["P"]["passed"])
