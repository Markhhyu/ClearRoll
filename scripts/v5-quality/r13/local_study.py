"""Physical capture and replay. Only this harness sees chart positions and targets."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

import chart
import confirm
from edge_score import classification, score_output
from edges import series
from local_color import restore
from metrics import EPS, require
from replay import HERE, old

SEALED = {"rv4": "b4e9006a1702258a14699d8f0b5c39d16f180d6e5e350f9079eecdc7232187fa",
          "rv4s": "8b05acd96a71443c0a940c6b5f5919760f02c4131a806e602dd7d62f1e7d821b"}
STRESS = ((2, 1), (1, 2), (-1, 2), (-2, 1), (-2, -1), (-1, -2), (1, -2), (2, -1))


def scenes(name):
    raw = (HERE/(name+".json")).read_bytes()
    require(sha256(raw).hexdigest() == SEALED[name], "sealed panel")
    groups = json.loads(raw, object_pairs_hook=old.decode_unique)["groups"]
    keys = ("x", "y", "diag+", "diag-") if name == "rv4" else tuple(f"{x},{y}" for x, y in STRESS)
    configs = [(keys.index(g[0]), g[1:7], *g[7:]) for g in groups]
    require(len({g[-1] for g in groups}) == 8, "noise streams")
    if name == "rv4":
        return confirm.generate(configs)
    require([g[0] for g in configs] == list(range(8)), "signed normals")
    return confirm.generate_panel(configs, STRESS)


def apply_patchwise(codes, phase, filtered, **options):
    keep = filtered.copy()
    choices = []
    for i in range(72):
        raw = chart.tile(codes, i)[chart.ROI].copy()
        part = chart.tile(keep, i)[chart.ROI]
        part[:], row = restore(raw, phase, part.copy(), **options)
        choices.append(row)
    return keep, choices


def evaluate(codes, phase, entries, frames, *, confirmation=True, **options):
    require(len(entries) == 72, "coverage")
    o, _, f = frames
    keep, choices = apply_patchwise(codes, phase, f, **options)
    verdict = (confirm.verdict([c["label"] for c in choices]) if confirmation
               else classification(choices, entries))
    scored = score_output(codes, entries, frames, choices, verdict, keep, confirmation=confirmation)
    delta = abs(keep.astype(float)-f)
    for i, row in enumerate(scored["rows"]):
        row["change"] = float(chart.tile(delta, i).max())
        if row["kind"] != "V" and (row["choice"]["label"] == "V" or row["change"] > EPS):
            scored["failures"].append([i, "false color"])
    scored["switch_pass"] &= not scored["failures"]
    scored["y_local"] = float(abs((keep.astype(float)-o) @ chart.LUMA).max())
    scored["output"] = sha256(keep.tobytes()).hexdigest()
    return scored


def compare(codes, phase, entries, frames):
    result = evaluate(codes, phase, entries, frames)
    result["uniform"] = evaluate(codes, phase, entries, frames, uniform=True)
    return result


def run(name, root, build=None):
    return series(root, build, *scenes(name), compare)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", choices=SEALED)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--capture", type=Path, metavar="BUILD")
    args = parser.parse_args()
    run(args.panel, args.batch.resolve(), args.capture.resolve(strict=True) if args.capture else None)
