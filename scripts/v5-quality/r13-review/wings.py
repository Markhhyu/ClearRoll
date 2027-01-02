"""Known-parameter mechanistic test. A one-sided color stripe must not cross the edge."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"r13"))

import chart
from discriminator import AXES
from edges import series
from g2_report import resources, load
from gap_study import REGIONS, measure, violations
from joint_scene import groups, pattern
from joint_study import detail, render
from metrics import EPS, require
from replay import digest, old

CASES = ("left", "through", "right")


def color(g):
    return 1 if (g[0]+int(g[8] == 0)) % 2 else -1


def chart_data(params):
    image = np.empty(chart.SHAPE, dtype="<f4")
    entries = []
    for g in params:
        base, areas = pattern(g[:10], "half")
        dx, dy = AXES[g[0]]
        p = (dx*chart.X+dy*chart.Y)/np.hypot(dx, dy)
        d = (dx*chart.Y-dy*chart.X-g[7]-g[12])/(np.hypot(dx, dy)*g[11])
        vector = chart.RED if color(g) == 1 else np.array([-.0001, -.0001, .9999])
        signal = (g[10]*np.exp(-.5*d*d))[..., None]*vector
        noise = np.random.Generator(np.random.PCG64(g[9])).normal(0., .0015, base.shape)
        for support in (p <= -6, np.ones_like(p, bool), p >= 6):
            truth = base+support[..., None]*signal
            for sign in (0, 1, -1):
                chart.tile(image, len(entries))[:] = truth+sign*noise
                entries.append(("half", sign, truth[chart.ROI], areas))
    require(len(entries) == 72 and 0 < image.min() < image.max() < 1, "chart")
    return image, entries


def compare(raw, phase, entries, frames, params):
    o, _, f = frames
    images, traces = render(raw, phase, f)
    u, x, j = images[3:]
    chroma = j.astype(float)-x
    require(abs(chroma[..., ::2]-chroma[..., 1:2]).max() <= EPS, "color mismatch")
    ref = detail(f, entries, params, phase, raw)
    results = {}
    for label, tested in zip(("U", "X", "J"), (u, x, j), strict=True):
        require(0 < tested.min() < tested.max() < 1 and abs(tested.astype(float)-f).max() <= .060+EPS, "range")
        drift = float(abs((tested.astype(float)-o) @ chart.LUMA).max())
        require(drift <= 2e-6 or label == "J", "fixed Y")
        rows = measure([f, images[1], tested], entries, traces)
        diag = detail(tested, entries, params, phase, raw)
        fails = violations(rows, "F")
        additional = [[i, k] for i, v in enumerate(diag) for k, val in v["extra"].items()
                      if val > ref[i]["extra"][k]+EPS]
        stats = {}
        for idx, case in enumerate(CASES):
            selected = [i for i in range(72) if i//3 % 3 == idx]
            losses = {}
            for name in (*REGIONS[:-1], "cross"):
                values = []
                for i in selected:
                    if name == "cross":
                        values.append([d[i]["extra"]["cross_mae"] for d in (ref, diag)])
                    else:
                        values.append([rows[i]["regions"][name][s]["mae"] for s in ("F", "G4")])
                mean = np.array(values).reshape(8, 3, 2).mean(axis=0)
                losses[name] = mean.tolist()
            misses = [[k, sign] for k, group in losses.items() for sign, (baseline, candidate)
                      in zip((0, 1, -1), group, strict=True)
                      if (k != "cross" or idx == 1) and (baseline <= EPS or candidate > .9*baseline)]
            stats[case] = dict(losses=losses, misses=misses,
                               wrong=sum(diag[i]["wrong"] for i in selected),
                               total=sum(diag[i]["total"] for i in selected),
                               original=[r for r in fails if r[0] in selected],
                               extra=[r for r in additional if r[0] in selected])
        results[label] = dict(cases=stats, dy=drift, digest=sha256(tested.tobytes()).hexdigest())
    mistakes = [i for i in range(72) if traces[i][2] != (color(params[i//9]) if i//3 % 3 == 1 else 0)]
    spill = [i for i in range(72) if i//3 % 3 != 1 and not np.array_equal(chart.tile(u, i), chart.tile(x, i))]
    ok = not (mistakes or spill or any(v["misses"] or v["wrong"] or v["original"] or v["extra"]
                                     for v in results["X"]["cases"].values()))
    return dict(arms=results, classifier=dict(mistakes=mistakes, spill=spill), switch_pass=ok)


def run(root, build):
    params = groups("rv6x")
    source = Path(__file__)
    identity = digest(source)

    def score(raw, phase, entries, frames):
        return compare(raw, phase, entries, frames, params)
    panel = series(root, build, *chart_data(params), score)
    require(identity == digest(source), "driver drift")
    result = dict(driver=identity, source=load(root/"plan.json")["source"], receipt=digest(root/"complete.json"),
                  guard=resources(root, ["atlas-"+r for r in old.ORDER]),
                  sample=max(panel[r]["sample"] for r in old.LAYOUTS),
                  reference=max(max(v["drift"]) for v in panel.values()),
                  dy=max(v["max_y"] for v in panel.values()))
    require(result["sample"] <= 2e-7, "CFA site")
    for role in old.LAYOUTS:
        result[role] = {k: panel[role][k] for k in ("arms", "classifier", "switch_pass")}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    result = run(args.batch.resolve(), args.capture.resolve(strict=True) if args.capture else None)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=1)
        fp.write("\n")
