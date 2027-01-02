"""Four primary states and one-sided interference, at fixed neutral or weakly tinted F."""
import argparse
import json
from pathlib import Path

import numpy as np

from weak_color import restore, chart, prior
from signal_study import parameters, old, wings
from joint_scene import pattern
from pairs import AXES, rb, summarize, EPS, require


def trials():
    for g in parameters("rv8w"):
        dx, dy = AXES[g[0]]
        n = np.hypot(dx, dy)
        p = (dx*chart.X+dy*chart.Y)/n
        d = (dx*chart.Y-dy*chart.X-g[7]-g[12])/(n*g[11])
        vector = chart.RED if wings.color(g) == 1 else chart.PURPLE-chart.RED
        stripe = (g[10]*np.exp(-.5*d*d))[..., None]*vector
        noise = np.random.default_rng(g[9]).normal(0., .0015, chart.X.shape+(3,))
        base, areas = pattern(g[:10], "full")
        gray = np.repeat((base @ chart.LUMA)[..., None], 3, axis=2)
        states = [gray, *(pattern(g[:10], t)[0] for t in ("gap", "half", "full"))]
        for sign in (0, 1, -1):
            for role, phase in old.LAYOUTS.items():
                for side in (-1, 1):
                    term = sign*noise+(p*side >= 6)[..., None]*stripe
                    codes = [old.sample_image(role, (v+term)[chart.ROI].astype("<f4"))[0] for v in states]
                    yield codes, phase, gray[chart.ROI].astype("<f4"), areas["D"], states


def controls(*, tinted=False):
    rows = []
    for codes, phase, f, mask, states in trials():
        if tinted:
            f = (f+.003*chart.PURPLE).astype("<f4")
        item, previous = {}, None
        for key, raw, target in zip(("gray", "gap", "half", "full"), codes, states, strict=True):
            frames, (_, u, label, _, _) = restore(raw, phase, f)
            expected = prior.purple(target[chart.ROI][mask])
            for arm, a in zip(("M", "T"), frames[::3], strict=True):
                v = a.astype(float)
                require(0. < v.min() < v.max() < 1. and abs(v-f).max() <= .060+EPS
                        and abs((v-f) @ chart.LUMA).max() <= 2e-6, "bounds")
                value = prior.purple(v[mask])
                step = value-previous[arm] if previous is not None else None
                item[key+"-"+arm] = dict(error=float(abs(value-expected).mean()), accepted=int(bool(label)),
                                         spill=int(np.any(abs(rb(v[mask])) > abs(rb(u[mask]))+EPS)),
                                         reverse=int(step is not None and step.mean() < -EPS),
                                         any_reverse=int(step is not None and np.any(step < -EPS)))
            a, b = (prior.purple(t[mask].astype(float)) for t in frames[::3])
            item[key+"-changes"] = dict(added=int(np.any(b > a+EPS)),
                                        worse=int(abs(b-expected).mean() > abs(a-expected).mean()+EPS),
                                        changed=int(not np.array_equal(frames[0], frames[-1])))
            previous = None if key == "gray" else dict(M=a, T=b)
        rows.append(item)
    require(len(rows) == 192, "coverage")
    return dict(n=len(rows), results=summarize(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tinted", action="store_true")
    args = parser.parse_args()
    result = controls(tinted=args.tinted)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=1)
        fp.write("\n")
