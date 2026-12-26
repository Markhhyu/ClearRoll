"""DIR-10 CPU FP32 reference and checkpoint/recompute dataflow (pure stdlib).

Executable CPU model of the Vulkan shader arithmetic:
  * ``spk_iir_h_tiled.comp`` / ``spk_iir_df_acc.comp`` double-float
    recurrence using precise FP32 operations and optional fused-FMA two_prod
    (``spk_split_product.glsl`` fallback).
  * full-frame horizontal-then-vertical IIR component (``run_full_component``);
  * one intermediate mixture component with checkpoint/recompute row strips
    and in-place old-accumulator result (``run_checkpoint_component``).

All arrays are row-major interleaved RGB float32 in Python lists; every
operation is rounded to binary32 with ``struct``.  Small deterministic cases
can be exported as JSON or a binary float32 bundle for GPU prototype checks
(``make_case``, ``export_json``, ``pack_binary``, ``compare_f32``).
No device, file I/O, network, product or admission change is involved.
"""

from __future__ import annotations

import json
import math
import random
import struct

_F32 = struct.Struct("<f")
_U32 = struct.Struct("<I")
_BIN_MAGIC = b"IIR10BIN"
_BIN_VERSION = 1
_SIGMAS_DEFAULT = (3.2, 6.0, 10.0)
_ACTIVE_DEFAULT = (True, True, True)
_WEIGHT_DEFAULT = (0.25, 0.5, 0.75)
_FAULTS = ("reset_state_at_strip", "tail_one_row_short",
           "forward_into_old_acc", "drop_forward_state_lo",
           "drop_backward_carry_lo")


def f32(value) -> float:
    """Round a finite Python number to IEEE binary32; reject overflow/NaN/Inf."""
    if type(value) is bool or not isinstance(value, (int, float)):
        raise ValueError("f32 expects a number")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError("float32 overflow")
    if not math.isfinite(number):
        raise ValueError("non-finite float32 value")
    try:
        result = _F32.unpack(_F32.pack(number))[0]
    except OverflowError:
        raise ValueError("float32 overflow")
    if not math.isfinite(result):
        raise ValueError("float32 overflow")
    return result


def mix_accumulate(old_accumulator, weight, value) -> float:
    """Final precise mixture step: round weight*value, then add old_acc."""
    old_v = f32(old_accumulator)
    prod = f32(f32(weight) * f32(value))
    return f32(old_v + prod)


def _fadd(a: float, b: float) -> float:
    return f32(a + b)


def _fsub(a: float, b: float) -> float:
    return f32(a - b)


def _fmul(a: float, b: float) -> float:
    return f32(a * b)


def _two_sum(a: float, b: float):
    s = _fadd(a, b)
    bb = _fsub(s, a)
    e = _fadd(_fsub(a, _fsub(s, bb)), _fsub(b, bb))
    return (s, e)


def _quick_two_sum(a: float, b: float):
    s = _fadd(a, b)
    e = _fsub(b, _fsub(s, a))
    return (s, e)


def _split_product(a: float, b: float):
    """GLSL spk_split_product: error-free product without fma."""
    p = _fmul(a, b)
    ca = _fmul(4097.0, a)
    ahi = _fsub(ca, _fsub(ca, a))
    alo = _fsub(a, ahi)
    cb = _fmul(4097.0, b)
    bhi = _fsub(cb, _fsub(cb, b))
    blo = _fsub(b, bhi)
    e = _fsub(_fmul(ahi, bhi), p)
    e = _fadd(e, _fmul(ahi, blo))
    e = _fadd(e, _fmul(alo, bhi))
    e = _fadd(e, _fmul(alo, blo))
    return (p, e)


def _two_prod(a: float, b: float, fused: bool):
    p = _fmul(a, b)
    if fused:
        # a,b are exact binary32 values; a*b is exact in binary64
        # (48-bit significand), so a*b-p rounded once to binary32 equals fma.
        return (p, f32(a * b - p))
    return _split_product(a, b)


def _df_add(a, b):
    s = _two_sum(a[0], b[0])
    t = _two_sum(a[1], b[1])
    lo = _fadd(s[1], t[0])
    s = _quick_two_sum(s[0], lo)
    final_lo = _fadd(s[1], t[1])
    return _quick_two_sum(s[0], final_lo)


def _df_mul(a, b, fused: bool):
    p = _two_prod(a[0], b[0], fused)
    cross = _fadd(_fmul(a[0], b[1]), _fmul(a[1], b[0]))
    lo = _fadd(p[1], cross)
    return _quick_two_sum(p[0], lo)


def _df_mul_f(a, b: float, fused: bool):
    p = _two_prod(a[0], b, fused)
    lo = _fadd(p[1], _fmul(a[1], b))
    return _quick_two_sum(p[0], lo)


