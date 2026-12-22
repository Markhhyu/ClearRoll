"""DIR-12 single-variable B2/B3 same-column fusion reference and static model.

This module is the isolated DIR-12 derivative of ``iir11.py``.  It reuses the
DIR-11 CPU binary32 double-float reference, input/output wire codecs, geometry,
allocation/traffic/schedule helpers and measured-stats conventions instead of
duplicating them.  The only new prototype variable is the fused mode:

* ``full``   - unchanged DIR-11 final-output full-frame baseline (2 dispatches).
* ``stream`` - unchanged DIR-11 final-output checkpoint/recompute control
               (5*N dispatches), kept as the unfused S control.
* ``fused``  - B2 vertical-forward recompute and B3 backward accumulate run in
               one same-column invocation per strip.  The forward values stay
               in a private f32 ``fstrip[167]`` local array instead of being
               written to and read back from ``strip_buffer``.  Dispatches drop
               from 5*N to 4*N and logical full-plane traffic from 14P to 12P.
               VkBuffer allocations, staging, output wire, handshake and timing
               boundary are identical to unfused S.

Everything in this module is a static CPU/model deliverable.  The fused GPU
prototype under ``iir12/`` is authored but not compiled or run here; logical
traffic, register/spill estimates and target-geometry numbers are model values,
not device measurements.  See ``iir12/README.md`` and ``interface_list()``.
"""

from __future__ import annotations

import math
from fractions import Fraction

import iir11


WIDTH, HEIGHT = iir11.WIDTH, iir11.HEIGHT  # 37, 341
PRIMARY_STRIP = iir11.PRIMARY_STRIP  # 167
STRIPS = iir11.STRIPS  # (167, 64)
SEED = iir11.SEED
SIGMAS = iir11.SIGMAS
ACTIVE = iir11.ACTIVE
WEIGHT = iir11.WEIGHT
FUSED_FMA = iir11.FUSED_FMA
MODES = ("full", "stream", "fused")
PLAN_NAME = "SFFS"
# PLAN-DIR12 fusion-1: S = unfused strip control (stream), F = only B2/B3
# same-column fusion (fused).  `full` remains an optional unchanged DIR-11
# baseline in the prototype, not a DIR-12 SFFS arm.
PLAN_ORDER = ("stream", "fused", "fused", "stream")
MAX_FUSED_ROWS = 167
TARGET_DIMS = iir11.TARGET_DIMS
TARGET_P_BYTES = iir11.TARGET_P_BYTES
TARGET_P_MIB = iir11.TARGET_P_MIB
ADMISSION_FLOOR_MIB = iir11.ADMISSION_FLOOR_MIB
TIMING_BOUNDARY = iir11.TIMING_BOUNDARY
FIVE_NODE_SCOPE = iir11.FIVE_NODE_SCOPE

_FAULTS = iir11._FAULTS + (
    "fstrip_horizontal_not_forward",
    "fstrip_off_by_one",
    "mix_fused_fma",
)

# Public codec/comparison/CPU-reference aliases reused unchanged from DIR-11.
f32 = iir11.f32
compare_f32 = iir11.compare_f32
effective_coefficients = iir11.effective_coefficients
encode_input = iir11.encode_input
pack_output = iir11.pack_output
unpack_output = iir11.unpack_output
compare_output = iir11.compare_output
run_full_output = iir11.run_full_output
run_stream_output = iir11.run_stream_output
input_arrays = iir11.input_arrays
mix_accumulate = iir11.mix_accumulate


def _validate_mode(mode: str) -> str:
    if mode not in MODES:
        raise ValueError("mode must be full, stream or fused")
    return mode


def _validate_fused_strip_rows(strip_rows, height) -> int:
    strip_rows = iir11._validate_strip_rows(strip_rows, height)
    if strip_rows > MAX_FUSED_ROWS:
        raise ValueError(
            "fused prototype supports strip_rows <= %d (local f32 array)"
            % MAX_FUSED_ROWS)
    return strip_rows


def _f32_from_fraction(value: Fraction) -> float:
    """Round an exact rational to IEEE binary32 (round-to-nearest-even)."""
    if value == 0:
        return 0.0
    sign = -1.0 if value < 0 else 1.0
    ax = -value if value < 0 else value
    n, d = ax.numerator, ax.denominator

    def ge_pow2(k: int) -> bool:
        if k >= 0:
            return n >= (d << k)
        return (n << (-k)) >= d

    e = n.bit_length() - d.bit_length()
    while not ge_pow2(e):
        e -= 1
    while ge_pow2(e + 1):
        e += 1
    half = Fraction(1, 2)
    if e < -126:
        scaled = ax * (1 << 149)
        q = scaled.numerator // scaled.denominator
        rem = scaled - q
        if rem > half or (rem == half and (q & 1)):
            q += 1
        if q == 0:
            return sign * 0.0
        return sign * math.ldexp(float(q), -149)
    scaled = ax * (Fraction(2) ** (23 - e))
    q = scaled.numerator // scaled.denominator
    rem = scaled - q
    if rem > half or (rem == half and (q & 1)):
        q += 1
    if q >= (1 << 24):
        q >>= 1
        e += 1
    if e > 127:
        raise ValueError("float32 overflow")
    return sign * math.ldexp(float(q), e - 23)


def _mix_accumulate_fused(old_accumulator, weight, value) -> float:
    """Fault control: one-rounding fused mix instead of round product then add."""
    old_v = iir11.f32(old_accumulator)
    w = iir11.f32(weight)
    v = iir11.f32(value)
    return _f32_from_fraction(
        Fraction(old_v) + Fraction(w) * Fraction(v))


def _mix(old_value, weight, value, fault):
    if fault == "mix_fused_fma":
        return _mix_accumulate_fused(old_value, weight, value)
    return iir11.mix_accumulate(old_value, weight, value)


