"""G5 comparison to G4, including off-target signals in all five legacy captures."""
import argparse
import json
from pathlib import Path

import numpy as np

import chart
from gap_regression import analytic
from joint_color import variants
from local_report import inputs, perturb
from metrics import EPS, require
from replay import HERE, old


def primary(codes, phase, f, *, wide=False):
    require(not wide, "no wide G5")
    frames, weights = variants(codes, phase, f)
    return frames[4], frames[2], weights[1]


def run(g2, g3):
    charts = {}
    original = json.loads((HERE/"gap-regression.json").read_bytes())
    for root in (g2/"gpu1", g2/"edges1", g2/"confirm1", g3/"rv4-batch", g3/"rv4s-batch"):
        results = {}
        for role, phase in old.LAYOUTS.items():
            raw, (_, d, f) = inputs(root, role)
            changes = []
            for i in range(72):
                def tile(frame):
                    return chart.tile(frame, i)[chart.ROI]
                frames, _ = variants(tile(raw), phase, tile(f))
                changes.append([float(abs(a.astype(float)-frames[2]).max()) for a in frames[3:]])
            values = np.array(changes)
            row = dict(peak=values.max(axis=0).tolist(), changed=(values > EPS).sum(axis=0).tolist(),
                       exact=(values == 0).sum(axis=0).tolist())
            if root.name == "confirm1":
                row["sensitivity"] = perturb(raw, phase, d, f, candidate=primary)
                row["unchanged"] = row["sensitivity"] == original["baseline"][root.name][role]["sensitivity"]
            results[role] = row
        charts[root.name] = results
    rows = [analytic(r, j/4, candidate=primary) for r in range(3) for j in range(5)]
    for new, previous in zip(rows, original["analytic"], strict=True):
        for name, area in new["areas"].items():
            for k in ("mean", "worst"):
                require(area[k][2] == previous["areas"][name][k][3], "G4 drift")
    return dict(charts=charts, analytic=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("g2", "g3", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    result = run(args.g2, args.g3)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, indent=2, allow_nan=False)
        fp.write("\n")
