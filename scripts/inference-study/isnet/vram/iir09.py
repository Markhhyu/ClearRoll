"""DIR-09 offline IIR fusion/layout and budget assessment for 7008x4672.

Pure standard library, no file/device access.  Evaluates the first-round
same-layer and inter-layer 7P co-high nodes of the target all-IIR DIR:
mix_same_1 (1 component) and mix_inter_1 (4 components).  It includes
intermediate-plane elimination, bidirectional recurrence boundaries,
rounding/barriers, bandwidth accounting, applicability and falsifiable
counterexamples.  Local node differences are never added into a stage peak
or budget, and no device or product change is claimed.
"""

from __future__ import annotations

import json

MIB = 1 << 20
TARGET_DIMS = (7008, 4672)
SMALL_SIGMA_MAX = 3.0
FILM_FORMAT_MM = 35.0
SAME_UM = 16.0
INTER_UM = 30.0
TAIL_UM = 200.0
TAIL_SIGMA_RATIOS = (0.5360, 1.5236, 2.7684)
Q_BYTES = 12 * 3400 * 2266
M_BYTES = 12 * 1600 * 1066
BAYER_BYTES = (2 * TARGET_DIMS[0] * TARGET_DIMS[1] + 3) & ~3
P_BYTES = 12 * TARGET_DIMS[0] * TARGET_DIMS[1]
P_MIB = P_BYTES / MIB
FIRST_ROUND_NODES = ("mix_same_1", "mix_inter_1")
ALL_CO_HIGH_NODES = (
    "apply_corr1", "mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2",
)
ADMISSION_FLOOR_MIB = 5496

SOURCE_REFS = {
    "first_round": "pipeline.cpp:2059-2070 (mix_same_1, mix_inter_1); "
                   "2029-2038,2088-2104",
    "iir": "blur.cpp:110-182 (IIR horizontal first, vertical in-place "
           "accumulate, no consume_input parameter for IIR)",
    "shader_h": "spk_iir_h_tiled.comp:65-190 (32-row workgroups, 16-pixel "
                "chunks, carried w1..w3/y1..y3, backward accumulation)",
    "shader_v": "spk_iir_df_acc.comp:71-114 (per column/channel; forward and "
                "backward sweeps; old accumulator read at 111; output in-place)",
    "mixture": "blur.cpp:298-332 (base + zero/accumulator + output; one "
               "node_barrier after each component)",
    "pool": "vulkan_gpu.cpp:2038-2079,2141-2156 (refs/queued/sync/size fit; "
            "requested/live vs pool total)",
    "barriers": "vulkan_gpu.cpp:1217-1231; gpu.hpp:370-372 (node_barrier "
                "checks budget in batched mode; not a wait)",
}


