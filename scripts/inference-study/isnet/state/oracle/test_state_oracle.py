"""Executable counterexample ground-truth suite for CR-65F-CPU-STATE-80D7.

Pure Python standard library (unittest). Runs offline on synthetic fixtures with
no CPU load, no probes, and no repo writes.

Default target: ``state_oracle.classify``.
To verify a developer's ``classify(samples)`` against all frozen cases, set:
    CR65F_CLASSIFIER_SPEC="path/to/module.py:classify"
or  CR65F_CLASSIFIER_SPEC="package.module:classify"
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import state_oracle as oracle  # noqa: E402


def _load_classifier() -> Callable[[object], str]:
    spec = os.environ.get("CR65F_CLASSIFIER_SPEC", "").strip()
    if not spec:
        return oracle.classify
    if ":" not in spec:
        raise ValueError(f"CR65F_CLASSIFIER_SPEC must be '<path_or_module>:<func>', got {spec!r}")
    mod_ref, func_name = spec.rsplit(":", 1)
    if mod_ref.endswith(".py") or "/" in mod_ref or "\\" in mod_ref:
        path = Path(mod_ref).resolve()
        mod_spec = importlib.util.spec_from_file_location("cr65f_dev_classifier", path)
        if mod_spec is None or mod_spec.loader is None:
            raise ImportError(f"cannot load module from {path}")
        module = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(module)
    else:
        module = importlib.import_module(mod_ref)
    fn = getattr(module, func_name)
    if not callable(fn):
        raise TypeError(f"{spec!r} is not callable")
    return fn


CLASSIFY = _load_classifier()


def make_trace(values: list[float | None], step_ms: float = 500.0, start_ms: float = 500.0) -> list[list[float | None]]:
    return [[start_ms + i * step_ms, v] for i, v in enumerate(values)]


def make_buckets(per_sec_iters: list[int], cpu_fracs: list[float] | None = None) -> list[list[float]]:
    rows: list[list[float]] = []
    cum_cpu = 0.0
    cum_iter = 0
    for idx, n in enumerate(per_sec_iters, start=1):
        frac = 1.0 if cpu_fracs is None else cpu_fracs[idx - 1]
        cum_cpu += 1000.0 * frac
        cum_iter += n
        rows.append([idx * 1000.0, cum_cpu, float(cum_iter)])
    return rows


class TestClassifyReplayClues(unittest.TestCase):
    """#356 replay clues (old 3 slow, 6 fast, and CPU controls) as sanity checks."""

    def test_old_3_slow_isnet_profiles(self) -> None:
        # Early ~195-199% for ~3s (6 pts), transition ~1 pt, then ~68-69% for ~60s (118 pts).
        for early, late in [(198.3, 68.9), (195.5, 68.6), (198.7, 68.2)]:
            vals = [early] * 6 + [95.0] + [late] * 118
            self.assertEqual(CLASSIFY(make_trace(vals)), "abnormal")

    def test_old_6_fast_isnet_profiles(self) -> None:
        # ~7.5s, 15 samples staying in ~176-196%.
        for early, late in [
            (195.8, 184.2), (178.9, 183.8), (176.7, 186.5),
            (192.0, 178.3), (196.4, 189.9), (183.5, 183.9),
        ]:
            vals = [early] * 4 + [late] * 11
            self.assertEqual(CLASSIFY(make_trace(vals)), "normal")

    def test_old_cpu_control_profiles(self) -> None:
        # 2 slow 12w controls (15s, ~30 pts: early 165-180% -> late ~70%).
        for early in (180.0, 165.0):
            vals = [early] * 6 + [92.0] + [70.0] * 23
            self.assertEqual(CLASSIFY(make_trace(vals)), "abnormal")
        # 2 fast 1w controls (104-137% and 127-125%): must be normal, not false positive!
        self.assertEqual(CLASSIFY(make_trace([103.9] * 6 + [137.1] * 24)), "normal")
        self.assertEqual(CLASSIFY(make_trace([127.0] * 6 + [125.0] * 24)), "normal")
        # 2 fast 12w repeat controls (161->170% and 183->171%).
        self.assertEqual(CLASSIFY(make_trace([160.9] * 6 + [169.7] * 28)), "normal")
        self.assertEqual(CLASSIFY(make_trace([183.0] * 6 + [171.0] * 28)), "normal")

    def test_input_is_never_mutated(self) -> None:
        samples = make_trace([180.0, 180.0, 65.0, 180.0, 180.0, None, 180.0])
        snap = copy.deepcopy(samples)
        res = CLASSIFY(samples)
        self.assertEqual(res, "normal")
        self.assertEqual(samples, snap)


