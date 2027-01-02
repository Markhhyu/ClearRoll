"""Common G5 gates for held-out and development charts. Each arm uses the same masks."""
from collections import Counter
from hashlib import sha256

import numpy as np

from stable import ARMS, chart, variants
from panels import wings
from edge_score import crop
from gap_study import measure, violations, enough, REGIONS
from joint_study import detail
from metrics import EPS, require


def render(codes, phase, f):
    frames = [f]+[f.copy() for _ in range(2+len(ARMS))]
    info = []
    for i in range(72):
        def roi(a):
            return chart.tile(a, i)[chart.ROI]
        tile, trace = variants(roi(codes).copy(), phase, roi(f).copy())
        info.append(trace)
        for frame, values in zip(frames[1:], tile[1:], strict=True):
            roi(frame)[:] = values
    return frames, info


def comparisons(rows, ref, diagnostics, labels, wing):
    groups, misses = {}, []
    for case in dict.fromkeys(labels):
        indices = [i for i, k in enumerate(labels) if k == case]
        require(len(indices) == 24, "group")
        scores = {}
        for region in REGIONS:
            by_arm = np.array([[rows[i]["regions"][region][s]["mae"]
                                for s in ("F", "G3", "G4")] for i in indices])
            means = by_arm.reshape(8, 3, 3).mean(axis=0)
            if region != "W":
                for sign, values in zip((0, 1, -1), means, strict=True):
                    if not enough("half" if wing else case, region, values):
                        misses.append([case, region, sign])
            scores[region] = by_arm[:, -1].mean().item()
        for k in ref[indices[0]]["extra"]:
            values = [[records[i]["extra"][k] for records in (ref, diagnostics)]
                      for i in indices if k in diagnostics[i]["extra"]]
            scores[k] = float(np.mean(values, axis=0)[1])
            if case == "through" and k == "cross_mae":
                for sign, (f, x) in zip((0, 1, -1), np.array(values).reshape(8, 3, 2).mean(axis=0), strict=True):
                    if f <= EPS or x > .9*f:
                        misses.append([case, "cross", sign])
        scores["sign"] = [sum(diagnostics[i][a] for i in indices) for a in ("wrong", "total")]
        if "excess" in rows[indices[0]]["regions"]["D"]["G4"]:
            p = [rows[i]["regions"]["D"] for i in indices]
            scores["purple"] = [sum(d["G4"]["excess"] > EPS for d in p),
                                sum(d["G4"]["excess"] > d["F"]["excess"]+EPS for d in p)]
        for key, green in (("green", True), ("other", False)):
            obs = [(err, peak) for i in indices for g, err, peak in diagnostics[i]["strata"] if g == green]
            scores[key] = [len(obs), sum(peak > EPS for _, peak in obs), sum(err for err, _ in obs)]
        groups[case] = scores
    return groups, misses


