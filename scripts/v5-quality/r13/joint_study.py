"""Capture the frozen G5 candidates. Score them without supplying labels to reconstruction."""
import argparse
from hashlib import sha256
from pathlib import Path

import numpy as np

import chart
from discriminator import AXES
from edges import series
from edge_score import crop
from gap_study import grade, measure
from joint_color import variants
from joint_scene import generate, groups, SEALED
from metrics import EPS, require, rms
from model import purple

STAGES = ("F", "G3", "G4", "U", "X", "J")


def render(codes, phase, f):
    outputs = [f]+[f.copy() for _ in STAGES[1:]]
    traces = []
    for i in range(72):
        def region(frame):
            return chart.tile(frame, i)[chart.ROI]
        images, trace = variants(region(codes).copy(), phase, region(f).copy())
        for out, prediction in zip(outputs[1:], images[1:], strict=True):
            region(out)[:] = prediction
        traces.append(trace)
    return outputs, traces


def signals(a):
    return {"purple": purple(a), "cross": a[..., 0]-a[..., 2], "y": a @ chart.LUMA}


def detail(frame, entries, params, phase, codes):
    """One row per tile, with separate directional, sampling and pairing diagnostics."""
    y, x = chart.Y[chart.ROI], chart.X[chart.ROI]
    channel = np.array(phase)[2*(y % 2)+x % 2]
    raw = codes.astype(float)/65535.
    records = []
    for i, (kind, sign, target, zones) in enumerate(entries):
        g = params[i//9]
        dx, dy = AXES[g[0]]
        k = dx*y-dy*x
        mask = zones["D"]
        out = crop(frame, i)
        expected, actual = signals(target[mask]), signals(out[mask])
        extra = {}
        for name in expected:
            err = abs(actual[name]-expected[name])
            extra[name+"_mae"] = float(err.mean())
            extra[name+"_peak"] = float(err.max())
        if not sign:
            mid, plus, minus = [crop(frame, t)[mask] @ chart.LUMA for t in (i, i+1, i+2)]
            extra.update(y_noise=rms((plus-minus)/2), y_bias=rms((plus+minus)/2-mid))
        wrong = total = 0
        if kind == "cross" or len(g) == 13:
            peak = g[10] if len(g) == 13 else .034
            near = abs(expected["cross"]) >= peak/2
            total = int(near.sum())
            wrong = int((actual["cross"][near]*np.sign(expected["cross"][near]) <= EPS).sum())
            if kind == "full":
                old_out = signals(crop(frame, i-6)[mask])
                old_target = signals(entries[i-6][2][mask])
                for key in ("purple", "cross"):
                    diff = (actual[key]-old_out[key])-(expected[key]-old_target[key])
                    extra["pair_"+key+"_mae"] = float(abs(diff).mean())
                    extra["pair_"+key+"_peak"] = float(abs(diff).max())
        strata = []
        for j in np.unique(k[mask]):
            row = k[mask] == j
            green = bool(np.all(channel[k == j] == 1))
            err = actual["purple"][row]-expected["purple"][row]
            strata.append((green, float(abs(err).mean()), float(max(0., err.max()))))
        native = np.take_along_axis(out, channel[..., None], axis=2)[..., 0]
        drift = float(abs(native-crop(raw, i)).max())
        records.append(dict(extra=extra, wrong=wrong, total=total, native=drift, strata=strata))
    return records


def evaluate(codes, phase, entries, frames, params):
    o, _, f = frames
    images, traces = render(codes, phase, f)
    delta = images[5].astype(float)-images[4]
    require(abs(delta[..., ::2]-delta[..., 1:2]).max() <= EPS, "J changed X chroma")
    # Reuse G4's immutable scorer. Its third slot ("G4") always means the tested frame.
    results = {}
    reference = detail(f, entries, params, phase, codes)
    for index, label in enumerate(STAGES[2:], 2):
        frame = images[index]
        require(np.isfinite(frame).all() and 0 < frame.min() < frame.max() < 1, "range")
        change = float(abs(frame.astype(float)-f).max())
        require(change <= .060+EPS, "change")
        dy = (frame.astype(float)-o) @ chart.LUMA
        drift = float(abs(dy).max())
        if label != "J":
            require(drift <= 2e-6, "fixed Y")
        tail = max(float(abs(crop(dy, i)[~e[3]["W"]]).max()) for i, e in enumerate(entries))
        rows = measure([f, images[1], frame], entries, traces)
        verdict = grade(rows)
        diagnostics = detail(frame, entries, params, phase, codes)
        added = [[i, key] for i, info in enumerate(diagnostics) for key, value in info["extra"].items()
                 if value > reference[i]["extra"][key]+EPS]
        wrong = sum(v["wrong"] for v in diagnostics)
        results[label] = dict(rows=rows, diagnostics=diagnostics, extra_failures=added,
                              change=change, dy=drift, outside=tail,
                              eligible=bool(verdict["switch_pass"] and not added and not wrong and drift <= 2e-6),
                              **verdict)
    return dict(arms=results, reference=reference, hashes=[sha256(a.tobytes()).hexdigest() for a in images],
                classifier=dict(cross=sum(t[2] != 0 for t in traces), x=sum(t[1] > 0 for t in traces)),
                switch_pass=results["X"]["eligible"])


def run(name, path, build=None):
    params = groups(name)

    def compare(codes, phase, entries, frames):
        return evaluate(codes, phase, entries, frames, params)
    return series(path, build, *generate(name), compare)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=SEALED)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    run(args.name, args.batch.resolve(), args.capture.resolve(strict=True) if args.capture else None)
