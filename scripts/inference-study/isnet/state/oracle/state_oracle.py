"""Independent frozen preregistration oracle for CR-65F-CPU-STATE-80D7.

Pure Python standard library only. No CPU load, no probes, no network, no writes
to the repository. Exports the frozen system-signal classifier ``classify(samples)``
and deterministic evaluators for throughput/ISNet decay, 60s slicing, repeated
reversals, same-concurrency recovery, observer overhead, stop-batch guards, and
non-presumptive attribution.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from typing import Any, Sequence

STUDY_ID = "CR-65F-CPU-STATE-80D7"
BASELINE_COMMIT = "dd348759b581087156f433098416a44417150487"
FROZEN_PROBE_SHA256 = (
    "7abdaa118ae3e3acf444d9d0661a840bb744076294a7a27e0872099bbb8979b6"
)

# Frozen system-signal 3-way classifier constants.
NORMAL_MIN = 100.0
ABNORMAL_MAX = 85.0
MIN_VALID_SAMPLES = 5
MIN_VALID_SPAN_MS = 2000.0
MIN_VALID_RATIO_NUM = 3  # 4 * M >= 3 * N  (exact 75%)
MIN_VALID_RATIO_DEN = 4
MAX_CONSECUTIVE_MISSING = 2
MAX_VALID_GAP_MS = 2000.0
MIN_ABNORMAL_TAIL_SAMPLES = 4
MIN_ABNORMAL_TAIL_SPAN_MS = 1500.0
MAX_OUTLIER_DEN = 5  # 5 * outliers <= count (exact 20%)

# Frozen throughput / ISNet decay / recovery / overhead / stop-batch constants.
CPU_DECAY_RATIO_MAX = 0.70
CPU_NORMAL_RATIO_MIN = 0.85
CPU_BASELINE_NORMAL_MIN = 0.80
SLICE_60S_WIDTH_MS = 5000.0
SLICE_60S_COUNT = 12

ISNET_STALL_MULTIPLIER = 2.0
ISNET_STALL_MIN_MS = 1500.0
ISNET_DECAY_LATE_MS = 3000.0
ISNET_NON_DECAY_LATE_MS = 1500.0

REVERSAL_MIN_ROUND_TRIPS = 2  # >=2 N->A and >=2 A->N (>=4 clean flips)
RECOVERY_NORMAL_MIN = 0.85
RECOVERY_HYSTERESIS_MAX = 0.70
ISNET_RECOVERY_MAX_RATIO = 1.20

OVERHEAD_MAX_PCT = 5.0
OVERHEAD_SHORT_MAX_MS = 500.0

PROCESS_WALL_BUDGET_MS = 240_000.0
PEAK_WS_BUDGET_BYTES = 6 * 1024 * 1024 * 1024
LOG_BUDGET_BYTES = 2 * 1024 * 1024
BATCH_WALL_BUDGET_MS = 3_600_000.0
DISK_BUDGET_BYTES = 16 * 1024 * 1024 * 1024
RESIDUAL_WINDOW_SIZE = 10
RESIDUAL_MEAN_LIMIT_PP = 40.0
MAX_INTERFERENCE_RERUNS = 1
MAX_OVERLAP_TOL_MS = 50.0
INTER_RUN_OVER_TOL_MS = 15_000.0
INTER_RUN_UNDER_TOL_MS = 500.0
ENV_EFFECT_MIN_PCT = 20.0


def _is_finite_real(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _median3(a: float, b: float, c: float) -> float:
    if a > b:
        a, b = b, a
    if b > c:
        b, c = c, b
    if a > b:
        a, b = b, a
    return b


def classify(samples: Any) -> str:
    """Classify an in-load PDH % Processor Performance trace into 3 states.

    Input: ``samples`` as a list of ``[rel_ms, pdh_pct_or_None]`` pairs (~500ms).
    Returns: ``"normal"``, ``"abnormal"``, or ``"uncertain"``.
    Never mutates ``samples`` and never coerces ``None`` to ``0``.
    """
    if not isinstance(samples, list) or not samples:
        return "uncertain"

    total = len(samples)
    valid: list[tuple[float, float]] = []
    prev_t: float | None = None
    consec_missing = 0
    max_consec_missing = 0

    for item in samples:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return "uncertain"
        raw_t, raw_v = item[0], item[1]
        if not _is_finite_real(raw_t) or raw_t < 0:
            return "uncertain"
        t = float(raw_t)
        if prev_t is not None and t <= prev_t:
            return "uncertain"
        prev_t = t

        if raw_v is None:
            consec_missing += 1
            if consec_missing > max_consec_missing:
                max_consec_missing = consec_missing
            continue

        if not _is_finite_real(raw_v) or raw_v < 0:
            return "uncertain"
        consec_missing = 0
        valid.append((t, float(raw_v)))

    m = len(valid)
    if m < MIN_VALID_SAMPLES:
        return "uncertain"
    if max_consec_missing > MAX_CONSECUTIVE_MISSING:
        return "uncertain"
    if MIN_VALID_RATIO_DEN * m < MIN_VALID_RATIO_NUM * total:
        return "uncertain"
    if valid[-1][0] - valid[0][0] < MIN_VALID_SPAN_MS:
        return "uncertain"
    for i in range(1, m):
        if valid[i][0] - valid[i - 1][0] > MAX_VALID_GAP_MS:
            return "uncertain"

    vals = [v for _, v in valid]
    despiked = [0.0] * m
    despiked[0] = _median3(vals[0], vals[1], vals[2])
    for i in range(1, m - 1):
        despiked[i] = _median3(vals[i - 1], vals[i], vals[i + 1])
    despiked[m - 1] = _median3(vals[m - 3], vals[m - 2], vals[m - 1])

    # Normal rule: all despiked >= 100.0 and raw < 100.0 <= 20% (exact 1/5).
    if all(x >= NORMAL_MIN for x in despiked):
        raw_non_normal = sum(1 for x in vals if x < NORMAL_MIN)
        if MAX_OUTLIER_DEN * raw_non_normal <= m:
            return "normal"

    # Abnormal rule: sustained trailing suffix <= 85.0 with no prior abnormal-recovery cycle.
    k = m
    while k > 0 and despiked[k - 1] <= ABNORMAL_MAX:
        k -= 1
    tail_len = m - k
    if tail_len >= MIN_ABNORMAL_TAIL_SAMPLES:
        tail_span_ms = valid[m - 1][0] - valid[k][0]
        if (
            tail_span_ms >= MIN_ABNORMAL_TAIL_SPAN_MS
            and all(x > ABNORMAL_MAX for x in despiked[:k])
        ):
            raw_non_abn = sum(1 for x in vals[k:] if x > ABNORMAL_MAX)
            if MAX_OUTLIER_DEN * raw_non_abn <= tail_len:
                return "abnormal"

    return "uncertain"


def evaluate_cpu_decay(
    worker_buckets: Sequence[Sequence[Sequence[float]]],
    duration_s: float,
    clean_baseline_iter_per_s: float | None = None,
) -> dict[str, Any]:
    """Evaluate non-ORT CPU control buckets: [[end_ms, cum_cpu_ms, cum_iter], ...]."""
    early_bins: list[tuple[float, float, float]] = []
    late_bins: list[tuple[float, float, float]] = []
    all_bins: list[tuple[float, float, float]] = []

    late_start_ms = 4900.0 if duration_s >= 10.0 else 3000.0
    for worker in worker_buckets:
        prev_t = prev_cpu = prev_n = 0.0
        for row in worker:
            end_ms, cum_cpu, cum_n = float(row[0]), float(row[1]), float(row[2])
            if end_ms <= prev_t or cum_cpu < prev_cpu or cum_n < prev_n:
                raise ValueError("non-monotonic worker bucket")
            dt, dcpu, dn = end_ms - prev_t, cum_cpu - prev_cpu, cum_n - prev_n
            all_bins.append((dt, dcpu, dn))
            if end_ms <= 2200.0:
                early_bins.append((dt, dcpu, dn))
            elif prev_t >= late_start_ms:
                late_bins.append((dt, dcpu, dn))
            prev_t, prev_cpu, prev_n = end_ms, cum_cpu, cum_n

    def _agg(bins: list[tuple[float, float, float]]) -> dict[str, float] | None:
        if not bins:
            return None
        w = sum(b[0] for b in bins)
        c = sum(b[1] for b in bins)
        n = sum(b[2] for b in bins)
        if w <= 0 or c <= 0:
            return None
        return {
            "iter_per_s": n * 1000.0 / w,
            "iter_per_cpu_s": n * 1000.0 / c,
            "cpu_frac": c / w,
        }

    overall = _agg(all_bins)
    early = _agg(early_bins)
    late = _agg(late_bins)
    if overall is None:
        return {"regime": "intermediate", "reason": "empty_or_zero_cpu"}

    baseline_ratio = (
        overall["iter_per_s"] / clean_baseline_iter_per_s
        if clean_baseline_iter_per_s and clean_baseline_iter_per_s > 0
        else None
    )

    if duration_s >= 10.0 and early and late:
        ratio = late["iter_per_s"] / early["iter_per_s"]
        cpu_ratio = late["iter_per_cpu_s"] / early["iter_per_cpu_s"]
        if (
            ratio <= CPU_DECAY_RATIO_MAX
            or cpu_ratio <= CPU_DECAY_RATIO_MAX
            or (baseline_ratio is not None and baseline_ratio <= CPU_DECAY_RATIO_MAX)
        ):
            regime = "decayed"
        elif (
            ratio >= CPU_NORMAL_RATIO_MIN
            and cpu_ratio >= CPU_NORMAL_RATIO_MIN
            and (baseline_ratio is None or baseline_ratio >= CPU_BASELINE_NORMAL_MIN)
        ):
            regime = "normal"
        else:
            regime = "intermediate"
        return {
            "regime": regime,
            "ratio": ratio,
            "cpu_ratio": cpu_ratio,
            "baseline_ratio": baseline_ratio,
            "overall": overall,
            "early": early,
            "late": late,
        }

    # Short runs (1/2/3/5s): rely on clean same-concurrency baseline ratio.
    aux_ratio = (
        late["iter_per_s"] / early["iter_per_s"] if early and late else None
    )
    if baseline_ratio is None:
        regime = "intermediate"
    elif baseline_ratio <= CPU_DECAY_RATIO_MAX:
        regime = "decayed"
    elif baseline_ratio >= CPU_NORMAL_RATIO_MIN:
        regime = "normal"
    else:
        regime = "intermediate"
    return {
        "regime": regime,
        "ratio": aux_ratio,
        "baseline_ratio": baseline_ratio,
        "overall": overall,
    }


def slice_60s_pdh(
    samples: list[list[Any]],
    slice_width_ms: float = SLICE_60S_WIDTH_MS,
    slice_count: int = SLICE_60S_COUNT,
    classifier: Any = classify,
) -> list[dict[str, Any]]:
    """Split a 60s PDH trace into non-overlapping 5s slices and classify each."""
    out: list[dict[str, Any]] = []
    for idx in range(slice_count):
        start = idx * slice_width_ms
        end = (idx + 1) * slice_width_ms
        sub = [
            [float(t) - start, v]
            for t, v in samples
            if _is_finite_real(t) and start <= float(t) < end
        ]
        out.append(
            {
                "slice": idx,
                "start_ms": start,
                "end_ms": end,
                "count": len(sub),
                "state": classifier(sub),
            }
        )
    return out


def evaluate_isnet_decay(run_ms: Sequence[float]) -> dict[str, Any]:
    """Apply frozen #355/#356 ISNet 12-call long-stall and late-median criteria."""
    if len(run_ms) != 12 or not all(_is_finite_real(x) and x > 0 for x in run_ms):
        raise ValueError("expected 12 positive finite run_ms values")
    vals = [float(x) for x in run_ms]
    m23 = (vals[1] + vals[2]) / 2.0
    stalls = [
        i + 1
        for i, v in enumerate(vals)
        if v >= ISNET_STALL_MULTIPLIER * m23 and v >= ISNET_STALL_MIN_MS
    ]
    late_median = float(statistics.median(vals[4:12]))
    if len(stalls) >= 1 or late_median >= ISNET_DECAY_LATE_MS:
        regime = "decayed"
    elif len(stalls) == 0 and late_median < ISNET_NON_DECAY_LATE_MS:
        regime = "non_decayed"
    else:
        regime = "intermediate"
    return {
        "regime": regime,
        "own_median_calls_2_3": m23,
        "stall_positions": stalls,
        "stall_count": len(stalls),
        "late_run_median_ms": late_median,
    }


