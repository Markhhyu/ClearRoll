"""Reproduce the fixed RV3 decision and derive necessary bounds without fitting weights."""
import argparse
import json
from pathlib import Path

import numpy as np

import chart
import confirm
from confirm_sealed import CONFIGS
from edge_score import crop
from g2_report import load, read, resources
from metrics import EPS, require, rms
from model import opponents
from replay import digest, old


def bounds(rows, d, f, entries):
    baseline, changes, limits = [], [], []
    for i in range(0, 72, 9):
        mask = abs(entries[i][-1][chart.ROI]) <= 3.5
        labels = "".join(r["choice"]["label"] for r in rows[i:i+3])
        diff = crop(d, i)[mask]-crop(f, i)[mask]
        baseline.append(rows[i]["F"]["mae"])
        changes.append(float(abs(diff).mean()) if labels[0] == "V" else 0.)
        # The two noisy frames both stay at F. Changing the clean output alone
        # moves the bias vector by weight * opponents(D-F).
        if labels[0] == "V" and "V" not in labels[1:]:
            b = rows[i]["pairF"]["bias"]
            length = rms(opponents(diff))
            if length > 0:
                limits.append([i, b, length, (2*b+EPS)/length])
    return dict(clean_required=float(.1*np.mean(baseline)/np.mean(changes)) if any(changes) else None,
                bias_caps=limits)


def summary(root):
    results = confirm.run(root, None)
    _, entries = confirm.generate(CONFIGS)
    plan = load(root/"plan.json")
    report = dict(source=plan["source"], atlas=plan["atlas"], receipt=digest(root/"complete.json"),
                  guard=resources(root, ["atlas-"+r for r in old.ORDER]),
                  reference_max=max(max(r["drift"]) for r in results.values()),
                  y_max=max(r["max_y"] for r in results.values()),
                  sample_max=max(r["sample"] for r in results.values() if r["sample"] is not None))
    for role in old.LAYOUTS:
        result = results[role]
        rows = result["rows"]
        require(len(rows) == 72, "coverage")
        d, f = read(root, role, "denoise"), read(root, role, "both")
        fails = []
        for i, kind in result["failures"]:
            key = "pair" if kind == "pair" else ""
            fails.append([i, kind, rows[i][key+"F"], rows[i][key+"K"]])
        report[role] = dict(choices="".join(x["choice"]["label"] for x in rows),
                            classifier=result["classifier"], mean_mae_D_F_midpoint=result["primary"],
                            failures=fails, passed=result["switch_pass"],
                            fixed_labels=bounds(rows, d, f, entries))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = summary(args.batch.resolve(strict=True))
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, indent=2, allow_nan=False)
        fp.write("\n")