def yvv_coeffs(sigma: float):
    """engine/src/core/numeric.cpp:94-106 (double precision coefficients)."""
    if type(sigma) is bool or not isinstance(sigma, (int, float)):
        raise ValueError("invalid sigma")
    try:
        sigma = float(sigma)
    except OverflowError:
        raise ValueError("invalid sigma")
    if not math.isfinite(sigma) or sigma < 0.0:
        raise ValueError("invalid sigma")
    if sigma >= 2.5:
        q = 0.98711 * sigma - 0.96330
    else:
        q = 3.97156 - 4.14554 * math.sqrt(1.0 - 0.26891 * sigma)
    q2 = q * q
    q3 = q2 * q
    b0 = 1.57825 + 2.44413 * q + 1.4281 * q2 + 0.422205 * q3
    b1 = 2.44413 * q + 2.85619 * q2 + 1.26661 * q3
    b2 = -(1.4281 * q2 + 1.26661 * q3)
    b3 = 0.422205 * q3
    if not all(math.isfinite(x) for x in (q, q2, q3, b0, b1, b2, b3)):
        raise ValueError("non-finite coefficient intermediate")
    if b0 == 0.0:
        raise ValueError("zero coefficient denominator")
    coeffs = (
        1.0 - (b1 + b2 + b3) / b0,
        b1 / b0,
        b2 / b0,
        b3 / b0,
    )
    if not all(math.isfinite(x) for x in coeffs):
        raise ValueError("non-finite coefficient")
    return coeffs


def _split_double(value: float):
    hi = f32(value)
    lo = f32(float(value) - float(hi))
    return (hi, lo)


