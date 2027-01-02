"""Use G2, G3 and G5 through G7 evidence as development material only."""
import argparse
import json
from pathlib import Path

import numpy as np

from weak_color import G7, chart, restore
from weak_grade import compact, score
import signal_study as g7_driver
from panels import ROOT as G6, parameters, make, old, wings
from gap_regression import analytic
from joint_scene import generate, groups
from local_report import inputs, perturb
from g2_report import load
from replay import digest
from metrics import require


def explain(raw, phase, filtered, entries, i):
    def tile(a):
        return chart.tile(a, i)[chart.ROI]
    trace = {}
    restore(tile(raw), phase, tile(filtered), trace=trace)
    mask = entries[i][3]["D"]
    rows = trace["ix"]
    result = {k: v for k, v in trace.items() if not isinstance(v, np.ndarray)}
    result["rows"] = []
    for k in np.unique(rows[mask]):
        at = mask & (rows == k)
        row = {name: float(trace[name][k]) for name in ("loss", "snr", "pooled", "direct", "loo")}
        row.update(k=int(k)-36, **{name: float(trace[name][at].mean())
                                  for name in ("scale", "taper", "requested", "realized")})
        result["rows"].append(row)
    return result


def prior(g5, g6, g7):
    result = {}
    for name in ("rv8w", "rv8", "rv7w", "rv7", "wings", "rv6"):
        legacy = name in ("rv6", "wings")
        recent = name.startswith("rv8")
        source = load(G7/("evidence.json" if recent else "controls.json"))[name]
        folder = (g5 if legacy else g7 if recent else g6)/(name+"-batch")
        wing = name in ("wings", "rv7w", "rv8w")
        if legacy:
            ref = (load(G6.parent/"r13-review/wings.json") if wing
                   else load(G6.parent/"r13/joint-evidence.json")[name])
            require(digest(folder/"complete.json") == ref["receipt"], "G5 receipt")
            params = groups("rv6x" if wing else "rv6")
            image, entries = wings.chart_data(params) if wing else generate(name)
        elif recent:
            require(digest(folder/"signal.json") == source["receipt"]
                    and digest(folder/"complete.json") == load(folder/"signal.json")["batch"], "G7 receipt")
            params = g7_driver.parameters(name)
            image, entries = wings.chart_data(params) if wing else g7_driver.crossing_chart(params)
        else:
            require(digest(folder/"stable.json") == load(G6/"evidence.json")[name]["receipt"]
                    and digest(folder/"complete.json") == load(folder/"stable.json")["batch"], "G6 receipt")
            params = parameters(name)
            image, entries = make(name, params)
        require(image.tobytes() == (folder/"atlas.f32").read_bytes(), "input")
        phases = {}
        for role, phase in old.LAYOUTS.items():
            raw, frames = inputs(folder, role)
            require(np.array_equal(old.sample_image(role, image)[0], raw), "raw")
            r = score(raw, phase, entries, frames, params, wing=wing)
            baseline = source[role]["arms"]["M"]
            for key in ("digest", "groups", "errors", "wrong", "spill", "misses", "dy", "change"):
                require(baseline[key] == r["arms"]["M"][key], "baseline "+key)
            item = dict(arms=compact(r))
            t = r["arms"]["T"]
            print(name, role, t["new_noise"], t["misses"], t["original"]["added"], flush=True)
            if (name, role) == ("rv8w", "BGGR"):
                ids = [7, 43, 52, 61]
                item["trace"] = {str(i): explain(raw, phase, frames[2], entries, i) for i in ids}
                item["witnesses"] = {str(i): {a: {k: v[i] for k, v in arm["raw_checks"]["values"].items()}
                                              for a, arm in r["arms"].items()} for i in ids}
            phases[role] = item
        result[name] = phases
        print("replayed", name, flush=True)
    return result


def primary(codes, phase, f, *, wide=False):
    require(not wide, "no wide arm")
    frames, info = restore(codes, phase, f)
    return frames[-1], frames[0], info[-1]


def legacy(g2, g3):
    reference = load(G7/"controls.json")
    result = {}
    for root in (g2/"gpu1", g2/"edges1", g2/"confirm1", g3/"rv4-batch", g3/"rv4s-batch"):
        phases = {}
        for role, phase in old.LAYOUTS.items():
            raw, (_, d, f) = inputs(root, role)
            counts = np.zeros(3, dtype=int)
            for i in range(72):
                def roi(x):
                    return chart.tile(x, i)[chart.ROI]
                values = restore(roi(raw), phase, roi(f))[0]
                counts += [np.array_equal(v, values[0]) for v in values[1:]]
            item = dict(exact=counts.tolist())
            if root.name == "confirm1":
                item["sensitivity"] = perturb(raw, phase, d, f, candidate=primary)
                require(item["sensitivity"] == reference["charts"][root.name][role]["sensitivity"],
                        "sensitivity drift")
            phases[role] = item
        result[root.name] = phases
    rows = [analytic(radius, j/4, candidate=primary) for radius in range(3) for j in range(5)]
    for row, prior_row in zip(rows, reference["analytic"], strict=True):
        for k, data in row["areas"].items():
            require(data["mean"][2] == prior_row["areas"][k]["mean"][3], "analytic M")
    return dict(charts=result, analytic=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("g2", "g3", "g5", "g6", "g7", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    report = dict(**prior(args.g5, args.g6, args.g7), **legacy(args.g2, args.g3))
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(report, fp, allow_nan=False, indent=1)
        fp.write("\n")