def _require(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def mib(value: int | float) -> float:
    return float(value) / MIB


def same_sigma() -> float:
    return SAME_UM * TARGET_DIMS[0] / (FILM_FORMAT_MM * 1000.0)


def inter_sigmas() -> tuple[float, ...]:
    edge = float(TARGET_DIMS[0])
    tail = TAIL_UM * edge / (FILM_FORMAT_MM * 1000.0)
    return (INTER_UM * edge / (FILM_FORMAT_MM * 1000.0),) + tuple(
        ratio * tail for ratio in TAIL_SIGMA_RATIOS)


def kernel_for(sigma: float) -> str:
    if sigma <= 0.0:
        return "identity"
    return "FIR" if sigma < SMALL_SIGMA_MAX else "IIR"


def target_geometry() -> dict:
    width, height = TARGET_DIMS
    same = same_sigma()
    inter = inter_sigmas()
    row_bytes = width * 3 * 4
    padded_row_bytes = ((row_bytes + 255) // 256) * 256
    pad_bytes = (padded_row_bytes - row_bytes) * height
    persistent = P_BYTES + Q_BYTES + M_BYTES
    dir_overlap = (7 + 1) * P_BYTES + Q_BYTES + M_BYTES
    raw_overlap = dir_overlap + BAYER_BYTES
    return {
        "dims": TARGET_DIMS,
        "p_bytes": P_BYTES,
        "p_mib": P_MIB,
        "q_bytes": Q_BYTES,
        "q_mib": mib(Q_BYTES),
        "m_bytes": M_BYTES,
        "m_mib": mib(M_BYTES),
        "bayer_bytes": BAYER_BYTES,
        "bayer_mib": mib(BAYER_BYTES),
        "same_sigma": same,
        "same_kernel": kernel_for(same),
        "inter_sigmas": inter,
        "inter_kernels": tuple(kernel_for(value) for value in inter),
        "first_round_nodes": list(FIRST_ROUND_NODES),
        "baseline_first_round_peak_planes": {
            "mix_same_1": 7,
            "mix_inter_1": 7,
        },
        "baseline_all_five_peak_planes": 7,
        "seven_p_bytes": 7 * P_BYTES,
        "seven_p_mib": 7 * P_MIB,
        "persistent_retained_bytes": persistent,
        "persistent_retained_mib": mib(persistent),
        "dir_overlap_bytes": dir_overlap,
        "dir_overlap_mib": mib(dir_overlap),
        "raw_overlap_bytes": raw_overlap,
        "raw_overlap_mib": mib(raw_overlap),
        "row_layout": {
            "row_bytes": row_bytes,
            "row_mod_128": row_bytes % 128,
            "row_mod_256": row_bytes % 256,
            "pad_to_256_row_bytes": padded_row_bytes,
            "pad_to_256_adds_per_plane_bytes": pad_bytes,
            "pad_to_256_adds_per_plane_mib": mib(pad_bytes),
            "note": "row starts are 128B aligned, not 256B; row padding "
                    "would enlarge every plane and break layout/contracts "
                    "without reducing live planes; not a candidate",
        },
        "admission": {
            "floor_mib": ADMISSION_FLOOR_MIB,
            "target_state": "unadmitted",
            "free_range_mib": (4271, 4722),
            "free_below_floor": 4722 < ADMISSION_FLOOR_MIB,
            "unchanged": True,
        },
    }


def component_traffic_planes(component_index: int = 0,
                             total_components: int = 1,
                             *, zero_free_first: bool = False,
                             input_inplace: bool = False,
                             accumulate: bool = True) -> dict:
    """Logical shader plane access for one active, full-frame IIR component.

    Each axis has a forward sweep (read source, write forward plane) and a
    backward sweep (re-read forward plane, write result): horizontal = 2R+2W
    = 4P; vertical = 2R+2W plus the old-accumulator read = 5P (4P for a
    zero-free first component).  Thus a component is 9P (zero-free first 8P).
    The 5P/4P axis-interface lower bound is kept separately; it omits the
    two forward-sweep writebacks and two backward re-reads (4P per component).
    Endpoint seeds x0/xn are bounded scalar per-line reads, not full planes.
    All channels active, full frame, no cache/DRAM/zero-fill measurement.
    """
    _require(type(component_index) is int and component_index >= 0,
             "invalid component_index")
    _require(type(total_components) is int and total_components >= 1,
             "invalid total_components")
    _require(component_index < total_components, "component_index out of range")
    for name, value in (("zero_free_first", zero_free_first),
                        ("input_inplace", input_inplace),
                        ("accumulate", accumulate)):
        _require(type(value) is bool, f"invalid {name}")
    first = component_index == 0
    acc_read = 1 if (accumulate and not (first and zero_free_first)) else 0
    # Horizontal: forward read+write (2P), backward read+write (2P) = 4P.
    h_forward_read = 1
    h_forward_write = 1
    h_backward_read = 1
    h_backward_write = 1
    h_reads = h_forward_read + h_backward_read
    h_writes = h_forward_write + h_backward_write
    # Vertical: forward read+write (2P); backward re-read forward plane and
    # optionally old accumulator, then write result.
    v_forward_read = 1
    v_forward_write = 1
    v_backward_read_forward = 1
    v_backward_acc_read = acc_read
    v_backward_write = 1
    v_reads = v_forward_read + v_backward_read_forward + v_backward_acc_read
    v_writes = v_forward_write + v_backward_write
    logical_reads = h_reads + v_reads
    logical_writes = h_writes + v_writes
    logical_total = logical_reads + logical_writes
    # Axis-interface lower bound: each axis one input read and one output write;
    # vertical additionally reads old accumulator when accumulating.
    interface_reads = 1 + (1 + acc_read)
    interface_writes = 2
    interface_total = interface_reads + interface_writes
    zero_alloc = 1 if (first and not zero_free_first) else 0
    return {
        "component_index": component_index,
        "total_components": total_components,
        "first_component": first,
        "zero_free_first": zero_free_first,
        "input_inplace": input_inplace,
        "accumulator_read_planes": acc_read,
        "horizontal_forward": {
            "read_planes": h_forward_read, "write_planes": h_forward_write,
        },
        "horizontal_backward": {
            "read_planes": h_backward_read, "write_planes": h_backward_write,
        },
        "vertical_forward": {
            "read_planes": v_forward_read, "write_planes": v_forward_write,
        },
        "vertical_backward": {
            "read_planes": v_backward_read_forward + v_backward_acc_read,
            "write_planes": v_backward_write,
        },
        "horizontal_read_planes": h_reads,
        "horizontal_write_planes": h_writes,
        "vertical_read_planes": v_reads,
        "vertical_write_planes": v_writes,
        "logical_shader_read_planes": logical_reads,
        "logical_shader_write_planes": logical_writes,
        "logical_shader_total_planes": logical_total,
        "logical_shader_total_bytes": logical_total * P_BYTES,
        "logical_shader_total_mib": logical_total * P_MIB,
        "axis_interface_read_planes": interface_reads,
        "axis_interface_write_planes": interface_writes,
        "axis_interface_lower_bound_planes": interface_total,
        "axis_interface_lower_bound_bytes": interface_total * P_BYTES,
        "axis_interface_lower_bound_mib": interface_total * P_MIB,
        "forward_sweep_writeback_planes": 2,
        "backward_reread_planes": 2,
        "omitted_by_axis_interface_planes": 4,
        "logical_shader_access_only": True,
        "not_dram_measurement": True,
        "endpoint_seed_reads_note": "x0/xn endpoint seeds per line/channel are "
                                    "bounded scalar reads (vertical re-reads "
                                    "line endpoints); not a full plane and not "
                                    "an extra plane allocation; excluded from "
                                    "plane accounting",
        "zero_allocation_planes": zero_alloc,
        "zero_fill_not_in_logical_traffic": True,
        "input_inplace_note": "in-place aliasing changes capacity/liveness, "
                              "not the logical shader read+write plane count",
    }


def mixture_traffic(components: int, *, zero_free_first: bool = False,
                    consume_same_inplace: bool = False,
                    consume_last_inplace: bool = False) -> dict:
    _require(type(components) is int and components >= 1, "invalid components")
    for name, value in (("zero_free_first", zero_free_first),
                        ("consume_same_inplace", consume_same_inplace),
                        ("consume_last_inplace", consume_last_inplace)):
        _require(type(value) is bool, f"invalid {name}")
    rows = []
    for index in range(components):
        inplace = (components == 1 and consume_same_inplace) or (
            components > 1 and index == components - 1 and consume_last_inplace)
        rows.append(component_traffic_planes(
            index, components, zero_free_first=zero_free_first,
            input_inplace=inplace, accumulate=True))
    logical_total = sum(row["logical_shader_total_planes"] for row in rows)
    interface_total = sum(row["axis_interface_lower_bound_planes"]
                          for row in rows)
    return {
        "components": components,
        "zero_free_first": zero_free_first,
        "consume_same_inplace": consume_same_inplace,
        "consume_last_inplace": consume_last_inplace,
        "components_detail": rows,
        "logical_shader_total_planes": logical_total,
        "logical_shader_total_bytes": logical_total * P_BYTES,
        "logical_shader_total_mib": logical_total * P_MIB,
        "axis_interface_lower_bound_planes": interface_total,
        "axis_interface_lower_bound_bytes": interface_total * P_BYTES,
        "axis_interface_lower_bound_mib": interface_total * P_MIB,
        "zero_allocation_planes": sum(row["zero_allocation_planes"]
                                      for row in rows),
        "logical_shader_access_only": True,
        "not_dram_measurement": True,
    }


def mixture_plane_assessment() -> dict:
    """First-round same/inter planes and intermediate-plane elimination."""
    same = {
        "node": "mix_same_1",
        "kind": "single-component all-IIR",
        "base_live_planes": 5,
        "baseline_peak_planes": 7,
        "variants": {
            "baseline": {
                "peak_planes": 7, "extra_planes": 2,
                "axis_interface_lower_bound_planes": 5,
                "logical_shader_traffic_planes": 9,
                "composition": "base5 + zero accumulator + output",
            },
            "zero_free_first": {
                "peak_planes": 6, "extra_planes": 1,
                "axis_interface_lower_bound_planes": 4,
                "logical_shader_traffic_planes": 8,
                "composition": "base5 + output; zero accumulator removed",
                "requires": "kernel computes exact 0.0f + weight*v.x "
                            "(signed-zero/rounding preserved) without zero plane",
            },
            "inplace_input_only": {
                "peak_planes": 6, "extra_planes": 1,
                "axis_interface_lower_bound_planes": 5,
                "logical_shader_traffic_planes": 9,
                "composition": "base5 + zero; output reuses consumed input",
                "requires": "ownership/no alias/no future reader; zero kept",
            },
            "zero_free_plus_inplace_input": {
                "peak_planes": 5, "extra_planes": 0,
                "axis_interface_lower_bound_planes": 4,
                "logical_shader_traffic_planes": 8,
                "composition": "base5 only; horizontal+vertical IIR in place "
                               "on consumed input, zero accumulator removed",
                "requires": "single component; last reference with no alias; "
                            "no future reader; in-place shader/access tracking; "
                            "exact FP32 zero-add semantics in register",
            },
        },
        "local_floor_planes": 5,
        "falsifier": "If zero-free+in-place fails exact FP32 parity, or an "
                     "extra alias/future reader exists, fall back to the "
                     "original 7P path; local drop is not a stage drop.",
    }
    inter = {
        "node": "mix_inter_1",
        "kind": "four-component all-IIR",
        "base_live_planes": 5,
        "components": 4,
        "baseline_peak_planes": 7,
        "first_component_min_extra": 1,
        "intermediate_component_min_extra": 2,
        "last_component_min_extra": 1,
        "baseline_extra_planes": 2,
        "floor_planes_with_current_layout": 7,
        "composition": {
            "baseline": "first base5+zero+out=7; intermediates base5+oldacc+"
                        "new=7; last base5+oldacc+new=7",
            "extended": "first zero-free base5+out=6; intermediate comps 2/3 "
                        "base5+oldacc+forward/result=7; last consume-input "
                        "base5+oldacc=6; node peak remains 7",
        },
        "why_intermediate_needs_two": "old accumulator is read while a full "
                                      "forward/result plane is needed; the "
                                      "shared raw_inter_0 source cannot be "
                                      "consumed before the last component; "
                                      "aliasing output to old accumulator is "
                                      "unsafe (forward sweep overwrites it "
                                      "before backward read)",
        "intermediate_plane_elimination": False,
        "last_input_inplace": "only legal on the last component with "
                              "ownership/no alias; still leaves oldacc+result "
                              "until vertical finishes; does not lower node peak",
        "axis_interface_traffic_baseline_planes": 20,
        "axis_interface_traffic_zero_free_first_planes": 19,
        "logical_shader_traffic_baseline_planes": 36,
        "logical_shader_traffic_zero_free_first_planes": 35,
        "falsifier": "If mix_inter_1 drops below 7P with current layout without "
                     "freeing one of the five base live planes or eliminating "
                     "the oldacc/forward coexistence, the accounting is wrong.",
    }
    return {
        "first_round_nodes": {"mix_same_1": same, "mix_inter_1": inter},
        "baseline_first_round_peak": {"mix_same_1": 7, "mix_inter_1": 7},
        "strongest_local_variant": {
            "mix_same_1_planes": 5,
            "mix_inter_1_planes": 7,
            "first_round_stage_peak_planes": 7,
            "co_high_remaining": ["mix_inter_1"],
            "local_differences_are_non_simultaneous": True,
        },
        "note": "plane counts use equal-size P blocks; requested vs live "
                "capacity can differ in real bytes; capacities/peaks are not "
                "summed across nodes",
    }


def fusion_layout_assessment() -> dict:
    width, height = TARGET_DIMS
    geom = target_geometry()
    row_bytes = geom["row_layout"]["row_bytes"]
    return {
        "axes": {
            "horizontal": "spk_iir_h_tiled: 32-row workgroups, 128 threads, "
                          "16-pixel chunks, shared 32x49 float tile; carries "
                          "w1..w3 forward and y1..y3 backward across chunks",
            "vertical": "spk_iir_df_acc: one invocation per column/channel "
                        "(width*3 = %d for target); forward top-to-bottom "
                        "then backward; output is in-place, accumulator separate"
                        % (width * 3),
            "order": "horizontal first, then vertical; required for FP32 "
                     "parity (exact arithmetic commutes, floating point does not)",
        },
        "layout": {
            "storage": "row-major interleaved (packed) RGB float32 in one "
                       "buffer, not planar; index = y*width*3 + x*3 + c "
                       "(= (y*width + x)*3 + c)",
            "row_bytes": row_bytes,
            "row_mod_128": geom["row_layout"]["row_mod_128"],
            "row_mod_256": geom["row_layout"]["row_mod_256"],
            "horizontal_workgroup_rows": 32,
            "horizontal_workgroups": (height + 31) // 32,
            "horizontal_chunks_16px": (width + 15) // 16,
            "horizontal_threads": ((height + 31) // 32) * 128,
            "vertical_invocations": width * 3,
            "shared_tile_bytes": 32 * 49 * 4,
            "padding_verdict": "256B row padding adds %d bytes per plane "
                               "(%.6f MiB), changes the shared layout contract "
                               "and does not remove planes; not selected"
                               % (
                                   geom["row_layout"][
                                       "pad_to_256_adds_per_plane_bytes"],
                                   geom["row_layout"][
                                       "pad_to_256_adds_per_plane_mib"]),
        },
        "fusion": {
            "single_kernel_fuses_horizontal_and_vertical": False,
            "why_not": "horizontal recurrence spans full width and vertical "
                       "recurrence spans full height; one workgroup cannot hold "
                       "the full plane, global cross-workgroup sync would be "
                       "needed, and the vertical backward pass still needs a "
                       "full forward/result plane; would change scheduling, "
                       "rounding order and boundary handling",
            "horizontal_inplace_input_possible": "conditionally, only for "
                                                 "consumed single component "
                                                 "or last component with no "
                                                 "alias/future readers",
            "vertical_inplace_input": "already used: output_data aliases "
                                      "image_data in the second axis; "
                                      "accumulator remains separate",
            "old_accumulator_alias_safe": False,
            "transpose_layout": "not needed; horizontal tiled kernel avoids "
                                "three transpose planes; adding transpose "
                                "layout would increase planes/traffic",
        },
        "source_refs": {
            "horizontal": SOURCE_REFS["shader_h"],
            "vertical": SOURCE_REFS["shader_v"],
            "first_round": SOURCE_REFS["first_round"],
        },
    }


def accumulator_boundary_assessment() -> dict:
    return {
        "horizontal": {
            "forward": "left-to-right per row/channel; first sample x0 is "
                       "replicated into w1=w2=w3=x0",
            "backward": "right-to-left per row/channel; last forward sample xn "
                        "is replicated into y1=y2=y3=xn",
            "chunk_boundary": "16-pixel chunks carry w1..w3 and y1..y3; "
                              "restarting at a chunk/tile boundary changes "
                              "pixels",
        },
        "vertical": {
            "forward": "top-to-bottom per column/channel; first sample x0 "
                       "replicated into w1=w2=w3=x0",
            "backward": "bottom-to-top per column/channel; last forward sample "
                        "xn replicated into y1=y2=y3=xn",
            "output_alias": "output_data may alias image_data for the second "
                            "axis; accumulator binding must remain separate",
        },
        "accumulation": {
            "site": "backward sweep final write computes precise "
                    "accumulator + weight * v.x (vertical kernel:107-113; "
                    "tiled horizontal final write:172-186)",
            "order": "old accumulator is added only after the complete 2D "
                     "blur value is formed; cannot move the add to the forward "
                     "sweep or horizontal pass without changing FP32 rounding",
            "old_acc_alias": "unsafe: vertical forward sweep writes "
                             "output_data (96-100) before backward reads "
                             "accumulator (111); if output aliases old acc the "
                             "old values are overwritten",
            "multi_component": "each component's accumulation order and "
                               "boundary seeds stay fixed; no reassociation",
        },
        "tiling": {
            "independent_tile_possible": False,
            "reason": "IIR recurrence has no finite halo; row/column tile "
                      "boundaries require exact carried double-float state and "
                      "preserve forward/backward order; FIR finite-halo sum "
                      "does not apply",
            "boundary_counterexample": "restart w1..w3/y1..y3 at a tile edge or "
                                       "swap axis order: boundary pixels differ "
                                       "even with identical interior inputs",
        },
        "source_refs": {
            "horizontal": SOURCE_REFS["shader_h"],
            "vertical": SOURCE_REFS["shader_v"],
        },
    }


def rounding_barrier_assessment() -> dict:
    return {
        "axis_order": "horizontal first, vertical second; swapping passes "
                      "moves last-place bits despite exact commutation",
        "arithmetic": "double-float hi/lo coefficients and recurrence; precise "
                      "two_sum/two_prod and split-product fallback; FP32 "
                      "intermediate output and weights preserved; no approximate "
                      "precision cut",
        "zero_free_first": "only valid if a kernel computes exact "
                           "0.0f + weight*v.x with the same signed-zero and "
                           "rounding result as reading a zeroed accumulator; "
                           "plain weight*v.x is not automatically equivalent",
        "accumulation": "precise accumulator + weight*v.x at the backward "
                        "write; no reassociation, no forward accumulation, no "
                        "moving weight into the recurrence",
        "barriers": "one node_barrier after each component stays; pipeline "
                    "P2024/P2086 and other barriers unchanged; in-place alias "
                    "needs same-queue access/barrier tracking, not barrier "
                    "removal",
        "sync_modes": "batched node_barrier only checks budget (not a wait); "
                      "sync dispatch finish_batch clears queued; no added wait "
                      "or changed execution mode",
        "vetoes": [
            "axis reorder or axial fusion changing floating-point order",
            "zero-free without exact FP32 signed-zero/rounding parity",
            "accumulation before full backward pass or old-acc/output alias",
            "removing barriers/access tracking or adding waits",
            "tile/chunk boundary state reset",
        ],
    }


def bandwidth_budget() -> dict:
    same_base = mixture_traffic(1)
    same_zero = mixture_traffic(1, zero_free_first=True)
    same_both = mixture_traffic(
        1, zero_free_first=True, consume_same_inplace=True)
    inter_base = mixture_traffic(4)
    inter_zero = mixture_traffic(4, zero_free_first=True)
    inter_both = mixture_traffic(
        4, zero_free_first=True, consume_last_inplace=True)
    pair_base = same_base["logical_shader_total_planes"] + inter_base[
        "logical_shader_total_planes"]
    pair_zero = same_zero["logical_shader_total_planes"] + inter_zero[
        "logical_shader_total_planes"]
    axis_pair_base = same_base["axis_interface_lower_bound_planes"] + \
        inter_base["axis_interface_lower_bound_planes"]
    axis_pair_zero = same_zero["axis_interface_lower_bound_planes"] + \
        inter_zero["axis_interface_lower_bound_planes"]
    return {
        "p_bytes": P_BYTES,
        "p_mib": P_MIB,
        "same_first_round": {
            "baseline": same_base,
            "zero_free": same_zero,
            "zero_free_plus_inplace": same_both,
        },
        "inter_first_round_4_components": {
            "baseline": inter_base,
            "zero_free_first": inter_zero,
            "zero_free_first_plus_last_inplace": inter_both,
        },
        "axis_interface_lower_bound_note": "5P baseline / 4P zero-free-first "
                                           "per component is only the axis-"
                                           "interface lower bound (25P->23P "
                                           "first-round pair); it omits the "
                                           "two forward-sweep writebacks and "
                                           "two backward re-reads (4P per "
                                           "component)",
        "logical_shader_access_note": "All channels active, full frame: each "
                                      "axis forward sweep writes back and "
                                      "backward sweep re-reads (horizontal "
                                      "2R2W=4P; vertical 2R2W plus old "
                                      "accumulator=5P, or 4P zero-free "
                                      "first), so each component is 9P "
                                      "(zero-free first 8P) and the first-"
                                      "round pair is 45P->43P. Endpoint seeds "
                                      "x0/xn are bounded scalar per-line "
                                      "reads, not extra planes.",
        "first_round_pair": {
            "baseline_total_planes": pair_base,
            "zero_free_both_total_planes": pair_zero,
            "logical_shader_traffic_difference_planes":
                pair_base - pair_zero,
            "logical_shader_traffic_difference_bytes":
                (pair_base - pair_zero) * P_BYTES,
            "logical_shader_traffic_difference_mib":
                (pair_base - pair_zero) * P_MIB,
            "axis_interface_lower_bound_baseline_planes": axis_pair_base,
            "axis_interface_lower_bound_zero_free_both_planes": axis_pair_zero,
            "axis_interface_lower_bound_difference_planes":
                axis_pair_base - axis_pair_zero,
            "omitted_by_axis_interface_per_component_planes": 4,
            "note": "logical full-plane shader access only (forward writeback "
                    "and backward re-read included); zero-fill allocation, "
                    "cache hit rate, compression and DRAM traffic are not "
                    "measured; not a peak or device claim",
        },
        "endpoint_seed_reads_note": "x0/xn seeds per line/channel are bounded "
                                    "scalar reads (vertical kernel re-reads "
                                    "endpoints); not a full plane, excluded "
                                    "from full-plane totals",
        "logical_shader_access_only": True,
        "not_dram_measurement": True,
        "allocation_zero_fill_not_included": True,
        "traffic_vs_capacity": "in-place reuse changes plane capacity/liveness, "
                               "not the logical shader read+write count; "
                               "zero-free removes one accumulator read and "
                               "the zero plane",
    }


def stage_peak_budget() -> dict:
    geom = target_geometry()
    variants = [
        {
            "name": "zero_free_first",
            "mix_same_1_planes": 6,
            "mix_inter_1_planes": 7,
        },
        {
            "name": "zero_free_plus_inplace_same",
            "mix_same_1_planes": 5,
            "mix_inter_1_planes": 7,
        },
        {
            "name": "zero_free_inplace_same_and_last_inter",
            "mix_same_1_planes": 5,
            "mix_inter_1_planes": 7,
        },
    ]
    for item in variants:
        item["stage_peak_planes"] = max(item["mix_same_1_planes"],
                                        item["mix_inter_1_planes"])
        item["stage_drop_bytes"] = (
            7 - item["stage_peak_planes"]) * P_BYTES
        item["stage_drop_mib"] = mib(item["stage_drop_bytes"])
        item["co_high_remaining"] = [
            node for node in FIRST_ROUND_NODES
            if {"mix_same_1": item["mix_same_1_planes"],
                "mix_inter_1": item["mix_inter_1_planes"]}[node]
            == item["stage_peak_planes"]
        ]
    local_differences = {
        "mix_same_1": {
            "baseline_planes": 7,
            "strongest_local_planes": 5,
            "difference_planes": 2,
            "difference_bytes": 2 * P_BYTES,
            "difference_mib": 2 * P_MIB,
        },
        "mix_inter_1": {
            "baseline_planes": 7,
            "strongest_local_planes": 7,
            "difference_planes": 0,
            "difference_bytes": 0,
            "difference_mib": 0.0,
        },
        "note": "per-node differences are non-simultaneous and are not summed; "
                "stage difference is listed separately as zero",
    }
    return {
        "target": {
            "p_bytes": P_BYTES,
            "p_mib": P_MIB,
            "baseline_first_round_peak_planes": 7,
            "baseline_first_round_peak_mib": geom["seven_p_mib"],
            "baseline_co_high_nodes": list(FIRST_ROUND_NODES),
        },
        "variants": variants,
        "local_node_differences": local_differences,
        "strongest_variant_stage_peak_planes": 7,
        "strongest_variant_stage_difference_bytes": 0,
        "strongest_variant_stage_difference_mib": 0.0,
        "local_differences_are_non_simultaneous": True,
        "budget": {
            "seven_p_bytes": geom["seven_p_bytes"],
            "seven_p_mib": geom["seven_p_mib"],
            "persistent_retained_bytes": geom["persistent_retained_bytes"],
            "persistent_retained_mib": geom["persistent_retained_mib"],
            "dir_overlap_bytes": geom["dir_overlap_bytes"],
            "dir_overlap_mib": geom["dir_overlap_mib"],
            "raw_overlap_bytes": geom["raw_overlap_bytes"],
            "raw_overlap_mib": geom["raw_overlap_mib"],
            "admission_floor_mib": ADMISSION_FLOOR_MIB,
            "admission_unchanged": True,
            "target_unadmitted": True,
            "local_benefits_must_not_be_added_to_budget": True,
            "note": "stage peak remains 7P; local 5P/6P differences are not "
                    "subtracted from 7P, raw overlap or admission floor",
        },
        "model_vs_device": {
            "model_stage_peak_planes": 7,
            "model_stage_difference_bytes": 0,
            "device_claimed": False,
            "device_measured": False,
            "reason": "no stage peak drop in model; actual heap/PID/card "
                      "memory and bandwidth unmeasured",
        },
    }


def applicability_conditions() -> dict:
    geom = target_geometry()
    return {
        "target": {
            "dims": TARGET_DIMS,
            "same_sigma": geom["same_sigma"],
            "same_kernel": geom["same_kernel"],
            "inter_kernels": geom["inter_kernels"],
            "node_scope": {
                "mix_same_1": "single component all IIR",
                "mix_inter_1": "four components all IIR",
            },
        },
        "in_place_input_requires": [
            "single component same-layer or last component of a mixture",
            "input ownership transferred and refs==0 (no alias or future reader)",
            "in-place shader bindings/access tracking and queue order; no "
            "barrier removal",
            "exact FP32 arithmetic/rounding preserved",
        ],
        "zero_free_first_requires": [
            "kernel variant computes exact 0.0f + weight*v.x in register, "
            "preserving signed-zero and rounding",
            "no change to weight/active/meta/coefficient precision",
            "no barrier/dispatch-order change",
        ],
        "fusion_or_layout_requires": [
            "horizontal-first then vertical order",
            "double-float recurrence and backward accumulation order",
            "no full-plane shared-memory assumption and no tile restart",
            "layout/padding changes only with producer/consumer contract and "
            "measured benefit",
        ],
        "out_of_scope": [
            "FIR paths and first-round FIR size classes",
            "single-kernel 2D fusion without exact state/barrier proof",
            "product/admission/device changes or retirement of 250 ms gates",
            "combining local node drops into a stage or budget reduction",
        ],
        "falsifiers": [
            "Target same sigma <3 or any inter component not IIR: first-round "
            "branch/plane baseline changes.",
            "Baseline mix_same_1 or mix_inter_1 does not reach 7P, or another "
            "node exceeds 7P: first-round peak model is wrong.",
            "zero-free/in-place same path does not reduce mix_same_1 7P->5P "
            "under ownership/no-alias or fails bit-exact FP32 signed-zero "
            "semantics.",
            "mix_inter_1 drops below 7P with current layout: intermediate "
            "oldacc+forward/result coexistence or base5 dependency missed.",
            "Output aliases old accumulator and is claimed safe: contradicts "
            "forward-sweep overwrite before backward accumulator read.",
            "Axis reorder, fused 2D kernel, or tile boundary state reset is "
            "claimed arithmetic-equivalent without exact parity proof.",
            "Any barrier/wait/queued/sync rule is removed or changed: "
            "in-flight reuse and node_barrier semantics violated.",
            "Local mix_same_1 2P reduction is added to stage peak or budget: "
            "stage remains 7P and maxima are non-simultaneous.",
            "Bandwidth is reported as 25P->23P by counting only axis-interface "
            "reads/writes: each axis forward sweep writes back and backward "
            "sweep re-reads (horizontal 2R2W=4P, vertical 2R2W+oldacc=5P or "
            "4P zero-free first), so component access is 9P/8P and first-"
            "round pair is 45P->43P; 5P/4P are axis-interface lower bounds.",
            "Traffic reduction is reported as device/DRAM or peak gain "
            "without measurement and without accounting for zero-fill/cache.",
        ],
    }


def assess() -> dict:
    geom = target_geometry()
    layout = fusion_layout_assessment()
    boundaries = accumulator_boundary_assessment()
    rounding = rounding_barrier_assessment()
    traffic = bandwidth_budget()
    stage = stage_peak_budget()
    applicable = applicability_conditions()
    return {
        "scope": {
            "baseline": "765ac5a",
            "offline_only": True,
            "device_verified": False,
            "admission_changed": False,
            "product_changed": False,
        },
        "source_refs": SOURCE_REFS,
        "target_geometry": geom,
        "mixture_planes": mixture_plane_assessment(),
        "fusion_layout": layout,
        "accumulator_boundaries": boundaries,
        "rounding_barriers": rounding,
        "bandwidth": traffic,
        "stage_peak_budget": stage,
        "applicability": applicable,
        "falsifiers": applicable["falsifiers"],
        "unverified": [
            "device heap/PID/card peaks and actual DRAM/cache bandwidth",
            "zero-free FP32 signed-zero/rounding parity and shader implementation",
            "in-place IIR access/barrier validation in batch and sync modes",
            "real carried-state tiling seam/pixel parity and cost",
            "high-resolution admission calibration; no product change",
        ],
    }


if __name__ == "__main__":
    print(json.dumps(assess(), sort_keys=True, separators=(",", ":")))
