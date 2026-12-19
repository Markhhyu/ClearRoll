"""Frozen three-way classifier for in-load system PDH ``% Processor Performance``.

Pure Python standard-library implementation of the independently frozen
preregistration for CR-65F-CPU-STATE-80D7.  Cross-platform and side-effect
free: no I/O, no clock, no dependency on Windows or the oracle module, and the
caller's ``samples`` are never mutated.
"""

from __future__ import annotations

import math
from typing import Any

NORMAL_MIN = 100.0
ABNORMAL_MAX = 85.0
MIN_VALID_SAMPLES = 5
MIN_VALID_SPAN_MS = 2000.0
MAX_CONSECUTIVE_MISSING = 2
MAX_VALID_GAP_MS = 2000.0
MIN_ABNORMAL_TAIL_SAMPLES = 4
MIN_ABNORMAL_TAIL_SPAN_MS = 1500.0
# Exact rational thresholds: valid_ratio = 3/4, outlier_fraction = 1/5.
MIN_VALID_RATIO = (3, 4)
MAX_OUTLIER_RATIO = (1, 5)


def _is_finite_real(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        # Integers too large to convert to a finite float are corrupt input.
        return False


def _median3(a: float, b: float, c: float) -> float:
    if a > b:
        a, b = b, a
    if b > c:
        b, c = c, b
    if a > b:
        a, b = b, a
    return b


def _despike(values: list[float]) -> list[float]:
    """3-point median that removes only single isolated spikes/dips."""
    m = len(values)
    out = [_median3(values[0], values[1], values[2])]
    out.extend(
        _median3(values[i - 1], values[i], values[i + 1]) for i in range(1, m - 1)
    )
    out.append(_median3(values[m - 3], values[m - 2], values[m - 1]))
    return out


def classify(samples: Any) -> str:
    """Return ``"normal"``, ``"abnormal"`` or ``"uncertain"`` for ``samples``.

    ``samples`` is a list of ``[rel_ms, pdh_pct_or_none]`` pairs covering only
    the load window (~500 ms spacing).  ``rel_ms`` must be a finite non-negative
    real (not ``bool``) and strictly increase.  ``pdh_pct_or_none`` is either
    ``None`` (missing, never coerced to zero) or a finite non-negative real
    (not ``bool``).  Malformed input returns ``"uncertain"``.
    """
    # 1. Structure, corruption and strict monotonicity gate.
    if not isinstance(samples, list) or not samples:
        return "uncertain"

    valid: list[tuple[float, float]] = []
    previous_t: float | None = None
    missing_run = 0
    longest_missing_run = 0

    for row in samples:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            return "uncertain"
        raw_t, raw_v = row[0], row[1]
        if not _is_finite_real(raw_t) or raw_t < 0:
            return "uncertain"
        t = float(raw_t)
        if previous_t is not None and t <= previous_t:
            return "uncertain"
        previous_t = t

        if raw_v is None:
            missing_run += 1
            if missing_run > longest_missing_run:
                longest_missing_run = missing_run
            continue
        if not _is_finite_real(raw_v) or raw_v < 0:
            return "uncertain"
        missing_run = 0
        valid.append((t, float(raw_v)))

    # 2. Missing-data and short-window gate.
    total = len(samples)
    count = len(valid)
    if count < MIN_VALID_SAMPLES:
        return "uncertain"
    if longest_missing_run > MAX_CONSECUTIVE_MISSING:
        return "uncertain"
    if MIN_VALID_RATIO[1] * count < MIN_VALID_RATIO[0] * total:
        return "uncertain"
    if valid[-1][0] - valid[0][0] < MIN_VALID_SPAN_MS:
        return "uncertain"
    if any(
        valid[i][0] - valid[i - 1][0] > MAX_VALID_GAP_MS
        for i in range(1, count)
    ):
        return "uncertain"

    # 3. Isolated-point despike (3-point median).
    values = [value for _, value in valid]
    smoothed = _despike(values)

    # 4. Normal: all despiked >= 100 and raw < 100 <= 20% (exact 1/5).
    if all(value >= NORMAL_MIN for value in smoothed):
        below = sum(1 for value in values if value < NORMAL_MIN)
        if MAX_OUTLIER_RATIO[1] * below <= MAX_OUTLIER_RATIO[0] * count:
            return "normal"

    # 5. Abnormal: sustained trailing <= 85 suffix, no earlier abnormal->recovery
    # oscillation, tail >= 4 samples and >= 1500 ms, raw > 85 outliers <= 20%.
    start = count
    while start > 0 and smoothed[start - 1] <= ABNORMAL_MAX:
        start -= 1
    tail_len = count - start
    if (
        tail_len >= MIN_ABNORMAL_TAIL_SAMPLES
        and valid[-1][0] - valid[start][0] >= MIN_ABNORMAL_TAIL_SPAN_MS
        and all(value > ABNORMAL_MAX for value in smoothed[:start])
    ):
        above = sum(1 for value in values[start:] if value > ABNORMAL_MAX)
        if MAX_OUTLIER_RATIO[1] * above <= MAX_OUTLIER_RATIO[0] * tail_len:
            return "abnormal"

    # 6. Grey zone, recovery, oscillation and insufficient tails.
    return "uncertain"