def score(raw, phase, entries, inputs, params, *, wing=False):
    o, _, f = inputs
    frames, traces = render(raw, phase, f)
    _, g3, u, x, b, stable, c, t, j = frames
    labels = [wings.CASES[i//3 % 3] if wing else row[0] for i, row in enumerate(entries)]
    desired = []
    for i, kind in enumerate(labels):
        if wing:
            desired.append(wings.color(params[i//9]) if kind == "through" else 0)
        elif len(params[i//9]) == 13:
            desired.append(1 if kind == "red" else -1)
        else:
            desired.append(-1 if kind == "cross" else 0)
    ref = detail(f, entries, params, phase, raw)
    arms = {}
    delta = j.astype(float)-t
    require(abs(delta[..., ::2]-delta[..., 1:2]).max() <= EPS, "diagnostic chroma")
    require(abs((t[..., 0]-t[..., 2])-(c[..., 0]-c[..., 2])).max() <= EPS, "T changed R-B")
    for label, image, key in zip(ARMS, frames[3:], ("original", "b", "s", "c", "c", "c"), strict=True):
        change = float(abs(image.astype(float)-f).max())
        require(np.isfinite(image).all() and 0 < image.min() < image.max() < 1 and change <= .060+EPS, "range")
        dy = (image.astype(float)-o) @ chart.LUMA
        peak = float(abs(dy).max())
        require(label == "J" or peak <= 2e-6, "luminance drift")
        outside = max(float(abs(crop(dy, i)[~e[3]["W"]]).max()) for i, e in enumerate(entries))
        # G4 is the slot for the arm being graded, never a source of ground truth.
        rows = measure([f, g3, image], entries, [0]*72)
        stats = detail(image, entries, params, phase, raw)
        groups, misses = comparisons(rows, ref, stats, labels, wing)
        original = violations(rows, "F")
        extra = [[i, k] for i, d in enumerate(stats) for k, v in d["extra"].items()
                 if v > ref[i]["extra"][k]+EPS]
        errors = [i for i in range(72) if traces[i][key] != desired[i]]
        wrong = sum(d["wrong"] for d in stats)
        # C must equal U on one-wing sites. T/J compare with the same coordinate
        # operation after disabling the crossing, independently of any label.
        spill = []
        if wing:
            for i in range(72):
                if desired[i]:
                    continue
                if label in ("T", "J"):
                    ref_frame = no_crossing(raw, phase, f, i)[int(label == "J")]
                else:
                    ref_frame = crop(u, i)
                if not np.array_equal(crop(image, i), ref_frame):
                    spill.append(i)
        arms[label] = dict(digest=sha256(image.tobytes()).hexdigest(), misses=misses, errors=errors,
                           spill=spill, wrong=wrong, original=original, extra=extra, groups=groups,
                           dy=peak, outside=outside, change=change, native=max(d["native"] for d in stats),
                           passed=not (original or extra or misses or errors or wrong or spill or peak > 2e-6))
    return dict(arms=arms, traces=traces, classifier=dict(errors=arms["C"]["errors"], wrong=arms["C"]["wrong"]),
                switch_pass=arms["C"]["passed"])


def no_crossing(raw, phase, f, i):
    from joint_color import estimate, separate
    from local_color import X, Y, NORMALS, direction
    from stable import coordinate
    codes = chart.tile(raw, i)[chart.ROI]
    src = chart.tile(f, i)[chart.ROI]
    values = codes.astype(float)/65535.
    axis, p, *_ = direction(values)
    g4 = separate(codes, phase, src)[0]
    if axis >= 4:
        return g4, g4
    dx, dy = NORMALS[axis]
    channel = np.array(phase)[2*(Y % 2)+X % 2]
    u, joint, _ = estimate(values, channel, phase, src, g4, dx*Y-dy*X+36, None)
    shift = (joint.astype(float)-u) @ chart.LUMA
    return coordinate(u, src.astype(float), shift, p)


def compact(result):
    arms = {}
    for label, arm in result["arms"].items():
        fields = {k: v for k, v in arm.items() if k not in ("original", "extra")}
        for name in ("original", "extra"):
            base = set(map(tuple, result["arms"]["X"][name]))
            now = set(map(tuple, arm[name]))
            fields[name] = dict(count=len(now), removed=len(base-now), added=len(now-base),
                                types=dict(Counter(item[-1] for item in sorted(now))))
        arms[label] = fields
    traces = result["traces"]
    fit = {}
    for key in ("B", "S"):
        paths = [t[key] for t in traces if t[key]]
        fit[key] = dict(count=len(paths), improved=sum(s[-1][0] < s[0][0]-1e-12 for s in paths),
                        rises=sum(v[0] > u[0]+1e-12 for s in paths for u, v in zip(s, s[1:])),
                        end_worse=sum(s[-1][0] > s[0][0]+1e-12 for s in paths),
                        side_worse=[sum(s[-1][j] > s[0][j]+1e-12 for s in paths) for j in (1, 2)])
    return dict(arms=arms, fit=fit)