class TestClassifyMissingAndMalformed(unittest.TestCase):
    """Category: missing / corrupted / malformed telemetry."""

    def test_empty_and_non_list_and_bad_rows(self) -> None:
        for bad in ([], None, "bad", 123, [[500.0]], [[500.0, 180.0, 1.0]], ["not-a-row"]):
            self.assertEqual(CLASSIFY(bad), "uncertain")

    def test_all_none_never_coerced_to_zero(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([None] * 12)), "uncertain")

    def test_missing_ratio_exact_75_pct_boundary(self) -> None:
        # 6/8 = 75% valid (exact pass) vs 5/8 = 62.5% (fail) and 11/15 = 73.3% (fail).
        ok_75 = make_trace([180.0, None, 180.0, 180.0, None, 180.0, 180.0, 180.0])
        self.assertEqual(CLASSIFY(ok_75), "normal")
        bad_73 = make_trace([180.0, None, 180.0, 180.0, None, 180.0, 180.0, None,
                             180.0, 180.0, None, 180.0, 180.0, 180.0, 180.0])
        self.assertEqual(CLASSIFY(bad_73), "uncertain")

    def test_consecutive_missing_2_ok_vs_3_rejected(self) -> None:
        ok_2 = make_trace([180.0, 180.0, None, None, 180.0, 180.0, 180.0, 180.0])
        self.assertEqual(CLASSIFY(ok_2), "normal")
        bad_3 = make_trace([180.0, 180.0, None, None, None, 180.0, 180.0, 180.0, 180.0, 180.0, 180.0, 180.0])
        self.assertEqual(CLASSIFY(bad_3), "uncertain")

    def test_valid_gap_2000ms_ok_vs_2001ms_rejected(self) -> None:
        ok_gap = [[500, 180], [1000, 180], [3000, 180], [3500, 180], [4000, 180]]
        self.assertEqual(CLASSIFY(ok_gap), "normal")
        bad_gap = [[500, 180], [1000, 180], [3001, 180], [3500, 180], [4000, 180]]
        self.assertEqual(CLASSIFY(bad_gap), "uncertain")

    def test_corrupted_values_rejected(self) -> None:
        for bad_val in (math.nan, math.inf, -math.inf, -0.1, 10**400, -(10**400), True, False, "180"):
            samples = make_trace([180.0, 180.0, bad_val, 180.0, 180.0, 180.0])
            self.assertEqual(CLASSIFY(samples), "uncertain")
        # F1 overflow counterexamples (single-row and timestamp overflow).
        self.assertEqual(CLASSIFY([[500, 10**400]]), "uncertain")
        self.assertEqual(
            CLASSIFY([[500, 180.0], [1000, 180.0], [10**400, 180.0], [2000, 180.0], [2500, 180.0]]),
            "uncertain",
        )