def _validate_bool(value, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be bool")
    return value


def _validate_dimensions(width, height):
    for name, value in (("width", width), ("height", height)):
        if type(value) is not int or value <= 0:
            raise ValueError(f"invalid {name}")


def _validate_sigmas(sigmas):
    if type(sigmas) not in (tuple, list) or len(sigmas) != 3:
        raise ValueError("sigmas must be length 3")
    out = []
    for sigma in sigmas:
        finite_sigma = False
        if type(sigma) in (int, float):
            try:
                finite_sigma = math.isfinite(sigma)
            except OverflowError:
                finite_sigma = False
        if not finite_sigma or sigma < 0.0:
            raise ValueError("invalid sigma")
        out.append(float(sigma))
    return out


def _validate_active(active):
    if type(active) not in (tuple, list) or len(active) != 3:
        raise ValueError("active must be length 3")
    return [_validate_bool(value, "active") for value in active]


def _validate_weight(weight):
    if weight is None:
        return [f32(1.0), f32(1.0), f32(1.0)]
    if type(weight) not in (tuple, list) or len(weight) != 3:
        raise ValueError("weight must be length 3")
    out = []
    for value in weight:
        finite_value = False
        if type(value) in (int, float):
            try:
                finite_value = math.isfinite(value)
            except OverflowError:
                finite_value = False
        if not finite_value:
            raise ValueError("invalid weight")
        out.append(f32(value))
    return out


def _validate_strip_rows(strip_rows, height):
    if type(strip_rows) is not int or not 1 <= strip_rows <= height:
        raise ValueError("invalid strip_rows")
    return strip_rows


def _validate_buffer(values, width, height, name: str):
    n = width * height * 3
    if type(values) not in (list, tuple) or len(values) != n:
        raise ValueError(f"{name} length must be {n}")
    out = []
    for value in values:
        finite_value = False
        if type(value) in (int, float):
            try:
                finite_value = math.isfinite(value)
            except OverflowError:
                finite_value = False
        if not finite_value:
            raise ValueError(f"{name} contains invalid value")
        out.append(f32(value))
    return out


def _prepare_coefficients(sigmas, active):
    active_eff = []
    coeffs = []
    for c in range(3):
        is_on = bool(active[c] and sigmas[c] > 0.0)
        active_eff.append(is_on)
        if is_on:
            vals = yvv_coeffs(sigmas[c])
            coeffs.append([_split_double(v) for v in vals])
        else:
            coeffs.append([(0.0, 0.0)] * 4)
    return coeffs, active_eff


def _coeffs_flat(coeffs):
    flat = []
    for c in range(3):
        row = []
        for pair in coeffs[c]:
            row.extend([pair[0], pair[1]])
        flat.append(row)
    return flat


def effective_coefficients(sigmas, active) -> dict:
    """Return the 24 effective f32 coefficient words and active_effective."""
    sigmas_v = _validate_sigmas(sigmas)
    active_v = _validate_active(active)
    coeffs, active_eff = _prepare_coefficients(sigmas_v, active_v)
    return {
        "coefficients": _coeffs_flat(coeffs),
        "active_effective": list(active_eff),
    }


def _horizontal_plane(frame, width, height, coeffs, active_eff, weight,
                      fused_fma: bool, accumulator=None):
    """Horizontal IIR pass (tiled shader arithmetic; accumulate at final write)."""
    out = [0.0] * len(frame)
    for y in range(height):
        row_base = y * width * 3
        for c in range(3):
            B, B1, B2, B3 = coeffs[c]
            if not active_eff[c]:
                for x in range(width):
                    idx = row_base + x * 3 + c
                    val = frame[idx]
                    if accumulator is not None:
                        val = mix_accumulate(accumulator[idx], weight[c], val)
                    out[idx] = val
                continue
            w1 = w2 = w3 = (frame[row_base + c], 0.0)
            for x in range(width):
                idx = row_base + x * 3 + c
                v = _df_mul_f(B, frame[idx], fused_fma)
                v = _df_add(v, _df_mul(B1, w1, fused_fma))
                v = _df_add(v, _df_mul(B2, w2, fused_fma))
                v = _df_add(v, _df_mul(B3, w3, fused_fma))
                out[idx] = v[0]
                w3, w2, w1 = w2, w1, v
            xn = out[row_base + (width - 1) * 3 + c]
            y1 = y2 = y3 = (xn, 0.0)
            for x in range(width - 1, -1, -1):
                idx = row_base + x * 3 + c
                v = _df_mul_f(B, out[idx], fused_fma)
                v = _df_add(v, _df_mul(B1, y1, fused_fma))
                v = _df_add(v, _df_mul(B2, y2, fused_fma))
                v = _df_add(v, _df_mul(B3, y3, fused_fma))
                val = v[0]
                if accumulator is not None:
                    val = mix_accumulate(accumulator[idx], weight[c], val)
                out[idx] = val
                y3, y2, y1 = y2, y1, v
    return out


def _vertical_plane(source, width, height, coeffs, active_eff, weight,
                    fused_fma: bool, accumulator=None, capture_forward=False,
                    capture_backward=False, capture_states=False):
    n = len(source)
    out = [0.0] * n
    fwd_plane = [0.0] * n if capture_forward else None
    bwd_plane = [0.0] * n if capture_backward else None
    stride = width * 3
    state_len = width * 3 * 6
    fwd_rows = None
    bwd_rows = None
    if capture_states:
        fwd_rows = [[0.0] * state_len for _ in range(height)]
        bwd_rows = [[0.0] * state_len for _ in range(height)]
    for x in range(width):
        base = x * 3
        for c in range(3):
            B, B1, B2, B3 = coeffs[c]
            if not active_eff[c]:
                idx = base + c
                for y in range(height):
                    val = source[idx]
                    if accumulator is not None:
                        val = mix_accumulate(accumulator[idx], weight[c], val)
                    out[idx] = val
                    if fwd_plane is not None:
                        fwd_plane[idx] = source[idx]
                    if bwd_plane is not None:
                        bwd_plane[idx] = source[idx]
                    idx += stride
                continue
            start = base + c
            line = x * 3 + c
            off = line * 6
            w1 = w2 = w3 = (source[start], 0.0)
            idx = start
            for y in range(height):
                v = _df_mul_f(B, source[idx], fused_fma)
                v = _df_add(v, _df_mul(B1, w1, fused_fma))
                v = _df_add(v, _df_mul(B2, w2, fused_fma))
                v = _df_add(v, _df_mul(B3, w3, fused_fma))
                out[idx] = v[0]
                if fwd_plane is not None:
                    fwd_plane[idx] = v[0]
                w3, w2, w1 = w2, w1, v
                if fwd_rows is not None:
                    row = fwd_rows[y]
                    row[off: off + 6] = [
                        w1[0], w1[1], w2[0], w2[1], w3[0], w3[1]]
                idx += stride
            last = start + (height - 1) * stride
            xn = out[last]
            y1 = y2 = y3 = (xn, 0.0)
            idx = last
            for y in range(height - 1, -1, -1):
                v = _df_mul_f(B, out[idx], fused_fma)
                v = _df_add(v, _df_mul(B1, y1, fused_fma))
                v = _df_add(v, _df_mul(B2, y2, fused_fma))
                v = _df_add(v, _df_mul(B3, y3, fused_fma))
                if bwd_plane is not None:
                    bwd_plane[idx] = v[0]
                if accumulator is not None:
                    out[idx] = mix_accumulate(
                        accumulator[idx], weight[c], v[0])
                else:
                    out[idx] = v[0]
                y3, y2, y1 = y2, y1, v
                if bwd_rows is not None:
                    row = bwd_rows[y]
                    row[off: off + 6] = [
                        y1[0], y1[1], y2[0], y2[1], y3[0], y3[1]]
                idx -= stride
    return {"output": out, "forward_plane": fwd_plane,
            "backward_plane": bwd_plane,
            "forward_state_rows": fwd_rows,
            "backward_state_rows": bwd_rows}


def run_full_component(frame, width, height, sigmas, active, weight=None,
                       accumulator=None, *, fused_fma: bool = True,
                       axis_order: str = "hv",
                       trace_states: bool = False) -> dict:
    """Full-frame CPU component; axis_order='vh' is a negative control only."""
    _validate_dimensions(width, height)
    sigmas_v = _validate_sigmas(sigmas)
    active_v = _validate_active(active)
    weight_v = _validate_weight(weight)
    _validate_bool(fused_fma, "fused_fma")
    _validate_bool(trace_states, "trace_states")
    if axis_order not in ("hv", "vh"):
        raise ValueError("axis_order must be 'hv' or 'vh'")
    if trace_states and axis_order != "hv":
        raise ValueError("trace_states requires axis_order='hv'")
    if accumulator is not None and accumulator is frame:
        raise ValueError("old accumulator aliases input frame")
    frame_f = _validate_buffer(frame, width, height, "frame")
    acc_f = None
    if accumulator is not None:
        acc_f = _validate_buffer(accumulator, width, height, "accumulator")
    coeffs, active_eff = _prepare_coefficients(sigmas_v, active_v)
    if axis_order == "hv":
        horiz = _horizontal_plane(frame_f, width, height, coeffs, active_eff,
                                  weight_v, fused_fma, accumulator=None)
        vres = _vertical_plane(horiz, width, height, coeffs, active_eff,
                               weight_v, fused_fma, accumulator=acc_f,
                               capture_forward=True, capture_backward=True,
                               capture_states=trace_states)
        return {
            "output": vres["output"],
            "horizontal_plane": horiz,
            "vertical_forward_plane": vres["forward_plane"],
            "vertical_backward_plane": vres["backward_plane"],
            "vertical_forward_state_rows": vres["forward_state_rows"],
            "vertical_backward_state_rows": vres["backward_state_rows"],
            "first_axis_plane": horiz,
            "second_axis_plane": vres["output"],
            "axis_order": "hv",
            "coefficients": _coeffs_flat(coeffs),
            "active_effective": list(active_eff),
            "weight": list(weight_v),
        }
    vfirst = _vertical_plane(frame_f, width, height, coeffs, active_eff,
                             weight_v, fused_fma, accumulator=None,
                             capture_forward=True)
    hfinal = _horizontal_plane(vfirst["output"], width, height, coeffs,
                               active_eff, weight_v, fused_fma,
                               accumulator=acc_f)
    return {
        "output": hfinal,
        "horizontal_plane": hfinal,
        "vertical_forward_plane": vfirst["forward_plane"],
        "vertical_backward_plane": None,
        "vertical_forward_state_rows": None,
        "vertical_backward_state_rows": None,
        "first_axis_plane": vfirst["output"],
        "second_axis_plane": hfinal,
        "axis_order": "vh",
        "coefficients": _coeffs_flat(coeffs),
        "active_effective": list(active_eff),
        "weight": list(weight_v),
    }


def iir_full(frame, width, height, sigmas, active, weight=None,
             accumulator=None, *, fused_fma: bool = True) -> list:
    return run_full_component(
        frame, width, height, sigmas, active, weight, accumulator,
        fused_fma=fused_fma)["output"]


def _initial_vertical_state(hstrip, width, height, coeffs, active_eff):
    lines = width * 3
    state = [0.0] * (lines * 6)
    for x in range(width):
        for c in range(3):
            if not active_eff[c]:
                continue
            line = x * 3 + c
            x0 = hstrip[x * 3 + c]  # top strip row 0, column x, channel c
            state[line * 6: line * 6 + 6] = [x0, 0.0, x0, 0.0, x0, 0.0]
    return state


def run_checkpoint_component(frame, width, height, sigmas, active, weight,
                             accumulator, *, strip_rows: int = 17,
                             fused_fma: bool = True,
                             inplace_accumulator: bool = True,
                             fault: str | None = None) -> dict:
    """Execute one intermediate component with checkpoint/recompute strips."""
    _validate_dimensions(width, height)
    sigmas_v = _validate_sigmas(sigmas)
    active_v = _validate_active(active)
    weight_v = _validate_weight(weight)
    _validate_bool(fused_fma, "fused_fma")
    _validate_bool(inplace_accumulator, "inplace_accumulator")
    strip_rows = _validate_strip_rows(strip_rows, height)
    if fault is not None and fault not in _FAULTS:
        raise ValueError("unknown fault")
    if accumulator is None:
        raise ValueError("intermediate component requires old accumulator")
    if accumulator is frame:
        raise ValueError("old accumulator aliases input frame")
    frame_f = _validate_buffer(frame, width, height, "frame")
    acc_initial = _validate_buffer(accumulator, width, height, "accumulator")
    if inplace_accumulator:
        if not isinstance(accumulator, list):
            raise ValueError("in-place result needs list accumulator")
        accumulator[:] = acc_initial
        acc_work = accumulator
    else:
        acc_work = list(acc_initial)
    coeffs, active_eff = _prepare_coefficients(sigmas_v, active_v)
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

    # Phase A: top-down horizontal strip + vertical forward checkpoint pass.
    for strip in range(n):
        y0 = strip * strip_rows
        y1 = min(y0 + strip_rows, height)
        rows = y1 - y0
        hstrip = _horizontal_plane(
            frame_f[y0 * width * 3:y1 * width * 3], width, rows,
            coeffs, active_eff, weight_v, fused_fma)
        reset = fault == "reset_state_at_strip"
        if strip == 0 or reset:
            state = _initial_vertical_state(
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
                    v = _df_mul_f(B, hstrip[idx], fused_fma)
                    v = _df_add(v, _df_mul(B1, w1, fused_fma))
                    v = _df_add(v, _df_mul(B2, w2, fused_fma))
                    v = _df_add(v, _df_mul(B3, w3, fused_fma))
                    w3, w2, w1 = w2, w1, v
                    last_v = v
                state[off: off + 6] = [w1[0], w1[1], w2[0], w2[1],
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

    # Phase B: bottom-up recompute horizontal/vertical forward, backward into acc.
    for strip in range(n - 1, -1, -1):
        y0 = strip * strip_rows
        y1 = min(y0 + strip_rows, height)
        rows = y1 - y0
        hstrip = _horizontal_plane(
            frame_f[y0 * width * 3:y1 * width * 3], width, rows,
            coeffs, active_eff, weight_v, fused_fma)
        fstrip = list(hstrip)  # inactive channels stay horizontal/identity input
        reset = fault == "reset_state_at_strip"
        if strip == 0 or reset:
            fwd_state = _initial_vertical_state(
                hstrip, width, rows, coeffs, active_eff)
        else:
            fwd_state = list(checkpoints[strip - 1])
            traffic["checkpoint_read_bytes"] += state_bytes
        for x in range(width):
            for c in range(3):
                if not active_eff[c]:
                    continue
                B, B1, B2, B3 = coeffs[c]
                line = x * 3 + c
                off = line * 6
                w1 = (fwd_state[off], fwd_state[off + 1])
                w2 = (fwd_state[off + 2], fwd_state[off + 3])
                w3 = (fwd_state[off + 4], fwd_state[off + 5])
                for yy in range(rows):
                    idx = ((yy * width) + x) * 3 + c
                    v = _df_mul_f(B, hstrip[idx], fused_fma)
                    v = _df_add(v, _df_mul(B1, w1, fused_fma))
                    v = _df_add(v, _df_mul(B2, w2, fused_fma))
                    v = _df_add(v, _df_mul(B3, w3, fused_fma))
                    fstrip[idx] = v[0]
                    w3, w2, w1 = w2, w1, v
        if fault == "forward_into_old_acc":
            # Negative control: overwrite old accumulator with forward plane.
            for yy in range(rows):
                src_base = yy * width * 3
                dst_base = (y0 + yy) * width * 3
                acc_work[dst_base:dst_base + width * 3] = \
                    fstrip[src_base:src_base + width * 3]
        if strip == n - 1:
            traffic["bottom_seed_read_bytes"] += bottom_bytes
            bwd_state = [0.0] * (lines * 6)
            if not reset:
                for x in range(width):
                    for c in range(3):
                        if not active_eff[c]:
                            continue
                        line = x * 3 + c
                        xn = bottom_forward[line]
                        bwd_state[line * 6: line * 6 + 6] = [
                            xn, 0.0, xn, 0.0, xn, 0.0]
            else:
                for x in range(width):
                    for c in range(3):
                        if not active_eff[c]:
                            continue
                        line = x * 3 + c
                        xn = fstrip[((rows - 1) * width + x) * 3 + c]
                        bwd_state[line * 6: line * 6 + 6] = [
                            xn, 0.0, xn, 0.0, xn, 0.0]
        else:
            if reset:
                bwd_state = [0.0] * (lines * 6)
                for x in range(width):
                    for c in range(3):
                        if not active_eff[c]:
                            continue
                        line = x * 3 + c
                        xn = fstrip[((rows - 1) * width + x) * 3 + c]
                        bwd_state[line * 6: line * 6 + 6] = [
                            xn, 0.0, xn, 0.0, xn, 0.0]
            else:
                bwd_state = list(backward_carries[strip])
                traffic["backward_carry_read_bytes"] += state_bytes
        for x in range(width):
            for c in range(3):
                B, B1, B2, B3 = coeffs[c]
                if not active_eff[c]:
                    for yy in range(rows):
                        idx = ((yy * width) + x) * 3 + c
                        full_idx = ((y0 + yy) * width + x) * 3 + c
                        old_val = acc_work[full_idx]
                        acc_work[full_idx] = mix_accumulate(
                            old_val, weight_v[c], fstrip[idx])
                    continue
                line = x * 3 + c
                off = line * 6
                y1v = (bwd_state[off], bwd_state[off + 1])
                y2v = (bwd_state[off + 2], bwd_state[off + 3])
                y3v = (bwd_state[off + 4], bwd_state[off + 5])
                y_start = rows - 1
                if fault == "tail_one_row_short" and strip == n - 1:
                    y_start -= 1
                for yy in range(y_start, -1, -1):
                    idx = ((yy * width) + x) * 3 + c
                    full_idx = ((y0 + yy) * width + x) * 3 + c
                    v = _df_mul_f(B, fstrip[idx], fused_fma)
                    v = _df_add(v, _df_mul(B1, y1v, fused_fma))
                    v = _df_add(v, _df_mul(B2, y2v, fused_fma))
                    v = _df_add(v, _df_mul(B3, y3v, fused_fma))
                    old_val = acc_work[full_idx]
                    acc_work[full_idx] = mix_accumulate(
                        old_val, weight_v[c], v[0])
                    y3v, y2v, y1v = y2v, y1v, v
                bwd_state[off: off + 6] = [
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
        "dispatches_emulated": 5 * n,
        "fault": fault,
        "fused_fma": bool(fused_fma),
    }


def compare_f32(actual, expected) -> dict:
    """Bitwise binary32 comparison; non-finite values are rejected."""
    if len(actual) != len(expected):
        raise ValueError("length mismatch")
    mismatch_count = 0
    first_mismatch = None
    max_abs = 0.0
    for index, (a, b) in enumerate(zip(actual, expected)):
        af = f32(a)
        bf = f32(b)
        if _F32.pack(af) != _F32.pack(bf):
            mismatch_count += 1
            if first_mismatch is None:
                first_mismatch = index
        diff = abs(af - bf)
        if diff > max_abs:
            max_abs = diff
    return {
        "count": len(actual),
        "exact": mismatch_count == 0,
        "mismatch_count": mismatch_count,
        "first_mismatch": first_mismatch,
        "max_abs_diff": max_abs,
    }


def pack_f32(values) -> bytes:
    vals = [f32(value) for value in values]
    return struct.pack(f"<{len(vals)}f", *vals) if vals else b""


def unpack_f32(data: bytes) -> list:
    if len(data) % 4:
        raise ValueError("invalid float32 byte length")
    count = len(data) // 4
    if count == 0:
        return []
    return list(struct.unpack(f"<{count}f", data))


def _make_pattern(length, pattern, seed, offset=0):
    if pattern not in ("ramp", "alternating", "mixed", "impulse"):
        raise ValueError("unknown pattern")
    rng = random.Random(seed * 1009 + offset)
    if pattern == "ramp":
        vals = [f32(((i % 23) - 11) / 3.0 + offset * 0.25)
                for i in range(length)]
    elif pattern == "alternating":
        vals = [f32((1.0 if (i // 3) % 2 else -1.0) + offset * 0.125)
                for i in range(length)]
    elif pattern == "impulse":
        vals = [f32(0.0)] * length
        for i in range(0, length, 17):
            vals[i] = f32(1.0 if (i // 17) % 2 == 0 else -1.0)
    else:
        vals = [f32(rng.uniform(-2.5, 2.5)) for _ in range(length)]
        specials = [
            0.0, -0.0, 1.0, -1.0, 1e18, -1e18, 1e-18, -1e-18,
            math.ldexp(1.0, -140), -math.ldexp(1.0, -140),
        ]
        anchors = [0, min(1, length - 1), length // 2, length - 1]
        for j, value in enumerate(specials):
            if length:
                vals[(j * 7 + anchors[j % len(anchors)]) % length] = f32(value)
    return vals


def _export_plan(height, strip_rows):
    n = (height + strip_rows - 1) // strip_rows
    steps = []

    def add(phase, strip, y0, y1, deps, uses, writes, **extra):
        index = len(steps)
        item = {
            "step": index, "phase": phase, "strip": strip,
            "y0": y0, "y1": y1, "depends_on": list(deps),
            "uses": list(uses), "writes": list(writes),
            "barrier_before": index > 0,
        }
        item.update(extra)
        steps.append(item)
        return index

    a1 = []
    a2 = []
    for i in range(n):
        y0 = i * strip_rows
        y1 = min(y0 + strip_rows, height)
        a1_i = add("A1_horizontal_strip", i, y0, y1,
                   [a2[i - 1]] if i > 0 else [],
                   ["src", "strip_buffer"], ["strip_H"])
        a1.append(a1_i)
        read = "top_seed_x0" if i == 0 else f"checkpoint_top_{i}"
        write = f"checkpoint_top_{i + 1}" if i < n - 1 else "bottom_forward_xn"
        a2_i = add("A2_vertical_forward_checkpoint", i, y0, y1,
                   [a1_i] + ([a2[i - 1]] if i > 0 else []),
                   ["strip_H", read], [write],
                   forward_state_read=read, writes_full_forward_plane=False)
        a2.append(a2_i)
    b1 = {}
    b2 = {}
    b3 = {}
    for i in range(n - 1, -1, -1):
        y0 = i * strip_rows
        y1 = min(y0 + strip_rows, height)
        prev = [b3[i + 1]] if b3 else [a2[-1]]
        b1_i = add("B1_horizontal_recompute", i, y0, y1, prev,
                   ["src", "strip_buffer"], ["strip_H"], pass_number=2)
        b1[i] = b1_i
        read = "top_seed_x0" if i == 0 else f"checkpoint_top_{i}"
        b2_i = add("B2_vertical_forward_recompute", i, y0, y1,
                   [b1_i] + ([a2[i - 1]] if i > 0 else []),
                   ["strip_H", read], ["strip_F"],
                   forward_state_read=read, in_place_on_strip_buffer=True)
        b2[i] = b2_i
        if i == n - 1:
            back_read = "bottom_forward_xn"
            back_dep = a2[-1]
        else:
            back_read = f"backward_carry_to_strip_{i}"
            back_dep = b3[i + 1]
        back_write = f"backward_carry_to_strip_{i - 1}" if i > 0 else None
        writes = ["old_acc_result_inplace"] + ([back_write] if back_write else [])
        b3_i = add("B3_vertical_backward_accumulate", i, y0, y1,
                   [b2_i, back_dep], ["strip_F", "old_acc", back_read],
                   writes, accumulates_precise=True,
                   backward_seed=("bottom_forward_xn" if i == n - 1
                                  else "carried_y1_y2_y3"),
                   backward_state_read=back_read,
                   backward_state_write=back_write,
                   backward_carry_physical_slot="backward_carry_slot",
                   output_aliases_old_acc=True)
        b3[i] = b3_i
    return steps


def make_case(width: int = 17, height: int = 11, *, strip_rows: int = 5,
              sigmas=_SIGMAS_DEFAULT, active=_ACTIVE_DEFAULT,
              weight=_WEIGHT_DEFAULT, pattern: str = "mixed", seed: int = 2026,
              fused_fma: bool = True, frame=None, accumulator=None) -> dict:
    """Build a small deterministic GPU-verifiable case from CPU execution."""
    _validate_dimensions(width, height)
    strip_rows = _validate_strip_rows(strip_rows, height)
    sigmas_v = _validate_sigmas(sigmas)
    active_v = _validate_active(active)
    weight_v = _validate_weight(weight)
    _validate_bool(fused_fma, "fused_fma")
    if frame is not None and accumulator is not None and frame is accumulator:
        raise ValueError("frame and accumulator must not be the same object")
    n_pixels = width * height * 3
    frame_v = (_make_pattern(n_pixels, pattern, seed, 0) if frame is None
               else _validate_buffer(frame, width, height, "frame"))
    acc_v = (_make_pattern(n_pixels, pattern, seed, 1)
             if accumulator is None
             else _validate_buffer(accumulator, width, height, "accumulator"))
    full = run_full_component(
        frame_v, width, height, sigmas_v, active_v, weight_v, acc_v,
        fused_fma=fused_fma, axis_order="hv")
    acc_stream = list(acc_v)
    stream = run_checkpoint_component(
        frame_v, width, height, sigmas_v, active_v, weight_v, acc_stream,
        strip_rows=strip_rows, fused_fma=fused_fma,
        inplace_accumulator=True, fault=None)
    parity = compare_f32(stream["output"], full["output"])
    if not parity["exact"]:
        raise RuntimeError(
            "CPU checkpoint/recompute parity failure: "
            + json.dumps(parity))
    for label, values in (
            ("input", frame_v), ("old_acc", acc_v),
            ("weight", weight_v), ("coefficients",
                                   [v for row in full["coefficients"]
                                    for v in row]),
            ("output", full["output"]),
            ("horizontal", full["horizontal_plane"]),
            ("vertical_forward", full["vertical_forward_plane"]),
            ("vertical_backward", full["vertical_backward_plane"]),
            ("bottom_forward", stream["bottom_forward"])):
        if not all(math.isfinite(v) for v in values):
            raise ValueError(f"non-finite {label}")
    for label, states in (
            ("checkpoints", stream["forward_checkpoints"]),
            ("backward_carry", stream["backward_carry_states"])):
        for state in states:
            if not all(math.isfinite(v) for v in state):
                raise ValueError(f"non-finite {label}")
    n_strips = stream["strip_count"]
    lines = width * 3
    state_bytes = lines * 6 * 4
    bottom_bytes = lines * 4
    plan = _export_plan(height, strip_rows)
    return {
        "format": "iir10-cpu-case-v1",
        "width": width,
        "height": height,
        "strip_rows": strip_rows,
        "strip_count": n_strips,
        "last_strip_rows": stream["last_strip_rows"],
        "strip_ranges": [
            [i * strip_rows, min((i + 1) * strip_rows, height)]
            for i in range(n_strips)
        ],
        "sigmas": sigmas_v,
        "active": active_v,
        "active_effective": full["active_effective"],
        "weight": full["weight"],
        "fused_fma": bool(fused_fma),
        "axis_order": "hv",
        "coefficients": full["coefficients"],
        "frames": {
            "input": frame_v,
            "old_acc": acc_v,
        },
        "expected": {
            "output": full["output"],
            "streaming_output": stream["output"],
            "horizontal_plane": full["horizontal_plane"],
            "vertical_forward_plane": full["vertical_forward_plane"],
            "vertical_backward_plane": full["vertical_backward_plane"],
            "checkpoints": stream["forward_checkpoints"],
            "backward_carry_states": stream["backward_carry_states"],
            "bottom_forward": stream["bottom_forward"],
            "state_traffic": stream["state_traffic"],
            "dispatches_emulated": stream["dispatches_emulated"],
        },
        "layout": {
            "pixel_count": width * height,
            "channel_count": 3,
            "frame_length": width * height * 3,
            "pixel_index": "y*width*3 + x*3 + c",
            "state_line_index": "x*3 + c",
            "state_vec2_order": [
                "w1_hi", "w1_lo", "w2_hi", "w2_lo", "w3_hi", "w3_lo"],
            "state_floats_per_line": 6,
            "state_bytes_per_boundary": state_bytes,
            "bottom_forward_bytes": bottom_bytes,
            "bottom_forward_length": lines,
            "checkpoint_count": n_strips - 1,
            "backward_carry_count": n_strips - 1,
            "checkpoint_labels": [
                f"checkpoint_top_{i}" for i in range(1, n_strips)],
            "backward_carry_labels": [
                f"backward_carry_to_strip_{i}" for i in range(n_strips - 1)],
            "state_traffic_formula": "5*(N-1)*S + 2*R",
        },
        "plan": plan,
        "parity": parity,
    }


def export_json(case: dict) -> str:
    return json.dumps(case, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def import_json(text: str) -> dict:
    case = json.loads(text)
    if case.get("format") != "iir10-cpu-case-v1":
        raise ValueError("unknown case format")
    return case


_CASE_ARRAYS = (
    ("input", ("frames", "input"), "vector"),
    ("old_acc", ("frames", "old_acc"), "vector"),
    ("output", ("expected", "output"), "vector"),
    ("streaming_output", ("expected", "streaming_output"), "vector"),
    ("horizontal_plane", ("expected", "horizontal_plane"), "vector"),
    ("vertical_forward_plane", ("expected", "vertical_forward_plane"), "vector"),
    ("vertical_backward_plane", ("expected", "vertical_backward_plane"), "vector"),
    ("bottom_forward", ("expected", "bottom_forward"), "vector"),
    ("checkpoints", ("expected", "checkpoints"), "matrix"),
    ("backward_carry_states", ("expected", "backward_carry_states"), "matrix"),
)


def _get_path(obj, path):
    cur = obj
    for key in path:
        cur = cur[key]
    return cur


def _set_path(obj, path, value):
    cur = obj
    for key in path[:-1]:
        cur = cur[key]
    cur[path[-1]] = value


def _del_path(obj, path):
    cur = obj
    for key in path[:-1]:
        cur = cur[key]
    del cur[path[-1]]


def pack_f32_array(values) -> bytes:
    vals = [f32(value) for value in values]
    return struct.pack(f"<{len(vals)}f", *vals) if vals else b""


def pack_binary(case: dict) -> bytes:
    """Serialize case metadata + float32 arrays for GPU verification."""
    manifest = json.loads(export_json(case))
    specs = []
    payload = []
    for name, path, kind in _CASE_ARRAYS:
        values = _get_path(case, path)
        if kind == "matrix":
            rows = len(values)
            cols = len(values[0]) if rows else 0
            flat = [v for row in values for v in row]
            if any(len(row) != cols for row in values):
                raise ValueError("ragged matrix")
            shape = [rows, cols]
        else:
            flat = list(values)
            shape = [len(flat)]
        payload.append(pack_f32_array(flat))
        specs.append({
            "name": name, "path": list(path), "shape": shape,
            "count": len(flat), "dtype": "float32_le",
        })
        _del_path(manifest, path)
    manifest["arrays"] = specs
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode("utf-8")
    header = struct.pack("<8sII", _BIN_MAGIC, _BIN_VERSION,
                         len(manifest_bytes))
    return header + manifest_bytes + b"".join(payload)


def unpack_binary(data: bytes) -> dict:
    if type(data) is not bytes:
        raise ValueError("binary data must be bytes")
    if len(data) < 16:
        raise ValueError("truncated binary case")
    magic, version, manifest_len = struct.unpack("<8sII", data[:16])
    if magic != _BIN_MAGIC or version != _BIN_VERSION:
        raise ValueError("invalid binary case header")
    end = 16 + manifest_len
    if end > len(data):
        raise ValueError("truncated manifest")
    manifest = json.loads(data[16:end].decode("utf-8"))
    specs = manifest.pop("arrays")
    offset = end
    for spec in specs:
        count = spec["count"]
        byte_count = count * 4
        chunk = data[offset:offset + byte_count]
        if len(chunk) != byte_count:
            raise ValueError("truncated array payload")
        offset += byte_count
        values = list(struct.unpack(f"<{count}f", chunk)) if count else []
        if len(spec["shape"]) == 2:
            rows, cols = spec["shape"]
            values = [values[r * cols:(r + 1) * cols] for r in range(rows)]
        _set_path(manifest, spec["path"], values)
    if offset != len(data):
        raise ValueError("trailing binary payload")
    return manifest
