"""Post-hoc localization on RV7. An oracle decomposition, never an input to G6."""
import argparse
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"r13-stable"))

from study import run
from panels import make, parameters, old, wings
from stable import chart, variants
from local_report import inputs
from metrics import require


def focus(root, name, role, labels):
    panel = run(name, root)
    actual = [(r, *m) for r in old.LAYOUTS for m in panel[r]["arms"]["C"]["misses"]]
    require(actual == [(role, label, "D", -1) for label in labels], "unexpected failures")
    _, scenes = make(name, parameters(name))
    codes, (o, _, f) = inputs(root, role)
    for label in labels:
        print(name, role, label)
        diagnose(codes, o, f, scenes, role, label)


def diagnose(codes, o, f, scenes, role, case):
    columns = "F G3 X S C T J perfect_Y perfect_chroma Y_floor P_error RB_error"
    print("tile", columns)
    rows = []
    for i, (label, sign, ref, areas) in enumerate(scenes):
        if label == "half":
            label = wings.CASES[(i//3) % 3]
        if (label, sign) != (case, -1):
            continue

        def tile(frame):
            return chart.tile(frame, i)[chart.ROI]
        arrays, _ = variants(tile(codes), old.LAYOUTS[role], tile(f))
        mask = areas["D"]
        errors = [v[mask].astype(float)-ref[mask] for v in arrays]
        current = errors[6]
        y = current @ chart.LUMA
        base = (tile(o)[mask]-ref[mask]) @ chart.LUMA
        floor = np.maximum(abs(base)-2e-6, 0.)/(3*max(chart.LUMA))
        rb = current[:, 0]-current[:, 2]
        v = arrays[6][mask].astype(float)
        p = np.maximum(np.minimum(v[:, 0], v[:, 2])-v[:, 1], 0.)
        truth = ref[mask]
        p -= np.maximum(np.minimum(truth[:, 0], truth[:, 2])-truth[:, 1], 0.)
        row = [abs(errors[m]).mean() for m in (0, 1, 3, 5, 6, 7, 8)]
        row.extend([abs(current-y[:, None]).mean(), abs(y).mean(), floor.mean(), abs(p).mean(), abs(rb).mean()])
        print(i, *(f"{v:.8f}" for v in row))
        rows.append(row)
    require(len(rows) == 8, "group size")
    mean = np.mean(rows, axis=0)
    print("mean", *(f"{v:.8f}" for v in mean))
    # G5 uses G3 for the fully missing segment and F for a half-color segment.
    limit = .9*mean[1 if case == "blue" else 0]
    require(mean[4] > limit, "failure did not reproduce")
    print("limit", limit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rv7", type=Path)
    parser.add_argument("rv7w", type=Path)
    args = parser.parse_args()
    focus(args.rv7.resolve(), "rv7", "GBRG", ["blue"])
    focus(args.rv7w.resolve(), "rv7w", "GRBG", ["left", "right"])