class TestClassifyShortWindows(unittest.TestCase):
    """Category: short load windows (1s/2s vs 3s minimum boundary)."""

    def test_1s_and_2s_runs_are_uncertain(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([180.0])), "uncertain")
        self.assertEqual(CLASSIFY(make_trace([70.0, 70.0])), "uncertain")
        self.assertEqual(CLASSIFY(make_trace([180.0, 180.0, 180.0])), "uncertain")
        self.assertEqual(CLASSIFY(make_trace([70.0, 70.0, 70.0, 70.0])), "uncertain")

    def test_4_valid_points_spanning_2000ms_is_uncertain(self) -> None:
        samples = [[500, 180], [1000, 180], [1500, 180], [2500, 180]]
        self.assertEqual(CLASSIFY(samples), "uncertain")

    def test_5_valid_points_spanning_1999ms_vs_2000ms(self) -> None:
        short_span = [[500, 180], [1000, 180], [1500, 180], [2000, 180], [2499, 180]]
        self.assertEqual(CLASSIFY(short_span), "uncertain")
        exact_normal = [[500, 180], [1000, 180], [1500, 180], [2000, 180], [2500, 180]]
        self.assertEqual(CLASSIFY(exact_normal), "normal")
        exact_abnormal = [[500, 70], [1000, 70], [1500, 70], [2000, 70], [2500, 70]]
        self.assertEqual(CLASSIFY(exact_abnormal), "abnormal")


class TestClassifyFalsePositives(unittest.TestCase):
    """Category: false-positive guards (never mislabel normal/grey as abnormal)."""

    def test_single_worker_low_turbo_is_normal(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([102.0, 105.0, 110.0, 115.0, 120.0, 118.0])), "normal")

    def test_turbo_droop_above_100_is_not_abnormal(self) -> None:
        # >45% relative drop from 198% to 105%, yet still >= 100% nominal!
        vals = [198.0, 195.0, 160.0, 130.0, 112.0, 108.0, 105.0, 105.0, 104.0, 105.0]
        self.assertEqual(CLASSIFY(make_trace(vals)), "normal")

    def test_grey_zone_is_uncertain_not_abnormal(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([92.0] * 10)), "uncertain")
        self.assertEqual(CLASSIFY(make_trace([180.0] * 4 + [90.0] * 6)), "uncertain")

    def test_single_trailing_teardown_dip_is_normal(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([180.0] * 9 + [68.0])), "normal")


class TestClassifyIsolatedOutliers(unittest.TestCase):
    """Category: isolated glitches vs sustained anomalies."""

    def test_single_dip_anywhere_in_normal_stays_normal(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([65.0, 180.0, 180.0, 180.0, 180.0])), "normal")
        self.assertEqual(CLASSIFY(make_trace([180.0, 180.0, 65.0, 180.0, 180.0])), "normal")
        self.assertEqual(CLASSIFY(make_trace([180.0, 180.0, 180.0, 180.0, 65.0])), "normal")

    def test_single_spike_anywhere_in_abnormal_stays_abnormal(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([180.0, 70.0, 70.0, 70.0, 70.0])), "abnormal")
        self.assertEqual(CLASSIFY(make_trace([70.0, 70.0, 180.0, 70.0, 70.0])), "abnormal")
        self.assertEqual(CLASSIFY(make_trace([70.0, 70.0, 70.0, 70.0, 180.0])), "abnormal")
        self.assertEqual(CLASSIFY(make_trace([180.0, 180.0, 180.0, 70.0, 70.0, 175.0, 70.0, 70.0])), "abnormal")

    def test_two_consecutive_dips_or_alternating_or_excess_outliers_are_uncertain(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([180.0, 180.0, 70.0, 70.0, 180.0, 180.0])), "uncertain")
        self.assertEqual(CLASSIFY(make_trace([180.0, 70.0, 180.0, 70.0, 180.0])), "uncertain")
        # 2 isolated dips out of 9 = 22.2% > 20% -> uncertain.
        self.assertEqual(CLASSIFY(make_trace([180.0, 70.0, 180.0, 180.0, 180.0, 70.0, 180.0, 180.0, 180.0])), "uncertain")
        # 3 raw abnormal + 1 trailing spike in 4-pt despiked tail -> 1/4 = 25% > 20% -> uncertain.
        self.assertEqual(CLASSIFY(make_trace([180.0, 180.0, 70.0, 70.0, 70.0, 180.0])), "uncertain")


