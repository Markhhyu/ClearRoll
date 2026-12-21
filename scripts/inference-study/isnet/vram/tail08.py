"""DIR-08 normalized sampler-tail analyzer (pure standard library, offline).

``analyze(blocks, arms)`` consumes eight 16-tick blocks in the fixed order
``ABBABAAB``.  ``arms`` is ``"PN"`` (A=Python original P, B=native07 N) or
``"NI"`` (A=native07 N, B=itemized-clock-only I).  Each block is
``{"arm": <actual char>, "ticks": [16 tick dicts]}``.  Each tick has exactly
``cycle, wait, cpu, free, pdh, dup, main``; all times are ms and ``cpu``
overlaps wall time.  A check is ``{"total": ms, "parts": null | [3 ms]}``;
``parts`` is allowed only on arm I and required there (create/walkMatch/close
sum <= total).  ``dup`` may be null when that extra check was not executed
(null is never zero-filled); the first tick of every block must have ``dup``.

Every block's cycle gaps are strictly positive and <= 1000 ms (original hard
line).  Wall components wait+free+pdh+main+dup must fit inside cycle.  The
16 cycle gaps give cumulative completion times; the last-second window is
taken backwards from the last point (included points satisfy end - t <=
1000 ms) and is reported with count, span and short flag (short = count < 5
or span < 550 ms).  Timestamps and window/span comparisons use exact
``Fraction(str(cycle))`` arithmetic; only the displayed ``spanMs`` is
converted to float.  Short windows and cycles > 250 ms are reported, not
silently dropped, and this model never returns a release/admission verdict.

Segment statistics are unrounded median, nearest-rank P95
(``ceil(0.95*n)-1``) and max.  ``other`` is wall residual
``cycle - wait - free - pdh - dup - main`` (includes scheduling, timer
granularity, guard and recording costs; not pure scheduling).  ``cpu`` is
never added to wall components; check ``parts`` are subsets of check totals;
maxima from different cycles are never summed.
"""

from __future__ import annotations

from fractions import Fraction
import math
import statistics

ORDER = "ABBABAAB"
PAIR_ORDER = ("AB", "BA", "BA", "AB")
ALLOWED_ARMS = ("PN", "NI")
TICK_KEYS = frozenset(("cycle", "wait", "cpu", "free", "pdh", "dup", "main"))
CHECK_KEYS = frozenset(("total", "parts"))
WAIT_TARGET_MS = 80.0
OVER_250_MS = 250.0
MAX_CYCLE_MS = 1000.0
WINDOW_MS = 1000.0
MIN_WINDOW_POINTS = 5
MIN_WINDOW_SPAN_MS = 550.0
WINDOW_EXACT = Fraction(1000, 1)
MIN_WINDOW_SPAN_EXACT = Fraction(550, 1)
TOL_MS = 0.001