def evaluate_reversals(
    pdh_states: Sequence[str],
    workload_regimes: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Count clean normal<->abnormal reversals and check PDH-vs-workload agreement."""
    n_to_a = 0
    a_to_n = 0
    for i in range(1, len(pdh_states)):
        prev, curr = pdh_states[i - 1], pdh_states[i]
        if prev == "normal" and curr == "abnormal":
            n_to_a += 1
        elif prev == "abnormal" and curr == "normal":
            a_to_n += 1

    discordant_indices: list[int] = []
    if workload_regimes is not None:
        if len(workload_regimes) != len(pdh_states):
            raise ValueError("workload_regimes length mismatch")
        for i, (ps, wr) in enumerate(zip(pdh_states, workload_regimes)):
            if (ps == "normal" and wr == "decayed") or (
                ps == "abnormal" and wr in ("normal", "non_decayed")
            ):
                discordant_indices.append(i)

    round_trips = min(n_to_a, a_to_n)
    if discordant_indices:
        verdict = "SIGNAL_WORKLOAD_DISCORDANCE"
    elif round_trips >= REVERSAL_MIN_ROUND_TRIPS:
        verdict = "REPRODUCIBLE_REVERSAL"
    elif round_trips == 1:
        verdict = "SINGLE_REVERSAL_UNCONFIRMED"
    else:
        verdict = "NO_REVERSAL_OBSERVED"

    return {
        "verdict": verdict,
        "normal_to_abnormal": n_to_a,
        "abnormal_to_normal": a_to_n,
        "round_trips": round_trips,
        "discordant_indices": discordant_indices,
    }


def evaluate_recovery(
    pre_state: str,
    post_state: str,
    pre_metric: float,
    post_metric: float,
    *,
    metric_kind: str = "throughput",
    correctness_ok: bool = True,
) -> dict[str, Any]:
    """Judge same-concurrency pre/post recovery (throughput or ISNet latency)."""
    if not correctness_ok:
        return {"status": "hard_fail_correctness", "ratio": None}
    if pre_state == "abnormal":
        return {"status": "baseline_already_abnormal", "ratio": post_metric / pre_metric}
    if pre_state != "normal" or post_state == "uncertain":
        return {"status": "uncertain_recovery", "ratio": post_metric / pre_metric}

    ratio = post_metric / pre_metric
    if metric_kind == "throughput":
        if post_state == "normal" and ratio >= RECOVERY_NORMAL_MIN:
            status = "recovered"
        elif post_state == "abnormal" or ratio <= RECOVERY_HYSTERESIS_MAX:
            status = "not_recovered_hysteresis"
        else:
            status = "uncertain_recovery"
    elif metric_kind == "latency":
        if post_state == "normal" and ratio <= ISNET_RECOVERY_MAX_RATIO:
            status = "recovered"
        elif post_state == "abnormal" or ratio >= 1.50:
            status = "not_recovered_hysteresis"
        else:
            status = "uncertain_recovery"
    else:
        raise ValueError(f"unknown metric_kind: {metric_kind}")
    return {"status": status, "ratio": ratio}


def evaluate_overhead(
    pairs: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate paired observer_on vs observer_off overhead and regime shifts.

    Each pair: {duration_s, on_wall_ms, off_wall_ms, on_regime, off_regime}.
    """
    if not pairs:
        raise ValueError("at least one paired observation is required")
    regime_flips = 0
    max_pct = 0.0
    max_abs_ms = 0.0
    exceeded = False

    for p in pairs:
        on_ms = float(p["on_wall_ms"])
        off_ms = float(p["off_wall_ms"])
        dur_s = float(p["duration_s"])
        if off_ms <= 0 or on_ms <= 0:
            raise ValueError("wall times must be positive")
        delta_ms = on_ms - off_ms
        pct = 100.0 * delta_ms / off_ms
        if abs(pct) > abs(max_pct):
            max_pct = pct
        if abs(delta_ms) > abs(max_abs_ms):
            max_abs_ms = delta_ms
        if p["on_regime"] != p["off_regime"]:
            regime_flips += 1
        if dur_s >= 5.0:
            if abs(pct) > OVERHEAD_MAX_PCT and abs(delta_ms) > OVERHEAD_SHORT_MAX_MS:
                exceeded = True
        else:
            if abs(delta_ms) > OVERHEAD_SHORT_MAX_MS:
                exceeded = True

    if regime_flips == len(pairs) and regime_flips >= 1:
        verdict = "OBSERVER_ARTIFACT_SUSPECTED"
    elif regime_flips > 0 or exceeded:
        verdict = "OVERHEAD_EXCEEDED"
    else:
        verdict = "acceptable"
    return {
        "verdict": verdict,
        "max_overhead_pct": max_pct,
        "max_delta_wall_ms": max_abs_ms,
        "regime_flips": regime_flips,
    }


def evaluate_stop_batch(run_meta: dict[str, Any]) -> dict[str, Any]:
    """Evaluate inherited #355/#356 hard-fail and interference stop-batch rules."""
    hard_errors: list[str] = []
    interference_errors: list[str] = []

    if run_meta.get("in_inner_job") is False or run_meta.get("orphan_processes", 0) > 0:
        hard_errors.append("job_guard_failed")
    if run_meta.get("breakaway_flag") is True:
        hard_errors.append("forbidden_breakaway_flag")
    if run_meta.get("exit_code", 0) != 0 or run_meta.get("timeout_triggered") is True:
        hard_errors.append("nonzero_exit_or_timeout")
    if run_meta.get("correctness_ok", True) is False or run_meta.get("pins_ok", True) is False:
        hard_errors.append("correctness_or_pin_failed")
    if run_meta.get("system_or_repo_mutated") is True:
        hard_errors.append("forbidden_mutation")

    wall_cap = float(run_meta.get("wall_cap_ms", PROCESS_WALL_BUDGET_MS))
    if float(run_meta.get("outer_wall_ms", 0.0)) > min(PROCESS_WALL_BUDGET_MS, wall_cap):
        hard_errors.append("process_wall_budget_exceeded")
    if float(run_meta.get("peak_ws_bytes", 0.0)) > PEAK_WS_BUDGET_BYTES:
        hard_errors.append("working_set_budget_exceeded")
    if float(run_meta.get("log_bytes", 0.0)) > LOG_BUDGET_BYTES:
        hard_errors.append("log_budget_exceeded")
    if float(run_meta.get("batch_elapsed_ms", 0.0)) > BATCH_WALL_BUDGET_MS:
        hard_errors.append("batch_wall_budget_exceeded")
    if float(run_meta.get("disk_used_bytes", 0.0)) > DISK_BUDGET_BYTES:
        hard_errors.append("disk_budget_exceeded")

    if run_meta.get("ac_start") == 0 or run_meta.get("ac_end") == 0:
        hard_errors.append("ac_power_lost_boundary")

    if "actual_gap_ms" in run_meta:
        gap = float(run_meta["actual_gap_ms"])
        planned = float(run_meta.get("planned_gap_ms", 0.0))
        if gap < -MAX_OVERLAP_TOL_MS:
            hard_errors.append("overlapping_runs")
        elif planned > 0 and gap < planned - INTER_RUN_UNDER_TOL_MS:
            hard_errors.append("planned_rest_cut_short")
        elif gap > planned + INTER_RUN_OVER_TOL_MS:
            hard_errors.append("hidden_wait_exceeded")

    # Background telemetry: rows of [ms, busy_pct, own_pct, ac]
    rows = run_meta.get("background_rows", [])
    residuals: list[float] = []
    for row in rows:
        _, busy, own, ac = row
        if ac == 0:
            hard_errors.append("ac_power_lost_sample")
            break
        residuals.append(float(busy) - float(own))

    max_residual_10: float | None = None
    if len(residuals) >= RESIDUAL_WINDOW_SIZE:
        for i in range(RESIDUAL_WINDOW_SIZE - 1, len(residuals)):
            win = sum(residuals[i - RESIDUAL_WINDOW_SIZE + 1 : i + 1]) / RESIDUAL_WINDOW_SIZE
            if max_residual_10 is None or win > max_residual_10:
                max_residual_10 = win
        if max_residual_10 is not None and max_residual_10 >= RESIDUAL_MEAN_LIMIT_PP:
            interference_errors.append("sustained_background_load_ge_40pp")

    if run_meta.get("competing_heavy_job") is True:
        interference_errors.append("competing_heavy_job")

    rerun_count = int(run_meta.get("rerun_count", 0))
    if hard_errors:
        action = "STOP_HARD_FAIL"
    elif interference_errors:
        action = (
            "BLOCKED_INTERFERENCE"
            if rerun_count >= MAX_INTERFERENCE_RERUNS
            else "STOP_INTERFERENCE_INVALIDATE"
        )
    elif rerun_count > MAX_INTERFERENCE_RERUNS:
        action = "BLOCKED_INTERFERENCE"
    else:
        action = "NONE"

    return {
        "action": action,
        "hard_errors": hard_errors,
        "interference_errors": interference_errors,
        "max_residual_10_pp": max_residual_10,
    }


def evaluate_attribution(summary: dict[str, Any]) -> dict[str, Any]:
    """Non-presumptive classification of duration/concurrency/order/env/state."""
    if summary.get("presets_causality") or summary.get("authorizes_default_change"):
        raise ValueError("non-presumption guardrail violated")

    # Expect forward & reverse boolean indicators of abnormal state by factor.
    fwd = summary["forward"]
    rev = summary["reverse"]

    all_states = (
        list(fwd.get("states", []))
        + list(rev.get("states", []))
    )
    if all_states and all(s == all_states[0] for s in all_states):
        return {"classification": "MACHINE_STATE_DRIVEN", "uniform_state": all_states[0]}

    # Environment locked across both orders?
    if (
        fwd.get("env_lead_abnormal") == rev.get("env_lead_abnormal")
        and fwd.get("env_indep_abnormal") == rev.get("env_indep_abnormal")
        and fwd.get("env_lead_abnormal") != fwd.get("env_indep_abnormal")
    ):
        return {"classification": "ENV_DRIVEN"}

    # Order driven: abnormal factor level flips between forward and reverse.
    if fwd.get("late_slot_abnormal") and rev.get("late_slot_abnormal") and not (
        fwd.get("early_slot_abnormal") or rev.get("early_slot_abnormal")
    ):
        return {"classification": "ORDER_DRIVEN"}

    # Concurrency driven: 12w abnormal & 1w normal in both orders.
    if (
        fwd.get("w12_abnormal")
        and rev.get("w12_abnormal")
        and not fwd.get("w1_abnormal")
        and not rev.get("w1_abnormal")
    ):
        # Refine if duration threshold also holds cleanly.
        if (
            fwd.get("long_abnormal_short_normal")
            and rev.get("long_abnormal_short_normal")
        ):
            return {"classification": "CONCURRENCY_AND_DURATION_DRIVEN"}
        return {"classification": "CONCURRENCY_DRIVEN"}

    # Duration driven across both orders.
    if fwd.get("long_abnormal_short_normal") and rev.get("long_abnormal_short_normal"):
        return {"classification": "DURATION_DRIVEN"}

    return {"classification": "MIXED_OR_INCONCLUSIVE"}


def get_self_check_contract() -> dict[str, Any]:
    return {
        "study_id": STUDY_ID,
        "baseline_commit": BASELINE_COMMIT,
        "frozen_probe_sha256": FROZEN_PROBE_SHA256,
        "classifier": {
            "signature": "classify(samples) -> 'normal' | 'abnormal' | 'uncertain'",
            "normal_min": NORMAL_MIN,
            "abnormal_max": ABNORMAL_MAX,
            "min_valid_samples": MIN_VALID_SAMPLES,
            "min_valid_span_ms": MIN_VALID_SPAN_MS,
            "min_valid_ratio": f"{MIN_VALID_RATIO_NUM}/{MIN_VALID_RATIO_DEN}",
            "max_consecutive_missing": MAX_CONSECUTIVE_MISSING,
            "max_valid_gap_ms": MAX_VALID_GAP_MS,
            "min_abnormal_tail_samples": MIN_ABNORMAL_TAIL_SAMPLES,
            "min_abnormal_tail_span_ms": MIN_ABNORMAL_TAIL_SPAN_MS,
            "max_outlier_fraction": f"1/{MAX_OUTLIER_DEN}",
        },
        "planned_durations_s": [1, 2, 3, 5, 10, 30, 60],
        "planned_workers": [1, 12],
        "slice_60s": {"width_ms": SLICE_60S_WIDTH_MS, "count": SLICE_60S_COUNT},
        "reversal_min_round_trips": REVERSAL_MIN_ROUND_TRIPS,
        "overhead_max_pct": OVERHEAD_MAX_PCT,
        "overhead_short_max_ms": OVERHEAD_SHORT_MAX_MS,
        "stop_batch": {
            "process_wall_budget_ms": PROCESS_WALL_BUDGET_MS,
            "peak_ws_budget_bytes": PEAK_WS_BUDGET_BYTES,
            "log_budget_bytes": LOG_BUDGET_BYTES,
            "batch_wall_budget_ms": BATCH_WALL_BUDGET_MS,
            "disk_budget_bytes": DISK_BUDGET_BYTES,
            "residual_window_size": RESIDUAL_WINDOW_SIZE,
            "residual_mean_limit_pp": RESIDUAL_MEAN_LIMIT_PP,
            "max_interference_reruns": MAX_INTERFERENCE_RERUNS,
        },
        "presets_causality": False,
        "authorizes_default_change": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-check" in args:
        print(json.dumps(get_self_check_contract(), indent=2))
        return 0
    print("Usage: python -B state_oracle.py --self-check", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
