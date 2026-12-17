"""Offline synthetic batch-count calibration for the #317 paired P50 endpoint.

Descriptive only: this tool generates exact synthetic batch changes, reuses
paired_latency.interval unchanged for the 10,000-draw AB/BA stratified
bootstrap, and reports coverage, support outcomes, and degeneracy counts.
It never makes a product, release, or real-sample-size decision.
"""

import argparse
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import random
import re
import sys

import paired_latency as paired


FORMAT = "paired-p50-batch-calibration-v1"
TARGET_DELTA_BP = 500
TARGET_CHANGE = -Fraction(TARGET_DELTA_BP, 100)

DEFAULT_BATCHES = (8, 12, 16)
DEFAULT_TRIALS = 60
DEFAULT_SEED = 20261216

MIN_INFER_BATCHES = 8
MAX_BATCHES = 64
MAX_CANDIDATES = 4
MAX_TRIALS_PER_CELL = 200
MAX_TOTAL_TRIALS = 1500
MAX_SEED = 2**32 - 1

SEED_SCHEME = (
    "sha256('clearroll-b4-80d7|<seed>|<role>|<scenario>|<batches>|<trial>') "
    "first 4 bytes, big-endian; role is 'data' or 'interval' for cell trials with trial=1..trials_per_cell, "
    "or 'control' for fixed controls with trial=0; derived seeds are not listed individually"
)


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    weights: tuple[tuple[Fraction, int], ...]
    truth: Fraction
    finite_approximation: bool = False


SCENARIOS = (
    Scenario(
        "no_benefit",
        "Median-centered symmetric noise: 25% at -6%, 50% at 0%, 25% at +6%; "
        "unique population median is 0% and batch values cross -5%.",
        ((Fraction(-6), 1), (Fraction(0), 2), (Fraction(6), 1)),
        Fraction(0),
    ),
    Scenario(
        "at_line",
        "Median-centered symmetric noise: 25% at -11%, 50% at -5%, 25% at +1%; "
        "unique population median is -5% (at the target) and batch values cross -5%.",
        ((Fraction(-11), 1), (Fraction(-5), 2), (Fraction(1), 1)),
        Fraction(-5),
    ),
    Scenario(
        "exceeds_target",
        "Median-centered symmetric noise: 25% at -13%, 50% at -7%, 25% at -1%; "
        "unique population median is -7% (beyond the target) and batch values cross -5%.",
        ((Fraction(-13), 1), (Fraction(-7), 2), (Fraction(-1), 1)),
        Fraction(-7),
    ),
    Scenario(
        "long_tail",
        "Finite discrete approximation to a sparse multi-level right tail: "
        "92% at -6%, 5% at +10%, 2% at +30%, 1% at +60%; unique population median is -6%. "
        "Fixed synthetic approximation, not an estimated real heavy-tail law.",
        ((Fraction(-6), 92), (Fraction(10), 5), (Fraction(30), 2), (Fraction(60), 1)),
        Fraction(-6),
        True,
    ),
    Scenario(
        "bimodal",
        "49% of batches change by -9% and 51% by -4%; population median is -4%.",
        ((Fraction(-9), 49), (Fraction(-4), 51)),
        Fraction(-4),
    ),
)


class CalibrationParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message):
        # Keep argument errors machine-readable without echoing arbitrary input.
        raise ValueError("invalid arguments (see --help)")


class OnceAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise ValueError(f"duplicate option: {option_string}")
        setattr(namespace, self.dest, values)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def population_median(weights):
    total = sum(weight for _, weight in weights)
    require(type(total) is int and total > 0, "invalid scenario distribution")
    cumulative = 0
    for value, weight in sorted(weights, key=lambda item: item[0]):
        require(isinstance(value, Fraction) and type(weight) is int and weight > 0,
                "invalid scenario distribution")
        cumulative += weight
        if 2 * cumulative >= total:
            return value
    raise ValueError("invalid scenario distribution")


