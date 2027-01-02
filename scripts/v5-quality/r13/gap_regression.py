"""R-13 G4. Compare to original immutable receipts before examining new panels."""
import argparse
import json
from pathlib import Path

import numpy as np

import chart
from discriminator import AXES
from edge_scene import BASE, panel
from gap_color import separate
from gap_scene import masks
from gap_study import apply
import interrupted
from local_report import inputs, perturb, regress, summarize
from local_color import restore
from metrics import EPS, require
from replay import HERE, old


def analytic(radius, fraction, *, wide=False, candidate=separate):
    regions = {key: [] for key in ("D", "L", "R", "A")}
    strengths = []
    for axis, (dx, dy) in enumerate(AXES):
        distance = dx*chart.Y-dy*chart.X
        last = int(np.floor(radius*np.hypot(dx, dy)))
        for params in BASE:
            gray = panel(axis, params, "gray")[0][chart.ROI]
            source, _, u = panel(axis, params, "V")
            truth = source[chart.ROI].copy()
            inside = abs(distance[chart.ROI]) <= last
            truth[inside] = gray[inside]+fraction*(truth[inside]-gray[inside])
            f = gray.astype("<f4")
            areas = masks(u[chart.ROI], distance[chart.ROI], last)
            for role, phase in old.LAYOUTS.items():
                codes = old.sample_image(role, truth.astype("<f4"))[0]
                new, local, weight = candidate(codes, phase, f, wide=wide)
                whole = restore(codes, phase, f, uniform=True)[0]
                strengths.append(weight)
                require(0 < new.min() < new.max() < 1
                        and abs((new.astype(float)-f) @ chart.LUMA).max() <= 2e-6, "output")
                for key, rows in regions.items():
                    errors = abs(np.stack([f, whole, local, new])[:, areas[key]]-truth[areas[key]])
                    rows.append([errors.mean(axis=(1, 2)), errors.max(axis=(1, 2))])
    scores = {}
    for key, rows in regions.items():
        require(len(rows) == 32, "coverage")
        mae, peak = np.asarray(rows).transpose(1, 0, 2)
        scores[key] = dict(mean=mae.mean(axis=0).tolist(), worst=peak.max(axis=0).tolist(),
                           worse_mae=(mae[:, 3:]-mae[:, :3] > EPS).sum(axis=0).tolist(),
                           worse_peak=(peak[:, 3:]-peak[:, :3] > EPS).sum(axis=0).tolist(),
                           peak_over_gray=(peak-peak[:, :1] > EPS).sum(axis=0).tolist())
    return dict(radius=radius, retained=fraction, active=sum(w > 0 for w in strengths), areas=scores)


def legacy(g2, g3):
    original = [interrupted.study(r, step/4) for r in range(3) for step in range(5)]
    require(original == json.loads((HERE/"interrupted.json").read_bytes()), "old interruption drift")
    atlas = dict(regression=regress(g2))
    for name in ("rv4", "rv4s"):
        atlas[name] = summarize(name, g3/(name+"-batch"))
    require(atlas == json.loads((HERE/"local-evidence.json").read_bytes()), "old scores drift")
    results = {}
    for root in (g2/"gpu1", g2/"edges1", g2/"confirm1", g3/"rv4-batch", g3/"rv4s-batch"):
        rows = {}
        for role, phase in old.LAYOUTS.items():
            codes, (_, d, f) = inputs(root, role)
            (_, g3_frame, g4_frame), weights = apply(codes, phase, f)
            require(g4_frame.tobytes() == g3_frame.tobytes(), "legacy G3 changed")
            rows[role] = dict(active=sum(w > 0 for w in weights), identical=True)
            if root.name == "confirm1":
                measured = perturb(codes, phase, d, f, candidate=separate)
                require(measured == atlas["regression"][role]["sensitivity"], "sensitivity")
                rows[role]["sensitivity"] = measured
        results[root.name] = rows
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--legacy", nargs=2, type=Path, metavar=("G2", "G3"))
    args = parser.parse_args()
    report = {}
    if args.legacy:
        report["baseline"] = legacy(*(p.resolve(strict=True) for p in args.legacy))
    for key in ("analytic", "wide"):
        report[key] = [analytic(r, step/4, wide=key == "wide") for r in range(3) for step in range(5)]
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(report, fp, indent=2, allow_nan=False)
        fp.write("\n")
