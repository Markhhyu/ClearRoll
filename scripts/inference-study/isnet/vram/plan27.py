#!/usr/bin/env python3
"""DIR-27 IIR pre-registered plan/schedule and decomposition helpers.

Pure Python, synthetic/static only: no device, child process, build, network,
file write or previous-tier gate import.  The DIR-27 layer reuses the locked
DIR-26 build artifacts and the existing verify25/runner25 measurement and
proof rules; it does not change the IIR algorithm, shaders, tiling or
checkpoint placement.
"""
from __future__ import annotations

from statistics import median, median_high

BASELINE = "e1b521c"
TIERS = ((37, 341), (512, 512), (1024, 1024), (2048, 2048), (1021, 1031))
PRIORITY_TIERS = (4, 3)  # 1021x1031 first, then 2048x2048 (V20/H only)
ELIGIBLE_ARMS = {
    0: ("18", "20", "host", "device"),
    1: ("18", "20", "host", "device"),
    2: ("18", "20", "host", "device"),
    3: ("20", "host"),
    4: ("18", "20", "host", "device"),
}
V24_ARMS = {
    0: ("host", "device"), 1: ("host", "device"), 2: ("host", "device"),
    3: ("host",), 4: ("host", "device"),
}
MODES = ("exact", "reset-x", "reset-y")
STRATA = ("cold", "warm", "continuous")
COLD_ARM, COLD_MODE = "20", "exact"
WARM_ARM, WARM_MODE = "20", "exact"
COLD_COUNT = 1
WARM_COUNT = 1
NORMAL_PAIRS = 2
NORMAL_REPEAT_COUNT = 1
AA_REPEAT_COUNT = 3
AA_BLOCKS = 2
AA_CALIBRATION_TIERS = (0, 1, 2)
AA_HOLDOUT_TIERS = (4, 3)
FULL_PROCESS_THRESHOLD = 0.05
AA_DRIFT_THRESHOLD = 0.05
BUILD_LOCK_REF = "D26-build.lock"
P0_QUALIFICATION = {
    "label": "p0iir", "width": 37, "height": 341, "arm": "20",
    "mode": "exact", "repeats": 2, "floor_screen": 4608,
    "floor_process": 4096, "full_admission": True, "not_g0": True,
}
PREVIOUS_LABEL = {4: "p0iir", 3: "g4a", 1: "g3a", 2: "g1a", 0: "g2a"}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def tier_index(width, height):
    for index, dims in enumerate(TIERS):
        if dims == (width, height):
            return index
    raise ValueError("tier")


def aa_split(index):
    check(index in range(len(TIERS)), "tier index")
    if index in AA_CALIBRATION_TIERS:
        return "calibration"
    check(index in AA_HOLDOUT_TIERS, "AA split")
    return "holdout"


