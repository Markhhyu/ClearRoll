"""Replay both previous charts and both frozen G5 charts. Keep the denominators separate."""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from g2_report import load, resources
import gap_report
import gap_scene
from joint_scene import SEALED
from joint_study import STAGES, evaluate, run
from local_report import inputs
from metrics import EPS, require
from replay import HERE, digest, old


def failures(arm, extra=False):
    if extra:
        return {(i, "D", key) for i, key in arm["extra_failures"]}
    return {tuple(e) for e in arm["failures"]}


def changes(now, previous):
    return dict(count=len(now), removed=len(previous-now), shared=len(previous & now),
                added=len(now-previous), types=dict(Counter(e[-1] for e in sorted(now))),
                new=dict(Counter(e[-1] for e in sorted(now-previous))))


def compact(data):
    arms = data["arms"]
    g4 = arms["G4"]
    base = g4["rows"]
    checks = {}
    for label, arm in arms.items():
        diagnostics = arm["diagnostics"]
        checks[label] = dict(passed=arm["eligible"], misses=arm["missed"],
                             original=changes(failures(arm), failures(g4)),
                             extra=changes(failures(arm, True), failures(g4, True)),
                             wrong=sum(d["wrong"] for d in diagnostics),
                             dy=arm["dy"], change=arm["change"], outside=arm["outside"],
                             native=max(d["native"] for d in diagnostics))
    groups = {}
    for kind in dict.fromkeys(row["kind"] for row in base):
        indices = [i for i, row in enumerate(base) if row["kind"] == kind]
        require(len(indices) == 24, "incomplete group")
        values = np.array([[[base[i]["regions"][region][s]["mae"] for s in STAGES[:2]]
                            +[arm["rows"][i]["regions"][region]["G4"]["mae"] for arm in arms.values()]
                            for region in ("D", "L", "R", "A", "W")] for i in indices])
        info = dict(mae=values.mean(axis=0).tolist(), arms={})
        for j, (label, arm) in enumerate(arms.items()):
            details = [arm["diagnostics"][i] for i in indices]
            errors = [d["extra"] for d in details]
            diff = values[:, 0, j+2]-values[:, 0, 2]
            rows = [arm["rows"][i]["regions"]["D"] for i in indices]
            entry = dict(vs_g4=[int((diff < -EPS).sum()), int((diff > EPS).sum())],
                         extra={key: float(np.mean([v[key] for v in errors if key in v]))
                                for key in errors[0]},
                         old=sum(i in indices for i, _, _ in failures(arm)),
                         added=sum(i in indices for i, _, _ in failures(arm, True)),
                         sign=[sum(d[k] for d in details) for k in ("wrong", "total")])
            if "excess" in rows[0]["G4"]:
                x = np.array([[r[s]["excess"] for s in ("F", "G4")] for r in rows])
                entry["excess"] = [int((x[:, 1] > EPS).sum()), int((x[:, 1] > x[:, 0]+EPS).sum()),
                                   float(x[:, 1].max())]
            for green, key in ((True, "green"), (False, "other")):
                obs = [(v, p) for d in details for g, v, p in d["strata"] if g == green]
                entry[key] = [len(obs), sum(p > EPS for _, p in obs), sum(v for v, _ in obs)]
            info["arms"][label] = entry
        info["reference"] = {key: float(np.mean([data["reference"][i]["extra"][key] for i in indices
                                                 if key in data["reference"][i]["extra"]]))
                             for key in data["reference"][indices[0]]["extra"]}
        info["detections"] = [sum(base[i]["weight"][2] == k for i in indices) for k in (-1, 0, 1)]
        groups[kind] = info
    return dict(groups=groups, hashes=data["hashes"], checks=checks)


def regression(root):
    baseline = gap_report.report(root/"rv5-batch", root/"rv5s-batch")
    require(baseline == load(HERE/"gap-evidence.json"), "previous captures")
    summaries = {}
    for name in gap_scene.DIGESTS:
        params = load(HERE/(name+".json"))["groups"]
        _, entries = gap_scene.generate(name)
        results = {}
        for role, phase in old.LAYOUTS.items():
            raw, frames = inputs(root/(name+"-batch"), role)
            data = evaluate(raw, phase, entries, frames, params)
            result = compact(data)
            previous = baseline[name][role]["local"]
            require(data["hashes"][1:3] == previous["hashes"] and
                    data["arms"]["G4"]["primary"] == previous["means"], "G4 score drift")
            if name == "rv5" and role in ("GRBG", "GBRG"):
                result["cases"] = {str(i): {label: arm["rows"][i]["regions"]["D"]["G4"]
                                            for label, arm in data["arms"].items()}
                                   for i in (39, 40, 41, 54, 55, 56)}
            results[role] = result
        summaries[name] = results
    return summaries


def report(g4, primary, stress):
    roots = (primary.resolve(strict=True), stress.resolve(strict=True))
    plans = [load(p/"plan.json") for p in roots]
    for key in ("gpu", "device", "source", "inputs"):
        require(plans[0][key] == plans[1][key], "panel setup drift")
    require(len({v for plan in plans for v in plan["arms"].values()}) == 10, "nonce")
    data = dict(source=plans[0]["source"], **regression(g4))
    for name, root, plan in zip(SEALED, roots, plans, strict=True):
        results = run(name, root)
        item = dict(receipt=digest(root/"complete.json"), atlas=plan["atlas"],
                    guard=resources(root, ["atlas-"+role for role in old.ORDER]),
                    reference_max=max(max(r["drift"]) for r in results.values()),
                    sample_max=max(results[r]["sample"] for r in old.LAYOUTS),
                    y_max=max(r["max_y"] for r in results.values()))
        require(item["sample_max"] <= 2e-7, "sample drift")
        for role in old.LAYOUTS:
            item[role] = compact(results[role])
        data[name] = item
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("g4", "primary", "stress", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    result = report(args.g4, args.primary, args.stress)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=1)
        fp.write("\n")