class TestClassifyRecoveryAndOscillation(unittest.TestCase):
    """Category: recovery and multi-reversal oscillation inside a single window."""

    def test_low_to_high_recovery_is_uncertain(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([70.0] * 5 + [175.0] * 5)), "uncertain")

    def test_high_low_high_recovery_is_uncertain(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([180.0] * 3 + [70.0] * 4 + [180.0] * 4)), "uncertain")

    def test_two_trailing_normals_after_abnormal_is_uncertain(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([70.0] * 6 + [170.0, 170.0])), "uncertain")

    def test_low_high_low_oscillation_is_uncertain(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([70.0] * 4 + [180.0] * 4 + [70.0] * 4)), "uncertain")

    def test_brief_trailing_drop_is_uncertain_while_gradual_ramp_to_sustained_low_is_abnormal(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([180.0] * 6 + [70.0, 70.0, 70.0])), "uncertain")
        ramp = [180.0, 145.0, 110.0, 92.0, 80.0, 72.0, 70.0, 70.0]
        self.assertEqual(CLASSIFY(make_trace(ramp)), "abnormal")


class TestClassifyNonMonotonic(unittest.TestCase):
    """Category: non-monotonic, duplicate, negative, or invalid timestamps."""

    def test_duplicate_or_rewound_or_negative_timestamps_are_uncertain(self) -> None:
        dup = [[500, 180], [1000, 180], [1000, 180], [1500, 180], [2000, 180], [2500, 180]]
        rew = [[500, 180], [1500, 180], [1200, 180], [2000, 180], [2500, 180], [3000, 180]]
        neg = [[-10, 180], [500, 180], [1000, 180], [1500, 180], [2000, 180]]
        nan_t = [[500, 180], [math.nan, 180], [1500, 180], [2000, 180], [2500, 180]]
        bool_t = [[False, 180], [500, 180], [1000, 180], [1500, 180], [2000, 180]]
        for bad in (dup, rew, neg, nan_t, bool_t):
            self.assertEqual(CLASSIFY(bad), "uncertain")


class TestClassifyExactBoundaries(unittest.TestCase):
    """Category: exact numeric and span boundaries."""

    def test_band_boundaries_100_and_85(self) -> None:
        self.assertEqual(CLASSIFY(make_trace([100.0] * 5, start_ms=0.0)), "normal")
        self.assertEqual(CLASSIFY(make_trace([99.99] * 5)), "uncertain")
        self.assertEqual(CLASSIFY(make_trace([85.01] * 5)), "uncertain")
        self.assertEqual(CLASSIFY(make_trace([85.0] * 5)), "abnormal")

    def test_abnormal_tail_count_and_span_boundaries(self) -> None:
        # Exact 4-sample / 1500ms trailing abnormal suffix -> abnormal.
        self.assertEqual(CLASSIFY(make_trace([100.0, 100.0, 100.0, 85.0, 85.0, 85.0, 85.0])), "abnormal")
        # 3-sample / 1000ms trailing abnormal suffix -> uncertain.
        self.assertEqual(CLASSIFY(make_trace([100.0, 100.0, 100.0, 100.0, 85.0, 85.0, 85.0])), "uncertain")
        # 4 trailing abnormal samples compressed into 1499ms -> uncertain.
        dense = [[500, 180], [1000, 180], [1500, 180], [2000, 85], [2500, 85], [3000, 85], [3499, 85]]
        self.assertEqual(CLASSIFY(dense), "uncertain")

    def test_exact_20_pct_outlier_boundary(self) -> None:
        # 2 isolated dips out of 10 = exact 20% (5*2 <= 10) -> normal.
        vals_20 = [180.0, 70.0, 180.0, 180.0, 180.0, 180.0, 70.0, 180.0, 180.0, 180.0]
        self.assertEqual(CLASSIFY(make_trace(vals_20)), "normal")


