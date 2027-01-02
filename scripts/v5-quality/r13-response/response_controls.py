"""Continuous primary strength and discontinuous crossing controls, fixed filtered inputs."""
import argparse
import json
from pathlib import Path

import numpy as np

from response import ARMS, restore, chart, prior
from pairs import rb, summarize, EPS, require, AXES, wings, old, pattern, groups
from signal_study import parameters


def checked(codes, phase, f):
    frames, info = restore(codes, phase, f)
    for image in frames:
        a = image.astype(float)
        require(0 < a.min() < a.max() < 1 and abs(a-f).max() <= .060+EPS
                and abs((a-f) @ chart.LUMA).max() <= 2e-6, "bounds")
    return frames, info


def cases(recipes):
    for g in recipes:
        dx, dy = AXES[g[0]]
        n = np.hypot(dx, dy)
        p = (dx*chart.X+dy*chart.Y)/n
        d = (dx*chart.Y-dy*chart.X-g[7]-g[12])/(n*g[11])
        vector = chart.RED if wings.color(g) == 1 else chart.PURPLE-chart.RED
        stripe = (g[10]*np.exp(-.5*d*d))[..., None]*vector
        noise = np.random.default_rng(g[9]).normal(0., .0015, stripe.shape)
        full, areas = pattern(g[:10], "full")
        gap = pattern(g[:10], "gap")[0]
        for sign in (0, 1, -1):
            for role, phase in old.LAYOUTS.items():
                yield (role, phase, p, stripe, sign*noise, full, gap, areas)


def sample(role, rgb):
    return old.sample_image(role, rgb[chart.ROI].astype("<f4"))[0]


def response(tint, recipes):
    records = []
    for role, phase, p, stripe, noise, full, gap, areas in cases(recipes):
        gray = np.repeat((full @ chart.LUMA)[..., None], 3, axis=2)[chart.ROI].astype("<f4")
        f = (gray+tint*chart.PURPLE).astype("<f4")
        for side in (-1, 1):
            values, targets = [], []
            for j in range(9):
                truth = gap+(j/8)*(full-gap)
                if j == 8:
                    truth = full
                raw = sample(role, truth+noise+(side*p >= 6)[..., None]*stripe)
                images, (_, _, prev, label) = checked(raw, phase, f)
                require(not prev and not label, "one-sided connection")
                values.append([prior.purple(a[areas["D"]].astype(float)) for a in images])
                targets.append(prior.purple(truth[chart.ROI][areas["D"]]))
            target = np.array(targets)
            result = {}
            for arm, v in zip(ARMS, np.asarray(values).transpose(1, 0, 2), strict=True):
                err = abs(v-target).mean(axis=1)
                diff = np.diff(v, axis=0)
                step = diff.mean(axis=1)
                half = np.diff(v[::4], axis=0)
                result[arm] = dict(reverse=int(np.sum(step < -EPS)),
                                   point=int(np.sum((diff < -EPS).any(axis=1))),
                                   flat=int(np.sum(abs(step) <= EPS)),
                                   down_gap=int(half[0].mean() < -EPS),
                                   down_full=int(half[1].mean() < -EPS),
                                   gap=float(err[0]), half=float(err[4]), full=float(err[8]),
                                   worst=float(err.max()), error=float(err.mean()),
                                   span=float(np.mean(v[-1]-v[0])),
                                   contrast=float(abs(diff-np.diff(target, axis=0)).mean()))
            records.append(result)
    require(len(records) == 192, "response coverage")
    changes = {}
    for arm in ARMS[1:]:
        changes[arm] = {}
        for key in ("gap", "half", "full", "error", "down_full", "reverse", "flat"):
            delta = np.array([r[arm][key]-r["T"][key] for r in records])
            changes[arm][key] = [int((delta < -EPS).sum()), int((delta > EPS).sum())]
    return dict(n=len(records), arms=summarize(records), changes=changes)


def stops():
    results = {}
    for role, phase, p, stripe, noise, full, gap, areas in cases(groups("rv6x")):
        f = ((full+gap)/2)[chart.ROI].astype("<f4")
        # The two opponent unit vectors both have a unit R-B difference.
        amp = abs(stripe[..., :1]-stripe[..., 2:])
        conflict = stripe*(p <= -6)[..., None]+(amp*chart.PURPLE-stripe)*(p >= 6)[..., None]
        for name, term in (("far", stripe*(abs(p) >= 6)[..., None]),
                           ("near", stripe*(abs(p) >= 4)[..., None]),
                           ("core", stripe*(abs(p) >= 2)[..., None]), ("rival", conflict),
                           ("center", stripe*(p != 0)[..., None])):
            v = (full+gap)/2+term+noise
            frames, (_, u, old_sign, new_sign) = checked(sample(role, v), phase, f)
            seg = areas["D"] & (abs(p[chart.ROI]) < (1e-6 if name == "center" else 2))
            if not seg.any():
                continue
            out = results.setdefault(name, dict(n=0, before=0, after=0, added=0, new=0))
            out["n"] += 1
            out["before"] += int(bool(old_sign))
            out["after"] += int(bool(new_sign))
            out["added"] += int(np.any(abs(rb(frames[2][seg])) > abs(rb(u[seg]))+EPS))
            out["new"] += int(np.any(abs(rb(frames[2][seg])) > abs(rb(frames[0][seg]))+EPS))
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--part", choices=("stops", "0", "1", "2", "3"), required=True)
    args = cli.parse_args()
    result = stops() if args.part == "stops" else response(int(args.part)*.001, parameters("rv8w"))
    print(result, flush=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=1)
        fp.write("\n")
