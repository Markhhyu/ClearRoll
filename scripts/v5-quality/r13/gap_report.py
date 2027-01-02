"""Verify fresh panels from raw readbacks and retain decisions, exceptions and paired changes."""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from gap_scene import DIGESTS, GROUPS
from gap_study import REGIONS, STAGES, run
from g2_report import load, resources
from metrics import EPS, require
from replay import digest, old


def exceptions(result, baseline):
    failures = result["failures" if baseline == "F" else "versus_g3"]
    detail = {}
    for index, area, key in failures:
        values = result["rows"][index]["regions"][area]
        delta = values["G4"][key]-values[baseline][key]
        require(delta > EPS, "violation")
        if key not in detail or delta > detail[key][0]:
            detail[key] = [delta, index, area, *[values[s][key] for s in STAGES]]
    return dict(count=len(failures), tiles=len({i for i, _, _ in failures}),
                by_metric=dict(Counter(k for _, _, k in failures)),
                by_area=dict(Counter(a for _, a, _ in failures)), largest=detail,
                violations=[f"{i}/{a}/{k}" for i, a, k in failures])


def origin(rows, failures):
    """Decompose breaches against F. This cannot excuse inherited failures."""
    previous = {(i, area, metric)
                for i, row in enumerate(rows) for area, values in row["regions"].items()
                for metric, x in values["G3"].items() if x > values["F"][metric]+EPS}
    current = {tuple(v) for v in failures}
    added = current-previous
    return dict(previous=len(previous), removed=len(previous-current), shared=len(previous & current),
                added=len(added), new_by_metric=dict(Counter(k for _, _, k in sorted(added))))


def compact(result, panel):
    rows = result["rows"]
    groups = {}
    for kind in GROUPS[panel]:
        subset = [v for v in rows if v["kind"] == kind]
        require(len(subset) == 24, "class size")
        data = dict(active=sum(v["weight"] > 0 for v in subset))
        for area in REGIONS:
            values = np.array([[v["regions"][area][s]["mae"] for s in STAGES] for v in subset])
            diff = values[:, 2]-values[:, 1]
            data[area] = dict(mean=values.mean(axis=0).tolist(),
                              vs_g3=[int((diff < -EPS).sum()), int((diff > EPS).sum())])
        if kind not in ("half", "full"):
            x = np.array([[v["regions"]["D"][s]["excess"] for s in STAGES] for v in subset])
            data["excess"] = dict(maximum=x.max(axis=0).tolist(), count=(x > EPS).sum(axis=0).tolist(),
                                  above_f=int((x[:, 2] > x[:, 0]+EPS).sum()))
        groups[kind] = data
    return dict(passed=result["switch_pass"], hashes=result["outputs"], y=result["y"],
                origin=origin(rows, result["failures"]), groups=groups, means=result["primary"], missed=result["missed"],
                vs_f=exceptions(result, "F"), vs_g3=exceptions(result, "G3"))


def summarize(name, root, plan):
    results = run(name, root)
    summary = dict(receipt=digest(root/"complete.json"), atlas=plan["atlas"],
                   guard=resources(root, ["atlas-"+role for role in old.ORDER]),
                   reference_max=max(max(r["drift"]) for r in results.values()),
                   sample_max=max(results[r]["sample"] for r in old.LAYOUTS),
                   y_max=max(r["max_y"] for r in results.values()))
    require(summary["sample_max"] <= 2e-7, "sample drift")
    for role in old.LAYOUTS:
        result = results[role]
        summary[role] = dict(local=compact(result, name), wide=compact(result["wide"], name))
    return summary


def report(primary, stress):
    roots = (primary.resolve(strict=True), stress.resolve(strict=True))
    plans = [load(p/"plan.json") for p in roots]
    for key in ("gpu", "device", "source", "inputs"):
        require(plans[0][key] == plans[1][key], "panel setup drift")
    require(len({v for plan in plans for v in plan["arms"].values()}) == 10, "reused nonce")
    data = dict(source=plans[0]["source"])
    for name, root, plan in zip(DIGESTS, roots, plans, strict=True):
        data[name] = summarize(name, root, plan)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("primary", "stress", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = report(args.primary, args.stress)
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(result, fp, allow_nan=False, indent=2)
        fp.write("\n")