def _run_fused_component(frame, width, height, sigmas, active, weight,
                         accumulator, *, strip_rows: int = PRIMARY_STRIP,
                         fused_fma: bool = True,
                         inplace_accumulator: bool = True,
                         fault: str | None = None) -> dict:
    """CPU reference for the DIR-12 B2/B3 same-column fused component."""
    iir11._validate_dimensions(width, height)
    sigmas_v = iir11._validate_sigmas(sigmas)
    active_v = iir11._validate_active(active)
    weight_v = iir11._validate_weight(weight)
    iir11._validate_bool(fused_fma, "fused_fma")
    iir11._validate_bool(inplace_accumulator, "inplace_accumulator")
    strip_rows = _validate_fused_strip_rows(strip_rows, height)
    if fault is not None and fault not in _FAULTS:
        raise ValueError("unknown fault")
    if accumulator is None:
        raise ValueError("intermediate component requires old accumulator")
    if accumulator is frame:
        raise ValueError("old accumulator aliases input frame")
    frame_f = iir11._validate_buffer(frame, width, height, "frame")
    acc_initial = iir11._validate_buffer(
        accumulator, width, height, "accumulator")
    if inplace_accumulator:
        if not isinstance(accumulator, list):
            raise ValueError("in-place result needs list accumulator")
        accumulator[:] = acc_initial
        acc_work = accumulator
    else:
        acc_work = list(acc_initial)
    coeffs, active_eff = iir11._prepare_coefficients(sigmas_v, active_v)
    n = (height + strip_rows - 1) // strip_rows
    lines = width * 3
    state_bytes = lines * 6 * 4
    bottom_bytes = lines * 4
    checkpoints = [None] * (n - 1)
    bottom_forward = [0.0] * lines
    backward_carries = [None] * (n - 1)
    traffic = {
        "checkpoint_write_bytes": 0,
        "checkpoint_read_bytes": 0,
        "backward_carry_write_bytes": 0,
        "backward_carry_read_bytes": 0,
        "bottom_seed_write_bytes": 0,
        "bottom_seed_read_bytes": 0,
    }
    local_fstrip_floats = 0

    # Phase A: top-down A1 horizontal strip + A2 vertical forward checkpoint.
    for strip in range(n):
        y0 = strip * strip_rows
        y1 = min(y0 + strip_rows, height)
        rows = y1 - y0
        hstrip = iir11._horizontal_plane(
            frame_f[y0 * width * 3:y1 * width * 3], width, rows,
            coeffs, active_eff, weight_v, fused_fma)
        reset = fault == "reset_state_at_strip"
        if strip == 0 or reset:
            state = iir11._initial_vertical_state(
                hstrip, width, rows, coeffs, active_eff)
        else:
            state = list(checkpoints[strip - 1])
            traffic["checkpoint_read_bytes"] += state_bytes
        for x in range(width):
            for c in range(3):
                if not active_eff[c]:
                    continue
                B, B1, B2, B3 = coeffs[c]
                line = x * 3 + c
                off = line * 6
                w1 = (state[off], state[off + 1])
                w2 = (state[off + 2], state[off + 3])
                w3 = (state[off + 4], state[off + 5])
                last_v = None
                for yy in range(rows):
                    idx = ((yy * width) + x) * 3 + c
                    v = iir11._df_mul_f(B, hstrip[idx], fused_fma)
                    v = iir11._df_add(v, iir11._df_mul(B1, w1, fused_fma))
                    v = iir11._df_add(v, iir11._df_mul(B2, w2, fused_fma))
                    v = iir11._df_add(v, iir11._df_mul(B3, w3, fused_fma))
                    w3, w2, w1 = w2, w1, v
                    last_v = v
                state[off:off + 6] = [w1[0], w1[1], w2[0], w2[1],
                                      w3[0], w3[1]]
                if strip == n - 1:
                    bottom_forward[line] = last_v[0] if last_v else 0.0
        if strip < n - 1:
            cp_state = list(state)
            if fault == "drop_forward_state_lo":
                for line in range(lines):
                    off = line * 6
                    cp_state[off + 1] = 0.0
                    cp_state[off + 3] = 0.0
                    cp_state[off + 5] = 0.0
            checkpoints[strip] = cp_state
            traffic["checkpoint_write_bytes"] += state_bytes
        else:
            traffic["bottom_seed_write_bytes"] += bottom_bytes

    # Phase B: bottom-up B1 horizontal recompute + fused B23 same-column pass.
    for strip in range(n - 1, -1, -1):
        y0 = strip * strip_rows
        y1 = min(y0 + strip_rows, height)
        rows = y1 - y0
        hstrip = iir11._horizontal_plane(
            frame_f[y0 * width * 3:y1 * width * 3], width, rows,
            coeffs, active_eff, weight_v, fused_fma)
        reset = fault == "reset_state_at_strip"
        if strip == n - 1:
            traffic["bottom_seed_read_bytes"] += bottom_bytes
        elif not reset:
            traffic["backward_carry_read_bytes"] += state_bytes
        if strip > 0 and not reset:
            traffic["checkpoint_read_bytes"] += state_bytes
        bwd_state = [0.0] * (lines * 6)
        if strip < n - 1 and not reset:
            bwd_state = list(backward_carries[strip])
        fwd_source = None
        if strip > 0 and not reset:
            fwd_source = checkpoints[strip - 1]
        for x in range(width):
            for c in range(3):
                line = x * 3 + c
                off = line * 6
                B, B1, B2, B3 = coeffs[c]
                if not active_eff[c]:
                    # Identical to B3 inactive branch: uses strip_buffer
                    # (horizontal/identity values); B2 left it untouched.
                    for yy in range(rows):
                        idx = ((yy * width) + x) * 3 + c
                        full_idx = ((y0 + yy) * width + x) * 3 + c
                        if fault == "forward_into_old_acc":
                            acc_work[full_idx] = hstrip[idx]
                        old_val = acc_work[full_idx]
                        acc_work[full_idx] = _mix(
                            old_val, weight_v[c], hstrip[idx], fault)
                    continue
                # B2 forward recompute into local fstrip f32 values.
                if strip == 0 or reset:
                    x0 = hstrip[x * 3 + c]
                    w1 = (x0, 0.0)
                    w2 = w1
                    w3 = w1
                else:
                    st = fwd_source
                    w1 = (st[off], st[off + 1])
                    w2 = (st[off + 2], st[off + 3])
                    w3 = (st[off + 4], st[off + 5])
                fstrip = [0.0] * rows
                for yy in range(rows):
                    idx = ((yy * width) + x) * 3 + c
                    v = iir11._df_mul_f(B, hstrip[idx], fused_fma)
                    v = iir11._df_add(v, iir11._df_mul(B1, w1, fused_fma))
                    v = iir11._df_add(v, iir11._df_mul(B2, w2, fused_fma))
                    v = iir11._df_add(v, iir11._df_mul(B3, w3, fused_fma))
                    fstrip[yy] = v[0]
                    w3, w2, w1 = w2, w1, v
                local_fstrip_floats += rows
                if fault == "forward_into_old_acc":
                    for yy in range(rows):
                        full_idx = ((y0 + yy) * width + x) * 3 + c
                        acc_work[full_idx] = fstrip[yy]
                # B3 backward seed: bottom seed for last strip, otherwise
                # physical carry slot; reset faults seed from forward row.
                if strip == n - 1:
                    xn = fstrip[rows - 1] if reset else bottom_forward[line]
                    y1v = (xn, 0.0)
                    y2v = y1v
                    y3v = y1v
                elif reset:
                    xn = fstrip[rows - 1]
                    y1v = (xn, 0.0)
                    y2v = y1v
                    y3v = y1v
                else:
                    st = bwd_state
                    y1v = (st[off], st[off + 1])
                    y2v = (st[off + 2], st[off + 3])
                    y3v = (st[off + 4], st[off + 5])
                y_start = rows - 1
                if fault == "tail_one_row_short" and strip == n - 1:
                    y_start -= 1
                for yy in range(y_start, -1, -1):
                    idx = ((yy * width) + x) * 3 + c
                    full_idx = ((y0 + yy) * width + x) * 3 + c
                    src_val = fstrip[yy]
                    if fault == "fstrip_horizontal_not_forward":
                        src_val = hstrip[idx]
                    elif fault == "fstrip_off_by_one":
                        src_val = (fstrip[yy + 1]
                                   if yy + 1 < rows else fstrip[yy])
                    v = iir11._df_mul_f(B, src_val, fused_fma)
                    v = iir11._df_add(v, iir11._df_mul(B1, y1v, fused_fma))
                    v = iir11._df_add(v, iir11._df_mul(B2, y2v, fused_fma))
                    v = iir11._df_add(v, iir11._df_mul(B3, y3v, fused_fma))
                    old_val = acc_work[full_idx]
                    acc_work[full_idx] = _mix(
                        old_val, weight_v[c], v[0], fault)
                    y3v, y2v, y1v = y2v, y1v, v
                bwd_state[off:off + 6] = [
                    y1v[0], y1v[1], y2v[0], y2v[1], y3v[0], y3v[1]]
        if strip > 0:
            carry_state = list(bwd_state)
            if fault == "drop_backward_carry_lo":
                for line in range(lines):
                    off = line * 6
                    carry_state[off + 1] = 0.0
                    carry_state[off + 3] = 0.0
                    carry_state[off + 5] = 0.0
            backward_carries[strip - 1] = carry_state
            traffic["backward_carry_write_bytes"] += state_bytes

    total_traffic = sum(traffic.values())
    expected_total = 5 * (n - 1) * state_bytes + 2 * bottom_bytes
    return {
        "output": acc_work,
        "result_aliases_old_acc": bool(inplace_accumulator),
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "strip_count": n,
        "last_strip_rows": height - (n - 1) * strip_rows,
        "forward_checkpoints": checkpoints,
        "backward_carry_states": backward_carries,
        "bottom_forward": bottom_forward,
        "checkpoint_tokens": [
            f"checkpoint_top_{i}" for i in range(1, n)],
        "backward_carry_tokens": [
            f"backward_carry_to_strip_{i}" for i in range(n - 1)],
        "state_traffic": {
            **traffic,
            "total_bytes": total_traffic,
            "expected_total_bytes": expected_total,
        },
        "dispatches_emulated": 4 * n,
        "local_fstrip_floats_active": local_fstrip_floats,
        "fused_b2_b3": True,
        "fault": fault,
        "fused_fma": bool(fused_fma),
    }


def run_fused_output(frame, width, height, sigmas, active, weight,
                     accumulator, *, strip_rows: int = PRIMARY_STRIP,
                     fused_fma: bool = True,
                     inplace_accumulator: bool = True,
                     fault=None) -> list:
    """Final output of the DIR-12 fused B2/B3 CPU reference only."""
    return _run_fused_component(
        frame, width, height, sigmas, active, weight, accumulator,
        strip_rows=strip_rows, fused_fma=fused_fma,
        inplace_accumulator=inplace_accumulator, fault=fault)["output"]


def final_case(width=WIDTH, height=HEIGHT, strip_rows=PRIMARY_STRIP, *,
               sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
               pattern="mixed", seed=SEED, fused_fma=FUSED_FMA,
               frame=None, accumulator=None, compute=True) -> dict:
    """Minimal DIR-12 case: inputs plus exact full/stream/fused outputs."""
    base = iir11.final_case(
        width, height, strip_rows, sigmas=sigmas, active=active,
        weight=weight, pattern=pattern, seed=seed, fused_fma=fused_fma,
        frame=frame, accumulator=accumulator, compute=compute)
    if not compute:
        return base
    frame_v = base["frames"]["input"]
    acc_v = base["frames"]["old_acc"]
    fused = _run_fused_component(
        frame_v, width, height, sigmas, active, weight, list(acc_v),
        strip_rows=strip_rows, fused_fma=fused_fma)["output"]
    parity = compare_f32(base["expected"]["full"], fused)
    if not parity["exact"]:
        raise RuntimeError("CPU fused final-output parity failure: %r"
                           % (parity,))
    return {**base,
            "expected": {**base["expected"], "fused": fused}}