def distribution_metadata(scenario):
    total = sum(weight for _, weight in scenario.weights)
    rows = []
    for value, weight in scenario.weights:
        probability = Fraction(weight, total)
        rows.append({
            "change_pct_exact": str(value),
            "change_pct": float(value),
            "weight": weight,
            "probability_exact": str(probability),
            "probability": float(probability),
        })
    return rows


def parse_integer(text, maximum_digits=10):
    require(isinstance(text, str) and re.fullmatch(rf"[0-9]{{1,{maximum_digits}}}", text) is not None,
            "arguments must be non-negative decimal integers")
    return int(text)


def check_batches(batches):
    require(isinstance(batches, (tuple, list)) and 1 <= len(batches) <= MAX_CANDIDATES,
            f"batches must contain 1..{MAX_CANDIDATES} candidate counts")
    for value in batches:
        require(type(value) is int and value % 2 == 0 and MIN_INFER_BATCHES <= value <= MAX_BATCHES,
                f"batches must be even integers in {MIN_INFER_BATCHES}..{MAX_BATCHES}")
    require(len(set(batches)) == len(batches), "duplicate batch count")
    return tuple(sorted(batches))


def parse_batches(text):
    require(isinstance(text, str) and text.strip() != "",
            f"batches must be even integers in {MIN_INFER_BATCHES}..{MAX_BATCHES}")
    parts = [part.strip() for part in text.split(",")]
    require(all(part != "" for part in parts), "batches must be comma-separated integers")
    values = []
    for part in parts:
        require(re.fullmatch(r"[0-9]{1,3}", part) is not None,
                f"batches must be even integers in {MIN_INFER_BATCHES}..{MAX_BATCHES}")
        values.append(int(part))
    return check_batches(values)


def check_trials(value):
    require(type(value) is int and 1 <= value <= MAX_TRIALS_PER_CELL,
            f"trials must be an integer in 1..{MAX_TRIALS_PER_CELL}")
    return value


def check_seed(value):
    require(type(value) is int and 0 <= value <= MAX_SEED,
            f"seed must be an integer in 0..{MAX_SEED}")
    return value


def validate_parameters(batches, trials, seed):
    checked_batches = check_batches(batches)
    checked_trials = check_trials(trials)
    checked_seed = check_seed(seed)
    planned = len(SCENARIOS) * len(checked_batches) * checked_trials
    require(planned <= MAX_TOTAL_TRIALS,
            f"planned {planned} trials exceed the fixed budget of {MAX_TOTAL_TRIALS}")
    return checked_batches, checked_trials, checked_seed, planned


def derive_seed(master_seed, role, scenario, batches, trial):
    material = f"clearroll-b4-80d7|{master_seed}|{role}|{scenario}|{batches}|{trial}"
    digest = hashlib.sha256(material.encode("ascii")).digest()
    return int.from_bytes(digest[:4], "big")


def sample_changes(scenario, batches, rng):
    values = [value for value, _ in scenario.weights]
    weights = [weight for _, weight in scenario.weights]
    total = sum(weights)
    thresholds = []
    running = 0
    for weight in weights:
        running += weight
        thresholds.append(running)
    changes = []
    for _ in range(batches):
        draw = rng.randrange(total)
        for value, threshold in zip(values, thresholds):
            if draw < threshold:
                changes.append(value)
                break
    return changes


def outcome_labels(truth_meets_target):
    if truth_meets_target:
        return "detection", "missed_detection"
    return "erroneous_support", "correct_non_support"


def is_supported(high):
    """Only an unrounded upper bound strictly below the target is supported."""
    return high < TARGET_CHANGE


def is_covered(low, high, truth):
    """Closed interval coverage includes both endpoints and degenerate intervals."""
    return low <= truth <= high


