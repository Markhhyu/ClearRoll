"""Post-hoc attribution of RV8 changes. Inputs are the two verified G7 batches."""
import argparse
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"r13-signal"))
from signal_study import report, old, load, parameters, crossing_chart, wings
from signal_color import restore, chart, profile, main_loss, direction, NORMALS, X, Y
from local_report import inputs
from metrics import EPS, require


def compare(raw_report, summary):
    for baseline, arm in (("C", "M"), ("M", "H"), ("H", "D")):
        print(baseline, "to", arm)
        for key in ("rgb", "purple_mae", "cross_mae"):
            pairs = []
            for role in old.LAYOUTS:
                records = raw_report[role]["arms"]
                def values(name):
                    require(records[name]["digest"] == summary[role]["arms"][name]["digest"], "digest")
                    return np.array(records[name]["raw_checks"]["values"][key])
                pairs.extend((v, role, i) for i, v in enumerate(values(arm)-values(baseline)))
            delta = np.array([v for v, _, _ in pairs])
            print(key, int((delta < -EPS).sum()), int((delta > EPS).sum()), "max", *max(pairs))


def inspect_primary(raw, phase, region):
    """Right-only controls. Reconstruct the native loss statistic before limiting RGB."""
    index, p, *_ = direction(raw)
    dx, dy = NORMALS[index]
    ix = dx*Y-dy*X+36
    ch = np.array(phase)[2*(Y % 2)+X % 2]
    fitted = profile(raw, phase, p, ch)
    if fitted is None:
        print("untrusted template", index)
        return
    band, _, delta, trust, noise = fitted
    h = band*chart.PURPLE[ch]*(abs(p) <= 4)
    loss = main_loss(ix, h, delta, noise, np.zeros_like(raw), np.zeros(73))
    for k in np.unique(ix[region]):
        sites = ix == k
        energy = np.sum(h[sites]**2)
        slope = np.sum(h[sites]*delta[sites])/max(energy, 1.e-15)
        support = np.sqrt(energy)/(1.12*noise)
        print("native k, channels, trust, noise, raw deficit, support, z, selected",
              k-36, np.unique(ch[sites]), trust, noise, slope, support, slope*support, loss[k])


def bounds(name, folder):
    groups = parameters(name)
    _, scenes = (wings.chart_data if name == "rv8w" else crossing_chart)(groups)
    observations, failed = [], []
    for role, phase in old.LAYOUTS.items():
        raw, (o, _, f) = inputs(folder, role)
        for i, (_, _, truth, zones) in enumerate(scenes):
            def tile(x):
                return chart.tile(x, i)[chart.ROI]
            mask = zones["D"]
            target = truth[mask]
            frames, info = restore(tile(raw), phase, tile(f))
            error = frames[-1][mask].astype(float)-target
            y = error @ chart.LUMA
            original = (tile(o)[mask]-target) @ chart.LUMA
            floor = np.maximum(0., abs(original)-2.e-6)/(3*max(chart.LUMA))
            require(np.all(abs(error).mean(axis=1)+1.e-12 >= floor), "Y bound")
            if name == "rv8w" and role == "BGGR" and i % 9 == 7:
                # Positive perturbation, right-only stripe on a half-color main line.
                def mae(v):
                    return abs(v[mask].astype(float)-target).mean()
                def purple(a):
                    return np.maximum(np.minimum(a[:, 0], a[:, 2])-a[:, 1], 0.)
                p_err = abs(purple(frames[-1][mask].astype(float))-purple(target)).mean()
                row = [mae(tile(f)), *(mae(v) for v in frames), p_err, abs(y).mean(),
                       abs(error-y[:, None]).mean(), floor.mean()]
                require(not info[2], "one-sided crossing")
                failed.append(row)
                print(i, "F C M H D P Y exact-Y floor", *(f"{v:.8f}" for v in row))
                inspect_primary(tile(raw).astype(float)/65535., phase, mask)
            observations.append([abs(error).mean(), abs(error-y[:, None]).mean(),
                                 abs(y).mean(), floor.mean()])
    if name == "rv8w":
        require(len(failed) == 8, "coverage")
        means = np.mean(failed, axis=0)
        require(np.all(means[1:5] > .9*means[0]), "failure")
        print("mean", *means, "limit", .9*means[0])
    print("D arm: RGB MAE, exact Y, exact chroma, lower bound", *np.mean(observations, axis=0))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rv8", type=Path)
    parser.add_argument("rv8w", type=Path)
    args = parser.parse_args()
    verified = report(args.rv8.resolve(), args.rv8w.resolve())
    for name, folder in (("rv8", args.rv8), ("rv8w", args.rv8w)):
        print(name)
        compare(load(folder/"report.json"), verified[name])
        bounds(name, folder)
