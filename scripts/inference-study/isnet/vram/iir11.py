"""DIR-11 isolated final-output reference and static study (pure stdlib).

The CPU FP32 double-float recurrence, full-frame and checkpoint/recompute
arithmetic are reused from the DIR-10 reference.  The DIR-11 public interface
is final-output-only (raw little-endian float32[n]); the GPU prototype under
``iir11/`` downloads only that same final output for F and S, has no debug
planes in F and no carry log in S, and keeps identical upload/readback staging,
controlled handshake and submission timing boundaries.  Internal CPU state
traces remain available only for the CPU reference tests and failure
controls.  The static dispatch/peak study is a model only; it does not touch
product defaults, admission or device measurements.
"""

from __future__ import annotations

import math
import random
import struct

_F32 = struct.Struct("<f")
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


def _run_full_component(frame, width, height, sigmas, active, weight=None,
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
    return _run_full_component(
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


def _run_checkpoint_component(frame, width, height, sigmas, active, weight,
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


# ---------------------------------------------------------------------------
# DIR-11 final-output-only interface and static model
# ---------------------------------------------------------------------------

WIDTH, HEIGHT = 37, 341
STRIPS = (167, 64)
PRIMARY_STRIP = 167
MODES = ("full", "stream", "stream", "full")  # FSSF
SEED = 2026
SIGMAS = _SIGMAS_DEFAULT
ACTIVE = _ACTIVE_DEFAULT
WEIGHT = _WEIGHT_DEFAULT
FUSED_FMA = True

TARGET_DIMS = (7008, 4672)
TARGET_P_BYTES = 12 * TARGET_DIMS[0] * TARGET_DIMS[1]
TARGET_P_MIB = TARGET_P_BYTES / (1 << 20)
ADMISSION_FLOOR_MIB = 5496
CO_HIGH_NODES = (
    "apply_corr1", "mix_same_1", "mix_inter_1", "mix_same_2", "mix_inter_2",
)
STREAM_TARGET_NODE = "mix_inter_1"
REMAINING_FOUR = (
    "apply_corr1", "mix_same_1", "mix_same_2", "mix_inter_2",
)
TIMING_BOUNDARY = (
    "host steady_clock from immediately before vkQueueSubmit to immediately "
    "after vkWaitForFences; includes GPU upload copies, all compute "
    "dispatches and final-output result copy; DIR10_READY/G and "
    "DIR10_DRAINED/X handshake waits, CPU map, finite validation, file "
    "writes and vkQueueWaitIdle drain are outside the timer"
)
FIVE_NODE_SCOPE = (
    "requested static model only; no device measurement or performance claim"
)


def _align16(value: int) -> int:
    return (value + 15) // 16 * 16


def _geometry(width: int, height: int, strip_rows: int) -> dict:
    _validate_dimensions(width, height)
    strip_rows = _validate_strip_rows(strip_rows, height)
    n = width * height * 3
    p_bytes = n * 4
    lines = width * 3
    row_bytes = lines * 4
    state_bytes = lines * 6 * 4
    strips = (height + strip_rows - 1) // strip_rows
    state_count = (strips - 1) * state_bytes
    strip_bytes = strip_rows * width * 3 * 4
    bottom_bytes = row_bytes
    carry_bytes = state_bytes
    up_off_frame = _align16(24 * 4)
    up_off_oldacc = _align16(up_off_frame + p_bytes)
    up_total = _align16(up_off_oldacc + p_bytes)
    rb_total = max(_align16(p_bytes), 16)
    scratch_bytes = strip_bytes + state_count + bottom_bytes + carry_bytes
    state_traffic = 5 * (strips - 1) * state_bytes + 2 * bottom_bytes
    return {
        "width": width, "height": height, "strip_rows": strip_rows,
        "strip_count": strips,
        "last_strip_rows": height - (strips - 1) * strip_rows,
        "n_values": n, "p_bytes": p_bytes, "lines": lines,
        "row_bytes": row_bytes, "state_bytes": state_bytes,
        "state_count": state_count, "strip_bytes": strip_bytes,
        "bottom_bytes": bottom_bytes, "carry_slot_bytes": carry_bytes,
        "scratch_bytes": scratch_bytes, "state_traffic_bytes": state_traffic,
        "upload_offsets": [0, up_off_frame, up_off_oldacc],
        "upload_staging_bytes": up_total,
        "readback_staging_bytes": rb_total,
        "upload_payload_bytes": 24 * 4 + 2 * p_bytes,
        "download_payload_bytes": p_bytes,
    }


def _validate_mode(mode: str) -> str:
    if mode not in ("full", "stream"):
        raise ValueError("mode must be full or stream")
    return mode


def run_full_output(frame, width, height, sigmas=SIGMAS, active=ACTIVE,
                    weight=WEIGHT, accumulator=None, *, fused_fma=True,
                    axis_order="hv") -> list:
    """Final output of the full-frame CPU reference (list of binary32 floats)."""
    return _run_full_component(
        frame, width, height, sigmas, active, weight, accumulator,
        fused_fma=fused_fma, axis_order=axis_order)["output"]


def run_stream_output(frame, width, height, sigmas, active, weight,
                      accumulator, *, strip_rows=PRIMARY_STRIP,
                      fused_fma=True, inplace_accumulator=True,
                      fault=None) -> list:
    """Final output of the checkpoint/recompute CPU reference only."""
    return _run_checkpoint_component(
        frame, width, height, sigmas, active, weight, accumulator,
        strip_rows=strip_rows, fused_fma=fused_fma,
        inplace_accumulator=inplace_accumulator, fault=fault)["output"]


def input_arrays(width=WIDTH, height=HEIGHT, strip_rows=PRIMARY_STRIP, *,
                 sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
                 pattern="mixed", seed=SEED, fused_fma=FUSED_FMA,
                 frame=None, accumulator=None) -> dict:
    """Build the GPU input arrays without running either CPU component."""
    _validate_dimensions(width, height)
    strip_rows = _validate_strip_rows(strip_rows, height)
    sigmas_v = _validate_sigmas(sigmas)
    active_v = _validate_active(active)
    weight_v = _validate_weight(weight)
    _validate_bool(fused_fma, "fused_fma")
    if frame is not None and accumulator is not None and frame is accumulator:
        raise ValueError("frame and accumulator must not be the same object")
    n = width * height * 3
    frame_v = (_make_pattern(n, pattern, seed, 0) if frame is None
               else _validate_buffer(frame, width, height, "frame"))
    acc_v = (_make_pattern(n, pattern, seed, 1) if accumulator is None
             else _validate_buffer(accumulator, width, height, "accumulator"))
    eff = effective_coefficients(sigmas_v, active_v)
    return {
        "width": width, "height": height, "strip_rows": strip_rows,
        "strip_count": (height + strip_rows - 1) // strip_rows,
        "fused_fma": bool(fused_fma),
        "sigmas": sigmas_v,
        "active": active_v,
        "active_effective": eff["active_effective"],
        "weight": weight_v,
        "coefficients": eff["coefficients"],
        "frames": {"input": frame_v, "old_acc": acc_v},
    }


def final_case(width=WIDTH, height=HEIGHT, strip_rows=PRIMARY_STRIP, *,
               sigmas=SIGMAS, active=ACTIVE, weight=WEIGHT,
               pattern="mixed", seed=SEED, fused_fma=FUSED_FMA,
               frame=None, accumulator=None, compute=True) -> dict:
    """Minimal DIR-11 case: input wire arrays and final CPU outputs only."""
    case = input_arrays(
        width, height, strip_rows, sigmas=sigmas, active=active,
        weight=weight, pattern=pattern, seed=seed, fused_fma=fused_fma,
        frame=frame, accumulator=accumulator)
    if not compute:
        return case
    frame_v = case["frames"]["input"]
    acc_v = case["frames"]["old_acc"]
    full = _run_full_component(
        frame_v, width, height, sigmas, active, weight, list(acc_v),
        fused_fma=fused_fma)["output"]
    stream = _run_checkpoint_component(
        frame_v, width, height, sigmas, active, weight, list(acc_v),
        strip_rows=strip_rows, fused_fma=fused_fma)["output"]
    parity = compare_f32(full, stream)
    if not parity["exact"]:
        raise RuntimeError("CPU final-output parity failure: %r" % (parity,))
    return {**case, "expected": {"full": full, "stream": stream}}


def encode_input(case: dict) -> bytes:
    """Encode the unchanged DIR-10-compatible input wire IIR10IN1."""
    w = int(case["width"])
    h = int(case["height"])
    b = int(case["strip_rows"])
    _validate_dimensions(w, h)
    _validate_strip_rows(b, h)
    flags = 1 if case.get("fused_fma", True) else 0
    for c, enabled in enumerate(case["active_effective"]):
        if enabled:
            flags |= 1 << (1 + c)
    weights = case["weight"]
    coeffs = [v for row in case["coefficients"] for v in row]
    if len(coeffs) != 24:
        raise ValueError("coefficients must be 24 words")
    frame = case["frames"]["input"]
    old_acc = case["frames"]["old_acc"]
    n = w * h * 3
    if len(frame) != n or len(old_acc) != n or len(weights) != 3:
        raise ValueError("input shape mismatch")
    blob = (struct.pack("<8s5I", b"IIR10IN1", 1, w, h, b, flags)
            + pack_f32(weights) + pack_f32(coeffs)
            + pack_f32(frame) + pack_f32(old_acc))
    if len(blob) != 136 + 24 * w * h:
        raise ValueError("input wire size mismatch")
    return blob


def pack_output(values) -> bytes:
    """Minimal F/S identical final-output wire: raw little-endian f32[n]."""
    return pack_f32(values)


def unpack_output(blob, count: int | None = None) -> list:
    if type(blob) not in (bytes, bytearray):
        raise ValueError("output must be bytes")
    raw = bytes(blob)
    if len(raw) % 4:
        raise ValueError("output length must be a multiple of 4")
    values = unpack_f32(raw)
    if count is not None and len(values) != count:
        raise ValueError("output count mismatch")
    if not all(math.isfinite(v) for v in values):
        raise ValueError("non-finite output")
    return values


def compare_output(actual_blob, expected, width, height) -> dict:
    n = width * height * 3
    values = unpack_output(actual_blob, n)
    if len(expected) != n:
        raise ValueError("expected count mismatch")
    return compare_f32(values, expected)


def allocations(mode: str, width=WIDTH, height=HEIGHT,
                strip_rows=PRIMARY_STRIP) -> dict:
    """Model requested VkBuffer sizes in host creation order (not measured)."""
    mode = _validate_mode(mode)
    g = _geometry(width, height, strip_rows)
    n_bytes = g["p_bytes"]
    entries = [
        ("coeffs", 96, "device"),
        ("input_frame", n_bytes, "device"),
        ("old_acc_inplace", n_bytes, "device"),
    ]
    if mode == "full":
        entries += [
            ("horizontal_plane", n_bytes, "device"),
            ("output_plane", n_bytes, "device"),
        ]
        scratch = 2 * n_bytes
    else:
        entries += [
            ("strip_buffer", g["strip_bytes"], "device"),
            ("forward_checkpoints", g["state_count"], "device"),
            ("bottom_forward", g["bottom_bytes"], "device"),
            ("backward_carry_slot", g["carry_slot_bytes"], "device"),
        ]
        scratch = g["scratch_bytes"]
    entries += [
        ("staging_upload", g["upload_staging_bytes"], "staging"),
        ("staging_readback", g["readback_staging_bytes"], "staging"),
    ]
    rows = [{"purpose": p, "requested_bytes": size, "kind": kind}
            for p, size, kind in entries]
    return {
        "mode": mode, "width": width, "height": height,
        "strip_rows": g["strip_rows"], "strip_count": g["strip_count"],
        "entries": rows,
        "requested_bytes": [r["requested_bytes"] for r in rows],
        "total_requested_bytes": sum(r["requested_bytes"] for r in rows),
        "device_requested_bytes": sum(r["requested_bytes"] for r in rows
                                      if r["kind"] == "device"),
        "staging_requested_bytes": sum(r["requested_bytes"] for r in rows
                                       if r["kind"] == "staging"),
        "scratch_requested_bytes": scratch,
        "upload_staging_bytes": g["upload_staging_bytes"],
        "readback_staging_bytes": g["readback_staging_bytes"],
        "model_only": True,
        "measured": False,
        "note": "requested sizes only; actual VkDeviceMemory allocated bytes, "
                "heapUsage and timing are measured separately in stats",
    }


def logical_traffic(mode: str, width=WIDTH, height=HEIGHT,
                    strip_rows=PRIMARY_STRIP) -> dict:
    """Modeled shader-visible plane access; not a DRAM or device measurement."""
    mode = _validate_mode(mode)
    g = _geometry(width, height, strip_rows)
    p = g["p_bytes"]
    if mode == "full":
        phases = [
            {"phase": "horizontal_full", "read_planes": 2,
             "write_planes": 2, "total_planes": 4},
            {"phase": "vertical_full", "read_planes": 3,
             "write_planes": 2, "total_planes": 5},
        ]
        state_bytes = 0
        removed = {
            "debug_plane_writes_bytes": 2 * p,
            "debug_or_extra_readback_bytes": 3 * p,
            "carry_log_bytes": 0,
        }
    else:
        phases = [
            {"phase": "A1_horizontal_strip", "read_planes": 2,
             "write_planes": 2, "total_planes": 4},
            {"phase": "A2_vertical_forward_checkpoint", "read_planes": 1,
             "write_planes": 0, "total_planes": 1},
            {"phase": "B1_horizontal_recompute", "read_planes": 2,
             "write_planes": 2, "total_planes": 4},
            {"phase": "B2_vertical_forward_recompute", "read_planes": 1,
             "write_planes": 1, "total_planes": 2},
            {"phase": "B3_vertical_backward_accumulate", "read_planes": 2,
             "write_planes": 1, "total_planes": 3},
        ]
        state_bytes = g["state_traffic_bytes"]
        removed = {
            "debug_plane_writes_bytes": 0,
            "debug_or_extra_readback_bytes": (
                2 * g["state_count"] + g["bottom_bytes"]),
            "carry_log_bytes": g["state_count"],
        }
    read_planes = sum(x["read_planes"] for x in phases)
    write_planes = sum(x["write_planes"] for x in phases)
    total_planes = sum(x["total_planes"] for x in phases)
    return {
        "mode": mode, "phases": phases,
        "read_planes": read_planes, "write_planes": write_planes,
        "logical_full_plane_planes": total_planes,
        "logical_full_plane_bytes": total_planes * p,
        "state_traffic_bytes": state_bytes,
        "state_traffic_note": "scalar double-float state traffic, separate "
                              "from full-plane logical access",
        "upload_payload_bytes": 96 + 2 * p,
        "download_payload_bytes": p,
        "upload_staging_requested_bytes": g["upload_staging_bytes"],
        "download_staging_requested_bytes": g["readback_staging_bytes"],
        "removed_verification_surface": removed,
        "model_only": True,
        "not_dram_measurement": True,
        "measured": False,
    }


def io_equivalence(width=WIDTH, height=HEIGHT,
                   strip_rows=PRIMARY_STRIP) -> dict:
    f = allocations("full", width, height, strip_rows)
    s = allocations("stream", width, height, strip_rows)
    f_up = [e for e in f["entries"] if e["purpose"] == "staging_upload"][0]
    s_up = [e for e in s["entries"] if e["purpose"] == "staging_upload"][0]
    f_rb = [e for e in f["entries"] if e["purpose"] == "staging_readback"][0]
    s_rb = [e for e in s["entries"] if e["purpose"] == "staging_readback"][0]
    g = _geometry(width, height, strip_rows)
    return {
        "full_matches_stream_upload_staging": f_up == s_up,
        "full_matches_stream_readback_staging": f_rb == s_rb,
        "upload_payload_bytes": g["upload_payload_bytes"],
        "download_payload_bytes": g["download_payload_bytes"],
        "output_count": g["n_values"],
        "output_format": "raw_f32_le",
        "full_readback_arrays": ["output"],
        "stream_readback_arrays": ["output"],
        "handshake": ["DIR10_READY", "G", "DIR10_DRAINED", "X"],
        "timing_boundary": TIMING_BOUNDARY,
        "full_device_purposes": [e["purpose"] for e in f["entries"]
                                 if e["kind"] == "device"],
        "stream_device_purposes": [e["purpose"] for e in s["entries"]
                                   if e["kind"] == "device"],
        "verification_surface": "none",
    }


def validate_allocations(mode: str, entries, width=WIDTH, height=HEIGHT,
                         strip_rows=PRIMARY_STRIP) -> dict:
    """Validate measured stats allocation entries against the model list."""
    model = allocations(mode, width, height, strip_rows)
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


def validate_measured_stats(stats: dict, mode: str, width=WIDTH,
                            height=HEIGHT, strip_rows=PRIMARY_STRIP, *,
                            fused_fma=True, active_mask=7) -> dict:
    """Separate DIR-11 model expectations from actual measured stats fields."""
    if type(stats) is not dict:
        raise ValueError("stats must be an object")
    _validate_mode(mode)
    g = _geometry(width, height, strip_rows)
    _validate_bool(fused_fma, "fused_fma")
    if type(active_mask) is not int or not 0 <= active_mask <= 7:
        raise ValueError("invalid active_mask")
    n = g["n_values"]
    commands = 2 if mode == "full" else 5 * g["strip_count"]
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


def schedule_model(mode: str, width=WIDTH, height=HEIGHT,
                   strip_rows=PRIMARY_STRIP) -> dict:
    """Recorded command/barrier order for the stripped F/S prototype."""
    mode = _validate_mode(mode)
    g = _geometry(width, height, strip_rows)
    steps = []

    def add(phase, strip, y0, y1, deps):
        idx = len(steps)
        steps.append({
            "command": idx, "phase": phase, "strip": strip,
            "y0": y0, "y1": y1, "rows": y1 - y0,
            "depends_on": sorted(set(deps)), "barrier_before": True,
        })
        return idx

    if mode == "full":
        i0 = add("horizontal_full", None, 0, height, [])
        add("vertical_full", None, 0, height, [i0])
    else:
        n = g["strip_count"]
        a1 = []
        a2 = []
        for i in range(n):
            y0 = i * g["strip_rows"]
            y1 = min(y0 + g["strip_rows"], height)
            i1 = add("A1_horizontal_strip", i, y0, y1,
                     [a2[i - 1]] if i > 0 else [])
            a1.append(i1)
            i2 = add("A2_vertical_forward_checkpoint", i, y0, y1,
                     [i1] + ([a2[i - 1]] if i > 0 else []))
            a2.append(i2)
        b1 = {}
        b2 = {}
        b3 = {}
        for i in range(n - 1, -1, -1):
            y0 = i * g["strip_rows"]
            y1 = min(y0 + g["strip_rows"], height)
            prev = [b3[i + 1]] if b3 else [a2[-1]]
            i1 = add("B1_horizontal_recompute", i, y0, y1, prev)
            b1[i] = i1
            i2 = add("B2_vertical_forward_recompute", i, y0, y1,
                     [i1] + ([a2[i - 1]] if i > 0 else []))
            b2[i] = i2
            back_dep = b3[i + 1] if i < n - 1 else a2[-1]
            i3 = add("B3_vertical_backward_accumulate", i, y0, y1,
                     [i2, back_dep])
            b3[i] = i3
    commands = len(steps)
    return {
        "mode": mode, "width": width, "height": height,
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
    }


def validate_schedule(schedule: dict) -> dict:
    errors = []
    mode = schedule.get("mode")
    if mode not in ("full", "stream"):
        return {"ok": False, "errors": ["invalid_mode"]}
    w = schedule.get("width")
    h = schedule.get("height")
    b = schedule.get("strip_rows")
    try:
        g = _geometry(w, h, b)
    except ValueError:
        return {"ok": False, "errors": ["invalid_geometry"]}
    steps = schedule.get("steps")
    if not isinstance(steps, list):
        return {"ok": False, "errors": ["steps_missing"]}
    expected = []
    if mode == "full":
        expected = [("horizontal_full", None, 0, h),
                    ("vertical_full", None, 0, h)]
    else:
        for i in range(g["strip_count"]):
            y0 = i * b
            y1 = min(y0 + b, h)
            expected.append(("A1_horizontal_strip", i, y0, y1))
            expected.append(("A2_vertical_forward_checkpoint", i, y0, y1))
        for i in range(g["strip_count"] - 1, -1, -1):
            y0 = i * b
            y1 = min(y0 + b, h)
            expected.append(("B1_horizontal_recompute", i, y0, y1))
            expected.append(("B2_vertical_forward_recompute", i, y0, y1))
            expected.append(("B3_vertical_backward_accumulate", i, y0, y1))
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
    # Explicit required dependency edges.
    by = {(s.get("phase"), s.get("strip")): s.get("command")
          for s in steps if isinstance(s, dict)}
    required_edges = []
    if mode == "full":
        required_edges = [(("vertical_full", None), [("horizontal_full", None)])]
    else:
        n = g["strip_count"]
        for i in range(n):
            required_edges.append((
                ("A1_horizontal_strip", i),
                [("A2_vertical_forward_checkpoint", i - 1)] if i > 0 else []))
            required_edges.append((
                ("A2_vertical_forward_checkpoint", i),
                [("A1_horizontal_strip", i)] +
                ([("A2_vertical_forward_checkpoint", i - 1)] if i > 0 else [])))
        for i in range(n - 1, -1, -1):
            required_edges.append((
                ("B1_horizontal_recompute", i),
                [("B3_vertical_backward_accumulate", i + 1)]
                if i < n - 1 else [("A2_vertical_forward_checkpoint", n - 1)]))
            required_edges.append((
                ("B2_vertical_forward_recompute", i),
                [("B1_horizontal_recompute", i)] +
                ([("A2_vertical_forward_checkpoint", i - 1)] if i > 0 else [])))
            required_edges.append((
                ("B3_vertical_backward_accumulate", i),
                [("B2_vertical_forward_recompute", i)] +
                ([("B3_vertical_backward_accumulate", i + 1)]
                 if i < n - 1 else [("A2_vertical_forward_checkpoint", n - 1)])))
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
    return {
        "ok": not errors, "errors": errors,
        "commands": len(steps), "barriers": schedule.get("barriers"),
        "strip_count": g["strip_count"],
        "tail": {"strip": g["strip_count"] - 1,
                 "rows": g["last_strip_rows"]},
    }


def fssf_plan(strip_rows=PRIMARY_STRIP) -> dict:
    g = _geometry(WIDTH, HEIGHT, strip_rows)
    eq = io_equivalence(WIDTH, HEIGHT, strip_rows)
    arms = []
    for i, mode in enumerate(MODES):
        arms.append({
            "position": i + 1, "mode": mode, "new_process": True,
            "same_input": True, "output_format": eq["output_format"],
            "uploads": eq["full_matches_stream_upload_staging"],
            "downloads_only_output": True,
            "handshake": eq["handshake"],
            "timing_boundary": eq["timing_boundary"],
        })
    return {
        "width": WIDTH, "height": HEIGHT,
        "strip_rows": g["strip_rows"], "strip_count": g["strip_count"],
        "last_strip_rows": g["last_strip_rows"],
        "primary": g["strip_rows"] == PRIMARY_STRIP,
        "order": list(MODES),
        "arms": arms,
        "single_variable": "F/S final-output stripped prototype only; "
                           "no dispatch fusion or peak transforms applied",
        "io_equivalence": eq,
        "product_default_changed": False,
    }


def failure_conditions() -> dict:
    return {
        "final_output": [
            "Any differing binary32 word, including subnormal or signed-zero, "
            "between CPU final output and either F or S output.",
            "Non-finite output word or truncated/extra output bytes.",
        ],
        "stripped_surface": [
            "F allocates or reads vertical_forward_debug/vertical_backward_debug.",
            "S allocates or writes backward_carry_log, or either mode downloads "
            "checkpoints/bottom_forward/backward_carry/debug planes.",
            "F/S upload staging, readback staging, handshake or timing boundary "
            "differ from one another.",
        ],
        "barrier_order": [
            "Missing upload/inter-command/compute-to-transfer/transfer-to-host "
            "barrier, missing dependency edge, wrong strip or phase order, "
            "wrong tail range, or timing includes handshake waits.",
        ],
        "low_word_accumulation": [
            "Forward checkpoint or backward carry low word dropped/truncated, "
            "state reset at strip boundary, or old accumulator overwritten "
            "before read.",
            "Final mix fused as fma instead of rounded weight*value then add",
        ],
        "model_vs_measured": [
            "Logical shader traffic or requested allocation sizes presented as "
            "measured DRAM traffic or measured VkDeviceMemory/heapUsage.",
            "Product default, admission floor, or other co-high peaks changed "
            "without separate verification.",
        ],
    }


def dispatch_peak_study(strip_rows=PRIMARY_STRIP) -> dict:
    """Static dispatch-reduction and remaining-four-peak study (model only)."""
    small = _geometry(WIDTH, HEIGHT, strip_rows)
    target = _geometry(TARGET_DIMS[0], TARGET_DIMS[1], 167)
    p = TARGET_P_BYTES
    p_small = small["p_bytes"]
    ns = small["strip_count"]
    nt = target["strip_count"]
    scratch_t = target["scratch_bytes"]
    candidates = [
        {
            "name": "F_stripped_baseline",
            "description": "full horizontal + full vertical, final output only",
            "commands_formula": "2",
            "commands_small": 2, "commands_target": 2,
            "barriers_formula": "5",
            "barriers_small": 5, "barriers_target": 5,
            "logical_planes": 9,
            "logical_bytes_small": 9 * p_small,
            "logical_bytes_target": 9 * p,
            "extra_full_planes": 0,
            "admissible_without_other_changes": True,
            "conditions": ["exact full-frame arithmetic", "no debug buffers"],
            "falsifiers": [
                "F reads/writes debug planes or reads back non-output arrays.",
                "Missing barrier or order/dependency change in 2-command sequence.",
            ],
        },
        {
            "name": "S_stripped_checkpoint_baseline",
            "description": "A1/A2 top-down + B1/B2/B3 bottom-up per strip; "
                           "final output only, no carry log",
            "commands_formula": "5*N",
            "commands_small": 5 * ns, "commands_target": 5 * nt,
            "barriers_formula": "5*N+3",
            "barriers_small": 5 * ns + 3,
            "barriers_target": 5 * nt + 3,
            "logical_planes": 14,
            "logical_bytes_small": 14 * p_small,
            "logical_bytes_target": 14 * p,
            "state_traffic_small": small["state_traffic_bytes"],
            "state_traffic_target": target["state_traffic_bytes"],
            "extra_full_planes": 0,
            "admissible_without_other_changes": True,
            "conditions": ["exact double-float states", "single-variable F/S"],
            "falsifiers": [
                "Carry log or state readback restored (not stripped).",
                "State/checkpoint/low-word or barrier order fails final parity.",
            ],
        },
        {
            "name": "S_fuse_B2_B3_local_fstrip",
            "description": "fuse forward recompute and backward accumulate "
                           "per strip inside one line invocation; keep Fstrip "
                           "in local array instead of writing/reading strip F",
            "commands_formula": "4*N",
            "commands_small": 4 * ns, "commands_target": 4 * nt,
            "barriers_formula": "4*N+3",
            "barriers_small": 4 * ns + 3,
            "barriers_target": 4 * nt + 3,
            "logical_planes": 12,
            "logical_bytes_small": 12 * p_small,
            "logical_bytes_target": 12 * p,
            "extra_full_planes": 0,
            "local_storage": "strip_rows f32 forward values per line/channel "
                             "(register/local memory spill unmeasured)",
            "admissible_without_other_changes": "conditional",
            "conditions": [
                "B2 forward and B3 backward remain exact and ordered per line",
                "strip_rows f32 local storage is large enough and initialized; "
                "compiler spill is separately measured",
                "strip carry dependency and barrier between strips retained",
                "old accumulator read-before-write order retained",
            ],
            "falsifiers": [
                "Any final output bit differs from CPU or B2/B3 state order "
                "changes; local array overflow/underflow or spill makes actual "
                "traffic/latency worse than the 12P logical model.",
                "Removing inter-strip barrier or carry dependency to save more "
                "dispatches violates exactness.",
            ],
        },
        {
            "name": "S_full_horizontal_plane",
            "description": "compute full horizontal plane once and drop B1 "
                           "recompute; A2/B2/B3 remain per strip",
            "commands_formula": "3*N+1",
            "commands_small": 3 * ns + 1, "commands_target": 3 * nt + 1,
            "barriers_formula": "3*N+4",
            "barriers_small": 3 * ns + 4,
            "barriers_target": 3 * nt + 4,
            "logical_planes": 10,
            "logical_bytes_small": 10 * p_small,
            "logical_bytes_target": 10 * p,
            "extra_full_planes": 1,
            "admissible_without_other_changes": False,
            "conditions": ["a full horizontal plane P must be retained while "
                           "state/strip scratch remains"],
            "falsifiers": [
                "Scratch >= P veto: stage peak 6P+scratch+P is not below 7P; "
                "the extra full plane cancels the checkpoint plane saving.",
            ],
        },
        {
            "name": "S_full_forward_plane_no_B2",
            "description": "store A2 vertical-forward full plane and drop "
                           "B1/B2 recompute; A1/A2/B3 per strip",
            "commands_formula": "3*N",
            "commands_small": 3 * ns, "commands_target": 3 * nt,
            "barriers_formula": "3*N+3",
            "barriers_small": 3 * ns + 3,
            "barriers_target": 3 * nt + 3,
            "logical_planes": 9,
            "logical_bytes_small": 9 * p_small,
            "logical_bytes_target": 9 * p,
            "extra_full_planes": 1,
            "admissible_without_other_changes": False,
            "conditions": ["full vertical-forward plane P instead of scalar "
                           "checkpoints; forward plane must not alias old_acc"],
            "falsifiers": [
                "Scratch >= P veto and old-acc/forward alias hazard; stage "
                "peak cannot improve below 7P under the minimal-scratch rule.",
            ],
        },
        {
            "name": "S_inline_horizontal_recompute",
            "description": "drop A1/B1 dispatches and recompute horizontal "
                           "rows inside each vertical line invocation",
            "commands_formula": "3*N",
            "commands_small": 3 * ns, "commands_target": 3 * nt,
            "barriers_formula": "3*N+3",
            "barriers_small": 3 * ns + 3,
            "barriers_target": 3 * nt + 3,
            "logical_planes": "O(width) repeated horizontal work, not 14P",
            "extra_full_planes": 0,
            "admissible_without_other_changes": False,
            "conditions": ["each line/channel recomputes full-row horizontal "
                           "recurrence for every row"],
            "falsifiers": [
                "Horizontal work/traffic increases by a factor of width "
                "(37x at prototype, 7008x at target); dispatch reduction "
                "cannot be counted as free or claimed efficient.",
            ],
        },
        {
            "name": "S_persistent_grid_sync_megakernel",
            "description": "merge all phases into one dispatch with device-side "
                           "grid-wide barriers",
            "commands_formula": "1",
            "commands_small": 1, "commands_target": 1,
            "barriers_formula": "internal grid barriers unverified",
            "logical_planes": 14,
            "extra_full_planes": 0,
            "admissible_without_other_changes": False,
            "conditions": ["portable grid-wide synchronization, forward "
                           "progress and cross-workgroup memory ordering"],
            "falsifiers": [
                "Vulkan core compute has no portable forward-progress grid "
                "barrier guarantee; an unverified mega-kernel cannot replace "
                "host barriers or be counted as a portable dispatch reduction.",
            ],
        },
    ]
    moves = {
        "apply_corr1": {
            "baseline_planes": 7, "after_planes": 6,
            "move": "raw_tot0 early last-ref release before apply_corr1 "
                    "curve dispatch (P2024 barrier kept)",
            "conditions": ["raw_tot0 last use is subtract dispatch P2013-2022",
                           "no alias or future reader", "P2024 barrier kept"],
            "falsifiers": ["raw_tot0 read later or aliases another live "
                           "buffer, or barrier removed -> stays 7P"],
        },
        "mix_same_1": {
            "baseline_planes": 7, "after_planes": 6,
            "move": "zero-free first component; optional consume same input "
                    "in-place lowers to 5P",
            "conditions": ["signed-zero/rounding exact zero-free first",
                           "optional input last use and no alias/future reader"],
            "falsifiers": ["zero-free change alters signed zero/rounding or "
                           "input aliases/future reader -> reject, stays 7P"],
        },
        "mix_same_2": {
            "baseline_planes": 7, "after_planes": 6,
            "optional_early_cmy_planes": 5,
            "move": "zero-free first component; optional early cmy release "
                    "after its last use lowers round-2 nodes to 5P",
            "conditions": ["same strict conditions as mix_same_1",
                           "cmy last use/no alias/no future reader for early "
                           "release"],
            "falsifiers": ["cmy alias/later reader or rounding change -> stays "
                           "7P or exactness fails"],
        },
        "mix_inter_2": {
            "baseline_planes": 7, "after_planes": "6P+scratch",
            "optional_early_cmy_planes": "5P+scratch",
            "move": "zero-free first + last-input in-place + streaming middle "
                    "components",
            "conditions": ["exact checkpoint/recompute and low-word state",
                           "last input ownership/no alias/no future reader",
                           "scratch < P", "optional early cmy conditions"],
            "falsifiers": ["any exactness/ownership/scratch condition fails -> "
                           "node stays 7P"],
        },
    }
    nodes_all_five = {
        "apply_corr1": 6 * p,
        "mix_same_1": 6 * p,
        "mix_inter_1": 6 * p + scratch_t,
        "mix_same_2": 6 * p,
        "mix_inter_2": 6 * p + scratch_t,
    }
    nodes_early_cmy = {
        "apply_corr1": 6 * p,
        "mix_same_1": 6 * p,
        "mix_inter_1": 6 * p + scratch_t,
        "mix_same_2": 5 * p,
        "mix_inter_2": 5 * p + scratch_t,
    }
    stage_all = max(nodes_all_five.values())
    stage_early = max(nodes_early_cmy.values())
    return {
        "model_only": True, "device_measured": False,
        "product_default_changed": False, "admission_changed": False,
        "admission_floor_mib": ADMISSION_FLOOR_MIB,
        "prototype_unchanged": True,
        "five_node_scope": FIVE_NODE_SCOPE,
        "small_geometry": small,
        "target_geometry": target,
        "dispatch_candidates": candidates,
        "remaining_four_peaks": {
            "model_only": True,
            "device_measured": False,
            "scope": FIVE_NODE_SCOPE,
            "target_node": STREAM_TARGET_NODE,
            "target_scope_assumption": "streaming target node is mix_inter_1; "
                                       "remaining four co-high nodes are the "
                                       "other members of CO_HIGH_NODES",
            "remaining_nodes": list(REMAINING_FOUR),
            "baseline_stage_planes": 7,
            "target_streaming_only_stage_planes": 7,
            "target_streaming_only_note":
                "streaming middle only leaves first/last components at 7P; "
                "the four other co-high nodes also keep stage at 7P",
            "target_local_complete_stage_planes": 7,
            "target_local_complete_note":
                "zero-free first + streaming middle + last-input in-place "
                "lowers target node to 6P+scratch, but four remaining nodes "
                "still hold stage at 7P",
            "moves": moves,
            "all_five_local_moves": {
                "nodes_bytes": nodes_all_five,
                "stage_bytes": stage_all,
                "stage_planes": "6P+scratch",
                "improves_below_7p": scratch_t < p,
                "remaining_7p_nodes": [],
                "co_high_remaining": ["mix_inter_1", "mix_inter_2"],
            },
            "optional_early_cmy": {
                "nodes_bytes": nodes_early_cmy,
                "stage_bytes": stage_early,
                "stage_planes": "6P+scratch",
                "co_high_remaining": ["mix_inter_1"],
            },
            "local_gains_not_additive": True,
            "falsifiers": [
                "If the target node is not mix_inter_1 or streaming is applied "
                "to another node set, re-derive the remaining-four list.",
                "Claiming target streaming alone lowers the stage while the "
                "four remaining co-high peaks stay 7P.",
                "Claiming stage improvement below 6P+scratch or summing local "
                "node differences.",
                "Applying raw_tot0/cmy early release, zero-free first, or "
                "last-input consume without ownership/no-alias/signed-zero/"
                "rounding proofs.",
                "Scratch >= P (e.g., strip_rows=height) or state/streaming "
                "exactness failure.",
                "Changing product defaults or admission floor 5496 MiB without "
                "separate authorization and device verification.",
            ],
        },
        "falsifiers": [
            "Treating the 4N/3N/1-dispatch candidates or 12P/10P logical "
            "figures as device measurements without FSSF validation.",
            "Stacking dispatch-fusion/peak transforms into the stripped F/S "
            "prototype instead of reviewing them as separate variables.",
            "Local array spill, barrier removal, grid-sync portability, or "
            "extra full-plane scratch invalidates a dispatch candidate.",
        ],
    }
