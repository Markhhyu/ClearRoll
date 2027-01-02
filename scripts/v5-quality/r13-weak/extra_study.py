"""Controlled G7 center pairs with a second synthetic observation."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np

from companion import prepare, combine, chart
from pairs import band, rb, summarize, old, wings, groups, pattern, AXES, require, EPS


def scenes(recipes):
    for g in recipes:
        base, areas = pattern(g[:10], "half")
        dx, dy = AXES[g[0]]
        p = dx*chart.X+dy*chart.Y
        mask = areas["D"] & (p[chart.ROI] == 0)
        if not mask.any():
            continue
        d = (dx*chart.Y-dy*chart.X-g[7]-g[12])/(np.hypot(dx, dy)*g[11])
        vector = chart.RED if wings.color(g) == 1 else chart.PURPLE-chart.RED
        stripe = (g[10]*np.exp(-.5*d*d))[..., None]*vector
        targets = (base+(p != 0)[..., None]*stripe, base+stripe)
        f = base[chart.ROI].astype("<f4")
        first = np.random.default_rng(g[9]).normal(0., .0015, base.shape)
        second = np.random.default_rng([g[9], 8]).normal(0., .0015, base.shape)
        for sign in (0, 1, -1):
            for role, phase in old.LAYOUTS.items():
                def sample(rgb):
                    return old.sample_image(role, rgb[chart.ROI].astype("<f4"))[0]
                sources = [prepare(sample(t+sign*first), phase, f) for t in targets]
                # Always independent noise on the second frame. Misalignment
                # is injected before cropping. The rolled boundary is excluded.
                yield (sources, [t+second for t in targets], mask, rb(stripe[chart.ROI][mask]),
                       (dy, dx), (dx, -dy))


def observe(source, second, mode, normal, tangent):
    phase = source["phase"]
    if mode == "copy":
        return source["codes"], tuple(phase)
    offset = {"same": 0, "x": 1, "y": 2, "xy": 3}.get(mode, source["request"])
    dest = tuple(phase[i ^ offset] for i in range(4))
    name = next(k for k, v in old.LAYOUTS.items() if tuple(v) == dest)
    shift = {"normal": normal, "tangent": tangent}.get(mode, (0, 0))
    image = np.roll(second, shift, axis=(0, 1))[chart.ROI]
    return old.sample_image(name, image.astype("<f4"))[0], dest


def check(output, first):
    v = output.astype(float)
    f = first["f"]
    require(0. < v.min() < v.max() < 1. and abs(v-f).max() <= .060+EPS
            and abs((v-f) @ chart.LUMA).max() <= 2e-6, "bounds")


def evaluate(case):
    sources, seconds, mask, y, normal, tangent = case
    subset = band(sources[0]["codes"].astype(int)-sources[1]["codes"])
    if subset == "same":
        require(sources[0]["request"] == sources[1]["request"], "adaptive phase")
    near = abs(y) >= abs(y).max()/2
    u = rb(sources[0]["u"][mask])
    result = {}
    for mode in ("copy", "same", "x", "y", "xy", "adaptive", "normal", "tangent"):
        obs, outputs, changes, choices = [], [], [], []
        for src, second in zip(sources, seconds, strict=True):
            codes, phase = observe(src, second, mode, normal, tangent)
            out, choice = combine(src, codes, phase)
            check(out, src)
            obs.append((codes, phase))
            changes.append(int(not np.array_equal(out, src["h"])))
            choices.append(choice)
            outputs.append(out)
        joint = subset == "same" and obs[0][1] == obs[1][1] and np.array_equal(obs[0][0], obs[1][0])
        a, b = (rb(v[mask]) for v in outputs)
        worst = max(abs(a).max(), abs(b-y).max())
        if joint:
            require(np.array_equal(*outputs) and worst+EPS >= abs(y).max()/2, "same observations")
        if mode == "copy":
            require(not any(changes), "duplicate")
        response = b[near]*np.sign(y[near])
        result[mode] = dict(joint=int(joint), changed=sum(changes), acted=sum(v != "keep" for v in choices),
                            false_gap=int(choices[1] == "gap"), false_through=int(choices[0] == "through"),
                            added=int(np.any(abs(a) > abs(u)+EPS)), reverse=int(np.any(response < -EPS)),
                            missed=int(np.any(response <= EPS)), absent=float(abs(a).max()),
                            through=float(abs(b-y).max()), worst=float(worst),
                            half_distance=float(abs(y).max()/2))
    return subset, result


def study(recipes):
    rows = defaultdict(list)
    for case in scenes(recipes):
        subset, item = evaluate(case)
        rows[subset].append(item)
    return {name: dict(n=len(r), arms=summarize(r)) for name, r in rows.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reserved", action="store_true")
    args = parser.parse_args()
    if args.reserved:
        from weak_run import parameters
        result = {name: study(parameters(name)) for name in ("rv9", "rv9w")}
    else:
        result = {"rv6x": study(groups("rv6x"))}
        require([result["rv6x"][k]["n"] for k in ("same", "one", "distinct")] == [7, 11, 66], "G7")
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=1)
        fp.write("\n")
