"""Reconstruct G3 decisions from raw readbacks, including unfavorable controls."""
import argparse
import json
from pathlib import Path

import numpy as np

import chart
import confirm
from confirm_sealed import CONFIGS
import edges
from g2_report import read, load, resources
from local_color import restore
from local_color import NORMALS
from discriminator import AXES
import local_study
from metrics import EPS, require
from replay import digest, HERE, old, verify


def compact(result, axes=AXES):
    rows = result["rows"]
    violations = []
    for i, reason in result["failures"]:
        row = rows[i]
        prefix = {"pair": "pair", "alternate": "as_color_"}.get(reason, "")
        violations.append([i, reason, row[prefix+"F"], row[prefix+"K"], row["change"]])
    negative = [r for r in rows if r["kind"] != "V"]
    primary = {key: [before, after] for key, (_, before, after) in result["primary"].items()}
    confusion = {}
    for row in rows:
        pred = row["choice"]
        expected = str(axes[row["axis"]])
        actual = "?"
        if "axis" in pred:
            sign = -1 if pred["reverse"] else 1
            actual = str(tuple(sign*x for x in NORMALS[pred["axis"]]))
        counts = confusion.setdefault(expected, {})
        counts[actual] = counts.get(actual, 0)+1
    return dict(labels="".join(r["choice"]["label"] for r in rows),
                classification=result["classifier"], directions=confusion,
                confidence_V=[r["choice"]["confidence"] for r in rows if r["kind"] == "V"],
                max_other=max(r["change"] for r in negative),
                mean_mae=primary, failures=violations, max_y=result["y_local"],
                max_change=max(r["change"] for r in rows), passed=result["switch_pass"])


def change(a, b):
    diff = abs(a.astype(float)-b).max(axis=-1)
    y, x = np.unravel_index(diff.argmax(), diff.shape)
    return [float(diff.max()), int(x), int(y), int((diff > EPS).sum())]


def perturb(codes, phase, d, f, *, candidate=restore):
    """Vary evidence alone, so ISP differences cannot mask a decision cliff."""
    def roi(a, i=45):
        return chart.tile(a, i)[chart.ROI]
    base = roi(codes).astype(int)
    filtered = roi(f)
    midpoint = ((filtered.astype(float)+roi(d))/2).astype("<f4")

    def outputs(raw):
        u = raw.astype("<u2")
        before = midpoint if confirm.decide(u, phase)["label"] == "V" else filtered
        return before, candidate(u, phase, filtered)[0]

    ref = outputs(base)
    single, steps = [], []
    for sign, index in ((1, 46), (-1, 47)):
        site = base.copy()
        site[18, 18] += sign
        single.append([change(a, b) for a, b in zip(ref, outputs(site), strict=True)])
        prev = ref
        for j in range(1, 17):
            now = outputs(np.rint(base+j*(roi(codes, index)-base)/16))
            steps.append([change(a, b) for a, b in zip(prev, now, strict=True)])
            prev = now

    def maxima(seq):
        return [max([[*r[k], j] for j, r in enumerate(seq)]) for k in range(2)]
    one, walk = maxima(single), maxima(steps)
    passed = one[1][0] < 1e-4 and walk[1][0] < .001
    if phase in (old.LAYOUTS["GRBG"], old.LAYOUTS["GBRG"]):
        passed &= walk[1][0] < walk[0][0]
    return dict(single=one, walk=walk, passed=passed)


def inputs(root, role):
    codes = np.fromfile(root/f"atlas-{role}"/"mosaic.u16", "<u2").reshape(chart.SHAPE[:2])
    return codes, [read(root, role, stage) for stage in old.LABELS[:3]]


def regress(base):
    """Require the exact G2 receipts as well as independently replaying the old decisions."""
    gpu, first, last = (base/name for name in ("gpu1", "edges1", "confirm1"))
    expected = load(HERE/"g2-evidence.json")["receipts"]
    receipts = (expected["gpu"], expected["edges"], load(HERE/"confirmation.json")["receipt"])
    for path, receipt in zip((gpu, first, last), receipts, strict=True):
        require(digest(path/"complete.json") == receipt, "G2 identity")
    verify(gpu)
    edges.run(first, None)
    confirm.run(last, None)
    entries = edges.generate(edges.HELD)[1], confirm.generate(CONFIGS)[1]
    report = {}
    for role, phase in old.LAYOUTS.items():
        raw, (_, _, f) = inputs(gpu, role)
        keep, _ = local_study.apply_patchwise(raw, phase, f)
        # Bit-identical to F is a sufficient nonregression check here, not a gain.
        require(keep.tobytes() == f.tobytes(), "legacy chart changed")
        row = dict(legacy_identical=True)
        for path, cells, is_confirm in ((first, entries[0], False), (last, entries[1], True)):
            raw, frames = inputs(path, role)
            args = raw, phase, cells, frames
            result = local_study.evaluate(*args, confirmation=is_confirm)
            row["RV3" if is_confirm else "RV2"] = compact(result)
            if is_confirm:
                row["sensitivity"] = perturb(raw, phase, *frames[1:])
                row["linear_gap"] = compact(local_study.evaluate(*args, linear_gap=True))
                row["uniform"] = compact(local_study.evaluate(*args, uniform=True))
        report[role] = row
    return report


def summarize(panel, path):
    results = local_study.run(panel, path)
    plan = load(path/"plan.json")
    result = dict(source=plan["source"], receipt=digest(path/"complete.json"), atlas=plan["atlas"],
                  guard=resources(path, ["atlas-"+role for role in old.ORDER]),
                  reference_max=max(max(r["drift"]) for r in results.values()),
                  sample_max=max(results[r]["sample"] for r in old.LAYOUTS),
                  y_max=max(r["max_y"] for r in results.values()))
    require(result["sample_max"] <= 2e-7, "raw station")
    axes = AXES if panel == "rv4" else local_study.STRESS
    for role in old.LAYOUTS:
        result[role] = dict(local=compact(results[role], axes), uniform=compact(results[role]["uniform"], axes))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path, help="parent of the three preserved G2 runs")
    parser.add_argument("output", type=Path)
    parser.add_argument("--panels", type=Path, nargs=2, metavar=("RV4", "RV4S"))
    args = parser.parse_args()
    data = dict(regression=regress(args.previous.resolve(strict=True)))
    if args.panels:
        args.panels = [root.resolve(strict=True) for root in args.panels]
        plans = [load(root/"plan.json") for root in args.panels]
        for key in ("gpu", "device", "source", "inputs"):
            require(plans[0][key] == plans[1][key], "panel setup drift")
        require(len({nonce for p in plans for nonce in p["arms"].values()}) == 10, "reused nonce")
        for name, root in zip(local_study.SEALED, args.panels, strict=True):
            data[name] = summarize(name, root)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(data, fp, allow_nan=False, indent=2)
        fp.write("\n")
