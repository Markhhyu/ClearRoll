"""DIR-08 CONT1 offline joint-lifecycle model for the target IIR DIR path.

Pure standard-library model, no file or device access.  Baseline e8e238a;
it models the five 7P co-high nodes of the target 7008x4672 all-IIR DIR:
apply_corr1, mix_same_1, mix_inter_1, mix_same_2, mix_inter_2.

The model separates:
  * requested/live-capacity planes (non-persistent refs > 0, V2141-2156/V1283);
  * pool total capacity (live + free + pending, V1281);
  * persistent retention (source plane, Q, M);
  * queued/pending vs idle blocks, aliases and sync-dispatch reuse rules
    (V2038-2079, V2141-2156);
  * model predictions from device memory evidence (heap/PID/card).

It does not change admission, product code, tests, or any device setting.
"""

from __future__ import annotations

import json
import math

MIB = 1 << 20
SMALL_SIGMA_MAX = 3.0
FILM_FORMAT_MM = 35.0
SAME_UM = 16.0
INTER_UM = 30.0
TAIL_UM = 200.0
TAIL_SIGMA_RATIOS = (0.5360, 1.5236, 2.7684)
TARGET_DIMS = (7008, 4672)
TARGET_P_BYTES = 12 * TARGET_DIMS[0] * TARGET_DIMS[1]
P0_FIVE_NODES_PEAK_PLANES = 7

CO_HIGH_NODES = (
    "apply_corr1",
    "mix_same_1",
    "mix_inter_1",
    "mix_same_2",
    "mix_inter_2",
)
MIX_COMPONENTS = {
    "mix_same_1": 1,
    "mix_inter_1": 4,
    "mix_same_2": 1,
    "mix_inter_2": 4,
}

EARLY_TOT0 = "raw_tot0_early_release"
EARLY_CMY = "cmy_early_release"
ZERO_FREE = "zero_free_first_component"
CONSUME_SAME = "consume_same_input_inplace"
CONSUME_LAST_INTER = "consume_last_inter_input_inplace"
ALL_TRANSFORMS = (
    EARLY_TOT0,
    EARLY_CMY,
    ZERO_FREE,
    CONSUME_SAME,
    CONSUME_LAST_INTER,
)

SOURCE_REFS = {
    "dir_lifecycle": "pipeline.cpp:1987-2118; apply_corr 2008-2027; "
                     "pipeline.cpp:2052-2056 raw_tot_0; mixes 2060-2070; "
                     "pipeline.cpp:2081-2085 edge/d_eff; "
                     "d_eff reset 2091; cmy/log cleanup 2116-2117",
    "blur_iir": "blur.cpp:110-182 (IIR horizontal first, vertical in-place "
                "accumulate, dummy/acc bindings)",
    "blur_mixture": "blur.cpp:298-332 (first component zero/acc, later "
                    "component old accumulator + new output)",
    "blur_demand": "blur.cpp:204-211 (FIR finite halo vs IIR carried)",
    "banding": "pipeline.cpp:4465-4499,4495-4523; band_from 4618-4623 "
               "(carried marked swept; halo sum; assembly)",
    "pool": "vulkan_gpu.cpp:2038-2079,2141-2156 (refs/queued/sync/size-fit "
            "selection; requested/live/pool total)",
    "barrier": "vulkan_gpu.cpp:1217-1231; gpu.hpp:370-372 (node_barrier "
               "checks batch budget in batched mode, not a wait)",
    "iir_shaders": "spk_iir_h_tiled.comp:65-190 (row recurrence over full "
                   "width); spk_iir_df_acc.comp:71-114 (forward/backward "
                   "sweeps, separate accumulator)",
    "vma": "vulkan_gpu.cpp:68-89,2159-2230 (VkBuffer/VMA storage buffers; "
           "no transient attachment/aliasing surface)",
}

STAGED_HISTORY = {
    "12MP": {
        "dims": (4000, 3000),
        "heapPeak": 1514.2011108398438,
        "peak": 1522.89453125,
    },
    "24MP": {
        "dims": (6000, 4000),
        "heapPeak": 2704.0936889648438,
        "peak": 2712.5859375,
    },
}

# phase.json phase12, mode T sample (bytes).  Peaks are
# (requested_at_capacity_peak, stage_requested_live_peak,
#  stage_live_capacity_peak, stage_resident_peak).
PHASE12_TRACE = {
    "film": {
        "begin": (0, 77563336, 276302464, 0),
        "end": (144000000, 797545928, 276302464, 1152017408),
        "peaks": (1152000144, 1152000144, 1152017408, 1507935520),
        "payload": None,
    },
    "print": {
        "begin": (0, 1085563336, 420302464, 1152017408),
        "end": (144000000, 77563336, 420304732, 1152017408),
        "peaks": (432000072, 432000072, 432017408, 1507937808),
        "payload": None,
    },
    "output-export": {
        "begin": (0, 77563336, 564304732, 1152017408),
        "end": (0, 184843336, 564304732, 1152017408),
        "peaks": (288184332, 288184332, 297442304, 931937808),
        "payload": 72000000,
    },
    "after": (184843336, 0, 184843336, 0, 564304732),
}

DIR06_EVIDENCE = {
    "target_state": "unadmitted",
    "target_floor_mib": 5496,
    "target_points": 108,
    "target_min_free_mib": 4271,
    "target_max_free_mib": 4722,
    "phase12_state": "passed",
    "phase24_state": "stopped",
}


