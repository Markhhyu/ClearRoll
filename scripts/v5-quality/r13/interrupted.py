"""Mechanism check only. Analytic fully desaturated input, no simulated GPU claim."""
import argparse
import json
from pathlib import Path

import numpy as np

import chart
from discriminator import AXES
from edge_scene import BASE, panel
from local_color import POS, fit, observations, restore
from metrics import EPS, require
from replay import old


def check_support(codes, phase, info, zone):
    """Within the core the distance taper must be inactive, isolating local mismatch."""
    if info["confidence"] == 0:
        return
    p = POS[info["axis"]]*(-1 if info["reverse"] else 1)
    raw = codes.astype(float)/65535.
    args = (*observations(raw, phase, p), raw[p <= -6].mean(), raw[p >= 6].mean())
    _, weights, params = fit(*args, color=True)
    require(abs(p[zone]-weights @ params[:, 0]).max() <= 2., "distance taper active")


def study(radius, fraction):
    trials = []
    idle = 0
    for axis, (dx, dy) in enumerate(AXES):
        t = ((dx*chart.Y-dy*chart.X)/np.hypot(dx, dy))[chart.ROI]
        for params in BASE:
            rgb, _, u = panel(axis, params, "V")
            gray = panel(axis, params, "gray")[0][chart.ROI]
            truth = rgb[chart.ROI].copy()
            gap = abs(t) <= radius
            truth[gap] = gray[gap]+fraction*(truth[gap]-gray[gap])
            core = abs(u[chart.ROI]) <= 1.5
            f = gray.astype("<f4")
            for role, phase in old.LAYOUTS.items():
                codes = old.sample_image(role, truth.astype("<f4"))[0]
                local, record = restore(codes, phase, f)
                whole, other = restore(codes, phase, f, uniform=True)
                require(record == other, "different fits")
                check_support(codes, phase, record, core)
                idle += int(max(abs(a[core]-f[core]).max() for a in (whole, local)) <= EPS)

                def score(a):
                    e = abs(a-truth)
                    return [e[core & gap].mean(), e[core & ~gap].mean(), e[core & gap].max()]
                trials.append([score(a) for a in (f, whole, local)])
    require(len(trials) == 32 and np.isfinite(trials).all(), "coverage")
    values = np.array(trials)
    base, uniform, local = values.transpose(1, 2, 0)
    better = (local[0]+EPS < uniform[0]) & (local[1] <= uniform[1]+EPS)
    return dict(radius=radius, retained=fraction, mean=values.mean(axis=0).tolist(),
                wins=int(better.sum()), worse_inside=int((local[0] > uniform[0]+EPS).sum()),
                worse_outside=int((local[1] > uniform[1]+EPS).sum()),
                peak_regressions=[int((v[2] > base[2]+EPS).sum()) for v in (uniform, local)],
                worst_inside=values[:, :, 2].max(axis=0).tolist(),
                both_idle=idle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    results = [study(radius, step/4) for radius in range(3) for step in range(5)]
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(results, fp, allow_nan=False, indent=2)
        fp.write("\n")
