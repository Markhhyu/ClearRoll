"""Score the raw-only decision and an offline D/F switch separately."""
import numpy as np
import chart
from discriminator import estimate
from metrics import EPS, errors, require, rms, worse
from model import opponents


def classify(codes, phase, entries):
    choices = [estimate(chart.tile(codes, i)[chart.ROI], phase) for i in range(72)]
    groups = {}
    for label, ids in (("clean", range(0, 48, 3)), ("noisy", [i for i in range(48) if i%3]),
                       ("held", range(64, 72))):
        for kind in ("V", "C"):
            pred = [choices[i]["label"] for i in ids if entries[i][1] == kind]
            require(len(pred) == dict(clean=8, noisy=16, held=4)[label], "unbalanced group")
            groups[label+kind] = [pred.count(kind), pred.count("?"),
                                  len(pred)-pred.count(kind)-pred.count("?")]
    spurious = [i for i in range(48, 64) if entries[i][1] != "ambiguous" and choices[i]["label"] == "V"]
    passed = not spurious and all(a >= .75*(a+b) and not c for a, b, c in groups.values())
    return choices, dict(groups=groups, spurious=spurious, passed=passed)


def crop(frame, i):
    return chart.tile(frame, i)[chart.ROI].astype(float)


def paired(frame, i, mask):
    clean, plus, minus = [opponents(crop(frame, j)[mask]) for j in (i, i+1, i+2)]
    return dict(noise=rms((plus-minus)/2), bias=rms((plus+minus)/2-clean))


def evaluate(codes, phase, entries, frames):
    choices, test = classify(codes, phase, entries)
    o, d, f = frames
    keep = f.copy()
    for i, c in enumerate(choices):
        if c["label"] == "V":
            chart.tile(keep, i)[:] = chart.tile(d, i)
    rows, fails = [], []
    for i, (axis, kind, sign, image, target, u) in enumerate(entries):
        mask = abs(u[chart.ROI]) <= 3.5
        def compare(a, t):
            return errors(crop(a, i)[mask], t[chart.ROI][mask])
        row = dict(index=i, axis=axis, kind=kind, sign=sign, choice=choices[i],
                   **{s: compare(a, target) for s, a in zip("ODFK", (*frames, keep), strict=True)})
        if worse(row["K"], row["F"], ("mae", "peak", "chroma")):
            fails.append([i, "signal"])
        if i < 48 and i%3 == 0:
            row.update(pairF=paired(f, i, mask), pairK=paired(keep, i, mask))
            if worse(row["pairK"], row["pairF"], ("noise", "bias")):
                fails.append([i, "pair"])
        if kind == "ambiguous":
            twin = axis*12+3
            require(np.array_equal(chart.tile(codes, i), chart.tile(codes, twin)) and
                    choices[i] == choices[twin], "label leak")
            row.update(as_color_F=compare(f, image), as_color_K=compare(keep, image))
            if worse(row["as_color_K"], row["as_color_F"], ("mae", "peak", "chroma")):
                fails.append([i, "alternate"])
        rows.append(row)
    primary = {}
    for group, ids in (("clean", range(0, 48, 3)), ("positive", range(1, 48, 3)),
                       ("negative", range(2, 48, 3)), ("held", range(64, 72))):
        primary[group] = [float(np.mean([rows[i][s]["mae"] for i in ids if rows[i]["kind"] == "V"]))
                          for s in "DFK"]
    gain = all(before > EPS and after <= .9*before for _, before, after in primary.values())
    return dict(rows=rows, classifier=test, primary=primary, failures=fails,
                switch_pass=bool(test["passed"] and gain and not fails))