def schedule(index):
    """Return the fixed DIR-27 schedule for one tier.

    Per tier: one cold and one warm V20 exact qualification (excluded from
    performance/AA), then continuous qualification (all eligible arms x
    exact/reset-x/reset-y), fixed two forward/reverse normal pair
    repetitions (repeat_count=1), and the fixed H,D,D,H (2048 H,H)
    repeat_count=3 AA blocks tagged calibration or holdout by tier.
    """
    check(index in range(len(TIERS)), "tier index")
    width, height = TIERS[index]
    arms = ELIGIBLE_ARMS[index]
    v24 = V24_ARMS[index]
    rows = []

    def add(stratum, arm, mode, phase, direction=None, repeat_count=1,
            pair_id=None, aa_set=None, aa_block=None):
        rows.append({
            "order": len(rows), "stratum": stratum, "arm": arm,
            "mode": mode, "phase": phase, "direction": direction,
            "repeat_count": repeat_count, "pair_id": pair_id,
            "aa_set": aa_set, "aa_block": aa_block,
        })

    for _ in range(COLD_COUNT):
        add("cold", COLD_ARM, COLD_MODE, "cold")
    for _ in range(WARM_COUNT):
        add("warm", WARM_ARM, WARM_MODE, "warm")
    for arm in arms:
        for mode in MODES:
            add("continuous", arm, mode, "qualification")
    for repetition in range(1, NORMAL_PAIRS + 1):
        for direction, order in (("forward", arms),
                                 ("reverse", tuple(reversed(arms)))):
            for arm in order:
                add("continuous", arm, "exact", "normal",
                    direction=direction,
                    repeat_count=NORMAL_REPEAT_COUNT,
                    pair_id="r%d-%s-%s" % (repetition, arm, direction))
    repeat_order = (("host", "device", "device", "host")
                    if "device" in v24 else ("host", "host"))
    split = aa_split(index)
    for block_index, arm in enumerate(repeat_order):
        add("continuous", arm, "exact", "repeat", direction=None,
            repeat_count=AA_REPEAT_COUNT, aa_set=split,
            aa_block=block_index // len(v24))
    check(len(repeat_order) == AA_BLOCKS * len(v24), "AA blocks")
    plan = {
        "schema": "iir27-plan-v1",
        "baseline": BASELINE,
        "index": index,
        "width": width,
        "height": height,
        "tier": [width, height],
        "eligible_arms": list(arms),
        "v24_arms": list(v24),
        "priority_rank": (PRIORITY_TIERS.index(index)
                          if index in PRIORITY_TIERS else None),
        "strata": {
            "cold": {"arm": COLD_ARM, "mode": COLD_MODE,
                     "count": COLD_COUNT, "excluded": True},
            "warm": {"arm": WARM_ARM, "mode": WARM_MODE,
                     "count": WARM_COUNT, "excluded": True},
            "continuous": {
                "qualification": len(arms) * len(MODES),
                "normal_pairs": NORMAL_PAIRS,
                "normal_entries": NORMAL_PAIRS * 2 * len(arms),
                "aa_blocks": AA_BLOCKS * len(v24),
                "aa_entries": len(repeat_order),
            },
        },
        "normal_pairs": NORMAL_PAIRS,
        "normal_repeat_count": NORMAL_REPEAT_COUNT,
        "aa_repeat_count": AA_REPEAT_COUNT,
        "aa_blocks": AA_BLOCKS,
        "aa_set": split,
        "aa_calibration_tiers": list(AA_CALIBRATION_TIERS),
        "aa_holdout_tiers": list(AA_HOLDOUT_TIERS),
        "full_process_threshold": FULL_PROCESS_THRESHOLD,
        "aa_drift_threshold": AA_DRIFT_THRESHOLD,
        "build_lock_ref": BUILD_LOCK_REF,
        "p0_qualification": dict(P0_QUALIFICATION),
        "schedule": rows,
        "expected_entries": len(rows),
    }
    validate_plan(plan)
    return plan


def validate_plan(plan):
    check(type(plan) is dict and plan.get("schema") == "iir27-plan-v1",
          "plan schema")
    index = plan["index"]
    check(index in range(len(TIERS)), "plan index")
    check((plan["width"], plan["height"]) == TIERS[index], "plan tier")
    check(plan["baseline"] == BASELINE, "plan baseline")
    check(plan["eligible_arms"] == list(ELIGIBLE_ARMS[index]),
          "eligible arms")
    check(plan["v24_arms"] == list(V24_ARMS[index]), "V24 arms")
    if index == 3:
        check(plan["eligible_arms"] == ["20", "host"],
              "2048 must be V20/H only")
    check(plan["normal_pairs"] == NORMAL_PAIRS, "normal pair count")
    check(plan["normal_repeat_count"] == NORMAL_REPEAT_COUNT,
          "normal repeat count")
    check(plan["aa_repeat_count"] == AA_REPEAT_COUNT, "AA repeat count")
    check(plan["aa_blocks"] == AA_BLOCKS, "AA block count")
    check(plan["aa_set"] == aa_split(index), "AA split")
    check(plan["full_process_threshold"] == FULL_PROCESS_THRESHOLD,
          "full process threshold")
    check(plan["aa_drift_threshold"] == AA_DRIFT_THRESHOLD,
          "AA drift threshold")
    check(plan["build_lock_ref"] == BUILD_LOCK_REF, "locked build reuse")
    check(plan["p0_qualification"] == P0_QUALIFICATION,
          "P0 qualification")
    rows = plan["schedule"]
    check(type(rows) is list and len(rows) == plan["expected_entries"],
          "schedule length")
    check([row["order"] for row in rows] == list(range(len(rows))),
          "schedule order")
    cold = [row for row in rows if row["stratum"] == "cold"]
    warm = [row for row in rows if row["stratum"] == "warm"]
    cont = [row for row in rows if row["stratum"] == "continuous"]
    check(len(cold) == COLD_COUNT and len(warm) == WARM_COUNT,
          "cold/warm count")
    for row in cold + warm:
        check(row["arm"] == "20" and row["mode"] == "exact" and
              row["repeat_count"] == 1 and row["direction"] is None and
              row["phase"] == row["stratum"], "cold/warm definition")
    for row in cont:
        check(row["phase"] in ("qualification", "normal", "repeat"),
              "continuous phase")
        check(row["phase"] != "cold" and row["phase"] != "warm",
              "cold/warm leaked into continuous")
    qual = [row for row in cont if row["phase"] == "qualification"]
    normal = [row for row in cont if row["phase"] == "normal"]
    repeat = [row for row in cont if row["phase"] == "repeat"]
    check(len(qual) == len(ELIGIBLE_ARMS[index]) * len(MODES),
          "qualification count")
    check(len(normal) == NORMAL_PAIRS * 2 * len(ELIGIBLE_ARMS[index]),
          "normal count")
    check(len(repeat) == AA_BLOCKS * len(V24_ARMS[index]),
          "repeat count")
    for repetition in range(1, NORMAL_PAIRS + 1):
        for direction, order in (("forward", ELIGIBLE_ARMS[index]),
                                 ("reverse",
                                  tuple(reversed(ELIGIBLE_ARMS[index])))):
            expected = ["r%d-%s-%s" % (repetition, arm, direction)
                        for arm in order]
            actual = [row["pair_id"] for row in normal
                      if row["pair_id"] and
                      row["pair_id"].startswith("r%d-" % repetition) and
                      row["pair_id"].endswith("-" + direction)]
            check(actual == expected, "normal pair order")
    for row in normal:
        check(row["repeat_count"] == NORMAL_REPEAT_COUNT,
              "normal repeat")
        check(row["mode"] == "exact", "normal mode")
    for row in repeat:
        check(row["arm"] in V24_ARMS[index], "repeat arm")
        check(row["repeat_count"] == AA_REPEAT_COUNT, "repeat count")
        check(row["direction"] is None, "repeat direction")
        check(row["aa_set"] == aa_split(index), "repeat AA split")
        check(row["aa_block"] in (0, 1), "repeat AA block")
    return {
        "index": index, "tier": list(TIERS[index]),
        "expected_entries": len(rows),
        "cold": len(cold), "warm": len(warm),
        "qualification": len(qual), "normal": len(normal),
        "repeat": len(repeat), "aa_set": aa_split(index),
    }


def unpack_decomposition(entry):
    """V20 unpack fluctuation decomposition; never subtracted from process."""
    check(entry["arm"] == "20", "unpack arm")
    b = entry["stats"]["dir21_breakdown"]
    calls = b["host_unpack_calls"]
    bytes_ = b["host_unpack_bytes"]
    unpack_ms = b["host_unpack_ms"]
    total = b["total_cost_ms"]
    return {
        "arm": "20",
        "host_unpack_ms": unpack_ms,
        "host_unpack_calls": calls,
        "host_unpack_bytes": bytes_,
        "unpack_ms_per_call": unpack_ms / calls if calls else None,
        "unpack_ms_per_mib": (unpack_ms / (bytes_ / (1 << 20))
                              if bytes_ else None),
        "unpack_share_of_total": unpack_ms / total if total else None,
        "host_map_ms": b["host_map_ms"],
        "host_unmap_ms": b["host_unmap_ms"],
        "host_pack_ms": b["host_pack_ms"],
        "submit_to_wait_ms": b["submit_to_wait_ms"],
        "pure_wait_ms": b["pure_wait_ms"],
        "read_transfer_bytes": b["read_transfer_bytes"],
        "write_transfer_bytes": b["write_transfer_bytes"],
        "total_transfer_bytes": b["total_transfer_bytes"],
        "read_transfer_calls": None,
        "read_transfer_calls_note": "not separately measured; never "
                                    "reuse host_unpack_calls",
        "nested_scope": "host_unpack_ms is inside total_cost_ms; never "
                        "subtracted from whole-process screening",
    }


def v24_sync_wait_drain(entry):
    """V24 sync/wait/drain decomposition with explicit nested scopes."""
    check(entry["arm"] in ("host", "device"), "V24 arm")
    t = entry["stats"]["timing_breakdown"]
    row = entry["row"]
    sync = dict(t["sync"])
    return {
        "arm": entry["arm"],
        "phase_a_wall_ms": t["phase_a_wall_ms"],
        "phase_b_wall_ms": t["phase_b_wall_ms"],
        "recompute_envelope_ms": t["phase_b_wall_ms"],
        "recompute_includes_transfer_and_wait": True,
        "transfer_unpack": dict(t["transfer_unpack"]),
        "sync": sync,
        "sync_fence_wait_ms_total": sync.get("fence_wait_ms_total"),
        "sync_elapsed_ms": sync.get("elapsed_ms"),
        "guard_wait_ms": {
            "ready_after_ms": row["ready_wait_ms"],
            "drained_after_ms": row["drained_wait_ms"],
            "total_ms": row["guard_windows_ms"]["total_ms"],
        },
        "drain_ms": t["drain"]["drain_ms"],
        "g_to_drained_ms": row["wallMs"],
        "process_whole_ms": row["process_ms"],
        "nested_scope": "phase_b includes transfer and sync/wait; "
                        "sync is inside submit_to_wait; guard waits and "
                        "drain are reported separately; no double counting",
    }


def _median_high(values):
    return median_high(values)


def _pair_section(entries, plan):
    by_key = {}
    for entry in entries:
        if entry.get("phase") == "normal":
            by_key[(entry["pair_id"], entry["arm"])] = entry
    pairs = []
    for repetition in range(1, plan["normal_pairs"] + 1):
        for direction in ("forward", "reverse"):
            v20 = by_key.get(("r%d-20-%s" % (repetition, direction), "20"))
            check(v20 is not None, "missing V20 normal pair")
            for arm in plan["v24_arms"]:
                candidate = by_key.get((
                    "r%d-%s-%s" % (repetition, arm, direction), arm))
                check(candidate is not None, "missing V24 normal pair")
                p20 = v20["row"]["process_ms"]
                p24 = candidate["row"]["process_ms"]
                check(p20 > 0 and p24 > 0, "pair process_ms")
                reduction = 1.0 - p24 / p20
                pairs.append({
                    "repetition": repetition,
                    "direction": direction,
                    "v24_arm": arm,
                    "v20_order": v20["order"],
                    "v24_order": candidate["order"],
                    "v20_process_ms": p20,
                    "v24_process_ms": p24,
                    "full_process_reduction": reduction,
                    "meets_5pct": reduction >= FULL_PROCESS_THRESHOLD,
                })
    summary = {}
    for arm in plan["v24_arms"]:
        rows = [pair for pair in pairs if pair["v24_arm"] == arm]
        forward = [p for p in rows if p["direction"] == "forward"]
        reverse = [p for p in rows if p["direction"] == "reverse"]
        check(len(forward) == plan["normal_pairs"] and
              len(reverse) == plan["normal_pairs"], "pair counts")
        forward_all = all(p["meets_5pct"] for p in forward)
        reverse_all = all(p["meets_5pct"] for p in reverse)
        summary[arm] = {
            "forward_all_meet_5pct": forward_all,
            "reverse_all_meet_5pct": reverse_all,
            "bidirectional_5pct": forward_all and reverse_all,
            "forward_reductions": [p["full_process_reduction"]
                                   for p in forward],
            "reverse_reductions": [p["full_process_reduction"]
                                   for p in reverse],
            "forward_median_reduction": median(
                [p["full_process_reduction"] for p in forward]),
            "reverse_median_reduction": median(
                [p["full_process_reduction"] for p in reverse]),
            "forward_min_reduction": min(
                p["full_process_reduction"] for p in forward),
            "reverse_min_reduction": min(
                p["full_process_reduction"] for p in reverse),
        }
    return pairs, summary


def _aa_section(entries, plan):
    split = plan["aa_set"]
    per_arm = {}
    for arm in plan["v24_arms"]:
        blocks = [entry for entry in entries
                  if entry.get("phase") == "repeat" and
                  entry["arm"] == arm]
        check(len(blocks) == plan["aa_blocks"], "AA blocks per arm")
        blocks.sort(key=lambda e: (e.get("aa_block"), e["order"]))
        check([e["aa_block"] for e in blocks] == [0, 1],
              "AA block indices")
        block_rows = []
        all_walls = []
        for block in blocks:
            check(block["repeat_count"] == AA_REPEAT_COUNT,
                  "AA repeat count")
            check(block["aa_set"] == split, "AA block set")
            rep = block["stats"]["repeat_verification"]
            check(rep["repeat_count"] == AA_REPEAT_COUNT,
                  "AA stats repeat count")
            walls = [rec["repeat_wall_ms"] for rec in rep["repeats"]]
            check(len(walls) == AA_REPEAT_COUNT, "AA walls")
            drift = max(walls) - min(walls)
            middle = _median_high(walls)
            fraction = drift / middle if middle > 0 else None
            warning = bool(fraction is not None and
                           fraction > AA_DRIFT_THRESHOLD)
            block_rows.append({
                "block": block["aa_block"], "order": block["order"],
                "walls_ms": walls, "upper_median_ms": middle,
                "drift_ms": drift, "drift_fraction": fraction,
                "warning": warning,
            })
            all_walls.extend(walls)
        pooled_drift = max(all_walls) - min(all_walls)
        pooled_middle = _median_high(all_walls)
        pooled_fraction = (pooled_drift / pooled_middle
                           if pooled_middle > 0 else None)
        pooled_warning = bool(
            pooled_fraction is not None and
            pooled_fraction > AA_DRIFT_THRESHOLD)
        per_arm[arm] = {
            "aa_set": split,
            "blocks": block_rows,
            "all_repeat_walls_ms": all_walls,
            "pooled_drift_ms": pooled_drift,
            "pooled_upper_median_ms": pooled_middle,
            "pooled_drift_fraction": pooled_fraction,
            "pooled_warning": pooled_warning,
            "warning": bool(pooled_warning or
                            any(b["warning"] for b in block_rows)),
            "threshold_fraction": AA_DRIFT_THRESHOLD,
            "threshold_frozen": True,
            "holdout_not_used_for_threshold": True,
            "calibration_used_for_threshold": False,
            "calibration_description_only": True,
        }
    return {
        "split": split,
        "calibration_tiers": list(plan["aa_calibration_tiers"]),
        "holdout_tiers": list(plan["aa_holdout_tiers"]),
        "threshold_fraction": AA_DRIFT_THRESHOLD,
        "threshold_frozen": True,
        "calibration_used_for_threshold": False,
        "holdout_not_used_for_threshold": True,
        "calibration_description_only": True,
        "disjoint": not (set(plan["aa_calibration_tiers"]) &
                         set(plan["aa_holdout_tiers"])),
        "arms": per_arm,
    }


def summarize(entries, plan):
    """Build the pre-registered DIR-27 top-level summary from entries."""
    if type(plan) is int:
        plan = schedule(plan)
    check(type(plan) is dict and plan.get("schema") == "iir27-plan-v1",
          "summary plan")
    rows = plan["schedule"]
    check(len(entries) == len(rows), "entry count")
    check([entry["order"] for entry in entries] ==
          [row["order"] for row in rows], "entry order")
    for entry, row in zip(entries, rows):
        for key in ("stratum", "arm", "mode", "phase", "order",
                    "direction", "repeat_count", "pair_id", "aa_set",
                    "aa_block"):
            check(entry.get(key) == row[key],
                  "entry plan metadata: " + key)
    cold = [e for e in entries if e["stratum"] == "cold"]
    warm = [e for e in entries if e["stratum"] == "warm"]
    continuous = [e for e in entries if e["stratum"] == "continuous"]
    pairs, pair_summary = _pair_section(entries, plan)
    aa = _aa_section(entries, plan)
    v20_unpack = [unpack_decomposition(e) for e in entries
                  if e["arm"] == "20" and e["stratum"] == "continuous"]
    v24 = [v24_sync_wait_drain(e) for e in entries
           if e["arm"] in ("host", "device") and
           e["stratum"] == "continuous"]
    unpack_by_arm = {}
    for direction in ("forward", "reverse"):
        values = [item["host_unpack_ms"] for item, entry
                  in zip(v20_unpack,
                         [e for e in entries if e["arm"] == "20" and
                          e["stratum"] == "continuous"])
                  if entry["phase"] == "normal" and
                  entry["direction"] == direction]
        if values:
            middle = median(values)
            unpack_by_arm[direction] = {
                "values_ms": values,
                "min_ms": min(values), "max_ms": max(values),
                "range_ms": max(values) - min(values),
                "range_fraction": (max(values) - min(values)) / middle
                if middle > 0 else None,
            }
    seam_tail = []
    for entry in entries:
        if entry["phase"] == "qualification":
            proof = entry["proof"]
            seam_tail.append({
                "arm": entry["arm"], "mode": entry["mode"],
                "order": entry["order"], "different": proof["different"],
                "x_seams": proof["x"]["seams"],
                "x_tail": proof["x"]["tail"],
                "x_tail_changed": proof["x"]["tailChanged"],
                "y_seams": proof["y"]["seams"],
                "y_tail": proof["y"]["tail"],
                "y_tail_changed": proof["y"]["tailChanged"],
                "chunk_bounds": len(proof["chunk_bounds"]),
            })
    return {
        "strata": {
            "cold": {"orders": [e["order"] for e in cold],
                     "excluded_from_performance": True,
                     "excluded_from_aa": True},
            "warm": {"orders": [e["order"] for e in warm],
                     "excluded_from_performance": True,
                     "excluded_from_aa": True},
            "continuous": {
                "orders": [e["order"] for e in continuous],
                "qualification": sum(1 for e in continuous
                                     if e["phase"] == "qualification"),
                "normal": sum(1 for e in continuous
                              if e["phase"] == "normal"),
                "repeat": sum(1 for e in continuous
                              if e["phase"] == "repeat"),
            },
        },
        "normal_pairs": pairs,
        "bidirectional_5pct": pair_summary,
        "aa": aa,
        "decomposition": {
            "v20_unpack": v20_unpack,
            "v20_unpack_variation": unpack_by_arm,
            "v24_sync_wait_drain": v24,
            "nested_no_double_count": True,
        },
        "seam_tail": seam_tail,
        "original_screening_5pct": {
            "policy": "fixed 2 forward/reverse pairs per arm; original "
                      "1 ms whole-process reduction; all pre-registered "
                      "pairs in both directions must meet >=5%",
            "threshold": FULL_PROCESS_THRESHOLD,
            "reported_separately": True,
            "candidate_claimed": False,
            "aa15_release_claimed": False,
            "pairs": pairs,
            "bidirectional": pair_summary,
        },
    }