def run_cell(scenario, batches, trials, master_seed):
    supported = 0
    covered = 0
    degenerate = 0
    for trial in range(1, trials + 1):
        data_seed = derive_seed(master_seed, "data", scenario.name, batches, trial)
        interval_seed = derive_seed(master_seed, "interval", scenario.name, batches, trial)
        changes = sample_changes(scenario, batches, random.Random(data_seed))
        require(len(changes) == batches and len(changes) % 2 == 0,
                "internal synthetic batch count error")
        low, high = paired.interval(changes, interval_seed)
        supported += is_supported(high)
        covered += is_covered(low, high, scenario.truth)
        degenerate += low == high

    truth_meets_target = scenario.truth < TARGET_CHANGE
    supported_label, unsupported_label = outcome_labels(truth_meets_target)
    unsupported = trials - supported
    return {
        "scenario": scenario.name,
        "scenario_description": scenario.description,
        "finite_approximation": scenario.finite_approximation,
        "distribution": distribution_metadata(scenario),
        "population_median_pct_exact": str(scenario.truth),
        "population_median_pct": float(scenario.truth),
        "truth_meets_target": truth_meets_target,
        "batches": batches,
        "ab_layer_batches": batches // 2,
        "ba_layer_batches": batches // 2,
        "trials": trials,
        "denominator": trials,
        "dropped": 0,
        "degenerate_intervals": {
            "count": degenerate,
            "denominator": trials,
            "rate": degenerate / trials,
            "rate_exact": str(Fraction(degenerate, trials)),
        },
        "closed_interval_coverage": {
            "count": covered,
            "denominator": trials,
            "rate": covered / trials,
            "rate_exact": str(Fraction(covered, trials)),
        },
        "outcomes_by_truth": {
            "truth_meets_target": truth_meets_target,
            "supported": {
                "label": supported_label,
                "count": supported,
                "denominator": trials,
                "rate": supported / trials,
            },
            "unsupported": {
                "label": unsupported_label,
                "count": unsupported,
                "denominator": trials,
                "rate": unsupported / trials,
            },
        },
        "degenerate_included_in_denominators": True,
    }


def control_case(name, kind, changes, truth, master_seed, note):
    interval_seed = derive_seed(master_seed, "control", name, len(changes), 0)
    low, high = paired.interval(list(changes), interval_seed)
    supported = is_supported(high)
    truth_meets_target = truth < TARGET_CHANGE
    supported_label, unsupported_label = outcome_labels(truth_meets_target)
    return {
        "case": name,
        "kind": kind,
        "note": note,
        "batches": len(changes),
        "changes_pct_exact": [str(value) for value in changes],
        "population_median_pct_exact": str(truth),
        "population_median_pct": float(truth),
        "truth_meets_target": truth_meets_target,
        "interval_low_pct_exact": str(low),
        "interval_high_pct_exact": str(high),
        "interval_pct": [float(low), float(high)],
        "closed_interval_covers_truth": is_covered(low, high, truth),
        "degenerate": low == high,
        "upper_strictly_below_target": supported,
        "supported": supported,
        "outcome_label": supported_label if supported else unsupported_label,
    }


def controls(master_seed):
    bimodal_truth = next(scenario.truth for scenario in SCENARIOS if scenario.name == "bimodal")
    return [
        control_case(
            "constant_all_zero_8_batches",
            "constant_boundary",
            [Fraction(0)] * 8,
            Fraction(0),
            master_seed,
            "Constant 0% boundary control: interval degenerates at 0%, not supported, and covers truth 0%.",
        ),
        control_case(
            "constant_all_minus5_8_batches",
            "constant_boundary",
            [Fraction(-5)] * 8,
            Fraction(-5),
            master_seed,
            "Constant -5% batches: the interval degenerates at -5%; the upper bound is not strictly below -5%, so it is not supported.",
        ),
        control_case(
            "constant_all_minus7_8_batches",
            "constant_boundary",
            [Fraction(-7)] * 8,
            Fraction(-7),
            master_seed,
            "Constant -7% boundary control: interval degenerates at -7%, strictly below -5%, so it is a detection.",
        ),
        control_case(
            "bimodal_8_batches_ab_all_minus9_ba_all_minus4",
            "bimodal_stratum_example",
            [Fraction(-9), Fraction(-4)] * 4,
            bimodal_truth,
            master_seed,
            "Fixed bimodal stratum example: AB stratum all -9% and BA stratum all -4%; every bootstrap median is -6.5%, so the interval degenerates at [-13/2, -13/2] and is erroneously supported although the bimodal population median is -4%.",
        ),
        control_case(
            "bimodal_8_batches_ab_all_minus9_ba_mixed",
            "bimodal_stratum_example",
            [Fraction(-9), Fraction(-9), Fraction(-9), Fraction(-9),
             Fraction(-9), Fraction(-4), Fraction(-9), Fraction(-4)],
            bimodal_truth,
            master_seed,
            "General one-stratum-all-fast example under bimodal support: AB stratum all -9% and BA stratum mixes -9%/-4%; every bootstrap median is at most -6.5%, so the upper bound is at most -6.5% and it is erroneously supported, but the interval [-9, -13/2] is not degenerate.",
        ),
    ]


