"""DIR-09 CONT1 executable dataflow/falsification model (pure offline).

Target: 7008x4672 first-round inter-layer 4-component all-IIR mixture
(mix_inter_1, intermediate components 1 and 2 zero-based).  It models a
checkpoint/recompute row-strip dataflow that removes the full-frame
forward/result plane for those intermediate components while reusing the old
accumulator as the result plane, and it jointly avoids the other 7P co-high
nodes.  No device, file I/O, product or admission change is claimed.
"""

from __future__ import annotations

import json

MIB = 1 << 20
TARGET_DIMS = (7008, 4672)
WIDTH, HEIGHT = TARGET_DIMS
P_BYTES = 12 * WIDTH * HEIGHT
P_MIB = P_BYTES / MIB
ROW_BYTES = WIDTH * 3 * 4
LINE_CHANNELS = WIDTH * 3
STATE_VEC2_FLOATS = 6  # w1,w2,w3 each vec2 (hi,lo)
STATE_BYTES_PER_BOUNDARY = LINE_CHANNELS * STATE_VEC2_FLOATS * 4
BOTTOM_FORWARD_BYTES = LINE_CHANNELS * 4
Q_BYTES = 12 * 3400 * 2266
M_BYTES = 12 * 1600 * 1066
BAYER_BYTES = (2 * WIDTH * HEIGHT + 3) & ~3
FIVE_CO_HIGH = (
    "apply_corr1", "mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2",
)
ADMISSION_FLOOR_MIB = 5496

SOURCE_REFS = {
    "horizontal": "spk_iir_h_tiled.comp:65-190 (forward writeback and backward "
                  "re-read in 16px chunks; shared tile; carried w/y states)",
    "vertical": "spk_iir_df_acc.comp:71-114 (forward writeback; backward "
                "re-read of forward plane and old accumulator; final write)",
    "iir": "blur.cpp:110-182 (horizontal first, vertical in-place accumulate; "
           "old accumulator separate; no consume path for IIR in baseline)",
    "mixture": "blur.cpp:298-332 (base 5 + zero/accumulator + output; barrier "
               "after each component)",
    "first_round": "pipeline.cpp:2059-2070 (mix_same_1/mix_inter_1); "
                   "2013-2026,2081-2085 (apply_corr1 and D_eff)",
    "pool": "vulkan_gpu.cpp:2038-2079,2141-2156 (refs/queued/sync/size fit; "
            "requested/live vs pool total; 64MiB fit floor)",
    "layout": "interleaved RGB float32 row-major: index y*width*3 + x*3 + c; "
              "row_bytes=84096 (128B aligned, not 256B); not planar",
    "barriers": "vulkan_gpu.cpp:1217-1231; gpu.hpp:370-372 (batched "
                "node_barrier is a budget check, sync finish clears queued)",
}


