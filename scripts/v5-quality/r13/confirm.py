"""Fresh, label-blind confirmation. Only the V veto and the midpoint replace the prior switch."""
import argparse
from pathlib import Path

import numpy as np

import chart
from discriminator import AXES, estimate
from edge_scene import panel
from edge_score import grade
from edges import series
from metrics import require
from rival import residual


def decide(crop, phase):
    record = estimate(crop, phase)
    if record["label"] == "V":
        alt = residual(crop, phase, record["direction"], tied=False)
        record["independent_shift"] = alt
        if alt-record["v"][0] < .001:
            record["label"] = "?"
    return record


def verdict(labels):
    groups = {}
    passed = True
    for k, kind in enumerate("VCU"):
        for key, signs in (("clean", (0,)), ("positive", (1,)), ("negative", (2,)), ("noisy", (1, 2))):
            seq = [labels[start + k*3 + sign] for start in range(0, 72, 9) for sign in signs]
            v, c = seq.count("V"), seq.count("C")
            groups[key+kind] = [v, c, seq.count("?")]
            require(sum(groups[key+kind]) == len(seq), "label")
            if key in ("clean", "noisy"):
                if kind == "U":
                    passed &= v == 0
                else:
                    good, bad = (v, c) if kind == "V" else (c, v)
                    passed &= good >= .75*len(seq) and bad == 0
    return dict(groups=groups, passed=passed)


def evaluate(codes, phase, entries, frames):
    choices = [decide(chart.tile(codes, i)[chart.ROI], phase) for i in range(72)]
    decision = verdict([row["label"] for row in choices])
    return grade(codes, entries, frames, choices, decision, midpoint=True)


def generate(configs):
    require(len(configs) == 8 and sorted(row[0] for row in configs) == [0, 0, 1, 1, 2, 2, 3, 3], "normals")
    return generate_panel(configs, AXES)


def generate_panel(configs, normals):
    image = np.empty(chart.SHAPE, dtype="<f4")
    entries = []
    for axis, params, channel, factor, seed in configs:
        noise = np.random.Generator(np.random.PCG64(seed)).normal(0., .0015, (72, 72, 3))
        for kind in "VCU":
            rgb, truth, u = panel(axis, params, "C" if kind == "U" else kind, normals=normals)
            if kind == "U":
                lo, hi, _, width, peak, _ = params
                delta = factor*peak*width/(hi-lo)
                require(channel in ("R", "B") and .2 <= factor <= .8, "smaller channel")
                rgb[..., 0 if channel == "R" else 2] = lo+(hi-lo)*np.clip(.5+(u+delta)/width, 0., 1.)
            for sign in (0, 1, -1):
                chart.tile(image, len(entries))[:] = rgb+sign*noise
                entries.append((axis, kind, sign, rgb+sign*noise, truth, u))
    require(np.isfinite(image).all() and 0 < image.min() < image.max() < 1, "signal bounds")
    return image, entries


def run(root, build):
    from confirm_sealed import CONFIGS
    return series(root, build, *generate(CONFIGS), evaluate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--capture", type=Path, metavar="BUILD")
    args = parser.parse_args()
    run(args.batch.resolve(), args.capture.resolve(strict=True) if args.capture else None)