def local_array_model(strip_rows: int = PRIMARY_STRIP,
                      width: int = WIDTH, height: int = HEIGHT) -> dict:
    """Model the shader-private f32 fstrip[167] array and spill/register risk."""
    strip_rows = _validate_fused_strip_rows(strip_rows, height)
    g = iir11._geometry(width, height, strip_rows)
    lines = g["lines"]  # effective column channels = width * 3
    p = g["p_bytes"]
    strip_count = g["strip_count"]
    rows_per_strip = [strip_rows] * (strip_count - 1) + [g["last_strip_rows"]]
    workgroup = 64
    workgroups_per_b23 = (lines + workgroup - 1) // workgroup
    launched_invocations_per_b23 = workgroups_per_b23 * workgroup
    idle_launched_invocations_per_b23 = (
        launched_invocations_per_b23 - lines)
    declared_bytes_per_invocation = MAX_FUSED_ROWS * 4
    used_bytes_per_invocation = strip_rows * 4
    fstrip_elements_total = lines * height
    fstrip_bytes_total = fstrip_elements_total * 4
    declared_launched_per_b23 = (
        launched_invocations_per_b23 * declared_bytes_per_invocation)
    declared_effective_per_b23 = lines * declared_bytes_per_invocation
    declared_idle_per_b23 = (
        idle_launched_invocations_per_b23 * declared_bytes_per_invocation)
    used_launched_per_b23 = launched_invocations_per_b23 * used_bytes_per_invocation
    used_effective_per_b23 = lines * used_bytes_per_invocation
    used_idle_per_b23 = idle_launched_invocations_per_b23 * used_bytes_per_invocation
    used_launched_all_strips = (
        launched_invocations_per_b23 * height * 4)
    used_effective_all_strips = lines * height * 4
    used_idle_all_strips = idle_launched_invocations_per_b23 * height * 4
    strips = []
    spill_per_strip = []
    for index, rows in enumerate(rows_per_strip):
        y0 = index * strip_rows
        is_tail = index == strip_count - 1
        effective_elements = lines * rows
        effective_bytes = effective_elements * 4
        spill_per_strip.append(2 * effective_bytes)
        used_launched = launched_invocations_per_b23 * rows * 4
        used_effective = lines * rows * 4
        used_idle = idle_launched_invocations_per_b23 * rows * 4
        strips.append({
            "strip_index": index,
            "y0": y0,
            "rows": rows,
            "is_tail": is_tail,
            "b23_dispatches": 1,
            "workgroups_launched": workgroups_per_b23,
            "invocations_launched": launched_invocations_per_b23,
            "effective_column_channels": lines,
            "idle_launched_invocations": idle_launched_invocations_per_b23,
            "effective_fstrip_elements": effective_elements,
            "effective_fstrip_bytes": effective_bytes,
            "declared_bytes_launched_fixed_array": declared_launched_per_b23,
            "declared_bytes_effective_fixed_array": declared_effective_per_b23,
            "declared_bytes_idle_fixed_array": declared_idle_per_b23,
            "used_rows_bytes_launched": used_launched,
            "used_rows_bytes_effective": used_effective,
            "used_rows_bytes_idle": used_idle,
            "spill_write_read_bytes_under_complete_write_read_once":
                2 * effective_bytes,
            "device_resident_fixed_array_bytes_launched":
                declared_launched_per_b23,
            "device_resident_fixed_array_bytes_effective":
                declared_effective_per_b23,
            "device_resident_used_rows_bytes_launched": used_launched,
            "device_resident_used_rows_bytes_effective": used_effective,
        })
    spill_condition = (
        "each effective fstrip element is written exactly once in B2 forward "
        "and read exactly once in B3 backward through device-backed local "
        "memory (complete single write+read); no partial spill, no register "
        "caching of rows, no reload and no coalescing assumption; other "
        "spill/residency outcomes are not 2P and require disassembly/profiler")
    spill_model = {
        "conditional": True,
        "measured": False,
        "not_dram_measurement": True,
        "condition": spill_condition,
        "write_bytes_under_condition": p,
        "read_bytes_under_condition": p,
        "write_read_total_bytes_under_condition": 2 * p,
        "planes_under_condition": 2,
        "effective_logical_planes_under_condition": 14,
        "cancels_2p_logical_saving_under_condition": True,
        "per_strip_write_bytes_under_condition": [
            value // 2 for value in spill_per_strip],
        "per_strip_write_read_bytes_under_condition": spill_per_strip,
        "register_resident_extra_traffic_bytes": 0,
        "partial_spill_traffic_bytes": None,
        "partial_spill_note": "not equal to 2P in general; unknown without "
                              "compiler disassembly or profiler; only a "
                              "complete single write+read gives 2P",
    }
    device_resident = {
        "conditional": True,
        "measured": False,
        "in_vkdevicememory_stats": False,
        "note": "private/local memory is driver/compiler-managed; these are "
                "conditional footprints if fstrip is materialized off-register, "
                "not a VkBuffer/VkDeviceMemory allocation, absent from host "
                "stats, and not additive across sequential B23 dispatches",
        "if_fixed_array_materialized": {
            "per_b23_dispatch_launched_bytes": declared_launched_per_b23,
            "per_b23_dispatch_effective_bytes": declared_effective_per_b23,
            "per_b23_dispatch_idle_bytes": declared_idle_per_b23,
            "max_concurrent_per_b23_dispatch_bytes": declared_launched_per_b23,
            "all_b23_dispatches_launched_sum_bytes":
                strip_count * declared_launched_per_b23,
            "all_b23_dispatches_effective_sum_bytes":
                strip_count * declared_effective_per_b23,
            "all_b23_dispatches_idle_sum_bytes":
                strip_count * declared_idle_per_b23,
        },
        "if_used_rows_only": {
            "per_b23_dispatch_launched_bytes_max_rows": used_launched_per_b23,
            "per_b23_dispatch_effective_bytes_max_rows": used_effective_per_b23,
            "per_b23_dispatch_idle_bytes_max_rows": used_idle_per_b23,
            "max_concurrent_per_b23_dispatch_bytes": max(
                launched_invocations_per_b23 * rows * 4
                for rows in rows_per_strip),
            "tail_strip_launched_bytes":
                launched_invocations_per_b23 * rows_per_strip[-1] * 4,
            "tail_strip_effective_bytes": lines * rows_per_strip[-1] * 4,
            "tail_strip_idle_bytes":
                idle_launched_invocations_per_b23 * rows_per_strip[-1] * 4,
            "all_b23_dispatches_launched_sum_bytes": used_launched_all_strips,
            "all_b23_dispatches_effective_sum_bytes":
                used_effective_all_strips,
            "all_b23_dispatches_idle_sum_bytes": used_idle_all_strips,
        },
    }
    return {
        "model_only": True,
        "measured": False,
        "verified_on_device": False,
        "strip_rows": strip_rows,
        "strip_count": strip_count,
        "last_strip_rows": g["last_strip_rows"],
        "rows_per_strip": rows_per_strip,
        "lines": lines,
        "effective_column_channels": lines,
        "b23_dispatches_per_strip": 1,
        "b23_dispatch_count": strip_count,
        "workgroups_per_b23": workgroups_per_b23,
        "launched_invocations_per_b23": launched_invocations_per_b23,
        "idle_launched_invocations_per_b23":
            idle_launched_invocations_per_b23,
        "strips": strips,
        "p_bytes": p,
        "declared_array_elements": MAX_FUSED_ROWS,
        "declared_bytes_per_invocation": declared_bytes_per_invocation,
        "used_bytes_per_invocation": used_bytes_per_invocation,
        "workgroup_size": workgroup,
        "declared_bytes_per_workgroup": (
            workgroup * declared_bytes_per_invocation),
        "used_bytes_per_workgroup": workgroup * used_bytes_per_invocation,
        "declared_bytes_all_invocations": (
            lines * declared_bytes_per_invocation),
        "declared_bytes_effective_lines":
            declared_effective_per_b23,
        "declared_bytes_launched_per_b23": declared_launched_per_b23,
        "declared_bytes_idle_per_b23": declared_idle_per_b23,
        "declared_bytes_all_strips_launched_sum": (
            strip_count * declared_launched_per_b23),
        "declared_bytes_all_strips_effective_sum": (
            strip_count * declared_effective_per_b23),
        "declared_bytes_all_strips_idle_sum": (
            strip_count * declared_idle_per_b23),
        "used_rows_bytes_launched_per_b23_max_rows": used_launched_per_b23,
        "used_rows_bytes_effective_per_b23_max_rows": used_effective_per_b23,
        "used_rows_bytes_idle_per_b23_max_rows": used_idle_per_b23,
        "used_rows_bytes_launched_all_strips": used_launched_all_strips,
        "used_rows_bytes_effective_all_strips": used_effective_all_strips,
        "used_rows_bytes_idle_all_strips": used_idle_all_strips,
        "fstrip_elements_total": fstrip_elements_total,
        "fstrip_bytes_total": fstrip_bytes_total,
        "fstrip_bytes_equals_p": fstrip_bytes_total == p,
        "strip_buffer_bytes": g["strip_bytes"],
        "spill_conditional_write_read_bytes": 2 * p,
        "spill_conditional_write_read_bytes_condition": spill_condition,
        "spill_conditional_planes": 2,
        "logical_planes_without_spill": 12,
        "logical_planes_if_spilled_to_memory": 14,
        "logical_planes_if_spilled_to_memory_condition": spill_condition,
        "spill_cancels_logical_saving": True,
        "spill_cancels_logical_saving_condition": spill_condition,
        "spill_condition": spill_condition,
        "spill_model": spill_model,
        "device_resident_model": device_resident,
        "register_risk": {
            "model_only": True,
            "measured": False,
            "f32_array_registers_if_no_spill": MAX_FUSED_ROWS,
            "assumed_max_registers_per_thread": 255,
            "array_register_fraction_of_limit": round(
                MAX_FUSED_ROWS / 255.0, 6),
            "assumed_registers_per_sm": 65536,
            "assumed_max_threads_per_sm": 1536,
            "illustrative_total_registers_per_thread": 180,
            "illustrative_registers_per_workgroup": 180 * 64,
            "illustrative_workgroups_per_sm": 65536 // (180 * 64),
            "illustrative_active_threads_per_sm": (
                (65536 // (180 * 64)) * 64),
            "illustrative_occupancy_fraction": round(
                ((65536 // (180 * 64)) * 64) / 1536.0, 6),
            "effective_column_channels": lines,
            "workgroups_per_b23": workgroups_per_b23,
            "launched_invocations_per_b23": launched_invocations_per_b23,
            "idle_launched_invocations_per_b23":
                idle_launched_invocations_per_b23,
            "b23_dispatches_per_strip": 1,
            "b23_dispatch_count": strip_count,
            "illustrative_single_dispatch_threads":
                launched_invocations_per_b23,
            "illustrative_single_dispatch_occupancy_if_one_sm_fraction":
                round(min(
                    launched_invocations_per_b23,
                    (65536 // (180 * 64)) * 64,
                    1536) / 1536.0, 6),
            "illustrative_single_workgroup_occupancy_fraction":
                round(min(workgroup, 1536) / 1536.0, 6),
            "note": "assumed SM register file/occupancy numbers are "
                    "illustrative only, not measured hardware; dynamic "
                    "indexing of a 167-entry local array commonly forces "
                    "local memory spill; private/local memory is not a "
                    "VkDeviceMemory allocation and is absent from host stats; "
                    "host barriers serialize strips, so each B23 dispatch "
                    "launches only workgroups_per_b23 workgroups "
                    "(launched 128 vs 111 effective lines at 37x341)",
        },
        "local_memory_not_in_stats": True,
        "shared_memory_used": False,
        "cross_workgroup_sync_used": False,
        "in_shader_barriers": 0,
        "note": "private f32 fstrip array is not a VkBuffer allocation; "
                "logical 12P assumes it stays on-chip without memory traffic; "
                "2P write+read is a conditional model only for one complete "
                "single write and one complete single read per effective "
                "element through device-backed local memory (cancelling the "
                "2P saving); partial spill or register residency is not 2P "
                "and is unmeasured; declared array capacity and conditional "
                "device-resident footprints are separated above",
    }


def allocations(mode: str, width=WIDTH, height=HEIGHT,
                strip_rows=PRIMARY_STRIP) -> dict:
    """Model requested VkBuffer sizes in host creation order (not measured)."""
    mode = _validate_mode(mode)
    if mode in ("full", "stream"):
        return iir11.allocations(mode, width, height, strip_rows)
    base = iir11.allocations("stream", width, height, strip_rows)
    _validate_fused_strip_rows(strip_rows, height)
    out = dict(base)
    out["mode"] = "fused"
    out["shader_private_storage"] = local_array_model(
        strip_rows, width, height)
    out["note"] = (
        "requested VkBuffer sizes only; fused mode uses the same VkBuffer "
        "allocations as stream; the shader-private f32 fstrip[167] array is "
        "not a VkBuffer allocation or stats entry (see shader_private_storage "
        "for effective 111 vs launched 128 invocations per B23, declared vs "
        "conditional device-resident footprints, and conditional spill model); "
        "actual VkDeviceMemory, heapUsage and timing are measured separately "
        "in stats")
    return out


def logical_traffic(mode: str, width=WIDTH, height=HEIGHT,
                    strip_rows=PRIMARY_STRIP) -> dict:
    """Modeled shader-visible plane access; not a DRAM or device measurement."""
    mode = _validate_mode(mode)
    if mode in ("full", "stream"):
        return iir11.logical_traffic(mode, width, height, strip_rows)
    strip_rows = _validate_fused_strip_rows(strip_rows, height)
    g = iir11._geometry(width, height, strip_rows)
    p = g["p_bytes"]
    phases = [
        {"phase": "A1_horizontal_strip", "read_planes": 2,
         "write_planes": 2, "total_planes": 4},
        {"phase": "A2_vertical_forward_checkpoint", "read_planes": 1,
         "write_planes": 0, "total_planes": 1},
        {"phase": "B1_horizontal_recompute", "read_planes": 2,
         "write_planes": 2, "total_planes": 4},
        {"phase": "B23_fused_forward_backward", "read_planes": 2,
         "write_planes": 1, "total_planes": 3},
    ]
    read_planes = sum(x["read_planes"] for x in phases)
    write_planes = sum(x["write_planes"] for x in phases)
    total_planes = sum(x["total_planes"] for x in phases)
    removed = {
        "debug_plane_writes_bytes": 0,
        "debug_or_extra_readback_bytes": (
            2 * g["state_count"] + g["bottom_bytes"]),
        "carry_log_bytes": g["state_count"],
    }
    return {
        "mode": "fused", "phases": phases,
        "read_planes": read_planes, "write_planes": write_planes,
        "logical_full_plane_planes": total_planes,
        "logical_full_plane_bytes": total_planes * p,
        "state_traffic_bytes": g["state_traffic_bytes"],
        "state_traffic_note": "scalar double-float state traffic, separate "
                              "from full-plane logical access",
        "upload_payload_bytes": 96 + 2 * p,
        "download_payload_bytes": p,
        "upload_staging_requested_bytes": g["upload_staging_bytes"],
        "download_staging_requested_bytes": g["readback_staging_bytes"],
        "removed_verification_surface": removed,
        "fusion": "B2 forward recompute and B3 backward accumulate in one "
                  "same-column invocation; Fstrip kept in local f32 array "
                  "instead of strip_buffer write+read",
        "strip_buffer_traffic_saved_planes": 2,
        "spill_conditional_traffic_bytes": 2 * p,
        "logical_planes_if_spill_to_memory": 14,
        "spill_conditional_traffic_model": {
            "conditional": True,
            "measured": False,
            "condition": "one complete single write and one complete single "
                         "read per effective fstrip element through "
                         "device-backed local memory; partial spill or "
                         "register residency is not 2P",
            "write_bytes_under_condition": p,
            "read_bytes_under_condition": p,
            "write_read_total_bytes_under_condition": 2 * p,
            "planes_under_condition": 2,
            "effective_logical_planes_under_condition": 14,
            "partial_spill_traffic_bytes": None,
        },
        "local_array_model": local_array_model(strip_rows, width, height),
        "model_only": True,
        "not_dram_measurement": True,
        "measured": False,
    }


def io_equivalence(width=WIDTH, height=HEIGHT,
                   strip_rows=PRIMARY_STRIP) -> dict:
    """Verify full/S/F share upload, readback, wire, handshake and timing."""
    strip_rows = _validate_fused_strip_rows(strip_rows, height)
    eq = iir11.io_equivalence(width, height, strip_rows)
    f = allocations("full", width, height, strip_rows)
    s = allocations("stream", width, height, strip_rows)
    x = allocations("fused", width, height, strip_rows)

    def staging(model, purpose):
        return [e for e in model["entries"]
                if e["purpose"] == purpose][0]

    def purposes(model):
        return [e["purpose"] for e in model["entries"]
                if e["kind"] == "device"]

    return {
        **eq,
        "fused_matches_stream_upload_staging": (
            staging(x, "staging_upload") == staging(s, "staging_upload")),
        "fused_matches_stream_readback_staging": (
            staging(x, "staging_readback") == staging(s, "staging_readback")),
        "full_matches_fused_upload_staging": (
            staging(f, "staging_upload") == staging(x, "staging_upload")),
        "full_matches_fused_readback_staging": (
            staging(f, "staging_readback") == staging(x, "staging_readback")),
        "fused_device_purposes": purposes(x),
        "fused_matches_stream_device_purposes": (
            purposes(x) == purposes(s)),
        "fused_readback_arrays": ["output"],
        "output_format": "raw_f32_le",
        "verification_surface": "none",
        "local_array_is_not_vkbuffer": True,
    }


def validate_allocations(mode: str, entries, width=WIDTH, height=HEIGHT,
                         strip_rows=PRIMARY_STRIP) -> dict:
    """Validate measured stats allocation entries against the model list."""
    mode = _validate_mode(mode)
    if mode in ("full", "stream"):
        return iir11.validate_allocations(
            mode, entries, width, height, strip_rows)
    model = allocations("fused", width, height, strip_rows)
    if not isinstance(entries, list):
        raise ValueError("allocations must be a list")
    if len(entries) != len(model["entries"]):
        raise ValueError("allocation count mismatch")
    names = []
    measured = []
    for got, expected in zip(entries, model["entries"]):
        if not isinstance(got, dict):
            raise ValueError("allocation entry must be an object")
        if got.get("purpose") != expected["purpose"]:
            raise ValueError("unexpected allocation purpose: %r"
                             % (got.get("purpose"),))
        names.append(got["purpose"])
        requested = got.get("requested_bytes")
        if (type(requested) is not int
                or requested != expected["requested_bytes"]):
            raise ValueError("requested bytes mismatch for "
                             + expected["purpose"])
        allocated = got.get("allocation_bytes")
        if type(allocated) is not int or allocated < max(
                expected["requested_bytes"], 16):
            raise ValueError("allocation_bytes too small for "
                             + expected["purpose"])
        if type(got.get("device_local")) is not bool:
            raise ValueError("device_local flag missing")
        if expected["kind"] == "device" and not got["device_local"]:
            raise ValueError("device-local role expected for "
                             + expected["purpose"])
        measured.append(allocated)
    return {
        "model": model,
        "measured_allocation_bytes": measured,
        "measured_total_bytes": sum(measured),
        "measured_device_local_bytes": sum(
            a for a, e in zip(measured, entries) if e["device_local"]),
        "names": names,
    }


def schedule_model(mode: str, width=WIDTH, height=HEIGHT,
                   strip_rows=PRIMARY_STRIP) -> dict:
    """Recorded command/barrier order for full/S/F prototype modes."""
    mode = _validate_mode(mode)
    if mode in ("full", "stream"):
        out = dict(iir11.schedule_model(mode, width, height, strip_rows))
        out["in_shader_barriers"] = 0
        out["cross_workgroup_sync"] = False
        return out
    strip_rows = _validate_fused_strip_rows(strip_rows, height)
    g = iir11._geometry(width, height, strip_rows)
    steps = []

    def add(phase, strip, y0, y1, deps):
        idx = len(steps)
        steps.append({
            "command": idx, "phase": phase, "strip": strip,
            "y0": y0, "y1": y1, "rows": y1 - y0,
            "depends_on": sorted(set(deps)), "barrier_before": True,
        })
        return idx

    n = g["strip_count"]
    a1 = []
    a2 = []
    for i in range(n):
        y0 = i * strip_rows
        y1 = min(y0 + strip_rows, height)
        i1 = add("A1_horizontal_strip", i, y0, y1,
                 [a2[i - 1]] if i > 0 else [])
        a1.append(i1)
        i2 = add("A2_vertical_forward_checkpoint", i, y0, y1,
                 [i1] + ([a2[i - 1]] if i > 0 else []))
        a2.append(i2)
    b1 = {}
    b23 = {}
    for i in range(n - 1, -1, -1):
        y0 = i * strip_rows
        y1 = min(y0 + strip_rows, height)
        prev = [b23[i + 1]] if b23 else [a2[-1]]
        i1 = add("B1_horizontal_recompute", i, y0, y1, prev)
        b1[i] = i1
        back_dep = b23[i + 1] if i < n - 1 else a2[-1]
        i23 = add("B23_fused_forward_backward", i, y0, y1,
                  [i1] + ([a2[i - 1]] if i > 0 else []) + [back_dep])
        b23[i] = i23
    commands = len(steps)
    return {
        "mode": "fused", "width": width, "height": height,
        "strip_rows": g["strip_rows"], "strip_count": g["strip_count"],
        "last_strip_rows": g["last_strip_rows"],
        "steps": steps, "commands": commands,
        "barriers": commands + 3, "submissions": 1,
        "barrier_breakdown": {
            "upload_to_compute": 1,
            "inter_command": commands,
            "compute_to_transfer": 1,
            "transfer_to_host": 1,
        },
        "timing_boundary": TIMING_BOUNDARY,
        "fusion": "B2/B3 same-column local f32 Fstrip",
        "in_shader_barriers": 0,
        "cross_workgroup_sync": False,
    }


def _validate_sync_fields(schedule: dict, errors: list) -> None:
    """Strictly require no in-shader barriers and no cross-workgroup sync."""
    if "cross_workgroup_sync" not in schedule:
        errors.append("missing_cross_workgroup_sync")
    else:
        value = schedule.get("cross_workgroup_sync")
        if type(value) is not bool or value is not False:
            errors.append("cross_workgroup_sync_mismatch")
    if "in_shader_barriers" not in schedule:
        errors.append("missing_in_shader_barriers")
    else:
        value = schedule.get("in_shader_barriers")
        if type(value) is not int or value != 0:
            errors.append("in_shader_barriers_mismatch")


def validate_schedule(schedule: dict) -> dict:
    errors = []
    mode = schedule.get("mode")
    if mode not in MODES:
        return {"ok": False, "errors": ["invalid_mode"]}
    if mode in ("full", "stream"):
        result = dict(iir11.validate_schedule(schedule))
        errors = list(result.get("errors", []))
        _validate_sync_fields(schedule, errors)
        result["errors"] = errors
        result["ok"] = not errors
        return result
    sync_errors = []
    _validate_sync_fields(schedule, sync_errors)
    w = schedule.get("width")
    h = schedule.get("height")
    b = schedule.get("strip_rows")
    try:
        g = iir11._geometry(w, h, b)
    except ValueError:
        return {"ok": False,
                "errors": ["invalid_geometry"] + sync_errors}
    if b > MAX_FUSED_ROWS:
        return {"ok": False,
                "errors": ["fused_strip_rows_above_167"] + sync_errors}
    steps = schedule.get("steps")
    if not isinstance(steps, list):
        return {"ok": False, "errors": ["steps_missing"] + sync_errors}
    expected = []
    n = g["strip_count"]
    for i in range(n):
        y0 = i * b
        y1 = min(y0 + b, h)
        expected.append(("A1_horizontal_strip", i, y0, y1))
        expected.append(("A2_vertical_forward_checkpoint", i, y0, y1))
    for i in range(n - 1, -1, -1):
        y0 = i * b
        y1 = min(y0 + b, h)
        expected.append(("B1_horizontal_recompute", i, y0, y1))
        expected.append(("B23_fused_forward_backward", i, y0, y1))
    if len(steps) != len(expected):
        errors.append("command_count_mismatch")
    for idx, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append("invalid_step:%d" % idx)
            continue
        if step.get("command") != idx:
            errors.append("command_index_mismatch:%d" % idx)
        if idx < len(expected):
            phase, strip, y0, y1 = expected[idx]
            if (step.get("phase"), step.get("strip"),
                    step.get("y0"), step.get("y1"), step.get("rows")) != (
                        phase, strip, y0, y1, y1 - y0):
                errors.append("order_or_range_mismatch:%d" % idx)
        if step.get("barrier_before") is not True:
            errors.append("missing_barrier:%d" % idx)
        deps = step.get("depends_on")
        if not isinstance(deps, list):
            errors.append("invalid_dependencies:%d" % idx)
            continue
        if any(type(d) is not int or not 0 <= d < idx for d in deps):
            errors.append("invalid_dependency:%d" % idx)
        if len(set(deps)) != len(deps):
            errors.append("duplicate_dependency:%d" % idx)
    by = {(s.get("phase"), s.get("strip")): s.get("command")
          for s in steps if isinstance(s, dict)}
    required_edges = []
    for i in range(n):
        required_edges.append((
            ("A1_horizontal_strip", i),
            [("A2_vertical_forward_checkpoint", i - 1)] if i > 0 else []))
        required_edges.append((
            ("A2_vertical_forward_checkpoint", i),
            [("A1_horizontal_strip", i)] +
            ([("A2_vertical_forward_checkpoint", i - 1)] if i > 0 else [])))
    for i in range(n - 1, -1, -1):
        back = (("B23_fused_forward_backward", i + 1)
                if i < n - 1
                else ("A2_vertical_forward_checkpoint", n - 1))
        required_edges.append((
            ("B1_horizontal_recompute", i), [back]))
        required_edges.append((
            ("B23_fused_forward_backward", i),
            [("B1_horizontal_recompute", i)] +
            ([("A2_vertical_forward_checkpoint", i - 1)] if i > 0 else []) +
            [back]))
    for target_key, source_keys in required_edges:
        target = by.get(target_key)
        if target is None:
            errors.append("missing_step:%r" % (target_key,))
            continue
        if (type(target) is not int or not 0 <= target < len(steps)
                or not isinstance(steps[target], dict)):
            errors.append("invalid_command_index:%r" % (target,))
            continue
        deps = steps[target].get("depends_on", [])
        if not isinstance(deps, list):
            deps = []
        for source_key in source_keys:
            source = by.get(source_key)
            if source is None or source not in deps:
                errors.append("missing_dependency:%r->%r"
                              % (source_key, target_key))
    commands = schedule.get("commands")
    if type(commands) is not int or commands != len(steps):
        errors.append("commands_field_mismatch")
    barriers = schedule.get("barriers")
    if (type(barriers) is not int or type(commands) is not int
            or barriers != commands + 3):
        errors.append("barriers_field_mismatch")
    submissions = schedule.get("submissions")
    if type(submissions) is not int or submissions != 1:
        errors.append("submissions_mismatch")
    expected_breakdown = {
        "upload_to_compute": 1,
        "inter_command": len(steps),
        "compute_to_transfer": 1,
        "transfer_to_host": 1,
    }
    breakdown = schedule.get("barrier_breakdown")
    if (not isinstance(breakdown, dict)
            or set(breakdown.keys()) != set(expected_breakdown)
            or any(type(breakdown.get(k)) is not int
                   or breakdown.get(k) != v
                   for k, v in expected_breakdown.items())):
        errors.append("barrier_breakdown_mismatch")
    if (not isinstance(schedule.get("timing_boundary"), str)
            or schedule.get("timing_boundary") != TIMING_BOUNDARY):
        errors.append("timing_boundary_mismatch")
    if type(schedule.get("strip_count")) is not int or \
            schedule.get("strip_count") != g["strip_count"]:
        errors.append("strip_count_mismatch")
    if type(schedule.get("last_strip_rows")) is not int or \
            schedule.get("last_strip_rows") != g["last_strip_rows"]:
        errors.append("tail_rows_mismatch")
    errors.extend(sync_errors)
    return {
        "ok": not errors, "errors": errors,
        "commands": len(steps), "barriers": schedule.get("barriers"),
        "strip_count": g["strip_count"],
        "tail": {"strip": g["strip_count"] - 1,
                 "rows": g["last_strip_rows"]},
    }


def validate_measured_stats(stats: dict, mode: str, width=WIDTH,
                            height=HEIGHT, strip_rows=PRIMARY_STRIP, *,
                            fused_fma=True, active_mask=7) -> dict:
    """Separate DIR-12 model expectations from actual measured stats fields."""
    if type(stats) is not dict:
        raise ValueError("stats must be an object")
    mode = _validate_mode(mode)
    if mode == "fused":
        _validate_fused_strip_rows(strip_rows, height)
    g = iir11._geometry(width, height, strip_rows)
    iir11._validate_bool(fused_fma, "fused_fma")
    if type(active_mask) is not int or not 0 <= active_mask <= 7:
        raise ValueError("invalid active_mask")
    n = g["n_values"]
    schedule = schedule_model(mode, width, height, strip_rows)
    commands = schedule["commands"]
    string_fields = {
        "result": "ok", "mode": mode, "input_format": "IIR10IN1",
        "output_format": "raw_f32_le", "verification_surface": "none",
    }
    for key, expected in string_fields.items():
        value = stats.get(key)
        if not isinstance(value, str) or value != expected:
            raise ValueError("stats mismatch for " + key)
    if (type(stats.get("fused_fma")) is not bool
            or stats.get("fused_fma") is not fused_fma):
        raise ValueError("stats mismatch for fused_fma")
    allocs = stats.get("allocs")
    if not isinstance(allocs, list):
        raise ValueError("allocs missing")
    int_fields = {
        "width": width, "height": height, "strip_rows": g["strip_rows"],
        "strip_count": g["strip_count"], "lines": g["lines"],
        "active_mask": active_mask, "output_count": n,
        "output_bytes": n * 4, "commands": commands,
        "barriers": commands + 3, "submissions": 1,
        "allocation_count": len(allocs),
    }
    for key, expected in int_fields.items():
        value = stats.get(key)
        if type(value) is not int or value != expected:
            raise ValueError("stats mismatch for " + key)
    alloc_info = validate_allocations(
        mode, allocs, width, height, strip_rows)
    peak_fields = {
        "device_memory_peak_bytes": sum(alloc_info["measured_allocation_bytes"]),
        "device_local_peak_bytes": alloc_info["measured_device_local_bytes"],
    }
    for key, expected in peak_fields.items():
        value = stats.get(key)
        if type(value) is not int or value != expected:
            raise ValueError("stats mismatch for " + key)
    heaps = stats.get("heaps")
    if not isinstance(heaps, list) or not heaps:
        raise ValueError("heaps missing or empty")
    for heap in heaps:
        if not isinstance(heap, dict):
            raise ValueError("invalid heap entry")
        if type(heap.get("heap_index")) is not int or heap["heap_index"] < 0:
            raise ValueError("invalid heap_index")
        if type(heap.get("size_bytes")) is not int or heap["size_bytes"] < 0:
            raise ValueError("invalid heap size_bytes")
        if type(heap.get("device_local")) is not bool:
            raise ValueError("invalid heap device_local")
        for key in ("heap_usage_bytes", "heap_budget_bytes"):
            if key not in heap:
                raise ValueError("heap field missing: " + key)
            value = heap[key]
            if value is None:
                continue
            if (type(value) not in (int, float)
                    or not math.isfinite(value) or value < 0):
                raise ValueError("invalid heap value for " + key)
    timing = stats.get("timing")
    if not isinstance(timing, dict) or "elapsed_ms" not in timing:
        raise ValueError("timing missing")
    if not isinstance(timing.get("boundary"), str) or \
            timing.get("boundary") != TIMING_BOUNDARY:
        raise ValueError("timing boundary mismatch")
    elapsed = timing["elapsed_ms"]
    if (type(elapsed) not in (int, float)
            or not math.isfinite(elapsed) or elapsed <= 0):
        raise ValueError("invalid elapsed_ms")
    return {
        "model": {
            "geometry": g,
            "requested_allocations": alloc_info["model"],
            "logical_traffic": logical_traffic(
                mode, width, height, strip_rows),
            "expected_commands": commands,
            "expected_barriers": commands + 3,
        },
        "measured": {
            "allocation_bytes": alloc_info["measured_allocation_bytes"],
            "device_memory_peak_bytes": stats["device_memory_peak_bytes"],
            "device_local_peak_bytes": stats["device_local_peak_bytes"],
            "heaps": stats["heaps"],
            "elapsed_ms": timing["elapsed_ms"],
        },
    }


def sffs_plan(strip_rows=PRIMARY_STRIP) -> dict:
    """DIR-12 SFFS fusion-1 plan: S=unfused stream, F=B2/B3 fused only."""
    g = iir11._geometry(WIDTH, HEIGHT, strip_rows)
    _validate_fused_strip_rows(strip_rows, HEIGHT)
    eq = io_equivalence(WIDTH, HEIGHT, strip_rows)
    arms = []
    for i, mode in enumerate(PLAN_ORDER):
        arms.append({
            "position": i + 1,
            "role": "S" if mode == "stream" else "F",
            "mode": mode, "new_process": True,
            "same_input": True, "output_format": eq["output_format"],
            "uploads": eq["full_matches_stream_upload_staging"],
            "downloads_only_output": True,
            "readback_arrays": ["output"],
            "handshake": eq["handshake"],
            "timing_boundary": eq["timing_boundary"],
        })
    return {
        "width": WIDTH, "height": HEIGHT,
        "strip_rows": g["strip_rows"], "strip_count": g["strip_count"],
        "last_strip_rows": g["last_strip_rows"],
        "primary": g["strip_rows"] == PRIMARY_STRIP,
        "order_name": PLAN_NAME,
        "order": list(PLAN_ORDER),
        "arms": arms,
        "legend": {"S": "stream (unfused strip control)",
                   "F": "fused (only B2/B3 same-column fusion)"},
        "control_mode": "stream",
        "fused_mode": "fused",
        "expected_schedule": {
            "S_stream": {"commands": 5 * g["strip_count"],
                         "barriers": 5 * g["strip_count"] + 3,
                         "submissions": 1},
            "F_fused": {"commands": 4 * g["strip_count"],
                        "barriers": 4 * g["strip_count"] + 3,
                        "submissions": 1},
        },
        "bitwise_locked_output_all_arms": True,
        "single_variable": "fused mode changes only B2/B3 same-column fusion "
                           "relative to unfused S; S is the unchanged DIR-11 "
                           "final-output stream control; local f32 "
                           "fstrip[167] array, no extra VkBuffer; upload, "
                           "readback and strip processing order unchanged",
        "io_equivalence": eq,
        "product_default_changed": False,
        "admission_changed": False,
    }


# DIR-11-compatible name retained for callers that used fssf_plan; DIR-12
# PLAN-DIR12 calls this SFFS (S=stream unfused, F=fused B2/B3 only).
fssf_plan = sffs_plan


def fused_study(strip_rows=PRIMARY_STRIP) -> dict:
    """Static DIR-12 dispatch/logical-traffic/spill-risk study (model only)."""
    _validate_fused_strip_rows(strip_rows, HEIGHT)
    small = iir11._geometry(WIDTH, HEIGHT, strip_rows)
    target = iir11._geometry(TARGET_DIMS[0], TARGET_DIMS[1], 167)
    ns, nt = small["strip_count"], target["strip_count"]
    p_s, p_t = small["p_bytes"], target["p_bytes"]
    la_s = local_array_model(strip_rows, WIDTH, HEIGHT)
    la_t = local_array_model(167, TARGET_DIMS[0], TARGET_DIMS[1])
    alloc_small = {
        m: allocations(m, WIDTH, HEIGHT, strip_rows)
        for m in MODES
    }
    alloc_target = {
        m: allocations(m, TARGET_DIMS[0], TARGET_DIMS[1], 167)
        for m in MODES
    }

    def arm(commands_s, commands_t, read_planes, write_planes,
            total_planes, state_s, state_t):
        return {
            "commands_small": commands_s, "commands_target": commands_t,
            "barriers_small": commands_s + 3,
            "barriers_target": commands_t + 3,
            "read_planes": read_planes, "write_planes": write_planes,
            "logical_planes": total_planes,
            "logical_bytes_small": total_planes * p_s,
            "logical_bytes_target": total_planes * p_t,
            "state_traffic_small": state_s,
            "state_traffic_target": state_t,
        }

    s_arm = arm(5 * ns, 5 * nt, 8, 6, 14,
                small["state_traffic_bytes"], target["state_traffic_bytes"])
    x_arm = arm(4 * ns, 4 * nt, 7, 5, 12,
                small["state_traffic_bytes"], target["state_traffic_bytes"])
    x_arm["strip_buffer_traffic_saved_planes"] = 2
    x_arm["local_array_model_small"] = la_s
    x_arm["local_array_model_target"] = la_t
    return {
        "model_only": True,
        "device_measured": False,
        "product_default_changed": False,
        "admission_changed": False,
        "admission_floor_mib": ADMISSION_FLOOR_MIB,
        "prototype_scope": "DIR-12 isolated prototype only; no product "
                           "default, admission floor or engine change",
        "plan_name": PLAN_NAME,
        "plan_order": list(PLAN_ORDER),
        "five_node_scope": FIVE_NODE_SCOPE,
        "small_geometry": small,
        "target_geometry": target,
        "timing_boundary": TIMING_BOUNDARY,
        "allocations_model": {
            "small": {
                m: {
                    "device_requested_bytes":
                        alloc_small[m]["device_requested_bytes"],
                    "staging_requested_bytes":
                        alloc_small[m]["staging_requested_bytes"],
                    "total_requested_bytes":
                        alloc_small[m]["total_requested_bytes"],
                    "scratch_requested_bytes":
                        alloc_small[m]["scratch_requested_bytes"],
                } for m in MODES
            },
            "target": {
                m: {
                    "device_requested_bytes":
                        alloc_target[m]["device_requested_bytes"],
                    "staging_requested_bytes":
                        alloc_target[m]["staging_requested_bytes"],
                    "total_requested_bytes":
                        alloc_target[m]["total_requested_bytes"],
                    "scratch_requested_bytes":
                        alloc_target[m]["scratch_requested_bytes"],
                } for m in MODES
            },
            "stream_matches_fused_vkbuffers": (
                alloc_small["stream"]["entries"] ==
                alloc_small["fused"]["entries"]),
            "model_only": True,
            "measured": False,
        },
        "comparison": {
            "dir11_full_baseline": arm(2, 2, 5, 4, 9, 0, 0),
            "S_unfused_stream": s_arm,
            "F_fused_B2_B3": x_arm,
        },
        "delta_S_to_fused": {
            "commands_small": ns,
            "commands_target": nt,
            "barriers_small": ns,
            "barriers_target": nt,
            "logical_planes": -2,
            "logical_bytes_small": -2 * p_s,
            "logical_bytes_target": -2 * p_t,
            "logical_bytes_target_mib": 2 * p_t / (1 << 20),
            "state_traffic_delta_bytes": 0,
            "vk_allocation_delta_bytes": 0,
        },
        "local_array_model": {"small": la_s, "target": la_t},
        "register_spill_risk": {
            "model_only": True,
            "measured": False,
            "conditional": True,
            "condition": "2P extra traffic only if each effective fstrip "
                         "element is written once and read once through "
                         "device-backed local memory (complete single "
                         "write+read); partial spill or register residency "
                         "is not 2P",
            "declared_array_elements": MAX_FUSED_ROWS,
            "declared_bytes_per_invocation": MAX_FUSED_ROWS * 4,
            "effective_column_channels": {
                "small": la_s["effective_column_channels"],
                "target": la_t["effective_column_channels"]},
            "workgroups_per_b23": {
                "small": la_s["workgroups_per_b23"],
                "target": la_t["workgroups_per_b23"]},
            "launched_invocations_per_b23": {
                "small": la_s["launched_invocations_per_b23"],
                "target": la_t["launched_invocations_per_b23"]},
            "idle_launched_invocations_per_b23": {
                "small": la_s["idle_launched_invocations_per_b23"],
                "target": la_t["idle_launched_invocations_per_b23"]},
            "b23_dispatches_per_strip": 1,
            "b23_dispatch_count": {
                "small": la_s["b23_dispatch_count"],
                "target": la_t["b23_dispatch_count"]},
            "declared_bytes_launched_per_b23": {
                "small": la_s["declared_bytes_launched_per_b23"],
                "target": la_t["declared_bytes_launched_per_b23"]},
            "device_resident_model": "see local_array_model "
                                     "device_resident_model; conditional, "
                                     "not VkDeviceMemory/stats, not additive "
                                     "across sequential B23 dispatches",
            "spill_conditional_extra_traffic_bytes": {
                "small": 2 * p_s, "target": 2 * p_t},
            "spill_conditional_extra_traffic_bytes_condition": "complete "
                "single write+read once through device-backed local memory; "
                "partial spill/register residency is not 2P",
            "spill_cancels_2p_logical_saving": True,
            "spill_cancels_2p_logical_saving_condition": "complete single "
                "write+read once through device-backed local memory; "
                "partial spill/register residency is not 2P",
            "logical_planes_if_spilled": 14,
            "logical_planes_if_spilled_condition": "complete single "
                "write+read once through device-backed local memory; "
                "partial spill/register residency is not 2P",
            "local_memory_absent_from_host_stats": True,
            "requires_disassembly_or_profiler": True,
        },
        "conditions": [
            "B2 forward and B3 backward arithmetic, coefficient order and "
            "old-accumulator read-before-write order stay exact per line",
            "double-float checkpoint/carry low words and bottom seed are "
            "preserved across all strip seams and the tail strip",
            "inactive channels keep the S identity/mix path and zero carry",
            "local f32 fstrip[167] stays register-resident, or the "
            "conditional complete single write+read spill model (2P) is "
            "measured and accepted; partial spill is not 2P and must be "
            "measured separately",
            "host inter-command barriers and bottom-up carry dependency are "
            "retained; no cross-workgroup spin is used",
            "strip_rows <= 167 is enforced before allocation/submission",
        ],
        "falsifiers": [
            "Any final output binary32 word differs from unfused S or full "
            "CPU reference, including signed zero or tail/seam rows.",
            "Local array spills to local/device memory: under the conditional "
            "complete single write+read once model it adds 2P (>=14P), while "
            "partial spill/register residency is not 2P and unknown; latency "
            "worsens relative to unfused S.",
            "State low word dropped, endpoint/tail/seam wrong, accumulation "
            "order fused differently, or old accumulator aliased/overwritten "
            "before read.",
            "Fused mode adds a VkBuffer, full intermediate plane, extra "
            "dispatch, extra barrier or cross-workgroup synchronization.",
            "Logical 12P / 4N figures or illustrative occupancy numbers are "
            "presented as measured device traffic, heap usage or latency.",
        ],
        "untested": [
            "glslangValidator compile and SPIR-V validation of the new fused "
            "shader",
            "driver handling of dynamic local fstrip[167] indexing: register "
            "allocation vs local memory spill, declared vs conditional "
            "device-resident footprint, occupancy, effective 111 vs launched "
            "128 invocations per B23 and 17 idle launched slots at 37x341",
            "GPU final-output bit parity, dispatch/barrier/submit stats and "
            "submit-to-fence latency under the experiment gate",
            "DRAM/L2/local-memory traffic (logical 12P is not a measurement)",
            "target 7008x4672 run (host 1,000,000-pixel cap still rejects it)",
            "strip_rows > 167 (explicitly rejected by fused host/model)",
            "any product default, admission floor or high-end imaging change",
        ],
    }


def dispatch_peak_study(strip_rows=PRIMARY_STRIP) -> dict:
    """DIR-12 alias for fused_study (static model only)."""
    return fused_study(strip_rows)


def failure_conditions() -> dict:
    return {
        "final_output": [
            "Any differing binary32 word, including subnormal or signed-zero, "
            "between CPU final output and full, S (stream) or F (fused) output.",
            "Non-finite output word or truncated/extra output bytes.",
        ],
        "fused_single_variable": [
            "Fused mode allocates a different VkBuffer set, staging size, "
            "output wire, handshake or timing boundary than unfused S.",
            "Fused mode changes arithmetic order, coefficient order, state "
            "words, inactive-channel path or strip_buffer ownership.",
            "Fused mode keeps an extra full intermediate plane or removes a "
            "required inter-command/barrier dependency.",
        ],
        "local_array_spill": [
            "Local f32 fstrip[167] spills to local/device memory: only one "
            "complete single write+read per effective element gives the "
            "conditional 2P (>=14P) model; partial spill or register "
            "residency is not 2P, is unmeasured and is absent from host "
            "VkDeviceMemory stats.",
            "Local array model conflates effective column channels (111 at "
            "37x341) with launched invocations (2 workgroups x 64 = 128, 17 "
            "idle) or declared capacity with conditional device-resident "
            "footprint; each strip has one B23 dispatch and its own effective "
            "amount including the tail strip.",
            "strip_rows > 167 reaches fused dispatch or fstrip index out of "
            "range; host/model must reject before allocation.",
            "Register pressure collapses occupancy or compiler reorders "
            "precise double-float arithmetic.",
        ],
        "stripped_surface": [
            "full allocates or reads vertical_forward_debug/vertical_backward_debug.",
            "S or F (fused) allocates or writes backward_carry_log, or downloads "
            "checkpoints/bottom_forward/backward_carry/debug planes.",
            "full/S/F upload staging, readback staging, handshake or timing "
            "boundary differ from one another.",
        ],
        "barrier_order": [
            "Missing upload/inter-command/compute-to-transfer/transfer-to-host "
            "barrier, missing dependency edge, wrong strip or phase order, "
            "wrong tail range, or timing includes handshake waits.",
            "Fused dispatch count is not 4*N or barrier count is not 4*N+3.",
            "cross_workgroup_sync is missing or not exactly bool False, or "
            "in_shader_barriers is missing or not exactly int 0 (True/1 or "
            "other types rejected).",
        ],
        "low_word_accumulation": [
            "Forward checkpoint or backward carry low word dropped/truncated, "
            "state reset at strip boundary, or old accumulator overwritten "
            "before read.",
            "Final mix fused as fma instead of rounded weight*value then add.",
            "Local fstrip stores wrong value (horizontal instead of forward, "
            "off-by-one row) or tail row skipped.",
        ],
        "alias_sync": [
            "Old accumulator aliases input frame, or fused result aliases "
            "anything other than the in-place old accumulator.",
            "Fused shader uses shared memory/workgroup barrier or "
            "cross-workgroup spin; host barrier/dependency is removed.",
        ],
        "model_vs_measured": [
            "Logical shader traffic, declared/device-resident local-array "
            "bytes, conditional spill estimates or illustrative occupancy "
            "numbers presented as measured DRAM/VkDeviceMemory/heapUsage/"
            "latency.",
            "Product default, admission floor, or other co-high peaks changed "
            "without separate verification.",
        ],
    }


def interface_list() -> dict:
    """Structured DIR-12 deliverable interface list (static, no device run)."""
    la = local_array_model(PRIMARY_STRIP, WIDTH, HEIGHT)
    return {
        "directory": "scripts/inference-study/isnet/vram/iir12/",
        "files": {
            "host": "iir12/iir12_vulkan.cpp",
            "fused_shader": "iir12/iir12_vertical_fused.comp",
            "readme": "iir12/README.md",
            "model": "iir12.py",
            "tests": "test_iir12.py",
            "reused_from_dir11": [
                "iir11/iir11_horizontal.comp",
                "iir11/iir11_vertical_full.comp",
                "iir11/iir11_vertical_stream.comp",
                "iir11.py",
            ],
        },
        "cli": "iir12_vulkan <full|stream|fused> --input <in.bin> "
               "--output <out.bin> [--spv-dir <dir>] [--stats <stats.json>]",
        "cli_aliases": {"S": "stream", "F": "fused"},
        "modes": {
            "full": "optional unchanged DIR-11 full-frame baseline, "
                    "2 dispatches, 9P (not a DIR-12 SFFS arm)",
            "stream": "S: unchanged DIR-11 unfused checkpoint/recompute "
                      "control, 5*N dispatches, 14P",
            "fused": "F: only B2/B3 same-column fusion with local f32 "
                     "fstrip[167], 4*N dispatches, 12P; strip_rows <= 167",
        },
        "fusion_plan": {"name": PLAN_NAME, "order": list(PLAN_ORDER),
                        "S": "stream unfused control",
                        "F": "fused B2/B3 only"},
        "input_wire": "IIR10IN1 unchanged (136 B header + frame[n] + old_acc[n])",
        "output_wire": "raw little-endian f32[n] for all modes; no header, "
                       "no debug planes, no checkpoint/carry/state readback",
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "timing_boundary": TIMING_BOUNDARY,
        "stats_fields": [
            "result", "mode", "input_file", "output_file", "width", "height",
            "strip_rows", "strip_count", "lines", "active_mask", "fused_fma",
            "input_format", "output_format", "output_count", "output_bytes",
            "commands", "barriers", "submissions", "verification_surface",
            "device_name", "vendor_id", "api_version", "queue_family_index",
            "memory_type_device_local", "memory_type_staging",
            "device_memory_peak_bytes", "device_local_peak_bytes",
            "allocation_count", "allocs", "heap_usage_supported",
            "heap_usage_is_peak", "heap_usage_snapshot_note",
            "memory_budget_extension_enabled", "heaps", "timing",
        ],
        "expected_commands": {"full": 2, "stream": "5*N", "fused": "4*N"},
        "expected_barriers": "commands + 3",
        "submissions": 1,
        "allocations": {
            "full": ["coeffs", "input_frame", "old_acc_inplace",
                     "horizontal_plane", "output_plane", "staging_upload",
                     "staging_readback"],
            "stream": ["coeffs", "input_frame", "old_acc_inplace",
                       "strip_buffer", "forward_checkpoints", "bottom_forward",
                       "backward_carry_slot", "staging_upload",
                       "staging_readback"],
            "fused": "same VkBuffer list as stream; f32 fstrip[167] is "
                     "shader-private, not a VkBuffer allocation or stats entry; "
                     "one B23 dispatch per strip, 111 effective column "
                     "channels vs 2x64=128 launched invocations (17 idle); "
                     "declared and conditional device-resident footprints are "
                     "separated in local_array_model",
        },
        "python_api": [
            "run_full_output", "run_stream_output", "run_fused_output",
            "input_arrays", "final_case", "encode_input", "pack_output",
            "unpack_output", "compare_output", "compare_f32",
            "effective_coefficients", "allocations", "logical_traffic",
            "local_array_model", "io_equivalence", "fssf_plan",
            "sffs_plan",
            "schedule_model", "validate_schedule", "validate_allocations",
            "validate_measured_stats", "fused_study", "dispatch_peak_study",
            "failure_conditions", "interface_list",
        ],
        "model_vs_measured": {
            "model": [
                "logical full-plane reads/writes (9P/14P/12P), state traffic",
                "requested VkBuffer sizes and allocation order",
                "dispatch/barrier/submission counts and dependency order",
                "fstrip local-array: effective 111 column channels vs 2x64=128 "
                "launched invocations per B23 (17 idle), per-strip/tail "
                "effective amounts, declared capacity vs conditional "
                "device-resident footprint, conditional complete single "
                "write+read once 2P spill model and illustrative "
                "register/occupancy numbers",
            ],
            "measured": [
                "actual VkDeviceMemory allocation bytes and peaks",
                "VK_EXT_memory_budget heapUsage/budget snapshot",
                "submit-to-fence elapsed_ms",
                "observed commands/barriers/submissions in stats",
            ],
            "unmeasured": [
                "DRAM/L2/local-memory traffic",
                "register allocation/spill and occupancy",
                "GPU bitwise parity and latency",
            ],
        },
        "primary_geometry": {
            "width": WIDTH, "height": HEIGHT, "strip_rows": PRIMARY_STRIP,
            "strip_count": 3, "last_strip_rows": 7,
        },
        "local_array_summary": {
            "effective_column_channels": la["effective_column_channels"],
            "workgroups_per_b23": la["workgroups_per_b23"],
            "launched_invocations_per_b23":
                la["launched_invocations_per_b23"],
            "idle_launched_invocations_per_b23":
                la["idle_launched_invocations_per_b23"],
            "b23_dispatches_per_strip": la["b23_dispatches_per_strip"],
            "b23_dispatch_count": la["b23_dispatch_count"],
            "declared_bytes_per_invocation":
                la["declared_bytes_per_invocation"],
            "declared_bytes_launched_per_b23":
                la["declared_bytes_launched_per_b23"],
            "declared_bytes_effective_per_b23":
                la["declared_bytes_effective_lines"],
            "declared_bytes_idle_per_b23":
                la["declared_bytes_idle_per_b23"],
            "tail_strip_effective_bytes":
                la["strips"][-1]["effective_fstrip_bytes"],
            "device_resident_conditional":
                la["device_resident_model"]["conditional"],
            "spill_2p_conditional": la["spill_model"]["conditional"],
            "spill_condition": la["spill_condition"],
        },
        "not_run_in_this_task": [
            "no tests, no compiler, no GPU/device, no network, no commit/push",
        ],
    }