def _require(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def mib(value: int | float) -> float:
    return float(value) / MIB


def target_context() -> dict:
    persistent = P_BYTES + Q_BYTES + M_BYTES
    baseline_dir_overlap = (7 + 1) * P_BYTES + Q_BYTES + M_BYTES
    baseline_raw_overlap = baseline_dir_overlap + BAYER_BYTES
    return {
        "dims": TARGET_DIMS,
        "p_bytes": P_BYTES,
        "p_mib": P_MIB,
        "row_bytes": ROW_BYTES,
        "line_channels": LINE_CHANNELS,
        "state_vec2_floats": STATE_VEC2_FLOATS,
        "state_bytes_per_boundary": STATE_BYTES_PER_BOUNDARY,
        "bottom_forward_bytes": BOTTOM_FORWARD_BYTES,
        "q_bytes": Q_BYTES,
        "m_bytes": M_BYTES,
        "bayer_bytes": BAYER_BYTES,
        "baseline_co_high_nodes": list(FIVE_CO_HIGH),
        "baseline_stage_peak_planes": 7,
        "baseline_stage_peak_bytes": 7 * P_BYTES,
        "baseline_stage_peak_mib": 7 * P_MIB,
        "persistent_retained_bytes": persistent,
        "persistent_retained_mib": mib(persistent),
        "dir_overlap_baseline_bytes": baseline_dir_overlap,
        "dir_overlap_baseline_mib": mib(baseline_dir_overlap),
        "raw_overlap_baseline_bytes": baseline_raw_overlap,
        "raw_overlap_baseline_mib": mib(baseline_raw_overlap),
        "admission": {
            "floor_mib": ADMISSION_FLOOR_MIB,
            "target_state": "unadmitted",
            "target_free_range_mib": (4271, 4722),
            "free_below_floor": 4722 < ADMISSION_FLOOR_MIB,
            "unchanged": True,
        },
    }


def streaming_storage(strip_rows: int = 256) -> dict:
    """Scratch capacity, state traffic and dispatch barriers for strip stream."""
    _require(type(strip_rows) is int and 0 < strip_rows <= HEIGHT,
             "invalid strip_rows")
    strips = (HEIGHT + strip_rows - 1) // strip_rows
    strip_buffer_bytes = strip_rows * ROW_BYTES
    # N-1 forward checkpoints at strip tops + one backward carry state buffer.
    state_buffer_bytes = strips * STATE_BYTES_PER_BOUNDARY
    bottom_forward_bytes = BOTTOM_FORWARD_BYTES
    total_scratch = strip_buffer_bytes + state_buffer_bytes + bottom_forward_bytes
    state_traffic = (5 * (strips - 1) * STATE_BYTES_PER_BOUNDARY
                     + 2 * bottom_forward_bytes)
    return {
        "strip_rows": strip_rows,
        "strip_count": strips,
        "last_strip_rows": HEIGHT - (strips - 1) * strip_rows,
        "strip_buffer_bytes": strip_buffer_bytes,
        "strip_buffer_mib": mib(strip_buffer_bytes),
        "forward_checkpoint_count": strips - 1,
        "backward_state_buffers": 1,
        "forward_checkpoint_storage": {
            "count": strips - 1,
            "bytes_each": STATE_BYTES_PER_BOUNDARY,
            "distinct_per_strip_top": True,
            "layout": "w1,w2,w3 vec2 per column/channel",
        },
        "backward_carry_physical_slot": {
            "name": "backward_carry_slot",
            "count": 1,
            "bytes": STATE_BYTES_PER_BOUNDARY,
            "reused_sequentially_bottom_up": True,
            "layout": "y1,y2,y3 vec2 per column/channel",
            "note": "one physical slot reused bottom-up; "
                    "backward_carry_to_strip_j tokens are producer/consumer "
                    "versions of this same slot, with a barrier before each "
                    "overwrite/read",
        },
        "state_buffer_bytes": state_buffer_bytes,
        "bottom_forward_bytes": bottom_forward_bytes,
        "total_scratch_bytes": total_scratch,
        "total_scratch_mib": mib(total_scratch),
        "scratch_fraction_of_p": total_scratch / P_BYTES,
        "state_checkpoint_and_seed_traffic_bytes": state_traffic,
        "state_traffic_mib": mib(state_traffic),
        "dispatches": 5 * strips,
        "baseline_dispatches_per_intermediate_component": 2,
        "dependency_barriers_min": 5 * strips - 1,
        "single_strip_buffer_serializes": True,
        "note": "scratch capacity is not a full P plane when strip_rows is "
                "moderate; it must still be allocated and counted; state "
                "traffic is sub-plane scalar data separate from 14P plane "
                "access",
    }


_OPTIMIZED_STORAGE: dict | None = None


def optimize_strip_rows() -> dict:
    """Choose strip rows minimizing total scratch bytes (tie: fewer strips)."""
    global _OPTIMIZED_STORAGE
    if _OPTIMIZED_STORAGE is None:
        best = None
        best_key = None
        for rows in range(1, HEIGHT + 1):
            candidate = streaming_storage(rows)
            key = (candidate["total_scratch_bytes"],
                   candidate["strip_count"], rows)
            if best_key is None or key < best_key:
                best_key = key
                best = candidate
        _OPTIMIZED_STORAGE = best
    return dict(_OPTIMIZED_STORAGE)


def streaming_component_traffic(strip_rows: int | None = None) -> dict:
    storage = (optimize_strip_rows() if strip_rows is None
               else streaming_storage(strip_rows))
    baseline_phases = [
        {
            "phase": "horizontal_full",
            "read_planes": 2, "write_planes": 2, "total_planes": 4,
            "detail": "forward writes horizontal forward plane (1R1W), "
                      "backward re-reads it and writes final (1R1W)",
        },
        {
            "phase": "vertical_full",
            "read_planes": 3, "write_planes": 2, "total_planes": 5,
            "detail": "forward read/write (1R1W); backward re-reads forward "
                      "plane and old accumulator (2R) then writes final (1W)",
        },
    ]
    streaming_phases = [
        {
            "phase": "A1_horizontal_strip",
            "read_planes": 2, "write_planes": 2, "total_planes": 4,
            "detail": "per strip: src read + forward write + forward re-read "
                      "+ final write; sums to 4P across all strips",
        },
        {
            "phase": "A2_vertical_forward_checkpoint",
            "read_planes": 1, "write_planes": 0, "total_planes": 1,
            "detail": "reads horizontal strip, carries exact w1..w3 state, "
                      "writes checkpoints/bottom xn only; no full forward write",
        },
        {
            "phase": "B1_horizontal_recompute",
            "read_planes": 2, "write_planes": 2, "total_planes": 4,
            "detail": "recomputes horizontal strip from source for backward "
                      "phase; second horizontal pass",
        },
        {
            "phase": "B2_vertical_forward_recompute",
            "read_planes": 1, "write_planes": 1, "total_planes": 2,
            "detail": "restores top checkpoint, recomputes forward strip "
                      "in-place into strip buffer (second forward vertical)",
        },
        {
            "phase": "B3_vertical_backward_accumulate",
            "read_planes": 2, "write_planes": 1, "total_planes": 3,
            "detail": "reads forward strip + old accumulator, writes precise "
                      "old_acc + weight*v.x into old_acc in-place and carries "
                      "backward y1..y3 state",
        },
    ]
    baseline_total = sum(p["total_planes"] for p in baseline_phases)
    streaming_total = sum(p["total_planes"] for p in streaming_phases)
    return {
        "storage": storage,
        "baseline_intermediate_component": {
            "phases": baseline_phases,
            "read_planes": sum(p["read_planes"] for p in baseline_phases),
            "write_planes": sum(p["write_planes"] for p in baseline_phases),
            "logical_shader_total_planes": baseline_total,
            "full_plane_peak_extra": 2,
            "composition": "base5 + old accumulator + full forward/result plane",
        },
        "streaming_intermediate_component": {
            "phases": streaming_phases,
            "read_planes": sum(p["read_planes"] for p in streaming_phases),
            "write_planes": sum(p["write_planes"] for p in streaming_phases),
            "logical_shader_total_planes": streaming_total,
            "full_plane_peak_extra": 1,
            "result_aliases_old_accumulator": True,
            "full_forward_plane_eliminated": True,
            "node_peak_bytes": 6 * P_BYTES + storage["total_scratch_bytes"],
            "node_peak_mib": mib(6 * P_BYTES + storage["total_scratch_bytes"]),
            "state_traffic_bytes": storage[
                "state_checkpoint_and_seed_traffic_bytes"],
            "state_traffic_note": "sub-plane scalar state traffic, separate "
                                  "from 14P full-plane logical access",
        },
        "comparison": {
            "logical_plane_extra": streaming_total - baseline_total,
            "logical_plane_ratio": streaming_total / baseline_total,
            "extra_breakdown": {
                "extra_horizontal_pass_planes": 4,
                "extra_vertical_forward_planes": 1,
            },
            "dispatches_baseline": 2,
            "dispatches_streaming": storage["dispatches"],
            "extra_dispatches": storage["dispatches"] - 2,
            "dependency_barriers_min": storage["dependency_barriers_min"],
            "all_channels_active_full_frame": True,
        },
    }


_STATE_EXACT = {"bottom_forward_xn"}
_STATE_PREFIXES = ("checkpoint_top_", "backward_carry_to_strip_",
                   "backward_state_")


def _is_state_token(token: str) -> bool:
    return token in _STATE_EXACT or token.startswith(_STATE_PREFIXES)


def _state_token_bytes(token: str) -> int:
    return (BOTTOM_FORWARD_BYTES if token == "bottom_forward_xn"
            else STATE_BYTES_PER_BOUNDARY)


def _count_state_traffic(steps) -> dict:
    writes_bytes = 0
    uses_bytes = 0
    writes_occurrences = 0
    uses_occurrences = 0
    for step in steps:
        if type(step) is not dict:
            continue
        for token in step.get("writes", []):
            if _is_state_token(token):
                writes_bytes += _state_token_bytes(token)
                writes_occurrences += 1
        for token in step.get("uses", []):
            if _is_state_token(token):
                uses_bytes += _state_token_bytes(token)
                uses_occurrences += 1
    return {
        "state_writes_bytes": writes_bytes,
        "state_uses_bytes": uses_bytes,
        "state_writes_occurrences": writes_occurrences,
        "state_uses_occurrences": uses_occurrences,
        "state_traffic_bytes": writes_bytes + uses_bytes,
    }


def state_traffic_from_plan(plan: dict) -> dict:
    """Independently count state writes/uses from plan steps (no closed form)."""
    steps = plan.get("steps", []) if isinstance(plan, dict) else []
    counted = _count_state_traffic(steps)
    n = plan.get("storage", {}).get("strip_count") if isinstance(plan, dict) else None
    formula = (5 * (n - 1) * STATE_BYTES_PER_BOUNDARY
               + 2 * BOTTOM_FORWARD_BYTES) if type(n) is int else None
    return {
        **counted,
        "strip_count": n,
        "formula_bytes": formula,
        "matches_formula": (formula is not None
                            and counted["state_traffic_bytes"] == formula),
        "formula": "5*(N-1)*S + 2*R (A2 checkpoint write, next A2 read, B2 "
                   "read, B3 carry write+read, bottom seed write/read)",
    }


def validate_streaming_plan(plan: dict) -> dict:
    """Check strip coverage, tail rows, token naming and producer/consumer edges."""
    errors = []
    steps = plan.get("steps") if isinstance(plan, dict) else None
    storage = plan.get("storage", {}) if isinstance(plan, dict) else {}
    b = storage.get("strip_rows", plan.get("strip_rows") if isinstance(plan, dict) else None)
    n = storage.get("strip_count", plan.get("strip_count") if isinstance(plan, dict) else None)
    if not isinstance(steps, list):
        return {"ok": False, "errors": ["plan_steps_missing"],
                "strip_count": n, "strip_rows": b, "height": HEIGHT}
    if type(b) is not int or not 0 < b <= HEIGHT:
        errors.append(f"invalid_strip_rows: {b!r}")
    if type(n) is not int or n <= 0:
        errors.append(f"invalid_strip_count: {n!r}")
    if errors:
        return {"ok": False, "errors": errors, "strip_count": n,
                "strip_rows": b, "height": HEIGHT}
    expected_n = (HEIGHT + b - 1) // b
    if n != expected_n:
        errors.append(f"strip_count_mismatch: {n} != {expected_n}")
    expected_ranges = [
        (i * b, min((i + 1) * b, HEIGHT), min((i + 1) * b, HEIGHT) - i * b)
        for i in range(n)
    ]
    phases = ("A1_horizontal_strip", "A2_vertical_forward_checkpoint",
              "B1_horizontal_recompute", "B2_vertical_forward_recompute",
              "B3_vertical_backward_accumulate")
    expected_order = []
    for i in range(n):
        expected_order.append(("A1_horizontal_strip", i))
        expected_order.append(("A2_vertical_forward_checkpoint", i))
    for i in range(n - 1, -1, -1):
        expected_order.append(("B1_horizontal_recompute", i))
        expected_order.append(("B2_vertical_forward_recompute", i))
        expected_order.append(("B3_vertical_backward_accumulate", i))
    if len(steps) != len(expected_order):
        errors.append(f"step_count_mismatch: {len(steps)} != {len(expected_order)}")
    for index, step in enumerate(steps):
        if type(step) is not dict:
            errors.append(f"invalid_step: {index}")
            continue
        if step.get("step") != index:
            errors.append(f"step_index_mismatch: {index}")
        if index < len(expected_order):
            expected_pair = expected_order[index]
            if (step.get("phase"), step.get("strip")) != expected_pair:
                errors.append(
                    f"phase_order_mismatch: step {index} "
                    f"{(step.get('phase'), step.get('strip'))} != {expected_pair}")
        strip = step.get("strip")
        if type(strip) is not int or not 0 <= strip < n:
            errors.append(f"strip_index_out_of_range: step {index} strip {strip!r}")
        else:
            ey0, ey1, erows = expected_ranges[strip]
            if (step.get("y0"), step.get("y1"), step.get("rows")) != (
                    ey0, ey1, erows):
                errors.append(
                    f"strip_range_mismatch: step {index} strip {strip} "
                    f"got {(step.get('y0'), step.get('y1'), step.get('rows'))} "
                    f"expected {(ey0, ey1, erows)}")
        deps = step.get("depends_on")
        if type(deps) is not list:
            errors.append(f"invalid_depends_on: step {index}")
        else:
            if len(set(deps)) != len(deps):
                errors.append(f"duplicate_dependency: step {index}")
            for dep in deps:
                if type(dep) is not int or not 0 <= dep < index:
                    errors.append(
                        f"invalid_dependency_index: step {index} dep {dep!r}")
        if step.get("barrier_before") is not (index > 0):
            errors.append(f"barrier_flag_mismatch: step {index}")
    by_pair = {}
    for index, step in enumerate(steps):
        if type(step) is dict:
            by_pair[(step.get("phase"), step.get("strip"))] = index

    def step_index(phase, strip):
        return by_pair.get((phase, strip))

    for i in range(n):
        expected_deps = {
            ("A1_horizontal_strip", i):
                [] if i == 0 else [step_index(phases[1], i - 1)],
            ("A2_vertical_forward_checkpoint", i):
                [step_index(phases[0], i)]
                + ([step_index(phases[1], i - 1)] if i > 0 else []),
            ("B1_horizontal_recompute", i):
                ([step_index(phases[4], i + 1)] if i < n - 1
                 else [step_index(phases[1], n - 1)]),
            ("B2_vertical_forward_recompute", i):
                [step_index(phases[2], i)]
                + ([step_index(phases[1], i - 1)] if i > 0 else []),
            ("B3_vertical_backward_accumulate", i):
                [step_index(phases[3], i)]
                + ([step_index(phases[1], n - 1)] if i == n - 1
                   else [step_index(phases[4], i + 1)]),
        }
        for (phase, strip_i), deps in expected_deps.items():
            idx = step_index(phase, strip_i)
            if idx is None or type(steps[idx]) is not dict:
                errors.append(f"missing_step: {phase} strip {strip_i}")
                continue
            actual = steps[idx].get("depends_on")
            wanted = [d for d in deps if d is not None]
            if (type(actual) is not list or any(d is None for d in deps)
                    or set(actual) != set(wanted)
                    or len(actual) != len(wanted)):
                errors.append(
                    f"dependency_mismatch: step {idx} {phase} strip {strip_i} "
                    f"got {actual} expected {wanted}")

    producers = {}
    consumers = {}
    for index, step in enumerate(steps):
        if type(step) is not dict:
            continue
        for token in step.get("writes", []):
            if _is_state_token(token):
                if token in producers:
                    errors.append(
                        f"duplicate_state_producer: {token} steps "
                        f"{producers[token]} and {index}")
                producers.setdefault(token, []).append(index)
        for token in step.get("uses", []):
            if _is_state_token(token):
                consumers.setdefault(token, []).append(index)
    for token, users in consumers.items():
        if token not in producers:
            errors.append(
                f"state_token_without_producer: {token} used by {users}")
            continue
        producer = producers[token][0]
        producer_step = steps[producer] if producer < len(steps) else {}
        if token.startswith("checkpoint_top_"):
            target_strip = int(token.rsplit("_", 1)[-1])
            if (producer_step.get("phase") != "A2_vertical_forward_checkpoint"
                    or producer_step.get("strip") != target_strip - 1):
                errors.append(
                    f"state_token_producer_misalignment: {token} producer "
                    f"step {producer}")
        elif token.startswith("backward_carry_to_strip_"):
            target_strip = int(token.rsplit("_", 1)[-1])
            if (producer_step.get("phase") != "B3_vertical_backward_accumulate"
                    or producer_step.get("strip") != target_strip + 1):
                errors.append(
                    f"state_token_producer_misalignment: {token} producer "
                    f"step {producer}")
        elif token == "bottom_forward_xn":
            if (producer_step.get("phase") != "A2_vertical_forward_checkpoint"
                    or producer_step.get("strip") != n - 1):
                errors.append(
                    f"state_token_producer_misalignment: {token} producer "
                    f"step {producer}")
        for user in users:
            step = steps[user]
            if producer not in step.get("depends_on", []):
                errors.append(
                    f"missing_producer_dependency: {token} producer "
                    f"{producer} consumer {user}")
            if token.startswith("checkpoint_top_"):
                target_strip = int(token.rsplit("_", 1)[-1])
                if (step.get("phase") not in ("A2_vertical_forward_checkpoint",
                                             "B2_vertical_forward_recompute")
                        or step.get("strip") != target_strip):
                    errors.append(
                        f"state_token_strip_misalignment: {token} consumer "
                        f"step {user}")
            elif token.startswith("backward_carry_to_strip_"):
                target_strip = int(token.rsplit("_", 1)[-1])
                if (step.get("phase") != "B3_vertical_backward_accumulate"
                        or step.get("strip") != target_strip):
                    errors.append(
                        f"state_token_strip_misalignment: {token} consumer "
                        f"step {user}")
            elif token == "bottom_forward_xn":
                if (step.get("phase") != "B3_vertical_backward_accumulate"
                        or step.get("strip") != n - 1):
                    errors.append(
                        f"state_token_strip_misalignment: {token} consumer "
                        f"step {user}")
    for token, producer_steps in producers.items():
        if token not in consumers:
            errors.append(
                f"state_token_without_consumer: {token} produced by "
                f"{producer_steps}")

    for index, step in enumerate(steps):
        if type(step) is not dict:
            continue
        phase, strip = step.get("phase"), step.get("strip")
        if phase in ("A2_vertical_forward_checkpoint",
                     "B2_vertical_forward_recompute") and type(strip) is int:
            expected_read = ("top_seed_x0" if strip == 0
                             else f"checkpoint_top_{strip}")
            if step.get("forward_state_read") != expected_read:
                errors.append(
                    f"forward_state_read_mismatch: step {index} "
                    f"{step.get('forward_state_read')!r} != {expected_read!r}")
            if expected_read not in step.get("uses", []):
                errors.append(
                    f"forward_state_not_in_uses: step {index} {expected_read}")
        if phase == "A2_vertical_forward_checkpoint" and type(strip) is int:
            expected_write = ("checkpoint_top_{}".format(strip + 1)
                              if strip < n - 1 else "bottom_forward_xn")
            if expected_write not in step.get("writes", []):
                errors.append(
                    f"forward_state_write_mismatch: step {index} "
                    f"missing {expected_write}")
        if phase == "B3_vertical_backward_accumulate" and type(strip) is int:
            expected_read = ("bottom_forward_xn" if strip == n - 1
                             else f"backward_carry_to_strip_{strip}")
            if step.get("backward_state_read") != expected_read:
                errors.append(
                    f"backward_state_read_mismatch: step {index} "
                    f"{step.get('backward_state_read')!r} != {expected_read!r}")
            if expected_read not in step.get("uses", []):
                errors.append(
                    f"backward_state_not_in_uses: step {index} {expected_read}")
            expected_write = (f"backward_carry_to_strip_{strip - 1}"
                              if strip > 0 else None)
            if expected_write and expected_write not in step.get("writes", []):
                errors.append(
                    f"backward_carry_write_mismatch: step {index} "
                    f"missing {expected_write}")
            if (strip == 0 and any(
                    str(t).startswith("backward_carry_to_strip_")
                    for t in step.get("writes", []))):
                errors.append(
                    f"unexpected_backward_carry_write: step {index}")
            if ("old_acc_result_inplace" not in step.get("writes", [])
                    or step.get("output_aliases_old_acc") is not True):
                errors.append(f"old_acc_write_mismatch: step {index}")

    def same_list(actual, expected) -> bool:
        return (type(actual) is list and len(actual) == len(expected)
                and len(actual) == len(set(actual))
                and set(actual) == set(expected))

    backward_slot = storage.get("backward_carry_physical_slot")
    backward_slot_name = (
        backward_slot.get("name") if isinstance(backward_slot, dict)
        else "backward_carry_slot")
    for index, step in enumerate(steps):
        if type(step) is not dict:
            continue
        phase, strip = step.get("phase"), step.get("strip")
        if type(strip) is not int:
            continue
        expected_uses = None
        expected_writes = None
        if phase == "A1_horizontal_strip":
            expected_uses = ["src", "strip_buffer"]
            expected_writes = ["strip_H"]
        elif phase == "A2_vertical_forward_checkpoint":
            fwd_read = ("top_seed_x0" if strip == 0
                        else f"checkpoint_top_{strip}")
            fwd_write = (f"checkpoint_top_{strip + 1}" if strip < n - 1
                         else "bottom_forward_xn")
            expected_uses = ["strip_H", fwd_read]
            expected_writes = [fwd_write]
            if step.get("writes_full_forward_plane") is not False:
                errors.append(
                    f"forward_plane_flag_mismatch: step {index} "
                    f"writes_full_forward_plane={step.get('writes_full_forward_plane')!r}")
            expected_prod = (None if strip == 0
                             else step_index(phases[1], strip - 1))
            if step.get("forward_state_producer_step") != expected_prod:
                errors.append(
                    f"producer_step_mismatch: step {index} forward "
                    f"{step.get('forward_state_producer_step')!r} != {expected_prod!r}")
            source = step.get("forward_state_source")
            if type(source) is not str or fwd_read not in source:
                errors.append(
                    f"forward_state_source_mismatch: step {index} {source!r}")
        elif phase == "B1_horizontal_recompute":
            expected_uses = ["src", "strip_buffer"]
            expected_writes = ["strip_H"]
            if step.get("pass_number") != 2:
                errors.append(
                    f"phase_flag_mismatch: step {index} B1 pass_number")
        elif phase == "B2_vertical_forward_recompute":
            fwd_read = ("top_seed_x0" if strip == 0
                        else f"checkpoint_top_{strip}")
            expected_uses = ["strip_H", fwd_read]
            expected_writes = ["strip_F"]
            if step.get("in_place_on_strip_buffer") is not True:
                errors.append(
                    f"phase_flag_mismatch: step {index} B2 "
                    f"in_place_on_strip_buffer")
            expected_prod = (None if strip == 0
                             else step_index(phases[1], strip - 1))
            if step.get("forward_state_producer_step") != expected_prod:
                errors.append(
                    f"producer_step_mismatch: step {index} forward "
                    f"{step.get('forward_state_producer_step')!r} != {expected_prod!r}")
            source = step.get("forward_state_source")
            if type(source) is not str or fwd_read not in source:
                errors.append(
                    f"forward_state_source_mismatch: step {index} {source!r}")
        elif phase == "B3_vertical_backward_accumulate":
            back_read = ("bottom_forward_xn" if strip == n - 1
                         else f"backward_carry_to_strip_{strip}")
            back_write = (f"backward_carry_to_strip_{strip - 1}"
                          if strip > 0 else None)
            expected_uses = ["strip_F", "old_acc", back_read]
            expected_writes = (["old_acc_result_inplace"]
                               + ([back_write] if back_write else []))
            if step.get("accumulates_precise") is not True:
                errors.append(
                    f"precise_flag_mismatch: step {index} accumulates_precise")
            if step.get("output_aliases_old_acc") is not True:
                errors.append(
                    f"alias_flag_mismatch: step {index} output_aliases_old_acc")
            if step.get("old_acc_read") != "old_acc":
                errors.append(
                    f"alias_flag_mismatch: step {index} old_acc_read")
            if step.get("backward_carry_physical_slot") != backward_slot_name:
                errors.append(
                    f"physical_slot_mismatch: step {index} "
                    f"{step.get('backward_carry_physical_slot')!r} != "
                    f"{backward_slot_name!r}")
            expected_prod = (
                step_index(phases[1], n - 1) if strip == n - 1
                else step_index(phases[4], strip + 1))
            if step.get("backward_state_producer_step") != expected_prod:
                errors.append(
                    f"producer_step_mismatch: step {index} backward "
                    f"{step.get('backward_state_producer_step')!r} != {expected_prod!r}")
            if step.get("backward_state_write_token") != back_write:
                errors.append(
                    f"phase_io_mismatch: step {index} backward write token "
                    f"{step.get('backward_state_write_token')!r} != {back_write!r}")
            expected_seed = ("bottom_forward_xn" if strip == n - 1
                             else "carried_y1_y2_y3")
            if step.get("backward_seed") != expected_seed:
                errors.append(
                    f"phase_io_mismatch: step {index} backward_seed "
                    f"{step.get('backward_seed')!r} != {expected_seed!r}")
        if expected_uses is not None and not same_list(
                step.get("uses"), expected_uses):
            errors.append(
                f"phase_io_mismatch: step {index} {phase} uses "
                f"{step.get('uses')!r} != {expected_uses!r}")
        if expected_writes is not None and not same_list(
                step.get("writes"), expected_writes):
            errors.append(
                f"phase_io_mismatch: step {index} {phase} writes "
                f"{step.get('writes')!r} != {expected_writes!r}")

    expected_strip_buffer = b * ROW_BYTES
    expected_state_buffer = n * STATE_BYTES_PER_BOUNDARY
    expected_scratch = (expected_strip_buffer + expected_state_buffer
                        + BOTTOM_FORWARD_BYTES)
    expected_state_traffic = (5 * (n - 1) * STATE_BYTES_PER_BOUNDARY
                              + 2 * BOTTOM_FORWARD_BYTES)
    expected_storage = {
        "strip_rows": b,
        "strip_count": n,
        "strip_buffer_bytes": expected_strip_buffer,
        "strip_buffer_mib": mib(expected_strip_buffer),
        "forward_checkpoint_count": n - 1,
        "backward_state_buffers": 1,
        "state_buffer_bytes": expected_state_buffer,
        "bottom_forward_bytes": BOTTOM_FORWARD_BYTES,
        "total_scratch_bytes": expected_scratch,
        "total_scratch_mib": mib(expected_scratch),
        "scratch_fraction_of_p": expected_scratch / P_BYTES,
        "state_checkpoint_and_seed_traffic_bytes": expected_state_traffic,
        "state_traffic_mib": mib(expected_state_traffic),
        "dispatches": 5 * n,
        "baseline_dispatches_per_intermediate_component": 2,
        "dependency_barriers_min": 5 * n - 1,
        "single_strip_buffer_serializes": True,
    }
    for key, expected_value in expected_storage.items():
        if storage.get(key) != expected_value:
            errors.append(
                f"capacity_metadata_mismatch: storage.{key} "
                f"{storage.get(key)!r} != {expected_value!r}")
    fcs = storage.get("forward_checkpoint_storage")
    if not (isinstance(fcs, dict)
            and fcs.get("count") == n - 1
            and fcs.get("bytes_each") == STATE_BYTES_PER_BOUNDARY
            and fcs.get("distinct_per_strip_top") is True):
        errors.append("capacity_metadata_mismatch: forward_checkpoint_storage")
    if not (isinstance(backward_slot, dict)
            and backward_slot.get("name") == "backward_carry_slot"
            and backward_slot.get("count") == 1
            and backward_slot.get("bytes") == STATE_BYTES_PER_BOUNDARY
            and backward_slot.get("reused_sequentially_bottom_up") is True):
        errors.append(
            "capacity_metadata_mismatch: backward_carry_physical_slot")
    pss = plan.get("physical_state_slots")
    if not (isinstance(pss, dict)
            and pss.get("forward_checkpoints") == fcs
            and pss.get("backward_carry") == backward_slot):
        errors.append("capacity_metadata_mismatch: physical_state_slots")
    for key, expected_value in (
            ("strip_rows", b), ("strip_count", n),
            ("dependency_barriers_min", 5 * n - 1),
            ("step_count", len(steps))):
        if plan.get(key) != expected_value:
            errors.append(
                f"capacity_metadata_mismatch: plan.{key} "
                f"{plan.get(key)!r} != {expected_value!r}")
    counted_state = _count_state_traffic(steps)
    if counted_state["state_traffic_bytes"] != expected_state_traffic:
        errors.append(
            f"state_traffic_mismatch: steps "
            f"{counted_state['state_traffic_bytes']} != "
            f"{expected_state_traffic}")

    a1_steps = [step for step in steps
                if isinstance(step, dict)
                and step.get("phase") == "A1_horizontal_strip"]
    a1_sorted = sorted(a1_steps, key=lambda s: s.get("strip", -1))
    covered = 0
    contiguous = True
    cursor = 0
    for step in a1_sorted:
        y0, y1, rows = step.get("y0"), step.get("y1"), step.get("rows")
        if not all(type(v) is int for v in (y0, y1, rows)):
            contiguous = False
            continue
        if y0 != cursor or y1 <= y0 or rows != y1 - y0:
            contiguous = False
        covered += rows
        cursor = y1
    contiguous = contiguous and cursor == HEIGHT and covered == HEIGHT
    if not contiguous or len(a1_sorted) != n:
        errors.append(
            f"row_coverage_gap_or_overlap: covered={covered} "
            f"cursor={cursor} strips={len(a1_sorted)}")
    tail_expected = HEIGHT - (n - 1) * b
    tail = {
        "strip": n - 1,
        "y0": (n - 1) * b,
        "y1": HEIGHT,
        "rows": tail_expected,
        "expected_rows": tail_expected,
    }
    tail_ok = 0 < tail_expected <= b
    if not tail_ok:
        errors.append(f"tail_rows_mismatch: {tail_expected}")
    cross_edges = []
    for token, producer_steps in sorted(producers.items()):
        for user in consumers.get(token, []):
            cross_edges.append({
                "token": token,
                "producer_step": producer_steps[0],
                "consumer_step": user,
                "producer_strip": steps[producer_steps[0]].get("strip"),
                "consumer_strip": steps[user].get("strip"),
            })
    return {
        "ok": not errors,
        "errors": errors,
        "strip_count": n,
        "strip_rows": b,
        "height": HEIGHT,
        "step_count": len(steps),
        "row_coverage": {
            "contiguous": contiguous,
            "covered_rows": covered,
            "total_rows": HEIGHT,
            "cursor_end": cursor,
        },
        "tail": tail,
        "tail_ok": tail_ok,
        "state_producers": {k: v[0] for k, v in sorted(producers.items())},
        "state_consumers": {k: sorted(v) for k, v in sorted(consumers.items())},
        "state_traffic_bytes": counted_state["state_traffic_bytes"],
        "state_traffic_expected_bytes": expected_state_traffic,
        "state_traffic_from_steps": counted_state,
        "state_traffic_ok": (
            counted_state["state_traffic_bytes"] == expected_state_traffic),
        "phase_io_ok": not any(
            err.startswith(("phase_io_", "phase_flag_",
                            "forward_plane_flag", "precise_flag",
                            "alias_flag", "forward_state_source"))
            for err in errors),
        "producer_step_ok": not any(
            err.startswith("producer_step_") for err in errors),
        "physical_slot_ok": not any(
            err.startswith("physical_slot_") for err in errors),
        "capacity_metadata_ok": not any(
            err.startswith("capacity_metadata_") for err in errors),
        "backward_carry_slot": {
            "name": "backward_carry_slot",
            "count": 1,
            "bytes": STATE_BYTES_PER_BOUNDARY,
            "tokens_are_versions_of_same_slot": True,
        },
        "cross_strip_edges": cross_edges,
        "producer_consumer_ok": not any(
            err.startswith(("state_token_", "missing_producer_dependency",
                            "forward_state_", "backward_", "old_acc_write"))
            for err in errors),
        "dependency_ok": not any(
            err.startswith(("dependency_", "invalid_dependency",
                            "missing_producer_dependency",
                            "duplicate_dependency"))
            for err in errors),
    }


def streaming_plan(strip_rows: int | None = None) -> dict:
    """Ordered executable strip/phase plan with explicit dependencies."""
    storage = (optimize_strip_rows() if strip_rows is None
               else streaming_storage(strip_rows))
    n = storage["strip_count"]
    b = storage["strip_rows"]
    steps = []

    def add(phase, strip, y0, y1, depends, uses, writes, **extra):
        index = len(steps)
        step = {
            "step": index,
            "phase": phase,
            "strip": strip,
            "y0": y0,
            "y1": y1,
            "rows": y1 - y0,
            "depends_on": list(depends),
            "uses": list(uses),
            "writes": list(writes),
            "barrier_before": index > 0,
        }
        step.update(extra)
        steps.append(step)
        return index

    a1 = []
    a2 = []
    for i in range(n):
        y0 = i * b
        y1 = min(y0 + b, HEIGHT)
        a1_i = add("A1_horizontal_strip", i, y0, y1,
                   [a2[i - 1]] if i > 0 else [],
                   ["src", "strip_buffer"], ["strip_H"])
        a1.append(a1_i)
        dep = [a1_i] + ([a2[i - 1]] if i > 0 else [])
        writes = [f"checkpoint_top_{i + 1}"] if i < n - 1 else ["bottom_forward_xn"]
        state_read = "top_seed_x0" if i == 0 else f"checkpoint_top_{i}"
        a2_i = add("A2_vertical_forward_checkpoint", i, y0, y1, dep,
                   ["strip_H", state_read], writes,
                   forward_state_read=state_read,
                   forward_state_source=(
                       "top_seed_x0 global first row x0 replicated into "
                       "w1=w2=w3" if i == 0
                       else f"previous strip A2 checkpoint {state_read} at "
                            f"top of strip {i}"),
                   forward_state_producer_step=(a2[i - 1] if i > 0 else None),
                   writes_full_forward_plane=False)
        a2.append(a2_i)
    b1 = {}
    b2 = {}
    b3 = {}
    for i in range(n - 1, -1, -1):
        y0 = i * b
        y1 = min(y0 + b, HEIGHT)
        prev = []
        if b3:
            prev.append(b3[i + 1])
        else:
            prev.append(a2[-1])  # Phase A checkpoint/bottom seed complete
        b1_i = add("B1_horizontal_recompute", i, y0, y1, prev,
                   ["src", "strip_buffer"], ["strip_H"],
                   pass_number=2)
        b1[i] = b1_i
        state_read = "top_seed_x0" if i == 0 else f"checkpoint_top_{i}"
        state_dep = [] if i == 0 else [a2[i - 1]]
        b2_i = add("B2_vertical_forward_recompute", i, y0, y1,
                   [b1_i] + state_dep,
                   ["strip_H", state_read], ["strip_F"],
                   forward_state_read=state_read,
                   forward_state_source=(
                       "top_seed_x0 global first row x0 replicated into "
                       "w1=w2=w3" if i == 0
                       else f"previous strip A2 checkpoint {state_read} at "
                            f"top of strip {i}"),
                   forward_state_producer_step=(a2[i - 1] if i > 0 else None),
                   in_place_on_strip_buffer=True)
        b2[i] = b2_i
        if i == n - 1:
            back_read = "bottom_forward_xn"
            back_dep = a2[-1]
        else:
            back_read = f"backward_carry_to_strip_{i}"
            back_dep = b3[i + 1]
        b3_writes = ["old_acc_result_inplace"]
        back_write = f"backward_carry_to_strip_{i - 1}" if i > 0 else None
        if back_write:
            b3_writes.append(back_write)
        b3_i = add("B3_vertical_backward_accumulate", i, y0, y1,
                   [b2_i, back_dep], ["strip_F", "old_acc", back_read],
                   b3_writes,
                   accumulates_precise=True,
                   backward_seed=("bottom_forward_xn" if i == n - 1
                                  else "carried_y1_y2_y3"),
                   backward_state_read=back_read,
                   backward_state_write=back_write,
                   backward_state_producer_step=back_dep,
                   backward_carry_physical_slot="backward_carry_slot",
                   backward_state_write_token=back_write,
                   old_acc_read="old_acc",
                   output_aliases_old_acc=True)
        b3[i] = b3_i
    plan = {
        "storage": storage,
        "steps": steps,
        "step_count": len(steps),
        "strip_rows": b,
        "strip_count": n,
        "phase_sequence": ["A1_horizontal_strip",
                           "A2_vertical_forward_checkpoint",
                           "B1_horizontal_recompute",
                           "B2_vertical_forward_recompute",
                           "B3_vertical_backward_accumulate"],
        "phase_order": "A strips top-down 0..N-1; B strips bottom-up N-1..0",
        "dependency_barriers_min": storage["dependency_barriers_min"],
        "physical_state_slots": {
            "forward_checkpoints": storage["forward_checkpoint_storage"],
            "backward_carry": storage["backward_carry_physical_slot"],
        },
        "cross_group_note": "horizontal workgroups are row-local; vertical "
                            "workgroups are column-local; strip phases are "
                            "dependent and sequentially ordered via barriers; "
                            "single strip buffer reuse forbids overlap",
    }
    plan["validation"] = validate_streaming_plan(plan)
    return plan


def endpoint_state_model() -> dict:
    return {
        "forward_state": "w1,w2,w3 are exact vec2 (hi,lo) pairs: 6 float32 = "
                         "24 bytes per column/channel; %d lines -> %d bytes "
                         "per boundary; A2/B2 strip0 read top_seed_x0, strip "
                         "i>0 read checkpoint_top_i produced by A2 strip i-1"
                         % (LINE_CHANNELS, STATE_BYTES_PER_BOUNDARY),
        "top_seed": "x0 replicated into w1=w2=w3 only at global first row; "
                    "each later strip restores its exact checkpoint state, "
                    "never re-seeds from local x0",
        "bottom_forward": "Phase A last strip captures last-row forward xn "
                          "per column/channel into %d-byte bottom_forward "
                          "buffer; backward initializes y1=y2=y3=vec2(xn,0)"
                          % BOTTOM_FORWARD_BYTES,
        "backward_carry": "y1..y3 carried bottom-up across strips in one "
                          "physical backward_carry_slot (producer B3 strip "
                          "j+1 writes backward_carry_to_strip_j; consumer B3 "
                          "strip j reads the same token); no backward re-seed "
                          "at strip boundaries",
        "horizontal_per_row": "horizontal forward/backward x0/xn seeds per "
                              "row are preserved in each strip pass; 16px "
                              "chunks carry recurrence states internally",
        "partial_last_strip": "last strip processes only the remaining rows; "
                              "state checkpoints and bottom xn use valid rows "
                              "only (no out-of-range reads)",
        "state_restore_exactness": "restore exact vec2 bits; no compression, "
                                   "re-rounding or format change",
        "old_accumulator": "backward strip reads old_acc once per pixel and "
                           "overwrites the same address with precise "
                           "old_acc + weight*v.x; forward values live in the "
                           "strip buffer, never old_acc, so no forward write "
                           "clobbers old_acc",
        "state_traffic": "5*(N-1)*state + 2*bottom_forward bytes per "
                         "intermediate component (A2 checkpoint write, next "
                         "A2 read, B2 read, B3 carry write+read, bottom seed "
                         "write/read); not part of full-plane 14P",
    }


def layout_dependency_model(strip_rows: int | None = None) -> dict:
    storage = (optimize_strip_rows() if strip_rows is None
               else streaming_storage(strip_rows))
    scratch = storage["total_scratch_bytes"]
    if scratch > P_BYTES:
        pool_fit = (
            "scratch request (~%.3f MiB) exceeds P (~%.3f MiB); strip_rows "
            "too large (scratch veto): a full-P block is smaller than the "
            "request and cannot satisfy block>=request; intermediate peak "
            "6P+scratch >7P, so stage <7P is not achieved"
            % (storage["total_scratch_mib"], P_MIB))
    elif P_BYTES - scratch > max(scratch, 64 * MIB):
        if scratch < 64 * MIB:
            pool_fit = (
                "scratch request (~%.3f MiB) is below 64MiB floor and a full "
                "P block differs by %.3f MiB, far more than max(scratch,64MiB); "
                "pool cannot reuse a full-P block for scratch, so scratch is a "
                "separate small allocation; six full-P blocks remain and "
                "6P+scratch <7P holds only conditionally when scratch<P and "
                "the other joint transforms hold"
                % (storage["total_scratch_mib"],
                   mib(P_BYTES - scratch)))
        else:
            pool_fit = (
                "scratch request (~%.3f MiB) is >=64MiB and a full P block "
                "differs by %.3f MiB > max(scratch,64MiB); pool cannot reuse "
                "a full-P block; 6P+scratch <7P holds only while scratch<P"
                % (storage["total_scratch_mib"],
                   mib(P_BYTES - scratch)))
    else:
        pool_fit = (
            "scratch request (~%.3f MiB) is large enough that a full P block "
            "could satisfy the 64MiB fit rule (P-scratch=%.3f MiB <= "
            "max(scratch,64MiB)); the pool could take a full-P block, so "
            "capacity may round toward 7P and stage <7P is not guaranteed; "
            "check allocator/block bytes"
            % (storage["total_scratch_mib"],
               mib(P_BYTES - scratch)))
    return {
        "storage_layout": "interleaved (packed) RGB float32 single buffer, "
                          "not planar; index = y*width*3 + x*3 + c; "
                          "row_bytes = %d" % ROW_BYTES,
        "strip_buffer": "strip_rows rows with the same row stride; final strip "
                        "is partial; capacity %d bytes (~%.3f MiB)"
                        % (storage["strip_buffer_bytes"],
                           storage["strip_buffer_mib"]),
        "state_layout": "per column/channel vec2 arrays for w1,w2,w3 and "
                        "y1,y2,y3; state boundary %d bytes; checkpoints %d; "
                        "bottom seed %d bytes" % (
                            STATE_BYTES_PER_BOUNDARY,
                            storage["forward_checkpoint_count"],
                            storage["bottom_forward_bytes"]),
        "cross_group_dependencies": {
            "horizontal": "row-local: row workgroups independent within a "
                          "strip; 16px chunks and shared tile carry state "
                          "per row",
            "vertical": "column-local: each column/channel independent; "
                        "forward state and "
                        "backward state cross strip boundaries, so strips are "
                        "sequential top-down (checkpoint) and bottom-up "
                        "(recompute/write)",
            "horizontal_to_vertical": "vertical strip phase needs completed "
                                      "horizontal strip; separate dispatch/"
                                      "barrier (cannot fuse in one standard "
                                      "dispatch without grid-wide sync)",
            "cross_column": "none, but schema/state buffers must be globally "
                            "indexed by column/channel",
        },
        "sync": {
            "existing_per_component_node_barrier": "unchanged; not removed",
            "new_strip_barriers": "at least one dependency barrier before each "
                                  "dependent strip phase; single strip buffer "
                                  "serializes %d steps with >=%d barriers per "
                                  "intermediate component" % (
                                      storage["dispatches"],
                                      storage["dependency_barriers_min"]),
            "batched_vs_sync": "batched node_barrier only checks budget; sync "
                               "dispatch finish_batch clears queued; neither "
                               "removes strip/access barriers",
            "scratch_lifetime": "scratch and state buffers are non-persistent "
                                "allocations; when refs==0 and queued they may "
                                "be re-borrowed in program order in default "
                                "async batch (V2062 !queued || "
                                "!sync_dispatch_) with same-queue tracking and "
                                "barriers; sync dispatch finish_batch clears "
                                "queued; reuse out of order or before required "
                                "barrier/access completion is forbidden; "
                                "old_acc in-place write must finish before "
                                "next component",
        },
        "required_kernel_changes": [
            "horizontal strip pass with y-offset/height (existing tiled "
            "kernel structure can be instantiated per strip)",
            "new vertical forward checkpoint kernel: reads horizontal strip, "
            "updates exact vec2 state, writes checkpoint/bottom xn without a "
            "full forward-plane write",
            "new vertical forward recompute kernel: restores checkpoint and "
            "writes forward strip in-place on strip buffer",
            "new vertical backward accumulate kernel: forward input and "
            "old_acc are separate; reads old_acc and writes result back to "
            "old_acc in-place, carries exact y state, preserves precise add",
        ],
        "current_executor": "not implemented: film_couplers is carried/swept "
                            "for IIR in the current band executor; strip_rows "
                            "alone does not create checkpointed strip phases",
        "pool_fit": pool_fit,
    }


def rounding_barrier_model() -> dict:
    return {
        "axis_order": "horizontal forward/backward first, vertical forward/"
                      "backward second; no axis swap",
        "precision": "double-float hi/lo recurrence and precise two_sum/"
                     "two_prod/split-product fallback; same FMA specialization "
                     "and FP32 intermediate planes/weights",
        "checkpoint_arithmetic": "forward checkpoint kernel and recompute "
                                 "kernel perform the identical recurrence op "
                                 "sequence; state restored exact (no rounding); "
                                 "bit parity requires same compiler/FMA mode",
        "accumulation": "vertical backward strip computes precise "
                        "old_acc + weight*v.x and writes old_acc; no "
                        "reassociation, no forward-sweep accumulation, no "
                        "moving weight into recurrence",
        "zero_free_first": "first component still must preserve exact "
                           "0.0f + weight*v.x signed-zero/rounding semantics",
        "old_acc_alias": "result may alias old_acc only because forward plane "
                         "is strip memory and backward reads each old_acc "
                         "value before overwriting it; forward plane must "
                         "never alias old_acc",
        "barriers": "existing per-component node_barrier and pipeline barriers "
                    "stay; strip phases add barriers and queued lifetime "
                    "checks; batched node_barrier not a wait; sync finish "
                    "clears queued; refs==0 && queued can be re-borrowed in "
                    "program order in default async batch (V2062), never out "
                    "of order",
        "tiling_endpoint": "strip boundaries carry exact states; no reset to "
                           "local x0/xn; global endpoints x0/xn only",
        "vetoes": [
            "recompute/checkpoint changes operation order or state precision",
            "old_acc overwritten before read or forward plane aliases old_acc",
            "strip boundary state reset or missing global endpoint seed",
            "axis reorder/fusion, reassociation or barrier removal",
            "zero-free plain multiply differing in signed-zero/rounding",
        ],
    }


def joint_peak_model(strip_rows: int | None = None) -> dict:
    storage = (optimize_strip_rows() if strip_rows is None
               else streaming_storage(strip_rows))
    scratch = storage["total_scratch_bytes"]
    baseline = {node: 7 * P_BYTES for node in FIVE_CO_HIGH}
    streaming_only = {
        "apply_corr1": 7 * P_BYTES,
        "mix_same_1": 7 * P_BYTES,
        "mix_inter_1": max(7 * P_BYTES, 6 * P_BYTES + scratch),
        "mix_same_2": 7 * P_BYTES,
        "mix_inter_2": max(7 * P_BYTES, 6 * P_BYTES + scratch),
    }
    minimal = {
        "apply_corr1": 6 * P_BYTES,
        "mix_same_1": 6 * P_BYTES,
        "mix_inter_1": max(6 * P_BYTES, 6 * P_BYTES + scratch),
        "mix_same_2": 6 * P_BYTES,
        "mix_inter_2": max(6 * P_BYTES, 6 * P_BYTES + scratch),
    }
    early_cmy = {
        "apply_corr1": 6 * P_BYTES,
        "mix_same_1": 6 * P_BYTES,
        "mix_inter_1": max(6 * P_BYTES, 6 * P_BYTES + scratch),
        "mix_same_2": 5 * P_BYTES,
        "mix_inter_2": max(5 * P_BYTES, 5 * P_BYTES + scratch),
    }

    def summarize(name, nodes):
        stage = max(nodes.values())
        drop = 7 * P_BYTES - stage
        co_high = [node for node in FIVE_CO_HIGH if nodes[node] == stage]
        return {
            "name": name,
            "node_peak_bytes": nodes,
            "node_peak_mib": {k: mib(v) for k, v in nodes.items()},
            "stage_peak_bytes": stage,
            "stage_peak_mib": mib(stage),
            "stage_drop_bytes": drop,
            "stage_drop_mib": mib(drop),
            "co_high_remaining": co_high,
            "remaining_7p_nodes": [node for node in FIVE_CO_HIGH
                                   if nodes[node] >= 7 * P_BYTES],
            "other_7p_avoided": all(nodes[node] < 7 * P_BYTES
                                    for node in FIVE_CO_HIGH
                                    if node != "mix_inter_1"),
            "stage_improves_below_7p": stage < 7 * P_BYTES,
        }

    baseline_summary = summarize("baseline", baseline)
    streaming_summary = summarize("streaming_only_no_other_moves", streaming_only)
    minimal_summary = summarize("minimal_joint_strip_and_7p_moves", minimal)
    early_summary = summarize("optional_early_cmy_joint", early_cmy)
    baseline_summary["note"] = "all five nodes at 7P baseline"
    if scratch < P_BYTES:
        streaming_summary["note"] = (
            "intermediate steps use 6P+scratch (<7P), but first/last inter "
            "components and other co-high nodes stay 7P; stage remains 7P")
        minimal_summary["note"] = (
            "raw_tot0 early release (apply_corr1 6P), zero-free single "
            "scripts (mix_same_1/2 6P), zero-free first + last-input in-place "
            "for inter (6P at first/last), and checkpoint/recompute middle "
            "steps (max(6P,6P+scratch)); scratch < P so all five nodes <7P; "
            "stage is 6P+scratch <7P")
        early_summary["note"] = (
            "optional early cmy release lowers round-2 local nodes to "
            "5P(+scratch) but stage peak stays 6P+scratch (<7P); local gains "
            "are not additive")
    else:
        streaming_summary["note"] = (
            "streaming inter node peak is max(7P,6P+scratch)=6P+scratch >=7P "
            "and first/last/other nodes stay 7P; scratch >= P veto: stage "
            "does not improve (or exceeds 7P)")
        minimal_summary["note"] = (
            "raw_tot0 early release / zero-free / last-input in-place / "
            "checkpoint-recompute middle steps; scratch >= P veto: streaming "
            "middle nodes peak max(6P,6P+scratch) >=7P, so stage does not "
            "improve; all-five-below-7P claim is conditional on scratch < P")
        early_summary["note"] = (
            "optional early cmy lowers round-2 local nodes, but round-1 "
            "mix_inter_1 streaming peak max(6P,6P+scratch)=6P+scratch >=7P "
            "and scratch >= P veto keeps stage >=7P; stage <7P is conditional "
            "on scratch<P")
    local_diffs = {
        node: {
            "baseline_bytes": baseline[node],
            "minimal_joint_bytes": minimal[node],
            "difference_bytes": baseline[node] - minimal[node],
            "difference_mib": mib(baseline[node] - minimal[node]),
        }
        for node in FIVE_CO_HIGH
    }
    local_diffs["note"] = ("per-node differences are non-simultaneous and not "
                           "summed; stage difference is listed separately")
    persistent = P_BYTES + Q_BYTES + M_BYTES
    candidate_stage = minimal_summary["stage_peak_bytes"]
    candidate_dir_overlap = candidate_stage + persistent
    candidate_raw_overlap = candidate_dir_overlap + BAYER_BYTES
    return {
        "storage": storage,
        "baseline": baseline_summary,
        "streaming_only": streaming_summary,
        "minimal_joint": minimal_summary,
        "optional_early_cmy": early_summary,
        "local_node_differences": local_diffs,
        "local_differences_non_simultaneous": True,
        "budget": {
            "baseline_stage_peak_bytes": 7 * P_BYTES,
            "minimal_candidate_stage_peak_bytes": candidate_stage,
            "stage_peak_difference_bytes": 7 * P_BYTES - candidate_stage,
            "stage_peak_difference_mib": mib(7 * P_BYTES - candidate_stage),
            "persistent_retained_bytes": persistent,
            "baseline_dir_overlap_bytes": 8 * P_BYTES + Q_BYTES + M_BYTES,
            "candidate_dir_overlap_bytes": candidate_dir_overlap,
            "candidate_dir_overlap_mib": mib(candidate_dir_overlap),
            "baseline_raw_overlap_bytes": 8 * P_BYTES + Q_BYTES + M_BYTES + BAYER_BYTES,
            "candidate_raw_overlap_bytes": candidate_raw_overlap,
            "candidate_raw_overlap_mib": mib(candidate_raw_overlap),
            "admission_floor_mib": ADMISSION_FLOOR_MIB,
            "admission_unchanged": True,
            "target_unadmitted": True,
            "local_gains_must_not_be_added": True,
            "pool_caveat": "model counts 6 full-P blocks + scratch small "
                           "allocations; an already-retained 7P pool block or "
                           "VMA heap high-water from earlier frames can keep "
                           "device capacity higher; proxy requested/live model "
                           "only",
            "note": "local node gains are not subtracted from the floor; "
                    "candidate stage drop is conditional on all joint "
                    "transforms and exactness; no device measurement or "
                    "admission/product change",
        },
        "cost_traffic": {
            "variant_assumption": "minimal_joint: zero-free same1/same2, "
                                  "zero-free first inter, last-input-in-place, "
                                  "streaming intermediate components 2/3",
            "same_layer_zero_free_traffic_planes": 8,
            "inter_layer_traffic_planes": 8 + 14 + 14 + 9,
            "first_round_pair_traffic_planes": 8 + 8 + 14 + 14 + 9,
            "baseline_first_round_pair_traffic_planes": 45,
            "extra_traffic_planes": 8 + 8 + 14 + 14 + 9 - 45,
            "extra_traffic_bytes": (8 + 8 + 14 + 14 + 9 - 45) * P_BYTES,
            "extra_traffic_mib": mib((8 + 8 + 14 + 14 + 9 - 45) * P_BYTES),
            "intermediate_extra_planes_each": 5,
            "state_traffic_two_intermediates_bytes":
                2 * storage["state_checkpoint_and_seed_traffic_bytes"],
            "dispatches_two_intermediates": 2 * storage["dispatches"],
            "baseline_dispatches_two_intermediates": 4,
            "extra_dispatches": 2 * storage["dispatches"] - 4,
            "dependency_barriers_two_intermediates":
                2 * storage["dependency_barriers_min"],
            "extra_compute_note": "two intermediate components add one extra "
                                  "horizontal pass and one extra vertical "
                                  "forward pass each (+5P logical plane access "
                                  "each), plus state traffic and 5N dispatches "
                                  "with serial strip barriers; efficiency/"
                                  "latency is unmeasured and likely costly",
        },
        "model_vs_device": {
            "model_stage_peak_planes": "6P + scratch (conditional) vs 7P",
            "device_measured": False,
            "device_claim": False,
            "reason": "no device/VMA/PID/card measurement; pool retention and "
                      "heap high-water may mask requested drop",
        },
        "falsifiers": [
            "Target not all-IIR or base live planes not five: node baseline/"
            "plane model wrong (6562 FIR/6563 IIR boundary).",
            "Forward checkpoint/recompute is not bit-identical (state "
            "precision, operations, FMA mode, axis order) or endpoint seeds "
            "x0/xn are reset at strip boundaries.",
            "Old accumulator is overwritten before read or the forward plane "
            "aliases old_acc; backward state is not carried across strips.",
            "Strip phases lack barriers/order or scratch is reused out of "
            "program order while queued (refs==0 && queued may be re-borrowed "
            "in order in default async batch per V2062; sync clears queued); "
            "cross-workgroup dependencies violated.",
            "Streaming-only is claimed to lower the stage: first/last inter "
            "components and apply_corr1/mix_same_1/2/mix_inter_2 remain 7P.",
            "Candidate stage omits scratch capacity/state buffers, assumes a P "
            "block can satisfy the small scratch request under the 64MiB fit "
            "rule, or ignores retained pool/VMA high-water.",
            "Extra compute/traffic is ignored or optimality/efficiency is "
            "claimed without measurement: each intermediate is 14P vs9P, "
            "first-round pair is 53P vs45P, dispatches 5N vs2.",
            "Zero-free first changes signed-zero/rounding, last-input consume "
            "has alias/future reader, or raw_tot0 early release has alias.",
            "Local node differences are summed instead of stage max, or "
            "admission floor/product are changed.",
            "Scratch veto: strip_rows too large makes scratch >= P (e.g., "
            "strip_rows=height), so stage 6P+scratch does not improve 7P.",
        ],
    }


def applicability_constraints() -> dict:
    return {
        "target_scope": {
            "dims": TARGET_DIMS,
            "first_round_inter": "mix_inter_1 has 4 all-IIR components; only "
                                 "zero-based intermediate components 1,2 use "
                                 "checkpoint/recompute streaming",
            "first_component": "zero-free first (6P) and/or preserve 0+weight*v",
            "last_component": "consume raw_inter input in-place only with "
                              "ownership/no alias/no future reader (6P)",
            "same_layer": "single-component same1/same2 zero-free (6P; "
                          "in-place consume optional 5P)",
            "apply_corr1": "raw_tot0 early last-ref release (6P; P2024 kept)",
            "other_7p_nodes": "must all be below candidate stage peak; "
                              "otherwise stage remains7P",
        },
        "required_conditions": [
            "all channels active, full frame, no alpha; target 7008x4672",
            "new checkpoint/recompute/backward kernels or equivalent dataflow",
            "exact float2 state buffers, checkpoints at all strip tops, "
            "bottom_forward xn seed, carried backward y state",
            "scratch allocation counted; raw P-block fit/reuse depends on "
            "scratch size (<64MiB wording only when scratch<64MiB and "
            "diff>max(scratch,64MiB)); scratch>=P is vetoed",
            "existing node_barrier/pipeline barriers kept; strip barriers/"
            "queued lifetime enforced; refs==0 && queued can be re-borrowed "
            "in program order in default async batch (V2062), sync finish "
            "clears queued, no out-of-order reuse",
            "ownership/no-alias conditions for raw_tot0, last input, and any "
            "in-place same input",
            "rounding/order unchanged: double-float precise recurrence, "
            "horizontal first, backward accumulation, zero-free exact add",
        ],
        "out_of_scope": [
            "FIR paths (separately numbered if repaired)",
            "single-kernel 2D fusion without global sync proof",
            "product/admission/device or latency claims",
            "porting; this is an offline executable model and falsification",
        ],
        "not_measured": [
            "real GPU kernel bit parity, compiler FMA/precise behavior",
            "strip barrier/dispatch overhead, throughput and latency cost",
            "pool/VMA retained capacity, alignment/allocation_bytes, heap/"
            "PID/card high-water",
            "real tiling seam/pixel parity under stresses",
        ],
    }


def assess() -> dict:
    storage = optimize_strip_rows()
    plan = streaming_plan(storage["strip_rows"])
    return {
        "scope": {
            "baseline": "4e757fe",
            "offline_only": True,
            "device_verified": False,
            "admission_changed": False,
            "product_changed": False,
            "source_refs": SOURCE_REFS,
        },
        "target": target_context(),
        "optimized_storage": storage,
        "storage_256_example": streaming_storage(256),
        "streaming_traffic": streaming_component_traffic(storage["strip_rows"]),
        "streaming_plan": plan,
        "endpoint_state": endpoint_state_model(),
        "layout_dependencies": layout_dependency_model(storage["strip_rows"]),
        "rounding_barriers": rounding_barrier_model(),
        "joint_peak": joint_peak_model(storage["strip_rows"]),
        "applicability": applicability_constraints(),
        "falsifiers": joint_peak_model(storage["strip_rows"])["falsifiers"],
        "unverified": applicability_constraints()["not_measured"],
    }


if __name__ == "__main__":
    print(json.dumps(assess(), sort_keys=True, separators=(",", ":")))