def calibrate(batches, trials, seed):
    checked_batches, checked_trials, checked_seed, planned = validate_parameters(batches, trials, seed)
    for scenario in SCENARIOS:
        require(population_median(scenario.weights) == scenario.truth,
                f"scenario truth mismatch: {scenario.name}")
    cells = []
    for scenario in SCENARIOS:
        for batch_count in checked_batches:
            cells.append(run_cell(scenario, batch_count, checked_trials, checked_seed))
    control_cases = controls(checked_seed)
    return {
        "format": FORMAT,
        "status": "descriptive_only",
        "descriptive_only": True,
        "product_eligible": False,
        "automatic_release": False,
        "target": {
            "delta_bp": TARGET_DELTA_BP,
            "change_pct_exact": str(TARGET_CHANGE),
            "change_pct": float(TARGET_CHANGE),
            "support_rule": "supported only when the unrounded upper 95% interval bound is strictly below the target",
        },
        "method": (
            "exact Fraction batch changes; equal-weight median; complete pairs stratified by AB/BA order; "
            "paired_latency.interval unchanged with 10000 draws; nearest-rank 2.5%/97.5% interval; "
            "closed-interval coverage includes endpoints and includes degenerate intervals"
        ),
        "interval_function": "paired_latency.interval",
        "draws_per_trial": paired.DRAWS,
        "seed": checked_seed,
        "seed_scheme": SEED_SCHEME,
        "candidate_batches": list(checked_batches),
        "trials_per_cell": checked_trials,
        "scenario_count": len(SCENARIOS),
        "cell_count": len(cells),
        "minimum_batches": MIN_INFER_BATCHES,
        "trial_budget": {
            "max_total_trials": MAX_TOTAL_TRIALS,
            "planned_total_trials": planned,
            "run_total_trials": planned,
            "enforced_before_running": True,
        },
        "interval_calls": {
            "trial_interval_calls": planned,
            "control_interval_calls": len(control_cases),
            "total_interval_calls": planned + len(control_cases),
            "draws_per_call": paired.DRAWS,
            "controls_outside_trial_budget": True,
        },
        "dropped_count": 0,
        "degenerate_included_in_denominators": True,
        "real_sample_size_claim": "none; synthetic descriptive calibration only",
        "control_count": len(control_cases),
        "cells": cells,
        "controls": control_cases,
    }


def main(argv=None):
    parser = CalibrationParser(description=__doc__)
    parser.add_argument("--batches", action=OnceAction, default=None,
                        help="comma-separated even batch counts in 8..64 (default: 8,12,16)")
    parser.add_argument("--trials", action=OnceAction, type=parse_integer, default=None,
                        help="trials per scenario and batch count, 1..200 (default: 60)")
    try:
        args = parser.parse_args(argv)
        batches_text = ",".join(str(value) for value in DEFAULT_BATCHES) if args.batches is None else args.batches
        trials = DEFAULT_TRIALS if args.trials is None else args.trials
        report = calibrate(parse_batches(batches_text), trials, DEFAULT_SEED)
    except (ValueError, RecursionError) as exc:
        report = {
            "format": FORMAT,
            "status": "invalid",
            "descriptive_only": True,
            "product_eligible": False,
            "automatic_release": False,
            "issues": [{"reason": str(exc)}],
        }
        print(json.dumps(report, allow_nan=False, indent=2))
        return 2
    print(json.dumps(report, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
