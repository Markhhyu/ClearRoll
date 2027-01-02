"""Post hoc observer for G5's seven evaluations. No edits to the estimator or fitted values."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

from wings import run
import chart
from joint_color import X, Y, NORMALS, crossing, direction
from local_report import inputs
from metrics import require, rms
from replay import old


def observe(raw, phase):
    i, p, *_ = direction(raw)
    dx, dy = NORMALS[i]
    k = dx*Y-dy*X
    channel = np.array(phase)[2*(Y % 2)+X % 2]
    samples = []

    def watch(frame, event, result):
        if event != "return" or frame.f_code.co_name != "project":
            return
        parent = frame.f_back
        if parent is None or parent.f_code is not crossing.__code__:
            return
        state = parent.f_locals
        amp = state["amp"]
        loss = rms(state["obs"]-amp*result[:, 0])
        samples.append([float(v) for v in (state["center"], state["width"], amp, loss)])

    require(sys.getprofile() is None, "profiling already in use")
    sys.setprofile(watch)
    try:
        stripe = crossing(raw, channel, p, k+36, np.hypot(dx, dy))
    finally:
        sys.setprofile(None)
    require(len(samples) == 7 and i == 1, "changed solver or direction")
    return dict(accepted=stripe is not None, steps=samples)


def trace(root):
    # Replay all five routes first. Selecting failure triplets cannot certify efficacy.
    report = run(root.resolve(strict=True), None)
    result = {}
    for role, phase in old.LAYOUTS.items():
        raw = inputs(root, role)[0]
        rows = {}
        missed = report[role]["classifier"]["mistakes"]
        for i in (30, 31, 32):
            r = observe(chart.tile(raw, i)[chart.ROI].astype(float)/65535., phase)
            require(r["accepted"] == (i not in missed), "different detection")
            rows[str(i)] = r
        result[role] = rows
    return dict(receipt=report["receipt"], cases=result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = trace(args.root)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=1)
        fp.write("\n")
