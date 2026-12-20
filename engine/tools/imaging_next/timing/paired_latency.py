"""Offline B4 review of one preregistered continuous-switch latency endpoint."""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import random
import re
from statistics import median


DRAWS = 10_000
MAX_US = 10**12
FAILURES = ("timeout", "wrong_frame", "device_lost", "error")


class ReviewParser(argparse.ArgumentParser):
    def error(self, message):
        # Keep usage errors machine-readable without echoing arbitrary arguments.
        raise ValueError("expected two JSON paths: plan runs (see --help)")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate JSON key")
    return result


def read_input(path):
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys), sha256(raw).hexdigest()


def fields(obj, keys, where):
    require(isinstance(obj, dict) and obj.keys() == set(keys.split()), f"{where}: unexpected fields")


def integer(value, low, high, where):
    require(type(value) is int and low <= value <= high, f"{where}: expected integer {low}..{high}")


def identifier(value, where):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value),
            f"{where}: invalid identifier")


def check_plan(plan):
    fields(plan, "format scene device baseline candidate batches switches baseline_floor_us delta_bp seed",
           "plan")
    require(plan["format"] == "paired-latency-v1", "unknown plan format")
    for key in ("scene", "device", "baseline", "candidate"):
        identifier(plan[key], key)
    require(plan["baseline"] != plan["candidate"], "same build in both arms")
    integer(plan["batches"], 2, 512, "batches")
    require(plan["batches"] % 2 == 0, "unbalanced plan")
    integer(plan["switches"], 2, 1024, "switches")
    integer(plan["baseline_floor_us"], 1, MAX_US, "baseline_floor_us")
    integer(plan["delta_bp"], 1, 9999, "delta_bp")
    integer(plan["seed"], 0, 2**32 - 1, "seed")


def index_runs(plan, rows):
    """Do not infer pairing, order or completeness from the file's row order."""
    require(isinstance(rows, list), "expected runs array")
    seen = set()
    indexed = {}
    for i, row in enumerate(rows):
        where = f"runs[{i}]"
        fields(row, "batch position run scene device build status latency_us", where)
        batch, pos, run = row["batch"], row["position"], row["run"]
        integer(batch, 1, plan["batches"], f"{where}.batch")
        integer(pos, 1, 2, f"{where}.position")
        identifier(run, f"{where}.run")
        require(run not in seen, f"{where}: reused run")
        seen.add(run)
        require((batch, pos) not in indexed, f"{where}: duplicate batch position")
        require(row["scene"] == plan["scene"] and row["device"] == plan["device"],
                f"{where}: scene or device mismatch")
        arm = "baseline" if batch % 2 == pos % 2 else "candidate"
        require(row["build"] == plan[arm], f"{where}: expected {arm} build")
        require(row["status"] in ("ok", "missing", *FAILURES), f"{where}: unknown status")
        times = row["latency_us"]
        require(isinstance(times, list) and len(times) <= plan["switches"],
                f"{where}: expected at most {plan['switches']} observations")
        for j, value in enumerate(times):
            integer(value, 1, MAX_US, f"{where}.latency_us[{j}]")
        indexed[batch, pos] = row
    return indexed


def median_us(values):
    ordered = sorted(values)
    n = len(ordered)
    return Fraction(ordered[(n - 1) // 2] + ordered[n // 2], 2)


def collect_pairs(plan, indexed):
    pairs, changes, issues = [], [], []
    for batch in range(1, plan["batches"] + 1):
        arms = {}
        for pos in (1, 2):
            row = indexed.get((batch, pos))
            if row is None:
                issues.append({"batch": batch, "position": pos, "reason": "missing_run"})
            elif row["status"] != "ok" or len(row["latency_us"]) != plan["switches"]:
                reason = row["status"] if row["status"] != "ok" else "short_run"
                issues.append({"batch": batch, "position": pos, "reason": reason, "run": row["run"]})
            else:
                arms[row["build"]] = row
        if len(arms) != 2:
            continue
        a, b = arms[plan["baseline"]], arms[plan["candidate"]]
        base = median_us(a["latency_us"])
        trial = median_us(b["latency_us"])
        if base <= plan["baseline_floor_us"]:
            issues.append({"batch": batch, "position": a["position"], "run": a["run"],
                           "reason": "baseline_too_small"})
            continue
        change = 100 * (trial - base) / base
        changes.append(change)
        pairs.append({"batch": batch, "baseline_run": a["run"], "candidate_run": b["run"],
                      "baseline_p50_us": float(base), "candidate_p50_us": float(trial),
                      "change_pct": float(change)})
    return pairs, changes, issues


def interval(changes, seed):
    """Resampling a batch's contrast keeps both arms and every consecutive frame together."""
    # Draw integer ranks so repeated sorts need no floating-point or rational comparisons.
    ordered = sorted(changes)
    ranks = {value: rank for rank, value in enumerate(ordered)}
    ab = [ranks[x] for x in changes[::2]]
    ba = [ranks[x] for x in changes[1::2]]
    half = len(ab)
    rng = random.Random(seed)
    draws = []
    for _ in range(DRAWS):
        sample = sorted(group[rng.randrange(half)] for group in (ab, ba) for _ in range(half))
        draws.append((ordered[sample[half - 1]] + ordered[sample[half]]) / 2)
    draws.sort()
    return draws[DRAWS // 40 - 1], draws[39 * DRAWS // 40 - 1]


def review(plan_path, runs_path):
    plan, plan_hash = read_input(plan_path)
    check_plan(plan)
    data, runs_hash = read_input(runs_path)
    fields(data, "plan_sha256 endpoint runs", "evidence")
    require(data["plan_sha256"] == plan_hash, "plan digest mismatch")
    require(data["endpoint"] == "switch_to_correct_full_frame", "wrong timing endpoint")
    pairs, changes, issues = collect_pairs(plan, index_runs(plan, data["runs"]))
    if plan["batches"] < 8:
        issues.append({"reason": "too_few_batches"})
    report = {
        "verdict": "unconfirmed", "product_eligible": False,
        "plan": plan, "plan_sha256": plan_hash, "runs_sha256": runs_hash,
        "endpoint": data["endpoint"], "pairs": pairs, "issues": issues,
        "method": "median of paired P50 changes, AB/BA stratified batch bootstrap, nearest rank",
        "draws": 0,
    }
    if issues:
        if any(issue["reason"] in FAILURES for issue in issues):
            report["verdict"] = "hard_failure"
        return report

    low, high = interval(changes, plan["seed"])
    estimate = median(changes)
    report.update(draws=DRAWS, estimate_pct=float(estimate), estimate_pct_exact=str(estimate),
                  ci95_pct=[float(low), float(high)], ci95_pct_exact=[str(low), str(high)])
    if high < -Fraction(plan["delta_bp"], 100):
        report["verdict"] = "supported"
    else:
        issues.append({"reason": "upper_bound_not_below_target"})
    return report


def main():
    parser = ReviewParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("runs", type=Path)
    try:
        args = parser.parse_args()
        report = review(args.plan, args.runs)
    except (OSError, ValueError, RecursionError) as exc:
        reason = "unreadable input" if isinstance(exc, OSError) else str(exc)
        report = {"verdict": "invalid", "product_eligible": False, "issues": [{"reason": reason}]}
    print(json.dumps(report, allow_nan=False, indent=2))
    return {"supported": 0, "unconfirmed": 1, "hard_failure": 1, "invalid": 2}[report["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