class TestDecaySlicingAndStudyCriteria(unittest.TestCase):
    """Counterexamples for throughput/ISNet decay, slicing, reversals, recovery, overhead, stop-batch, attribution."""

    def test_cpu_decay_normal_decayed_preslow_intermediate_and_short(self) -> None:
        normal_b = [make_buckets([4_000_000] * 10)]
        self.assertEqual(oracle.evaluate_cpu_decay(normal_b, 10.0, 4_000_000.0)["regime"], "normal")

        decayed_b = [make_buckets([4_000_000] * 3 + [1_000_000] * 7, [1.0] * 3 + [0.45] * 7)]
        self.assertEqual(oracle.evaluate_cpu_decay(decayed_b, 10.0, 4_000_000.0)["regime"], "decayed")

        # Already slow from t=0: early/late ratio is 1.0, caught via clean baseline!
        preslow_b = [make_buckets([1_000_000] * 10, [0.45] * 10)]
        self.assertEqual(oracle.evaluate_cpu_decay(preslow_b, 10.0, 4_000_000.0)["regime"], "decayed")

        mid_b = [make_buckets([4_000_000] * 3 + [3_100_000] * 7)]
        self.assertEqual(oracle.evaluate_cpu_decay(mid_b, 10.0, 4_000_000.0)["regime"], "intermediate")

        short_ok = [make_buckets([4_000_000, 3_900_000, 3_950_000])]
        self.assertEqual(oracle.evaluate_cpu_decay(short_ok, 3.0, 4_000_000.0)["regime"], "normal")
        self.assertEqual(oracle.evaluate_cpu_decay(short_ok, 3.0, None)["regime"], "intermediate")

        with self.assertRaises(ValueError):
            oracle.evaluate_cpu_decay([[[1000, 1000, 100], [900, 1000, 200]]], 2.0)

    def test_60s_slicing_pinpoints_transition(self) -> None:
        # 0..10s normal (20 pts), 10..60s abnormal (100 pts) at 500ms spacing starting at 250ms.
        vals = [180.0] * 20 + [70.0] * 100
        samples = make_trace(vals, step_ms=500.0, start_ms=250.0)
        slices = oracle.slice_60s_pdh(samples, classifier=CLASSIFY)
        self.assertEqual(len(slices), 12)
        self.assertEqual([s["state"] for s in slices], ["normal", "normal"] + ["abnormal"] * 10)

    def test_isnet_decay_criteria(self) -> None:
        fast = [590, 560, 555, 560, 570, 575, 565, 580, 570, 575, 565, 570]
        self.assertEqual(oracle.evaluate_isnet_decay(fast)["regime"], "non_decayed")

        stall = [590, 560, 555, 540, 1600, 8500, 8400, 8300, 8600, 8200, 8400, 8300]
        res = oracle.evaluate_isnet_decay(stall)
        self.assertEqual(res["regime"], "decayed")
        self.assertEqual(res["stall_positions"][0], 5)

        # Pre-slow from call 1: multiplier < 2x, still caught by late median >= 3000ms.
        preslow = [8200] * 12
        res_pre = oracle.evaluate_isnet_decay(preslow)
        self.assertEqual(res_pre["stall_count"], 0)
        self.assertEqual(res_pre["regime"], "decayed")

        mid = [600, 600, 600, 600] + [1800] * 8
        # 1800 >= 2*600 AND >= 1500 triggers stall; test true intermediate (calls 2-3 = 1100, late = 1800).
        true_mid = [1100, 1100, 1100, 1100] + [1800] * 8
        self.assertEqual(oracle.evaluate_isnet_decay(true_mid)["regime"], "intermediate")
        self.assertEqual(oracle.evaluate_isnet_decay(mid)["regime"], "decayed")

    def test_repeated_reversals_and_discordance(self) -> None:
        self.assertEqual(
            oracle.evaluate_reversals(["normal", "abnormal", "normal", "abnormal", "normal"])["verdict"],
            "REPRODUCIBLE_REVERSAL",
        )
        self.assertEqual(
            oracle.evaluate_reversals(["normal", "abnormal", "normal"])["verdict"],
            "SINGLE_REVERSAL_UNCONFIRMED",
        )
        self.assertEqual(
            oracle.evaluate_reversals(["normal", "abnormal"])["verdict"],
            "NO_REVERSAL_OBSERVED",
        )
        # Uncertain breaks direct N<->A transitions.
        self.assertEqual(
            oracle.evaluate_reversals(["normal", "uncertain", "abnormal", "uncertain", "normal"])["verdict"],
            "NO_REVERSAL_OBSERVED",
        )
        # PDH normal while workload decayed must flag discordance.
        disc = oracle.evaluate_reversals(["normal", "normal"], ["normal", "decayed"])
        self.assertEqual(disc["verdict"], "SIGNAL_WORKLOAD_DISCORDANCE")
        self.assertEqual(disc["discordant_indices"], [1])

    def test_same_concurrency_recovery(self) -> None:
        self.assertEqual(oracle.evaluate_recovery("normal", "normal", 4.0, 3.8)["status"], "recovered")
        self.assertEqual(oracle.evaluate_recovery("normal", "abnormal", 4.0, 0.5)["status"], "not_recovered_hysteresis")
        self.assertEqual(oracle.evaluate_recovery("normal", "normal", 4.0, 2.5)["status"], "not_recovered_hysteresis")
        self.assertEqual(oracle.evaluate_recovery("normal", "normal", 4.0, 3.1)["status"], "uncertain_recovery")
        self.assertEqual(oracle.evaluate_recovery("abnormal", "normal", 0.5, 4.0)["status"], "baseline_already_abnormal")
        self.assertEqual(
            oracle.evaluate_recovery("normal", "normal", 7.4, 7.6, metric_kind="latency")["status"],
            "recovered",
        )
        self.assertEqual(
            oracle.evaluate_recovery("normal", "normal", 7.4, 7.5, metric_kind="latency", correctness_ok=False)["status"],
            "hard_fail_correctness",
        )

    def test_lightweight_observer_overhead(self) -> None:
        ok_pairs = [
            {"duration_s": 10.0, "on_wall_ms": 10200, "off_wall_ms": 10050, "on_regime": "normal", "off_regime": "normal"},
            {"duration_s": 1.0, "on_wall_ms": 1350, "off_wall_ms": 1050, "on_regime": "normal", "off_regime": "normal"},
        ]
        self.assertEqual(oracle.evaluate_overhead(ok_pairs)["verdict"], "acceptable")

        heavy = [{"duration_s": 10.0, "on_wall_ms": 11200, "off_wall_ms": 10000, "on_regime": "normal", "off_regime": "normal"}]
        self.assertEqual(oracle.evaluate_overhead(heavy)["verdict"], "OVERHEAD_EXCEEDED")

        artifact = [
            {"duration_s": 10.0, "on_wall_ms": 65000, "off_wall_ms": 7500, "on_regime": "decayed", "off_regime": "non_decayed"},
            {"duration_s": 10.0, "on_wall_ms": 66000, "off_wall_ms": 7400, "on_regime": "decayed", "off_regime": "non_decayed"},
        ]
        self.assertEqual(oracle.evaluate_overhead(artifact)["verdict"], "OBSERVER_ARTIFACT_SUSPECTED")

    def test_stop_batch_hard_fail_and_interference(self) -> None:
        clean_rows = [[(i + 1) * 500, 60.0, 50.0, 1] for i in range(12)]
        base = {
            "in_inner_job": True,
            "orphan_processes": 0,
            "exit_code": 0,
            "outer_wall_ms": 15500.0,
            "peak_ws_bytes": 1_300_000_000,
            "log_bytes": 4096,
            "batch_elapsed_ms": 600_000.0,
            "disk_used_bytes": 100_000_000,
            "ac_start": 1,
            "ac_end": 1,
            "actual_gap_ms": 30_200.0,
            "planned_gap_ms": 30_000.0,
            "background_rows": clean_rows,
            "rerun_count": 0,
        }
        self.assertEqual(oracle.evaluate_stop_batch(base)["action"], "NONE")

        # Hard-fail counterexamples.
        hard_mutations = [
            {"in_inner_job": False},
            {"breakaway_flag": True},
            {"orphan_processes": 1},
            {"timeout_triggered": True},
            {"correctness_ok": False},
            {"outer_wall_ms": 240_001.0},
            {"peak_ws_bytes": oracle.PEAK_WS_BUDGET_BYTES + 1},
            {"log_bytes": oracle.LOG_BUDGET_BYTES + 1},
            {"batch_elapsed_ms": oracle.BATCH_WALL_BUDGET_MS + 1},
            {"disk_used_bytes": oracle.DISK_BUDGET_BYTES + 1},
            {"ac_start": 0},
            {"background_rows": clean_rows[:5] + [[3000, 60.0, 50.0, 0]]},
            {"actual_gap_ms": -60.0, "planned_gap_ms": 0.0},
            {"actual_gap_ms": 50_000.0, "planned_gap_ms": 30_000.0},
            {"actual_gap_ms": 29_000.0, "planned_gap_ms": 30_000.0},
        ]
        for mut in hard_mutations:
            cfg = {**base, **mut}
            self.assertEqual(oracle.evaluate_stop_batch(cfg)["action"], "STOP_HARD_FAIL", msg=str(mut))

        # 9-sample high residual is NOT yet 10 consecutive; 10-sample >=40pp triggers stop & invalidate.
        rows_9 = [[(i + 1) * 500, 90.0, 45.0, 1] for i in range(9)]
        self.assertEqual(oracle.evaluate_stop_batch({**base, "background_rows": rows_9})["action"], "NONE")
        rows_10 = [[(i + 1) * 500, 90.0, 45.0, 1] for i in range(10)]
        self.assertEqual(
            oracle.evaluate_stop_batch({**base, "background_rows": rows_10, "rerun_count": 0})["action"],
            "STOP_INTERFERENCE_INVALIDATE",
        )
        self.assertEqual(
            oracle.evaluate_stop_batch({**base, "background_rows": rows_10, "rerun_count": 1})["action"],
            "BLOCKED_INTERFERENCE",
        )

    def test_non_presumptive_attribution_and_cli_self_check(self) -> None:
        self.assertEqual(
            oracle.evaluate_attribution({"forward": {"states": ["normal", "normal"]}, "reverse": {"states": ["normal", "normal"]}})["classification"],
            "MACHINE_STATE_DRIVEN",
        )
        self.assertEqual(
            oracle.evaluate_attribution({
                "forward": {"states": ["abnormal", "normal"], "env_lead_abnormal": True, "env_indep_abnormal": False},
                "reverse": {"states": ["normal", "abnormal"], "env_lead_abnormal": True, "env_indep_abnormal": False},
            })["classification"],
            "ENV_DRIVEN",
        )
        self.assertEqual(
            oracle.evaluate_attribution({
                "forward": {"states": ["normal", "abnormal"], "early_slot_abnormal": False, "late_slot_abnormal": True},
                "reverse": {"states": ["normal", "abnormal"], "early_slot_abnormal": False, "late_slot_abnormal": True},
            })["classification"],
            "ORDER_DRIVEN",
        )
        self.assertEqual(
            oracle.evaluate_attribution({
                "forward": {"states": ["normal", "abnormal"], "w1_abnormal": False, "w12_abnormal": True, "long_abnormal_short_normal": True},
                "reverse": {"states": ["abnormal", "normal"], "w1_abnormal": False, "w12_abnormal": True, "long_abnormal_short_normal": True},
            })["classification"],
            "CONCURRENCY_AND_DURATION_DRIVEN",
        )
        with self.assertRaises(ValueError):
            oracle.evaluate_attribution({"presets_causality": True, "forward": {}, "reverse": {}})

        proc = subprocess.run(
            [sys.executable, "-B", str(HERE / "state_oracle.py"), "--self-check"],
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["study_id"], oracle.STUDY_ID)
        self.assertFalse(payload["presets_causality"])
        self.assertFalse(payload["authorizes_default_change"])


if __name__ == "__main__":
    unittest.main()