def _require(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def _bool(value, name: str) -> bool:
    _require(type(value) is bool, f"{name} must be bool")
    return value


def mib(value: int | float) -> float:
    return float(value) / MIB


def tier_dims(width: int, height: int, long_edge: int) -> tuple[int, int]:
    """engine.cpp:633-638: double division, multiply, then truncate."""
    edge = max(width, height)
    if long_edge <= 0 or edge <= long_edge:
        return width, height
    scale = float(long_edge) / float(edge)
    return (max(1, int(width * scale)), max(1, int(height * scale)))


def same_sigma(width: int, height: int) -> float:
    return SAME_UM * float(max(width, height)) / (FILM_FORMAT_MM * 1000.0)


def inter_sigmas(width: int, height: int) -> tuple[float, ...]:
    edge = float(max(width, height))
    tail = TAIL_UM * edge / (FILM_FORMAT_MM * 1000.0)
    return (INTER_UM * edge / (FILM_FORMAT_MM * 1000.0),) + tuple(
        ratio * tail for ratio in TAIL_SIGMA_RATIOS
    )


def kernel_for(sigma: float) -> str:
    if sigma <= 0.0:
        return "identity"
    return "FIR" if sigma < SMALL_SIGMA_MAX else "IIR"


def mixture_peak_planes(kernels) -> int:
    """Same base+temp accounting as source: FIR 8P, all-IIR 7P."""
    _require(bool(kernels), "mixture needs at least one component")
    branches = tuple(k if isinstance(k, str) else kernel_for(float(k))
                     for k in kernels)
    _require(all(branch in ("FIR", "IIR", "identity") for branch in branches),
             "unknown kernel")
    return 8 if any(branch == "FIR" for branch in branches) else 7


def frame_geometry(width: int, height: int) -> dict:
    """Payload geometry and source-level overlap scenarios (not device claims)."""
    _require(type(width) is int and type(height) is int and width > 0 and height > 0,
             "invalid dimensions")
    edge = max(width, height)
    p_bytes = 12 * width * height
    q_dims = tier_dims(width, height, 3400)
    m_dims = tier_dims(width, height, 1600)
    q_bytes = 12 * q_dims[0] * q_dims[1]
    m_bytes = 12 * m_dims[0] * m_dims[1]
    bayer_bytes = (2 * width * height + 3) & ~3
    ssig = same_sigma(width, height)
    isig = inter_sigmas(width, height)
    same_kernels = (kernel_for(ssig),)
    inter_kernels = tuple(kernel_for(value) for value in isig)
    same_peak = mixture_peak_planes(same_kernels)
    inter_peak = mixture_peak_planes(inter_kernels)
    planes = max(same_peak, inter_peak, P0_FIVE_NODES_PEAK_PLANES)
    persistent_bytes = p_bytes + q_bytes + m_bytes
    dir_overlap_bytes = (planes + 1) * p_bytes + q_bytes + m_bytes
    raw_overlap_bytes = dir_overlap_bytes + bayer_bytes
    return {
        "dims": (width, height),
        "edge": edge,
        "p_bytes": p_bytes,
        "p_mib": mib(p_bytes),
        "q_dims": q_dims,
        "q_bytes": q_bytes,
        "q_mib": mib(q_bytes),
        "m_dims": m_dims,
        "m_bytes": m_bytes,
        "m_mib": mib(m_bytes),
        "bayer_bytes": bayer_bytes,
        "bayer_mib": mib(bayer_bytes),
        "same_sigma": ssig,
        "inter_sigmas": isig,
        "same_kernels": same_kernels,
        "inter_kernels": inter_kernels,
        "nonpersistent_peak_planes": planes,
        "nonpersistent_peak_bytes": planes * p_bytes,
        "nonpersistent_peak_mib": mib(planes * p_bytes),
        "persistent_retained_bytes": persistent_bytes,
        "persistent_retained_mib": mib(persistent_bytes),
        "dir_overlap_bytes": dir_overlap_bytes,
        "dir_overlap_mib": mib(dir_overlap_bytes),
        "raw_overlap_bytes": raw_overlap_bytes,
        "raw_overlap_mib": mib(raw_overlap_bytes),
    }


def pool_reuse_eligible(*, refs: int, queued: bool, sync_dispatch: bool,
                        persistent: bool, fits: bool) -> bool:
    """V2038-2079 reuse predicate; queued alone is reusable in default batch."""
    _require(type(refs) is int and refs >= 0, "invalid refs")
    _bool(queued, "queued")
    _bool(sync_dispatch, "sync_dispatch")
    _bool(persistent, "persistent")
    _bool(fits, "fits")
    return bool(not persistent and refs == 0
                and (not queued or not sync_dispatch) and fits)


def capacity_fits(block_bytes: int, request_bytes: int,
                  floor: int = 64 * MIB) -> bool:
    """V2062-2064: block >= request and difference <= max(request, 64 MiB)."""
    _require(type(block_bytes) is int and type(request_bytes) is int
             and block_bytes >= 0 and request_bytes >= 0, "invalid sizes")
    return bool(block_bytes >= request_bytes
                and block_bytes - request_bytes <= max(request_bytes, floor))


def early_release_accounting(*, alias_refs: int = 0, queued: bool = True,
                             sync_dispatch: bool = False, fits: bool = True,
                             plane_bytes: int = TARGET_P_BYTES) -> dict:
    """Quantify one early release of a non-persistent full plane.

    A local handle release does not destroy the block.  Requested/live drop
    only when no alias remains (refs==0).  Pool-total peak can drop only if
    the zero-ref block is reusable for the next same-size request, subject to
    V2062 queued/sync/fit rules.  Alias refs > 0 keeps requested/live/pool live.
    """
    _require(type(alias_refs) is int and alias_refs >= 0, "invalid alias_refs")
    _bool(queued, "queued")
    _bool(sync_dispatch, "sync_dispatch")
    _bool(fits, "fits")
    _require(type(plane_bytes) is int and plane_bytes > 0, "invalid plane_bytes")
    last_reference = alias_refs == 0
    reusable = (last_reference
                and pool_reuse_eligible(refs=0, queued=queued,
                                        sync_dispatch=sync_dispatch,
                                        persistent=False, fits=fits))
    requested_delta = -plane_bytes if last_reference else 0
    live_delta = requested_delta
    pool_peak_delta = -plane_bytes if reusable else 0
    if reusable:
        state = "reusable_zero_ref"
    elif not last_reference:
        state = "alias_live_refs_remaining"
    elif queued and sync_dispatch:
        state = "pending_nonreusable_sync"
    elif not fits:
        state = "blocked_nonfitting"
    else:
        state = "blocked_nonreusable"
    return {
        "alias_refs": alias_refs,
        "last_reference": last_reference,
        "queued": queued,
        "sync_dispatch": sync_dispatch,
        "fits": fits,
        "plane_bytes": plane_bytes,
        "requested_delta_bytes": requested_delta,
        "live_capacity_delta_bytes": live_delta,
        "pool_total_peak_delta_bytes": pool_peak_delta,
        "requested_delta_planes": requested_delta // plane_bytes,
        "live_capacity_delta_planes": live_delta // plane_bytes,
        "pool_total_peak_delta_planes": pool_peak_delta // plane_bytes,
        "reusable_for_next_request": reusable,
        "block_state": state,
        "sync_finish_clears_queued": True,
        "queued_alone_blocks_reuse": False,
        "persistent_blocking_is_conditional": True,
        "note": "release alone leaves pool total unchanged; pool_total peak "
                "drops only if the block is reusable in place of a new block",
        "condition_note": "default batch allows refs==0 queued reuse; queued&&"
                          "sync non-reusable is only a premature/pre-finish "
                          "conditional case (sync finish_batch clears queued); "
                          "alias/persistent blocking is conditional fallback",
    }


def early_release_cases() -> dict:
    """Synthetic canonical alias/sync/fit cases for one released plane."""
    return {
        "last_ref_reusable_batch": early_release_accounting(
            alias_refs=0, queued=True, sync_dispatch=False, fits=True),
        "last_ref_nonreusable_queued_sync": early_release_accounting(
            alias_refs=0, queued=True, sync_dispatch=True, fits=True),
        "last_ref_reusable_sync_finished": early_release_accounting(
            alias_refs=0, queued=False, sync_dispatch=True, fits=True),
        "last_ref_nonreusable_nonfit": early_release_accounting(
            alias_refs=0, queued=False, sync_dispatch=False, fits=False),
        "alias_retained": early_release_accounting(
            alias_refs=1, queued=False, sync_dispatch=False, fits=True),
    }


def _mixture_peak_planes(base_planes: int, components: int, *,
                         zero_free: bool, consume_same: bool,
                         consume_last: bool) -> int:
    _require(type(base_planes) is int and base_planes >= 0, "base_planes")
    _require(type(components) is int and components >= 1, "components")
    if components == 1:
        extras = (0 if zero_free else 1) + (0 if consume_same else 1)
        return base_planes + extras
    first = base_planes + (1 if zero_free else 2)
    last = base_planes + (1 if consume_last else 2)
    middle = (base_planes + 2) if components >= 3 else -10**9
    return max(first, middle, last)


def evaluate_lifecycle(*, transforms=(),
                       sync_dispatch: bool = False,
                       alias_tot0: bool = False,
                       alias_cmy: bool = False,
                       tot0_nonreusable: bool = False,
                       tot0_nonreusable_round1: bool = False,
                       alias_tot0_round1: bool = False) -> dict:
    """Predict five node peaks and stage/pool accounting for a transform set."""
    _bool(sync_dispatch, "sync_dispatch")
    _bool(alias_tot0, "alias_tot0")
    _bool(alias_cmy, "alias_cmy")
    _bool(tot0_nonreusable, "tot0_nonreusable")
    _bool(tot0_nonreusable_round1, "tot0_nonreusable_round1")
    _bool(alias_tot0_round1, "alias_tot0_round1")
    _require(not tot0_nonreusable_round1 or tot0_nonreusable,
             "tot0_nonreusable_round1 requires tot0_nonreusable")
    _require(not alias_tot0_round1 or alias_tot0,
             "alias_tot0_round1 requires alias_tot0")
    _require(not (alias_tot0 and (tot0_nonreusable or tot0_nonreusable_round1)),
             "alias and refs==0 non-reusable are mutually exclusive")
    selected = set(transforms)
    _require(selected <= set(ALL_TRANSFORMS), "unknown transform")
    early_tot0 = EARLY_TOT0 in selected
    early_cmy = EARLY_CMY in selected
    zero_free = ZERO_FREE in selected
    consume_same = CONSUME_SAME in selected
    consume_last = CONSUME_LAST_INTER in selected

    if early_tot0 and not alias_tot0:
        apply_planes = 6
        apply_pool_planes = 7 if tot0_nonreusable else 6
    else:
        apply_planes = 7
        apply_pool_planes = 7

    round1_base = 5 + (1 if alias_tot0_round1 else 0)
    round2_base = 5 if (not early_cmy or alias_cmy) else 4
    peaks = {
        "apply_corr1": apply_planes,
        "mix_same_1": _mixture_peak_planes(
            round1_base, MIX_COMPONENTS["mix_same_1"],
            zero_free=zero_free, consume_same=consume_same,
            consume_last=False),
        "mix_inter_1": _mixture_peak_planes(
            round1_base, MIX_COMPONENTS["mix_inter_1"],
            zero_free=zero_free, consume_same=False,
            consume_last=consume_last),
        "mix_same_2": _mixture_peak_planes(
            round2_base, MIX_COMPONENTS["mix_same_2"],
            zero_free=zero_free, consume_same=consume_same,
            consume_last=False),
        "mix_inter_2": _mixture_peak_planes(
            round2_base, MIX_COMPONENTS["mix_inter_2"],
            zero_free=zero_free, consume_same=False,
            consume_last=consume_last),
    }
    stage_request = max(peaks.values())
    if tot0_nonreusable_round1 and early_tot0 and not alias_tot0:
        pool_floor = stage_request + 1
    elif tot0_nonreusable and early_tot0 and not alias_tot0:
        pool_floor = 7
    else:
        pool_floor = 0
    stage_pool_total = max(stage_request, pool_floor)
    co_high = [node for node in CO_HIGH_NODES if peaks[node] == stage_request]

    node_rows = {}
    for node in CO_HIGH_NODES:
        peak = peaks[node]
        drop_planes = P0_FIVE_NODES_PEAK_PLANES - peak
        if node == "apply_corr1":
            if early_tot0:
                if alias_tot0:
                    handle_use = ("local handle released early after subtract; "
                                  "alias refs>0 keep buffer live through curve peak")
                    dead_held = True
                    dead_through = True
                    held_by = "alias refs>0"
                    live_at_peak = 7
                else:
                    handle_use = ("early release after subtract dispatch before "
                                  "curve alloc P2025 (P2024 retained); original "
                                  "P2056 reset moved/removed")
                    dead_held = False
                    dead_through = False
                    held_by = ("none if refs==0; a non-reusable zero-ref block "
                               "stays only in pool total")
                    live_at_peak = 6
            else:
                handle_use = ("baseline original P2056 caller reset; held dead "
                              "through curve peak")
                dead_held = True
                dead_through = True
                held_by = ("local handle refs>0"
                           + (" + other alias" if alias_tot0 else ""))
                live_at_peak = 7
            row = {
                "base_live_planes": 5,
                "components": None,
                "peak_planes": peak,
                "pool_total_planes_at_node": apply_pool_planes,
                "dominant": "curve dst while raw_tot_0 still held (P2025-2026, "
                            "P2053-2056)",
                "arithmetic_vs_liveness": {
                    "raw_tot_0_arithmetic_last_use": "P2013-2022 subtract dispatch",
                    "raw_tot_0_handle_last_use": handle_use,
                    "arithmetically_dead_after_subtract": True,
                    "dead_held_after_subtract": dead_held,
                    "dead_held_through_curve_peak": dead_through,
                    "held_by": held_by,
                    "requested_live_at_curve_peak_planes": live_at_peak,
                    "zero_ref_nonreusable_block_remains_pool_total": bool(
                        early_tot0 and not alias_tot0 and tot0_nonreusable),
                    "live_requested_counts_refs_not_math_readers": True,
                },
            }
            if early_tot0 and not alias_tot0:
                row["dominant"] = ("curve dst after early raw_tot_0 last-ref "
                                   "release; P2024 barrier retained")
                if tot0_nonreusable:
                    row["dominant"] += " (refs==0 non-reusable: pool total 7P)"
            elif alias_tot0 and early_tot0:
                row["dominant"] = ("raw_tot_0 alias refs>0 keeps requested/"
                                   "live at 7P")
        else:
            base = round1_base if node.endswith("_1") else round2_base
            row = {
                "base_live_planes": base,
                "components": MIX_COMPONENTS[node],
                "peak_planes": peak,
                "pool_total_planes_at_node": None,
                "dominant": ("intermediate component old accumulator + "
                             "forward/result plane" if MIX_COMPONENTS[node] > 1
                             else "zero plane + output plane"
                             if not zero_free and not consume_same
                             else "reduced first/only IIR component"),
            }
        row.update({
            "baseline_planes": P0_FIVE_NODES_PEAK_PLANES,
            "peak_bytes": peak * TARGET_P_BYTES,
            "peak_mib": mib(peak * TARGET_P_BYTES),
            "local_drop_bytes": drop_planes * TARGET_P_BYTES,
            "local_drop_mib": mib(drop_planes * TARGET_P_BYTES),
        })
        node_rows[node] = row

    local_reduced = [node for node in CO_HIGH_NODES
                     if peaks[node] < P0_FIVE_NODES_PEAK_PLANES]
    stage_drop = (P0_FIVE_NODES_PEAK_PLANES - stage_request) * TARGET_P_BYTES
    geometry = frame_geometry(*TARGET_DIMS)
    return {
        "transforms": sorted(selected),
        "flags": {
            "early_tot0": early_tot0,
            "early_cmy": early_cmy,
            "zero_free": zero_free,
            "consume_same": consume_same,
            "consume_last_inter": consume_last,
            "tot0_nonreusable_round1": tot0_nonreusable_round1,
            "alias_tot0_round1": alias_tot0_round1,
        },
        "conditions": {
            "sync_dispatch": sync_dispatch,
            "alias_tot0": alias_tot0,
            "alias_cmy": alias_cmy,
            "tot0_nonreusable": tot0_nonreusable,
            "tot0_nonreusable_round1": tot0_nonreusable_round1,
            "alias_tot0_round1": alias_tot0_round1,
            "queued_rule": "V2062: reusable when !queued || !sync_dispatch_ "
                           "with refs==0 and size fit; queued alone is not "
                           "non-reusable in default batch",
            "default_batch_queued_reusable": True,
            "sync_finish_clears_queued": True,
            "persistent_blocking_is_conditional": True,
            "tot0_zero_ref_duration": (
                "through_round1_peak"
                if (tot0_nonreusable_round1 and early_tot0 and not alias_tot0)
                else "brief_nonreusable_at_release"
                if (tot0_nonreusable and early_tot0 and not alias_tot0)
                else "reusable_at_release_or_absent"),
            "alias_tot0_release_point": (
                "through_round1_peak" if alias_tot0_round1
                else "after_apply_corr1_before_round1_peak" if alias_tot0
                else "no_alias"),
            "alias_cmy_release_point": (
                "through_round2_peak (alias kept)"
                if alias_cmy and early_cmy
                else "baseline: P2116 after round-2 peak"
                if not early_cmy
                else "P2084 after lincomb_d_eff, before round-2 peak"),
        },
        "nodes": node_rows,
        "stage": {
            "baseline_requested_live_peak_planes": P0_FIVE_NODES_PEAK_PLANES,
            "requested_live_peak_planes": stage_request,
            "live_capacity_peak_planes": stage_request,
            "pool_total_capacity_peak_planes": stage_pool_total,
            "requested_drop_bytes": stage_drop,
            "requested_drop_mib": mib(stage_drop),
            "co_high_nodes": co_high,
            "baseline_co_high_nodes": list(CO_HIGH_NODES),
            "note": "equal-size P toy plane counts; requested/live capacity "
                    "can differ in real bytes when a larger block is reused",
        },
        "pool": {
            "persistent_retained_bytes": geometry["persistent_retained_bytes"],
            "persistent_retained_mib": geometry["persistent_retained_mib"],
            "idle_or_pending_excess_planes": max(0, stage_pool_total - stage_request),
            "blocked_persistent_planes": (
                1 if (tot0_nonreusable_round1 and early_tot0
                      and not alias_tot0) else 0),
            "requested_and_live_are_nonpersistent_refs_gt_0": True,
        },
        "model_benefit": {
            "local_nodes_reduced": local_reduced,
            "local_reductions": [
                {
                    "node": node,
                    "baseline_planes": P0_FIVE_NODES_PEAK_PLANES,
                    "candidate_planes": peaks[node],
                    "drop_bytes": (P0_FIVE_NODES_PEAK_PLANES - peaks[node])
                                  * TARGET_P_BYTES,
                    "drop_mib": mib((P0_FIVE_NODES_PEAK_PLANES - peaks[node])
                                    * TARGET_P_BYTES),
                }
                for node in local_reduced
            ],
            "local_differences_are_non_simultaneous": True,
            "stage_peak_drop_bytes": stage_drop,
            "stage_peak_drop_mib": mib(stage_drop),
            "note": "per-node differences occur at different nodes/times and "
                    "are not summed; stage peak difference is the actual "
                    "max-node difference, listed separately",
        },
    }


def release_duration_cases() -> dict:
    """J2 counterexamples: brief vs persistent blocking and alias release point."""
    transforms = (EARLY_TOT0, EARLY_CMY)

    def summary(evaluation: dict) -> dict:
        nodes = evaluation["nodes"]
        return {
            "apply_corr1_peak_planes": nodes["apply_corr1"]["peak_planes"],
            "apply_corr1_pool_total_planes": nodes["apply_corr1"][
                "pool_total_planes_at_node"],
            "mix_same_1_peak_planes": nodes["mix_same_1"]["peak_planes"],
            "mix_inter_1_peak_planes": nodes["mix_inter_1"]["peak_planes"],
            "mix_same_2_peak_planes": nodes["mix_same_2"]["peak_planes"],
            "mix_inter_2_peak_planes": nodes["mix_inter_2"]["peak_planes"],
            "stage_request_peak_planes": evaluation["stage"][
                "requested_live_peak_planes"],
            "stage_pool_total_peak_planes": evaluation["stage"][
                "pool_total_capacity_peak_planes"],
            "condition_note": evaluation["conditions"],
        }

    return {
        "brief_nonreusable": summary(evaluate_lifecycle(
            transforms=transforms, tot0_nonreusable=True)),
        "persistent_nonreusable_round1": summary(evaluate_lifecycle(
            transforms=transforms, tot0_nonreusable=True,
            tot0_nonreusable_round1=True)),
        "alias_released_before_round1": summary(evaluate_lifecycle(
            transforms=transforms, alias_tot0=True)),
        "alias_persistent_round1": summary(evaluate_lifecycle(
            transforms=transforms, alias_tot0=True,
            alias_tot0_round1=True)),
    }


def liveness_vs_dependency() -> dict:
    """J4: handle liveness is not arithmetic dependency; scope VMA claim."""
    return {
        "rule": "requested/live bytes count non-persistent handles with refs>0 "
                "(V2143/V1283), not mathematical shader readers; a buffer can be "
                "arithmetically dead while still held.",
        "raw_tot_0": {
            "arithmetic_last_use": "subtract dispatch P2013-2022 "
                                   "(lincomb/receiver_sub)",
            "counts_requested_live_while_held": True,
            "m1_meaning": "early release removes handle lifetime, not a shader "
                          "read, barrier, or arithmetic dependency; P2024 stays",
            "baseline_original": {
                "handle_last_use": "P2056 caller reset",
                "dead_held_after_subtract": True,
                "dead_held_through_curve_peak": True,
                "held_by": "local handle refs>0",
                "requested_live_at_curve_peak_planes": 7,
            },
            "early_release_last_reference": {
                "handle_last_use": "early after subtract dispatch before curve "
                                   "alloc P2025 (P2024 retained); original "
                                   "P2056 reset moved/removed",
                "dead_held_after_subtract": False,
                "dead_held_through_curve_peak": False,
                "held_by": "none if refs==0; a non-reusable zero-ref block "
                           "stays only in pool total",
                "requested_live_at_curve_peak_planes": 6,
            },
            "early_release_alias_retained": {
                "handle_last_use": "early local handle release; additional "
                                   "alias handle refs>0 remain through curve",
                "dead_held_after_subtract": True,
                "dead_held_through_curve_peak": True,
                "held_by": "alias refs>0",
                "requested_live_at_curve_peak_planes": 7,
            },
        },
        "alias": {
            "meaning": "another handle keeps refs>0 even when arithmetic reads "
                       "are done; the release point decides how long the buffer "
                       "stays in requested/live counts",
            "local_alias_released_before_round1": "apply_corr1 stays 7P, "
                                                  "round1 peak stays 7P",
            "alias_held_through_round1": "round1 base gains one live plane; "
                                         "request/live can reach 8P",
        },
        "vulkan_alias_scope": "The transient/aliasing limitation in this model "
                               "is scoped to this engine's current VkBuffer/VMA "
                               "storage-buffer pool path, not a general claim "
                               "that every Vulkan alias needs a special flag "
                               "(other mechanisms such as transient attachments "
                               "or image/view aliasing are outside this path).",
    }


def minimal_candidate() -> dict:
    """Smallest joint ownership/lifetime candidate (two moves, no arithmetic)."""
    evaluation = evaluate_lifecycle(transforms=(EARLY_TOT0, EARLY_CMY))
    p_mib = mib(TARGET_P_BYTES)
    return {
        "name": "M1_joint_lifecycle_rawtot0_cmy",
        "kind": "minimal two ownership/lifetime moves; no kernel or arithmetic change",
        "transforms": [
            {
                "id": EARLY_TOT0,
                "source": "pipeline.cpp:2013-2026,2052-2056",
                "change": "transfer raw_tot_0 ownership into apply_corr / explicit "
                          "release after subtract-dispatch last read, before "
                          "curve_interp allocation at P2025; keep P2024 barrier",
                "requires": "last reference (no alias); ownership not retained "
                            "by caller; P2024 barrier and dispatch order kept",
                "liveness": "raw_tot_0 is arithmetically dead after subtract "
                            "but remains held until P2056; removes handle "
                            "lifetime only",
            },
            {
                "id": EARLY_CMY,
                "source": "pipeline.cpp:1987,2084,2116 (P2084 lincomb_d_eff; "
                          "P2116 cleanup)",
                "change": "transfer cmy/d_in ownership (or release hook) so cmy "
                          "refs reach zero after P2084 lincomb(d_in, "
                          "edge_delta, d_eff), before P2086 barrier/round-2 "
                          "allocations; keep P2086 barrier",
                "requires": "last reference to cmy/d_in; caller 2116 reset no "
                            "longer held; no future reader after P2084",
            },
        ],
        "evaluation": evaluation,
        "predicted_local_peak_planes": {
            node: evaluation["nodes"][node]["peak_planes"]
            for node in CO_HIGH_NODES
        },
        "predicted_stage_request_peak_planes": evaluation["stage"][
            "requested_live_peak_planes"],
        "predicted_stage_live_capacity_peak_planes": evaluation["stage"][
            "live_capacity_peak_planes"],
        "predicted_pool_total_peak_planes": evaluation["stage"][
            "pool_total_capacity_peak_planes"],
        "predicted_stage_request_drop_bytes": evaluation["stage"][
            "requested_drop_bytes"],
        "predicted_local_drop_mib": {
            "apply_corr1": p_mib,
            "mix_same_2": p_mib,
            "mix_inter_2": p_mib,
            "note": "three local 7P->6P drops; never add them as a stage gain",
        },
        "expected_model_result": "three local node request/live peaks drop "
                                 "7P->6P (apply_corr1, mix_same_2, "
                                 "mix_inter_2); whole-stage peak stays 7P due "
                                 "mix_same_1 and mix_inter_1; pool total stays "
                                 "7P; no model stage-memory win",
        "normal_path_assumptions": [
            "default batch allows refs==0 queued reuse (V2062 !queued || "
            "!sync_dispatch_); queued alone is not a blocker",
            "sync dispatch finish_batch clears queued before return; a release "
            "after dispatch sees queued=false and is reusable",
            "persistent non-reuse or alias held through round-1 peak is a "
            "conditional fallback case, not the normal path",
        ],
        "falsifiers": [
            "Target same-layer sigma < 3 or inter components not all IIR "
            "(world != 7008x4672 all-IIR): base/temp plane count changes.",
            "Baseline five nodes do not each reach 7P, or a non-listed node "
            "reaches >7P: node model invalid.",
            "raw_tot_0 early release does not lower apply_corr1 requested/"
            "live 7P->6P when last reference is reusable.",
            "cmy last read is not P2084, or a caller/alias still holds cmy so "
            "round-2 mixture base stays 5P and mix_same_2/mix_inter_2 stay 7P.",
            "mix_same_1 or mix_inter_1 drops below 7P under these two "
            "lifecycle-only moves: base 5P + first/next IIR accounting wrong.",
            "Whole-stage requested/live peak drops below 7P under M1 without "
            "changing round-1 mix_inter_1: one of its live planes was missed.",
            "Default batch V2062 permits refs==0 queued block reuse and sync "
            "completion clears queued; claiming every queued or sync release "
            "blocks M1 falsifies the V2062 model.",
            "Conditional persistent non-reuse: if a refs==0 block remains "
            "non-reusable through round-1 7P, request peak is 7P but pool "
            "total can reach 8P; claiming 7P pool total or 8P request here "
            "falsifies the duration model.",
            "Conditional persistent alias: an alias held through round-1 peak "
            "adds one live plane and can raise request/live to 8P; an alias "
            "released before that peak stays 7P. Confusing release points or "
            "treating aliases as the normal path falsifies M1.",
        ],
        "device_claim": False,
        "admission_changed": False,
        "product_changed": False,
    }


def kernel_assisted_bound() -> dict:
    """Non-minimal local bound: zero-free + in-place consume, still stage 7P."""
    evaluation = evaluate_lifecycle(transforms=(
        EARLY_TOT0, EARLY_CMY, ZERO_FREE, CONSUME_SAME, CONSUME_LAST_INTER
    ))
    return {
        "name": "K1_kernel_assisted_local_bound",
        "kind": "non-minimal kernel/shader-assisted local bound",
        "non_minimal": True,
        "requirements": [
            "first component must omit the zeroed plane while preserving the "
            "exact FP32 '0.0f + weight*v' rounding/signed-zero semantics",
            "single-component same mixture and last inter component may "
            "consume input in place only with ownership, refs==1, no future "
            "readers/aliases, and required queue/access barriers",
            "component count and accumulation order unchanged; no reassociation",
        ],
        "evaluation": evaluation,
        "predicted_local_peak_planes": {
            node: evaluation["nodes"][node]["peak_planes"]
            for node in CO_HIGH_NODES
        },
        "predicted_stage_request_peak_planes": evaluation["stage"][
            "requested_live_peak_planes"],
        "predicted_stage_request_drop_bytes": evaluation["stage"][
            "requested_drop_bytes"],
        "expected_result": "local peaks 6/5/7/4/6 at apply/same1/inter1/"
                           "same2/inter2; mix_inter_1 intermediate component "
                           "floor is still 7P, so stage peak stays 7P and "
                           "pool total stays 7P; not a stage-peak candidate",
        "device_claim": False,
    }


def mix_inter1_floor() -> dict:
    """Why round-1 4-component inter mixture stays 7P under exact semantics."""
    p_mib = mib(TARGET_P_BYTES)
    return {
        "node": "mix_inter_1",
        "base_live_planes": 5,
        "base_live": {
            "cmy/d_in": "last read P2084 lincomb(d_in, edge_delta, d_eff)",
            "log_raw": "used by apply_corr2/apply_corr3 subtracts",
            "d1_flat": "needed P2081 edge_delta = d1 - d1_flat",
            "diff_same_0": "needed P2071 lincomb(corr_1); if mix order swapped, "
                           "raw_same_0 is live instead, still one full plane",
            "raw_inter_0": "input source for all four components",
        },
        "liveness_note": "these five entries are arithmetic/liveness "
                         "dependencies at the mixture peak; raw_tot_0 is not "
                         "among them because it is already dead-held/released "
                         "by M1 (arithmetic last use was subtract P2013-2022)",
        "components": 4,
        "first_component_min_extra": 1,
        "intermediate_component_min_extra": 2,
        "last_component_min_extra": 1,
        "why_intermediate_needs_two": "old accumulator is read while the "
                                      "forward/result plane is written; output "
                                      "aliasing old accumulator is unsafe "
                                      "(spk_iir_df_acc.comp:96-100 overwrites "
                                      "forward plane before backward read at "
                                      "109-112; vertical forward plane is "
                                      "full-frame)",
        "predicted_node_peak_planes": 7,
        "predicted_node_peak_mib": 7 * p_mib,
        "can_lifecycle_or_transient_alias_reduce_below_7": False,
        "to_break_requires": [
            "free one of the five base live planes before P2071/P2081/P2084 "
            "without recomputation or semantics change (none found)",
            "kernel/algorithm redesign avoiding coexistence of old accumulator "
            "and full forward/result plane (not minimal; parity/quality risk)",
            "tiled/streamed IIR with exact carried state and seam/pixel proof "
            "(current executor rejects; not minimal)",
        ],
    }


def transient_reuse_assessment() -> dict:
    """Vulkan transient/memory aliasing cannot lower the five-node live peak."""
    return {
        "api_surface": SOURCE_REFS["vma"],
        "pool_already_reuses_whole_blocks": SOURCE_REFS["pool"],
        "all_five_nodes_have_overlapping_live_buffers": True,
        "apply_corr1_live_planes": 7,
        "apply_corr1_peak_composition": (
            "curve dispatch needs 6 active planes (cmy, log_raw, raw_same_0, "
            "raw_inter_0, log_raw_0, d1_flat); baseline adds dead-held "
            "raw_tot_0 as the 7th live plane, M1 last-ref early release gives "
            "6, alias retention keeps 7"),
        "mixture_first_component_live_planes": 7,
        "mixture_intermediate_component_live_planes": 7,
        "mixture_peak_composition": (
            "base 5 + zero/accumulator + output/forward: all seven live "
            "planes are concurrently required/read/written at mixture peaks"),
        "can_lower_model_stage_peak": False,
        "why_not": [
            "At mixture peaks all seven live planes (base 5 + zero/acc + "
            "output/forward) are concurrently required/read/written, so "
            "memory aliasing cannot overlap them. Apply_corr1 is different: "
            "its curve dispatch needs 6 active planes while raw_tot_0 is "
            "dead-held as the 7th live plane in the baseline; M1 last-ref "
            "early release gives 6, alias retention keeps 7. Thus not every "
            "live plane at every peak is an arithmetic operand; dead-held "
            "live planes are liveness/accounting, not simultaneous operands.",
            "apply_corr1 raw_tot_0 is arithmetically dead after subtract but "
            "on the baseline original path remains held as a live reference "
            "until P2056; M1 moves that handle release before curve allocation "
            "(P2024 retained), while an alias keeps it live. These are "
            "liveness/handle-release cases, not a mathematical dependency or "
            "transient alias gain.",
            "The pool already reuses whole zero-ref blocks; queued/sync/size "
            "rules are V2038-2079, and the pool total only falls when reuse "
            "replaces a new block.",
            "Within this engine's current VkBuffer/VMA storage-buffer pool "
            "path, no transient attachment/aliasing surface is present; "
            "implementing memory aliasing for separate VkBuffer allocations "
            "in this path would need path-specific alias-capable allocation, "
            "barriers and queue ownership. This is not a general claim that "
            "every Vulkan alias mechanism (e.g. transient attachments or "
            "image/view aliasing) needs a special flag.",
            "Aliasing a buffer still referenced or queued in this path would "
            "also violate access tracking and node_barrier semantics.",
        ],
        "constraints": {
            "scope": "current engine VkBuffer/VMA storage-buffer path only; "
                     "not all Vulkan aliasing mechanisms",
            "refs_zero_required": True,
            "queued_reuse": "default batch allows queued reuse via same-queue "
                            "access tracking; sync dispatch rejects queued "
                            "reuse until finish_batch clears queued",
            "alias": "refs>0 alias keeps requested/live/pool live and blocks reuse",
            "size_fit": "block >= request and bytes-request <= max(request, 64MiB)",
            "sync": "node_barrier is not a wait in batched mode; sync mode waits "
                    "inside dispatch before queued clears",
            "persistent_blocking_is_conditional": True,
        },
        "possible_limited_use": "only non-overlapping dead lifetimes after "
                               "refs==0/queued completion; no reduction of the "
                               "7P stage peak beyond lifecycle changes",
        "device_claim": False,
    }


def tiling_assessment(strip_rows: int = 256) -> dict:
    """Current band executor and IIR recurrence/quality gate for tiling."""
    _require(type(strip_rows) is int and 0 < strip_rows <= TARGET_DIMS[1],
             "invalid strip_rows")
    geom = frame_geometry(*TARGET_DIMS)
    _require(geom["same_kernels"] == ("IIR",), "target same kernel must be IIR")
    ratio = strip_rows / float(TARGET_DIMS[1])
    scratch_full_mib = 2.0 * geom["p_mib"]
    hypothetical_scratch_saving_mib = scratch_full_mib * (1.0 - ratio)
    return {
        "strip_rows_example": strip_rows,
        "height_ratio": ratio,
        "current_executor": {
            "film_couplers_band_able": False,
            "resolution": "swept",
            "carried": True,
            "why": "Blur::demand sets carried=true for IIR sigma>=3 "
                   "(blur.cpp:204-211); run_stages_striped sets band_able="
                   "!d.carried (pipeline.cpp:4468-4473); film_couplers is "
                   "the DIR stage (P4355); log_e_film is also assembled "
                   "(P4501-4523); strip_rows cannot band this stage "
                   "(P4452-4594)",
        },
        "axes": {
            "horizontal": "recurrence along x per row (spk_iir_h_tiled.comp:"
                          "94-165); rows can be split, a row cannot be split "
                          "at x without carried state",
            "vertical": "recurrence along y per column (spk_iir_df_acc.comp:"
                        "71-114); columns independent, full y forward plane "
                        "needed before backward pass",
            "fir_vs_iir": "FIR halo finite and composes by sum (pipeline.cpp:"
                          "4487-4496); IIR has no finite halo, truncation "
                          "creates seam/error changes",
        },
        "memory": {
            "base_full_planes_at_mix_inter_1": 5,
            "full_forward_or_result_plane_floor": 1,
            "old_accumulator_floor": 1,
            "hypothetical_two_scratch_planes_mib": scratch_full_mib,
            "hypothetical_scratch_only_saving_mib_at_example":
                hypothetical_scratch_saving_mib,
            "hypothetical_saving_note": "NOT achievable under current "
                                        "two-sweep kernel/executor: the "
                                        "vertical forward plane and old "
                                        "accumulator remain full-frame, plus "
                                        "five base planes and assembly "
                                        "outputs; no guaranteed proportional "
                                        "memory reduction",
        },
        "quality_vetoes": [
            "cannot truncate IIR recurrence into independent small tiles; "
            "boundary state must be exact double-float carried order",
            "seams on highlights, diagonals, edge reflections, near-saturation "
            "and low-gradient regions; fixed seed/absolute row tests required",
            "global brightening at P1508-1513/P3903-3923 must not be "
            "renormalized per band; film grain/halation-enabled samples needed",
            "lossless scheduling needs pixel-exact output; FP32 intermediate "
            "error/outlier limits 3e-5/1e-5 and ICC/orientation checks",
            "assembly/log_e_film extra plane and tail strip require checking",
        ],
        "verdict": "not_minimal_reject_as_stage_peak_fix; current executor "
                   "cannot band film_couplers; no guaranteed linear memory "
                   "drop; any tiling requires a separate carried-state kernel "
                   "and quality/pixel validation",
        "device_claim": False,
    }


def historical_budget() -> dict:
    """De-identified historical anchors and target scenario envelopes."""
    target = frame_geometry(*TARGET_DIMS)
    staged = {}
    for label, item in STAGED_HISTORY.items():
        geom = frame_geometry(*item["dims"])
        heap = item["heapPeak"]
        pid = item["peak"]
        staged[label] = {
            "dims": item["dims"],
            "p_mib": geom["p_mib"],
            "nonpersistent_peak_planes": geom["nonpersistent_peak_planes"],
            "dir_overlap_mib": geom["dir_overlap_mib"],
            "heap_peak_mib": heap,
            "pid_peak_mib": pid,
            "heap_minus_dir_overlap_mib": heap - geom["dir_overlap_mib"],
            "pid_minus_heap_mib": pid - heap,
        }
    heap_residuals = [row["heap_minus_dir_overlap_mib"] for row in staged.values()]
    pid_residuals = [row["pid_minus_heap_mib"] for row in staged.values()]
    heap_lo = target["raw_overlap_mib"] + min(heap_residuals)
    heap_hi = target["raw_overlap_mib"] + max(heap_residuals)
    pid_lo = heap_lo + min(pid_residuals)
    pid_hi = heap_hi + max(pid_residuals)

    phase12 = {}
    for stage, row in PHASE12_TRACE.items():
        if stage == "after":
            total, live, idle, pending, persistent = row
            phase12["after"] = {
                "total_bytes": total,
                "live_bytes": live,
                "idle_bytes": idle,
                "pending_bytes": pending,
                "persistent_bytes": persistent,
                "sum_check": total == live + idle + pending,
            }
            continue
        req_at_cap, req_live, live_cap, resident = row["peaks"]
        begin_live, begin_free, begin_persistent, begin_fwh = row["begin"]
        end_live, end_free, end_persistent, end_fwh = row["end"]
        phase12[stage] = {
            "request_at_capacity_peak_bytes": req_at_cap,
            "requested_live_peak_bytes": req_live,
            "live_capacity_peak_bytes": live_cap,
            "resident_peak_bytes": resident,
            "payload_bytes": row["payload"],
            "begin_persistent_bytes": begin_persistent,
            "residual_bytes": resident - live_cap - begin_persistent,
            "end_tuple": list(row["end"]),
        }
    for stage in ("film", "print", "output-export"):
        phase12[stage]["live_capacity_minus_requested_bytes"] = (
            phase12[stage]["live_capacity_peak_bytes"]
            - phase12[stage]["requested_live_peak_bytes"])
    phase12["film"]["requested_equals_8p_plus_144"] = (
        phase12["film"]["requested_live_peak_bytes"] == 8 * 144000000 + 144)
    phase12["film"]["requested_minus_8p_bytes"] = (
        phase12["film"]["requested_live_peak_bytes"] - 8 * 144000000)
    phase12["film"]["live_capacity_minus_8p_bytes"] = (
        phase12["film"]["live_capacity_peak_bytes"] - 8 * 144000000)
    phase12["print"]["requested_equals_3p_plus_72"] = (
        phase12["print"]["requested_live_peak_bytes"] == 3 * 144000000 + 72)
    phase12["print"]["requested_minus_3p_bytes"] = (
        phase12["print"]["requested_live_peak_bytes"] - 3 * 144000000)
    phase12["print"]["live_capacity_minus_3p_bytes"] = (
        phase12["print"]["live_capacity_peak_bytes"] - 3 * 144000000)
    phase12["output-export"]["requested_equals_2p_plus_cmax_stats"] = (
        phase12["output-export"]["requested_live_peak_bytes"]
        == 2 * 144000000 + 64 * 720 * 4 + 12)
    phase12["output-export"]["requested_minus_2p_bytes"] = (
        phase12["output-export"]["requested_live_peak_bytes"] - 2 * 144000000)
    phase12["output-export"]["payload_equals_6wh"] = (
        phase12["output-export"]["payload_bytes"] == 6 * 4000 * 3000)

    return {
        "target_geometry": target,
        "staged": staged,
        "target_scenario_mib": {
            "raw_overlap": target["raw_overlap_mib"],
            "heap_range": (heap_lo, heap_hi),
            "pid_range": (pid_lo, pid_hi),
            "note": "adds historical 12/24 MP heap-overlap and PID-heap "
                    "residuals to the model raw overlap; unmeasured, not an "
                    "upper bound, not a device claim",
        },
        "phase12": phase12,
        "evidence": DIR06_EVIDENCE,
        "admission": {
            "floor_mib": DIR06_EVIDENCE["target_floor_mib"],
            "target_free_range_mib": (
                DIR06_EVIDENCE["target_min_free_mib"],
                DIR06_EVIDENCE["target_max_free_mib"],
            ),
            "free_below_floor": (
                DIR06_EVIDENCE["target_max_free_mib"]
                < DIR06_EVIDENCE["target_floor_mib"]
            ),
            "unchanged_by_this_model": True,
        },
    }


def analyze() -> dict:
    """Full offline assessment, JSON-serializable; never an admission decision."""
    baseline = evaluate_lifecycle(transforms=())
    minimal = minimal_candidate()
    kernel = kernel_assisted_bound()
    budget = historical_budget()
    return {
        "scope": {
            "baseline": "e8e238a",
            "offline_only": True,
            "device_verified": False,
            "admission_changed": False,
            "product_changed": False,
            "generated_evidence": "synthetic model + repository de-identified "
                                  "numbers only",
        },
        "source_refs": SOURCE_REFS,
        "target_geometry": budget["target_geometry"],
        "liveness_vs_dependency": liveness_vs_dependency(),
        "release_duration_cases": release_duration_cases(),
        "baseline": baseline,
        "minimal_candidate": minimal,
        "kernel_assisted_bound": kernel,
        "mix_inter1_floor": mix_inter1_floor(),
        "transient_reuse": transient_reuse_assessment(),
        "tiling": tiling_assessment(),
        "budget": budget,
        "model_vs_device": {
            "model": {
                "baseline_stage_request_peak_planes": 7,
                "minimal_candidate_stage_request_peak_planes": minimal[
                    "predicted_stage_request_peak_planes"],
                "minimal_candidate_stage_request_drop_bytes": minimal[
                    "predicted_stage_request_drop_bytes"],
                "minimal_candidate_pool_total_peak_planes": minimal[
                    "predicted_pool_total_peak_planes"],
                "kernel_assisted_stage_peak_planes": kernel[
                    "predicted_stage_request_peak_planes"],
                "local_reductions_only": True,
            },
            "device": {
                "claimed": False,
                "measured": False,
                "reason": "model stage requested/live/pool peak stays 7P; "
                          "resident/heap/PID/card peaks unmeasured; VMA heap "
                          "high-water is historical and allocation_bytes can "
                          "exceed requests; no device win may be claimed "
                          "without a gated same-image A/B",
            },
            "admission_unchanged": True,
            "product_change": False,
        },
        "falsifiers": minimal["falsifiers"],
        "unverified": [
            "device heap/PID/card peaks and allocation_bytes for M1",
            "bit-exactness and barrier/access validity for any in-place/zero-free "
            "extension (not part of M1)",
            "alias/ownership conditions in the real caller of eval_step/cmy",
            "carried-state tiling seam/pixel parity and cost",
            "admission calibration on high-resolution rendering",
            "duration/alias release-point outcomes for conditional persistent "
            "blocking and persistent alias scenarios",
        ],
    }


if __name__ == "__main__":
    print(json.dumps(analyze(), sort_keys=True, separators=(",", ":")))