def _require(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def _duration(value, label: str):
    if type(value) is int:
        _require(value >= 0, f"invalid {label}")
        return value
    if type(value) is float:
        _require(math.isfinite(value) and value >= 0.0, f"invalid {label}")
        return value
    raise ValueError(f"invalid {label}")


def _parse_check(record, arm_char: str, label: str):
    _require(type(record) is dict and set(record) == CHECK_KEYS,
             f"{label} schema")
    total = _duration(record["total"], f"{label}.total")
    parts = record["parts"]
    if arm_char == "I":
        _require(type(parts) is list and len(parts) == 3,
                 f"{label}.parts must be a 3-list for I")
        values = [_duration(part, f"{label}.parts[{index}]")
                  for index, part in enumerate(parts)]
        _require(sum(values) <= total + TOL_MS,
                 f"{label}.parts exceed total")
        return total, tuple(values)
    _require(parts is None, f"{label}.parts must be null for {arm_char}")
    return total, None


def _parse_ticks(ticks, block_index: int, arm_char: str):
    _require(type(ticks) is list and len(ticks) == 16,
             f"block {block_index} must have 16 ticks")
    parsed = []
    for tick_index, tick in enumerate(ticks):
        label = f"block {block_index} tick {tick_index}"
        _require(type(tick) is dict and set(tick) == TICK_KEYS,
                 f"{label} schema")
        cycle = _duration(tick["cycle"], f"{label}.cycle")
        _require(0 < cycle <= MAX_CYCLE_MS, f"{label}.cycle outside (0,1000]")
        wait = _duration(tick["wait"], f"{label}.wait")
        cpu = _duration(tick["cpu"], f"{label}.cpu")
        free = _duration(tick["free"], f"{label}.free")
        pdh = _duration(tick["pdh"], f"{label}.pdh")
        main_total, main_parts = _parse_check(tick["main"], arm_char,
                                              f"{label}.main")
        dup_obj = tick["dup"]
        if dup_obj is None:
            dup_total = None
            dup_parts = None
        else:
            dup_total, dup_parts = _parse_check(dup_obj, arm_char,
                                                f"{label}.dup")
        if tick_index == 0:
            _require(dup_obj is not None,
                     f"{label}.dup is required on the first tick")
        wall_used = wait + free + pdh + main_total + (
            dup_total if dup_total is not None else 0)
        _require(wall_used <= cycle + TOL_MS,
                 f"{label} wall parts exceed cycle")
        other = max(0.0, cycle - wall_used)
        if arm_char == "I":
            calls = [main_parts] + ([dup_parts] if dup_obj is not None else [])
            parts = tuple(sum(call[i] for call in calls) for i in range(3))
            check_total = main_total + (dup_total if dup_total is not None else 0)
            outside_inner = max(0.0, check_total - sum(parts))
        else:
            parts = None
            outside_inner = None
        parsed.append({
            "block": block_index,
            "tick": tick_index,
            "cycle": cycle,
            "wait": wait,
            "excessWait": wait - WAIT_TARGET_MS,
            "cpu": cpu,
            "free": free,
            "pdh": pdh,
            "dup": dup_total,
            "main": main_total,
            "other": other,
            "parts": parts,
            "outsideInner": outside_inner,
        })
    return parsed


def _parse_blocks(blocks, arms: str):
    _require(type(arms) is str and arms in ALLOWED_ARMS,
             "arms must be 'PN' or 'NI'")
    _require(type(blocks) is list and len(blocks) == 8,
             "blocks must be a list of 8")
    a_char, b_char = arms[0], arms[1]
    parsed = []
    for index, block in enumerate(blocks):
        tag = ORDER[index]
        expected = a_char if tag == "A" else b_char
        _require(type(block) is dict and set(block) == {"arm", "ticks"},
                 f"block {index} schema")
        _require(type(block["arm"]) is str and block["arm"] == expected,
                 f"block {index} arm/order")
        parsed.append({
            "index": index,
            "arm": expected,
            "ticks": _parse_ticks(block["ticks"], index, expected),
        })
    return parsed


def _stats(values):
    if not values:
        return {"n": 0, "median": None, "p95": None, "max": None}
    ordered = sorted(values)
    n = len(ordered)
    p95_index = max(0, math.ceil(0.95 * n) - 1)
    return {
        "n": n,
        "median": statistics.median(ordered),
        "p95": ordered[p95_index],
        "max": ordered[-1],
    }


def _last_second(ticks):
    elapsed = Fraction(0, 1)
    points = []
    for tick in ticks:
        cycle = tick["cycle"]
        elapsed += (Fraction(0, 1) if cycle == 0
                    else Fraction(str(cycle)))
        points.append(elapsed)
    end = points[-1]
    tail = [point for point in points if end - point <= WINDOW_EXACT]
    count = len(tail)
    span_exact = (tail[-1] - tail[0]) if tail else Fraction(0, 1)
    return {
        "count": count,
        "spanMs": float(span_exact),
        "short": (count < MIN_WINDOW_POINTS
                  or span_exact < MIN_WINDOW_SPAN_EXACT),
    }


def _slowest(records, arm_char: str):
    slow = None
    for record in records:
        if slow is None or record["cycle"] > slow["cycle"]:
            slow = record
    if slow is None:
        raise ValueError("empty arm")
    attribution = {
        "block": slow["block"],
        "tick": slow["tick"],
        "cycle": slow["cycle"],
        "wait": slow["wait"],
        "excessWait": slow["excessWait"],
        "cpu": slow["cpu"],
        "free": slow["free"],
        "pdh": slow["pdh"],
        "dup": slow["dup"],
        "main": slow["main"],
        "other": slow["other"],
    }
    if arm_char == "I":
        attribution.update({
            "createMs": slow["parts"][0],
            "walkMatchMs": slow["parts"][1],
            "closeMs": slow["parts"][2],
            "outsideInner": slow["outsideInner"],
        })
    else:
        attribution.update({
            "createMs": None,
            "walkMatchMs": None,
            "closeMs": None,
            "outsideInner": None,
        })
    return attribution


def _arm_report(parsed_blocks, arm_char: str):
    selected = sorted(
        (block for block in parsed_blocks if block["arm"] == arm_char),
        key=lambda block: block["index"],
    )
    records = []
    for block in selected:
        records.extend(block["ticks"])
    metrics = {
        "cycle": _stats([record["cycle"] for record in records]),
        "wait": _stats([record["wait"] for record in records]),
        "excessWait": _stats([record["excessWait"] for record in records]),
        "cpu": _stats([record["cpu"] for record in records]),
        "free": _stats([record["free"] for record in records]),
        "pdh": _stats([record["pdh"] for record in records]),
        "dup": _stats([record["dup"] for record in records
                       if record["dup"] is not None]),
        "main": _stats([record["main"] for record in records]),
        "other": _stats([record["other"] for record in records]),
    }
    if arm_char == "I":
        metrics.update({
            "createMs": _stats([record["parts"][0] for record in records]),
            "walkMatchMs": _stats([record["parts"][1] for record in records]),
            "closeMs": _stats([record["parts"][2] for record in records]),
            "outsideInner": _stats([record["outsideInner"]
                                    for record in records]),
        })
    else:
        metrics.update({
            "createMs": None,
            "walkMatchMs": None,
            "closeMs": None,
            "outsideInner": None,
        })
    windows = []
    for block in selected:
        window = _last_second(block["ticks"])
        windows.append({
            "block": block["index"],
            "count": window["count"],
            "spanMs": window["spanMs"],
            "short": window["short"],
        })
    return {
        "arm": arm_char,
        "blocks": [block["index"] for block in selected],
        "n": len(records),
        "metrics": metrics,
        "over250": sum(1 for record in records
                       if record["cycle"] > OVER_250_MS),
        "shortWindows": sum(1 for window in windows if window["short"]),
        "lastSecond": windows,
        "slowest": _slowest(records, arm_char),
    }


def analyze(blocks, arms: str) -> dict:
    """Validate and summarize normalized DIR-08 blocks (JSON-safe dict).

    Structural, type, clock, nested-group, 1000 ms hard-line and first-dup
    violations raise ValueError.  Short last-second windows and cycles above
    250 ms are reported in the result (never silently dropped), and the
    result is descriptive only: no release/admission decision is returned.
    """
    parsed = _parse_blocks(blocks, arms)
    a_char, b_char = arms[0], arms[1]
    per_arm = {
        "A": _arm_report(parsed, a_char),
        "B": _arm_report(parsed, b_char),
    }
    block_stats = {}
    for block in parsed:
        block_stats[block["index"]] = _stats(
            [tick["cycle"] for tick in block["ticks"]]
        )
    pairs = []
    for index, order in enumerate(PAIR_ORDER):
        _require(order == ORDER[2 * index:2 * index + 2], "pair order")
        a_block = 2 * index + order.index("A")
        b_block = 2 * index + order.index("B")
        a_stats = block_stats[a_block]
        b_stats = block_stats[b_block]
        pairs.append({
            "pair": index + 1,
            "order": order,
            "aBlock": a_block,
            "bBlock": b_block,
            "medianDiffMs": b_stats["median"] - a_stats["median"],
            "p95DiffMs": b_stats["p95"] - a_stats["p95"],
            "maxDiffMs": b_stats["max"] - a_stats["max"],
        })
    return {
        "arms": {"A": a_char, "B": b_char},
        "order": ORDER,
        "ticksPerBlock": 16,
        "perArm": per_arm,
        "pairs": pairs,
        "limits": {
            "descriptiveOnly": True,
            "cpuOverlapsWall": True,
            "excessWaitDerivedFromWait": True,
            "partsAreCheckSubsets": True,
            "otherIsWallResidual": True,
            "maximaNotAdditive": True,
            "dupNullIsNotExecuted": True,
            "dupCadenceTrusted": True,
            "note": (
                "cpu overlaps wall and must not be added; other = cycle - "
                "wait - free - pdh - dup - main includes scheduling, timer "
                "granularity, guard and recording; excessWait = wait - 80 is "
                "derived from wait; parts are subsets of check totals; the "
                "collector guarantees the >500 ms extra-check cadence (first "
                "tick checked here); maxima and paired diffs are descriptive, "
                "not an admission decision."
            ),
        },
    }
