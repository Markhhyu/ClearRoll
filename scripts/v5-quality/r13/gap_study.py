"""Physical baseline and offline R-13 G4. Targets are used only after reconstruction."""
import argparse
import hashlib
from pathlib import Path

import numpy as np

import chart
from edge_score import crop, paired
from edges import series
from gap_color import separate
from gap_scene import DIGESTS, generate
from metrics import EPS, errors, require
from model import purple

STAGES = ("F", "G3", "G4")
REGIONS = ("D", "L", "R", "A", "W")


def apply(codes, phase, f, *, wide=False):
    g3, g4 = f.copy(), f.copy()
    strength = []
    for i in range(72):
        raw = chart.tile(codes, i)[chart.ROI].copy()
        current = chart.tile(f, i)[chart.ROI].copy()
        new, previous, weight = separate(raw, phase, current, wide=wide)
        chart.tile(g3, i)[chart.ROI] = previous
        chart.tile(g4, i)[chart.ROI] = new
        strength.append(weight)
    return (f, g3, g4), strength


def measure(outputs, entries, weights):
    require(len(entries) == len(weights) == 72, "tile count")
    rows = []
    for i, (kind, sign, truth, areas) in enumerate(entries):
        require(sign == (0, 1, -1)[i % 3] and tuple(areas) == REGIONS, "group layout")
        stats = {}
        for key, mask in areas.items():
            actual = {}
            for name, frame in zip(STAGES, outputs, strict=True):
                values = crop(frame, i)[mask]
                e = errors(values, truth[mask])
                del e["y_peak"]  # Y is checked against actual O across the entire frame.
                if key == "D" and kind not in ("half", "full"):
                    e["excess"] = float(np.maximum(0., purple(values)-purple(truth[mask])).max())
                if sign == 0:
                    e.update(paired(frame, i, mask))
                actual[name] = e
            stats[key] = actual
        rows.append(dict(kind=kind, sign=sign, weight=weights[i], regions=stats))
    return rows


def violations(rows, baseline):
    fails = []
    for i, row in enumerate(rows):
        for key, region in row["regions"].items():
            for metric, value in region["G4"].items():
                if value > region[baseline][metric]+EPS:
                    fails.append([i, key, metric])
    return fails


def enough(kind, area, means):
    f, previous, new = means
    if area == "D" and kind not in ("half", "full"):
        return new <= (previous+EPS if previous <= EPS else .9*previous)
    return f > EPS and new <= .9*f


def grade(rows):
    primary, missed = {}, []
    for row in rows[:9]:
        kind, sign = row["kind"], row["sign"]
        group = [v for v in rows if v["kind"] == kind and v["sign"] == sign]
        label = f"{kind}/{sign}"
        require(len(group) == 8 and label not in primary, "group coverage")
        primary[label] = {}
        for key in REGIONS[:-1]:
            means = [float(np.mean([v["regions"][key][s]["mae"] for v in group])) for s in STAGES]
            primary[label][key] = means
            if not enough(kind, key, means):
                missed.append([label, key])
    require(len(primary) == 9, "missing group")
    fails = violations(rows, "F")
    return dict(primary=primary, missed=missed, failures=fails, versus_g3=violations(rows, "G3"),
                switch_pass=not (fails or missed))


def evaluate(codes, phase, entries, frames, *, wide=False):
    o, _, f = frames
    outputs, strength = apply(codes, phase, f, wide=wide)
    drift, hashes = [], []
    for frame in outputs[1:]:
        require(np.isfinite(frame).all() and 0 < frame.min() < frame.max() < 1, "range")
        drift.append(float(abs((frame.astype(float)-o) @ chart.LUMA).max()))
        hashes.append(hashlib.sha256(frame.tobytes()).hexdigest())
    require(max(drift) <= 2e-6, "luminance")
    rows = measure(outputs, entries, strength)
    verdict = grade(rows)
    # The shared five-route runner prints these counts. No class label controls a pixel.
    counts = dict(active=sum(x > 0 for x in strength), misses=len(verdict["missed"]),
                  violations=len(verdict["failures"]))
    return dict(rows=rows, classifier=counts, y=drift, outputs=hashes, **verdict)


def compare(codes, phase, entries, frames):
    result = evaluate(codes, phase, entries, frames)
    result["wide"] = evaluate(codes, phase, entries, frames, wide=True)
    require(result["outputs"][0] == result["wide"]["outputs"][0], "G3 baseline")
    return result


def run(name, path, build=None):
    return series(path, build, *generate(name), compare)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", choices=DIGESTS)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    run(args.panel, args.batch.resolve(), args.capture.resolve(strict=True) if args.capture else None)
