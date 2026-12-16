"""Describe paired within-run P95 changes by switch order. No performance verdict."""

from fractions import Fraction
import json
from pathlib import Path
from statistics import median

import paired_latency as paired


def contrast(base, trial):
    return {"change_pct": Fraction(100 * (trial - base), base),
            "delta_ms": Fraction(trial - base, 1000)}


def summary(rows):
    return {"batches": len(rows),
            "change_pct": median(row["change_pct"] for row in rows),
            "delta_ms": median(row["delta_ms"] for row in rows)}


def display(row):
    """Only round after computing medians, order gaps and ties."""
    out = dict(row)
    for key, value in row.items():
        if isinstance(value, Fraction):
            out[key] = float(value)
            out[key + "_exact"] = str(value)
    return out


def describe(pairs, runs, rank):
    by_run = {row["run"]: row for row in runs}
    rows = []
    for pair in pairs:
        a = by_run[pair["baseline_run"]]
        b = by_run[pair["candidate_run"]]
        base = sorted(a["latency_us"])[rank - 1]
        trial = sorted(b["latency_us"])[rank - 1]
        rows.append({"batch": pair["batch"], "order": "AB" if a["position"] == 1 else "BA",
                     "baseline_run": a["run"], "candidate_run": b["run"],
                     "baseline_p95_us": base, "candidate_p95_us": trial,
                     **contrast(base, trial)})

    layers = {order: summary([row for row in rows if row["order"] == order])
              for order in ("AB", "BA")}
    ab, ba = layers["AB"], layers["BA"]
    worst = {}
    for key in ("change_pct", "delta_ms"):
        largest = max(ab[key], ba[key])
        worst[key] = [order for order, layer in layers.items() if layer[key] == largest]
    return {
        "pairs": [display(row) for row in rows],
        "overall": display(summary(rows)),
        "by_order": {order: display(layer) for order, layer in layers.items()},
        "ba_minus_ab": display({"change_pp": ba["change_pct"] - ab["change_pct"],
                                "delta_ms": ba["delta_ms"] - ab["delta_ms"]}),
        "worst_order": worst,
    }


def review(plan_path, runs_path):
    plan, plan_hash = paired.read_input(plan_path)
    paired.check_plan(plan)
    data, runs_hash = paired.read_input(runs_path)
    paired.fields(data, "plan_sha256 endpoint runs", "evidence")
    paired.require(data["plan_sha256"] == plan_hash, "plan digest mismatch")
    paired.require(data["endpoint"] == "switch_to_correct_full_frame", "wrong timing endpoint")

    # Keep v1's P50 floor even if a single slow switch would lift P95 above it.
    indexed = paired.index_runs(plan, data["runs"])
    pairs, _, issues = paired.collect_pairs(plan, indexed)
    if plan["batches"] < 8:
        issues.append({"reason": "too_few_batches"})
    report = {
        "verdict": "unconfirmed", "product_eligible": False, "issues": issues,
        "plan": plan, "plan_sha256": plan_hash, "runs_sha256": runs_hash,
        "endpoint": data["endpoint"], "pairs": [],
        "method": "within-run nearest-rank P95, equal-weight medians of paired batch changes",
        "draws": 0,
    }
    if issues:
        if any(issue["reason"] in paired.FAILURES for issue in issues):
            report["verdict"] = "hard_failure"
        return report

    rank = (95 * plan["switches"] + 99) // 100
    report.update(verdict="descriptive", p95_rank=rank, **describe(pairs, data["runs"], rank))
    return report


def main():
    parser = paired.ReviewParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("runs", type=Path)
    try:
        args = parser.parse_args()
        report = review(args.plan, args.runs)
    except (OSError, ValueError, RecursionError) as exc:
        reason = "unreadable input" if isinstance(exc, OSError) else str(exc)
        report = {"verdict": "invalid", "product_eligible": False, "issues": [{"reason": reason}]}
    print(json.dumps(report, allow_nan=False, indent=2))
    return {"descriptive": 0, "unconfirmed": 1, "hard_failure": 1, "invalid": 2}[report["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
