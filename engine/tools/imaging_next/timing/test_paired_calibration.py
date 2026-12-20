from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock


TIMING_DIR = Path(__file__).resolve().parent
TOOL_PATH = TIMING_DIR / "paired_calibration.py"
if str(TIMING_DIR) not in sys.path:
    sys.path.insert(0, str(TIMING_DIR))

import paired_calibration as calibration
import paired_latency


class FakeRng:
    def __init__(self, values: list[int]):
        self.values = iter(values)
        self.limits: list[int] = []

    def randrange(self, limit: int) -> int:
        self.limits.append(limit)
        return next(self.values)


def scenario(name: str) -> calibration.Scenario:
    return next(item for item in calibration.SCENARIOS if item.name == name)


def has_unique_median(weights, truth: Fraction) -> bool:
    total = sum(weight for _, weight in weights)
    less = sum(weight for value, weight in weights if value < truth)
    equal = sum(weight for value, weight in weights if value == truth)
    return 2 * less < total and 2 * (less + equal) > total


class PairedCalibrationTests(unittest.TestCase):
    def run_cli(self, *args: str) -> tuple[int, dict, str]:
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOL_PATH), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
        )
        self.assertTrue(proc.stdout.strip(), f"empty stdout (rc={proc.returncode}, stderr={proc.stderr!r})")
        return proc.returncode, json.loads(proc.stdout), proc.stdout

    def test_scenarios_are_varying_with_unique_exact_median_truths(self):
        expected = {
            "no_benefit": (Fraction(0), ((Fraction(-6), 1), (Fraction(0), 2), (Fraction(6), 1))),
            "at_line": (Fraction(-5), ((Fraction(-11), 1), (Fraction(-5), 2), (Fraction(1), 1))),
            "exceeds_target": (Fraction(-7), ((Fraction(-13), 1), (Fraction(-7), 2), (Fraction(-1), 1))),
            "long_tail": (
                Fraction(-6),
                ((Fraction(-6), 92), (Fraction(10), 5), (Fraction(30), 2), (Fraction(60), 1)),
            ),
            "bimodal": (Fraction(-4), ((Fraction(-9), 49), (Fraction(-4), 51))),
        }
        self.assertEqual([item.name for item in calibration.SCENARIOS], list(expected))
        for item in calibration.SCENARIOS:
            truth, weights = expected[item.name]
            self.assertEqual(item.truth, truth)
            self.assertEqual(item.weights, weights)
            self.assertGreater(len({value for value, _ in weights}), 1)
            self.assertTrue(has_unique_median(weights, truth), item.name)
            self.assertEqual(calibration.population_median(weights), truth)
            rows = calibration.distribution_metadata(item)
            self.assertEqual(sum(Fraction(row["probability_exact"]) for row in rows), 1)
            self.assertEqual([row["weight"] for row in rows], [weight for _, weight in weights])

        for name in ("no_benefit", "at_line", "exceeds_target"):
            item = scenario(name)
            values = [value for value, _ in item.weights]
            self.assertGreaterEqual(len(values), 3)
            self.assertEqual(len(set(values)), len(values))
            self.assertLess(min(values), calibration.TARGET_CHANGE)
            self.assertGreater(max(values), calibration.TARGET_CHANGE)
            self.assertLess(min(values), item.truth)
            self.assertGreater(max(values), item.truth)
            self.assertIs(item.finite_approximation, False)

        long_tail = scenario("long_tail")
        values = [value for value, _ in long_tail.weights]
        self.assertEqual(values, [Fraction(-6), Fraction(10), Fraction(30), Fraction(60)])
        self.assertEqual([weight for _, weight in long_tail.weights], [92, 5, 2, 1])
        self.assertEqual(long_tail.truth, Fraction(-6))
        self.assertIs(long_tail.finite_approximation, True)
        self.assertEqual(
            sum(value * weight for value, weight in long_tail.weights) / sum(weight for _, weight in long_tail.weights),
            Fraction(-191, 50),
        )
        bimodal = scenario("bimodal")
        self.assertEqual(bimodal.weights, ((Fraction(-9), 49), (Fraction(-4), 51)))
        self.assertEqual(bimodal.truth, Fraction(-4))

    def test_sampling_uses_exact_integer_thresholds(self):
        rng = FakeRng([0, 1, 2, 3])
        changes = calibration.sample_changes(scenario("no_benefit"), 4, rng)
        self.assertEqual(changes, [Fraction(-6), Fraction(0), Fraction(0), Fraction(6)])
        self.assertEqual(rng.limits, [4, 4, 4, 4])

        rng = FakeRng([0, 1, 2, 3])
        changes = calibration.sample_changes(scenario("at_line"), 4, rng)
        self.assertEqual(changes, [Fraction(-11), Fraction(-5), Fraction(-5), Fraction(1)])
        self.assertEqual(rng.limits, [4, 4, 4, 4])

        rng = FakeRng([0, 91, 92, 96, 97, 98, 99])
        changes = calibration.sample_changes(scenario("long_tail"), 7, rng)
        self.assertEqual(
            changes,
            [Fraction(-6), Fraction(-6), Fraction(10), Fraction(10), Fraction(30), Fraction(30), Fraction(60)],
        )
        self.assertEqual(rng.limits, [100] * 7)

        rng = FakeRng([0, 48, 49, 99, 50])
        changes = calibration.sample_changes(scenario("bimodal"), 5, rng)
        self.assertEqual(
            changes,
            [Fraction(-9), Fraction(-9), Fraction(-4), Fraction(-4), Fraction(-4)],
        )
        self.assertEqual(rng.limits, [100] * 5)

    def test_varying_scenarios_and_constant_boundary_controls(self):
        report = calibration.calibrate((8,), 4, calibration.DEFAULT_SEED)
        cells = {cell["scenario"]: cell for cell in report["cells"]}
        controls = {item["case"]: item for item in report["controls"]}

        self.assertEqual(list(controls), [
            "constant_all_zero_8_batches",
            "constant_all_minus5_8_batches",
            "constant_all_minus7_8_batches",
            "bimodal_8_batches_ab_all_minus9_ba_all_minus4",
            "bimodal_8_batches_ab_all_minus9_ba_mixed",
        ])
        self.assertEqual(report["control_count"], 5)
        self.assertEqual(report["interval_calls"], {
            "trial_interval_calls": 20,
            "control_interval_calls": 5,
            "total_interval_calls": 25,
            "draws_per_call": 10_000,
            "controls_outside_trial_budget": True,
        })

        zero = controls["constant_all_zero_8_batches"]
        self.assertEqual(zero["interval_pct"], [0.0, 0.0])
        self.assertIs(zero["supported"], False)
        self.assertIs(zero["degenerate"], True)
        self.assertIs(zero["closed_interval_covers_truth"], True)
        self.assertEqual(zero["outcome_label"], "correct_non_support")

        all5 = controls["constant_all_minus5_8_batches"]
        self.assertEqual((all5["interval_low_pct_exact"], all5["interval_high_pct_exact"]), ("-5", "-5"))
        self.assertIs(all5["supported"], False)
        self.assertIs(all5["degenerate"], True)
        self.assertIs(all5["closed_interval_covers_truth"], True)
        self.assertIs(all5["truth_meets_target"], False)
        self.assertEqual(all5["outcome_label"], "correct_non_support")

        all7 = controls["constant_all_minus7_8_batches"]
        self.assertEqual((all7["interval_low_pct_exact"], all7["interval_high_pct_exact"]), ("-7", "-7"))
        self.assertIs(all7["supported"], True)
        self.assertIs(all7["degenerate"], True)
        self.assertIs(all7["closed_interval_covers_truth"], True)
        self.assertIs(all7["truth_meets_target"], True)
        self.assertEqual(all7["outcome_label"], "detection")

        for cell in report["cells"]:
            self.assertNotIn("inference_allowed", cell)
            self.assertEqual(cell["trials"], 4)
            self.assertEqual(cell["denominator"], 4)
            self.assertEqual(cell["dropped"], 0)
            self.assertIs(cell["degenerate_included_in_denominators"], True)
            self.assertLess(cell["degenerate_intervals"]["count"], 4, cell["scenario"])
            self.assertEqual(cell["degenerate_intervals"]["denominator"], 4)
            self.assertEqual(cell["closed_interval_coverage"]["denominator"], 4)
            supported = cell["outcomes_by_truth"]["supported"]
            unsupported = cell["outcomes_by_truth"]["unsupported"]
            self.assertEqual(supported["denominator"], 4)
            self.assertEqual(unsupported["denominator"], 4)
            self.assertEqual(supported["count"] + unsupported["count"], 4)
            self.assertGreaterEqual(len(cell["distribution"]), 2)

        self.assertIs(cells["no_benefit"]["truth_meets_target"], False)
        self.assertEqual(cells["no_benefit"]["outcomes_by_truth"]["supported"]["label"], "erroneous_support")
        self.assertEqual(cells["no_benefit"]["outcomes_by_truth"]["unsupported"]["label"], "correct_non_support")
        self.assertIs(cells["at_line"]["truth_meets_target"], False)
        self.assertEqual(cells["at_line"]["outcomes_by_truth"]["supported"]["label"], "erroneous_support")
        self.assertEqual(cells["at_line"]["outcomes_by_truth"]["unsupported"]["label"], "correct_non_support")
        self.assertIs(cells["exceeds_target"]["truth_meets_target"], True)
        self.assertEqual(cells["exceeds_target"]["outcomes_by_truth"]["supported"]["label"], "detection")
        self.assertEqual(cells["exceeds_target"]["outcomes_by_truth"]["unsupported"]["label"], "missed_detection")
        self.assertIs(cells["long_tail"]["truth_meets_target"], True)
        self.assertIs(cells["long_tail"]["finite_approximation"], True)
        self.assertIs(cells["bimodal"]["truth_meets_target"], False)
        self.assertEqual(cells["bimodal"]["population_median_pct_exact"], "-4")
        self.assertEqual(cells["bimodal"]["outcomes_by_truth"]["supported"]["label"], "erroneous_support")

        self.assertIs(report["product_eligible"], False)
        self.assertIs(report["automatic_release"], False)
        self.assertEqual(report["trial_budget"]["run_total_trials"], 20)
        self.assertEqual(report["minimum_batches"], 8)
        self.assertNotIn("inference_allowed", report)
        self.assertNotIn("minimum_batches_for_inference", report)

    def test_bimodal_fixed_and_general_stratum_controls_differ_in_degeneracy(self):
        report = calibration.calibrate((8,), 1, calibration.DEFAULT_SEED)
        controls = {item["case"]: item for item in report["controls"]}

        fixed = controls["bimodal_8_batches_ab_all_minus9_ba_all_minus4"]
        self.assertEqual(fixed["kind"], "bimodal_stratum_example")
        self.assertEqual(fixed["changes_pct_exact"], ["-9", "-4"] * 4)
        self.assertEqual(fixed["population_median_pct_exact"], "-4")
        self.assertIs(fixed["truth_meets_target"], False)
        self.assertEqual(
            (fixed["interval_low_pct_exact"], fixed["interval_high_pct_exact"]),
            ("-13/2", "-13/2"),
        )
        self.assertIs(fixed["degenerate"], True)
        self.assertIs(fixed["closed_interval_covers_truth"], False)
        self.assertIs(fixed["supported"], True)
        self.assertEqual(fixed["outcome_label"], "erroneous_support")

        mixed = controls["bimodal_8_batches_ab_all_minus9_ba_mixed"]
        self.assertEqual(mixed["kind"], "bimodal_stratum_example")
        self.assertEqual(mixed["changes_pct_exact"], ["-9", "-9", "-9", "-9", "-9", "-4", "-9", "-4"])
        self.assertEqual(mixed["changes_pct_exact"][::2], ["-9"] * 4)
        self.assertEqual(mixed["changes_pct_exact"][1::2], ["-9", "-9", "-4", "-4"])
        self.assertEqual(
            (mixed["interval_low_pct_exact"], mixed["interval_high_pct_exact"]),
            ("-9", "-13/2"),
        )
        self.assertEqual(mixed["interval_pct"], [-9.0, -6.5])
        self.assertIs(mixed["degenerate"], False)
        self.assertIs(mixed["upper_strictly_below_target"], True)
        self.assertIs(mixed["supported"], True)
        self.assertIs(mixed["closed_interval_covers_truth"], False)
        self.assertEqual(mixed["outcome_label"], "erroneous_support")

    def test_reuses_paired_latency_interval_unchanged(self):
        self.assertIs(calibration.paired, paired_latency)
        self.assertEqual(paired_latency.DRAWS, 10_000)
        original = paired_latency.interval
        calls = []

        def recording(changes, seed):
            calls.append((list(changes), seed))
            return original(changes, seed)

        with mock.patch.object(paired_latency, "interval", side_effect=recording):
            report = calibration.calibrate((8,), 1, 123)
        self.assertEqual(len(calls), 5 + 5)
        for changes, seed in calls:
            self.assertEqual(len(changes), 8)
            self.assertTrue(all(isinstance(value, Fraction) for value in changes))
            self.assertIs(type(seed), int)
            self.assertTrue(0 <= seed <= 2**32 - 1)
        self.assertEqual(report["draws_per_trial"], 10_000)
        self.assertEqual(report["interval_function"], "paired_latency.interval")
        self.assertEqual(report["interval_calls"]["trial_interval_calls"], 5)
        self.assertEqual(report["interval_calls"]["control_interval_calls"], 5)
        self.assertEqual(report["interval_calls"]["total_interval_calls"], 10)

    def test_preserves_batch_order_for_ab_ba_stratification(self):
        sequence = [Fraction(-9), Fraction(-4)] * 4
        original = paired_latency.interval
        seen = []

        def recording(changes, seed):
            seen.append(list(changes))
            return original(changes, seed)

        def fixed_sampling(scenario, batches, rng):
            return list(sequence)

        with mock.patch.object(calibration, "sample_changes", side_effect=fixed_sampling), \
                mock.patch.object(paired_latency, "interval", side_effect=recording):
            report = calibration.calibrate((8,), 1, 7)
        self.assertEqual(len(seen), 10)
        for changes in seen[:5]:
            self.assertEqual(changes, sequence)
            self.assertEqual(changes[::2], [Fraction(-9)] * 4)
            self.assertEqual(changes[1::2], [Fraction(-4)] * 4)
        for cell in report["cells"]:
            self.assertEqual(cell["outcomes_by_truth"]["supported"]["count"], 1)
            self.assertEqual(cell["degenerate_intervals"]["count"], 1)

    def test_cli_output_is_deterministic_and_self_describing(self):
        args = ("--batches", "8", "--trials", "1")
        rc1, payload, raw1 = self.run_cli(*args)
        rc2, payload2, raw2 = self.run_cli(*args)
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertEqual(raw1, raw2)
        self.assertEqual(payload, payload2)
        self.assertEqual(len(raw1.encode("utf-8")), len(raw2.encode("utf-8")))

        self.assertEqual(payload["format"], "paired-p50-batch-calibration-v1")
        self.assertEqual(payload["status"], "descriptive_only")
        self.assertIs(payload["descriptive_only"], True)
        self.assertIs(payload["product_eligible"], False)
        self.assertIs(payload["automatic_release"], False)
        self.assertEqual(payload["target"]["delta_bp"], 500)
        self.assertEqual(payload["target"]["change_pct_exact"], "-5")
        self.assertEqual(payload["draws_per_trial"], 10_000)
        self.assertEqual(payload["interval_function"], "paired_latency.interval")
        self.assertEqual(payload["seed"], calibration.DEFAULT_SEED)
        self.assertIn("trial=1..trials_per_cell", payload["seed_scheme"])
        self.assertIn("trial=0", payload["seed_scheme"])
        self.assertEqual(payload["candidate_batches"], [8])
        self.assertEqual(payload["trials_per_cell"], 1)
        self.assertEqual(payload["minimum_batches"], 8)
        self.assertNotIn("minimum_batches_for_inference", payload)
        self.assertEqual(payload["scenario_count"], 5)
        self.assertEqual(payload["cell_count"], 5)
        self.assertEqual(payload["control_count"], 5)
        self.assertEqual(payload["trial_budget"], {
            "max_total_trials": 1500,
            "planned_total_trials": 5,
            "run_total_trials": 5,
            "enforced_before_running": True,
        })
        self.assertEqual(payload["interval_calls"], {
            "trial_interval_calls": 5,
            "control_interval_calls": 5,
            "total_interval_calls": 10,
            "draws_per_call": 10_000,
            "controls_outside_trial_budget": True,
        })
        self.assertEqual(payload["dropped_count"], 0)
        self.assertIs(payload["degenerate_included_in_denominators"], True)
        self.assertEqual([cell["scenario"] for cell in payload["cells"]], [
            "no_benefit", "at_line", "exceeds_target", "long_tail", "bimodal",
        ])
        for cell in payload["cells"]:
            self.assertNotIn("inference_allowed", cell)
            self.assertEqual(cell["batches"], 8)
            self.assertEqual(cell["ab_layer_batches"], 4)
            self.assertEqual(cell["ba_layer_batches"], 4)
            self.assertEqual(cell["trials"], 1)
            self.assertEqual(cell["denominator"], 1)
            self.assertEqual(cell["dropped"], 0)
            self.assertEqual(cell["degenerate_intervals"]["denominator"], 1)
            self.assertEqual(cell["closed_interval_coverage"]["denominator"], 1)
            self.assertEqual(cell["outcomes_by_truth"]["supported"]["denominator"], 1)
            self.assertEqual(cell["outcomes_by_truth"]["unsupported"]["denominator"], 1)
            self.assertEqual(
                cell["outcomes_by_truth"]["supported"]["count"]
                + cell["outcomes_by_truth"]["unsupported"]["count"],
                1,
            )
        self.assertEqual([item["case"] for item in payload["controls"]], [
            "constant_all_zero_8_batches",
            "constant_all_minus5_8_batches",
            "constant_all_minus7_8_batches",
            "bimodal_8_batches_ab_all_minus9_ba_all_minus4",
            "bimodal_8_batches_ab_all_minus9_ba_mixed",
        ])
        self.assertNotIn("issues", payload)
        self.assertNotIn(str(TOOL_PATH), raw1)
        self.assertNotIn(str(TIMING_DIR), raw1)

    def test_cli_rejects_invalid_parameters_without_inference(self):
        cases = [
            ("--batches", "6", "--trials", "1"),
            ("--batches", "7", "--trials", "1"),
            ("--batches", "0", "--trials", "1"),
            ("--batches", "66", "--trials", "1"),
            ("--batches", "8,8", "--trials", "1"),
            ("--batches", "8,,12", "--trials", "1"),
            ("--batches", "", "--trials", "1"),
            ("--batches", "8,10,12,14,16", "--trials", "1"),
            ("--batches", "8", "--trials", "0"),
            ("--batches", "8", "--trials", "201"),
            ("--batches", "8", "--trials", "-1"),
            ("--batches", "8", "--trials", "abc"),
            ("--batches", "8", "--trials", "1.5"),
            ("--batches", "8", "--trials", "1_0"),
            ("--batches", "8", "--seed", "0"),
            ("--batches", "8,10,12,14", "--trials", "200"),
            ("--batches", "8", "--trials", "1", "extra"),
            ("--draws", "10000"),
            ("--bat", "8", "--tr", "1"),
            ("--batches", "8", "--trial", "1"),
            ("--batches", "6", "--batches", "8", "--trials", "1"),
            ("--batches", "8", "--trials", "9999", "--trials", "1"),
            ("--batches=8", "--batches=16", "--trials", "1"),
            ("--batches", "8", "--trials", "1", "--trials", "1"),
        ]
        for args in cases:
            with self.subTest(args=args):
                rc, payload, _ = self.run_cli(*args)
                self.assertEqual(rc, 2, payload)
                self.assertEqual(payload["status"], "invalid")
                self.assertIs(payload["product_eligible"], False)
                self.assertIs(payload["automatic_release"], False)
                self.assertNotIn("cells", payload)
                self.assertNotIn("controls", payload)
                self.assertTrue(payload["issues"])
                self.assertTrue(payload["issues"][0]["reason"])

    def test_parameter_validation_and_budget_boundaries(self):
        self.assertEqual(calibration.DEFAULT_BATCHES, (8, 12, 16))
        self.assertEqual(calibration.DEFAULT_TRIALS, 60)
        self.assertEqual(calibration.DEFAULT_SEED, 20261216)
        self.assertFalse(hasattr(calibration, "exact_median"))
        self.assertEqual(
            calibration.validate_parameters((8, 12, 16), 60, 0)[3],
            900,
        )
        self.assertEqual(
            calibration.validate_parameters((8, 12, 16), 100, 0)[3],
            1500,
        )
        with self.assertRaises(ValueError):
            calibration.validate_parameters((8, 12, 16), 101, 0)
        self.assertEqual(
            calibration.validate_parameters((8, 10, 12, 14), 75, 0)[3],
            1500,
        )
        with self.assertRaises(ValueError):
            calibration.validate_parameters((8, 10, 12, 14), 76, 0)
        self.assertEqual(calibration.parse_batches(" 12 , 8 "), (8, 12))
        self.assertEqual(calibration.parse_batches("16,8,12"), (8, 12, 16))
        for bad in ("", " ", "8,", ",8", "8,,12", "7", "6", "66", "8,8", "8.0", "+8", "-8", "8 12"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    calibration.parse_batches(bad)

        bad_calls = [
            ((6,), 1, 0),
            ((7,), 1, 0),
            ((0,), 1, 0),
            ((66,), 1, 0),
            ((8, 8), 1, 0),
            ((), 1, 0),
            ((8, 10, 12, 14, 16), 1, 0),
            ((8,), 0, 0),
            ((8,), 201, 0),
            ((8,), True, 0),
            ((8,), 1.0, 0),
            ((8,), 1, -1),
            ((8,), 1, 2**32),
            ((8,), 1, True),
            ("8", 1, 0),
        ]
        for batches, trials, seed in bad_calls:
            with self.subTest(batches=batches, trials=trials, seed=seed):
                with self.assertRaises(ValueError):
                    calibration.calibrate(batches, trials, seed)

    def test_non_degenerate_upper_bound_at_target_is_not_supported(self):
        # AB stratum all -9%; BA stratum [-9, -9, -1, -1].
        changes = [
            Fraction(-9), Fraction(-9), Fraction(-9), Fraction(-9),
            Fraction(-9), Fraction(-1), Fraction(-9), Fraction(-1),
        ]
        low, high = paired_latency.interval(changes, 0)
        self.assertEqual((low, high), (Fraction(-9), Fraction(-5)))
        self.assertIs(calibration.is_supported(high), False)
        self.assertIs(calibration.is_supported(Fraction(-5001, 1000)), True)
        self.assertIs(calibration.is_covered(low, high, Fraction(-5)), True)
        self.assertIs(calibration.is_covered(low, high, Fraction(-1)), False)


if __name__ == "__main__":
    unittest.main()
