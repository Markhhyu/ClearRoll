"""Old charts and analytic counterexamples only. RV6X is never an acceptance input."""
import argparse
import json
from pathlib import Path

import numpy as np

from stable import ARMS, variants, chart
from assessment import score, compact
from adversary import check
from panels import ROOT, wings, old
from g2_report import load
from gap_regression import analytic
from joint_scene import generate, groups
from local_report import inputs, perturb
from metrics import require
from replay import HERE, digest


def primary(codes, phase, f, *, wide=False):
    require(not wide, "no wide arm")
    frames, info = variants(codes, phase, f)
    return frames[6], frames[3], abs(info["c"])


def legacy(g2, g3):
    previous = load(HERE/"joint-regression.json")
    result = {}
    for root in (g2/"gpu1", g2/"edges1", g2/"confirm1", g3/"rv4-batch", g3/"rv4s-batch"):
        phases = {}
        for role, phase in old.LAYOUTS.items():
            codes, (_, d, f) = inputs(root, role)
            counts = np.zeros(len(ARMS)-1, dtype=int)
            for i in range(72):
                def roi(a):
                    return chart.tile(a, i)[chart.ROI]
                vals, _ = variants(roi(codes), phase, roi(f))
                counts += [np.array_equal(v, vals[3]) for v in vals[4:]]
            item = dict(exact=counts.tolist())
            if root.name == "confirm1":
                measured = perturb(codes, phase, d, f, candidate=primary)
                require(measured == previous["charts"][root.name][role]["sensitivity"], "sensitivity drift")
                item["sensitivity"] = measured
            phases[role] = item
        result[root.name] = phases
    rows = [analytic(radius, j/4, candidate=primary) for radius in range(3) for j in range(5)]
    for row, prior in zip(rows, previous["analytic"], strict=True):
        for key, data in row["areas"].items():
            require(data["mean"][2] == prior["areas"][key]["mean"][3], "analytic drift")
    return dict(charts=result, analytic=rows, traps=check())


def witnesses(raw, f, phase, entries):
    cases = {}
    for i in (23, 30, 31, 32):
        def crop(v):
            return chart.tile(v, i)[chart.ROI]
        images, info = variants(crop(raw), phase, crop(f))
        target = entries[i][2]
        y, x = 18, (17 if i == 23 else 21)
        cases[str(i)] = dict(trace=info, signed=[float(a[y, x, 0])-float(a[y, x, 2])
                                                for a in (target, *images[3:])])
    return cases


def controls(root):
    prior = load(HERE/"joint-evidence.json")["rv6"]
    base = load(ROOT.parent/"r13-review/wings.json")
    result = {}
    for wing in (False, True):
        name = "wings" if wing else "rv6"
        folder = root/(name+"-batch")
        ref = base if wing else prior
        require(digest(folder/"complete.json") == ref["receipt"], "prior capture")
        params = groups("rv6x" if wing else "rv6")
        image, entries = wings.chart_data(params) if wing else generate("rv6")
        require(image.tobytes() == (folder/"atlas.f32").read_bytes(), "input")
        phases = {}
        for role, phase in old.LAYOUTS.items():
            codes, frames = inputs(folder, role)
            require(np.array_equal(old.sample_image(role, image)[0], codes), "raw sites")
            data = score(codes, phase, entries, frames, params, wing=wing)
            expected = ref[role]["arms"]["X"]["digest"] if wing else ref[role]["hashes"][4]
            require(data["arms"]["X"]["digest"] == expected, "X drift")
            summary = compact(data)
            if wing:
                summary["cases"] = witnesses(codes, frames[2], phase, entries)
            phases[role] = summary
        result[name] = phases
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("g2", "g3", "g5", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    summary = dict(**controls(args.g5), **legacy(args.g2, args.g3))
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(summary, fp, allow_nan=False, indent=1)
        fp.write("\n")
