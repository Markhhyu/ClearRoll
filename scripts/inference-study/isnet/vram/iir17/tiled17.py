#!/usr/bin/env python3
"""DIR-17 independent CPU FP32 dual-axis tiled state-continuation prototype.

This is an offline CPU-only prototype: no subprocess, GPU, Vulkan, device or
network access.  It reuses iir11's binary32 double-float IIR arithmetic and
accumulator mixing, tiles the synthetic 37x341 image along both axes with
explicit cross-tile state carries (horizontal forward/backward carries across
x tile boundaries and vertical forward/backward carries across y tile
boundaries), stores the horizontal plane in a reclaimable temporary storage
(memory arena or optional TemporaryFile), and reports logical working-set,
external-storage and limitation information.  It does not claim measured RSS,
GPU performance, large-image authorization or any spill/occupancy inference.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import tempfile


_HERE = Path(__file__).resolve().parent
_VRAM = _HERE.parent
if str(_VRAM) not in sys.path:
    sys.path.insert(0, str(_VRAM))

import iir11  # noqa: E402


SCHEMA = "iir17-tiled-prototype-v1"
DEFAULT_WIDTH = 37
DEFAULT_HEIGHT = 341
DEFAULT_TILE_WIDTH = 17
DEFAULT_TILE_HEIGHT = 23
DEFAULT_SIGMAS = (3.2, 6.0, 10.0)
DEFAULT_ACTIVE = (True, True, True)
DEFAULT_WEIGHT = (0.25, 0.5, 0.75)
FAULTS = (None, "reset_x_carry", "reset_y_carry", "reset_both")


class TempArena:
    """Logical-byte tracked reclaimable temporary buffer arena (model only)."""

    def __init__(self):
        self._live = {}
        self.allocated_bytes = 0
        self.reclaimed_bytes = 0
        self.peak_bytes = 0
        self.allocations = 0
        self.reclamations = 0

    def alloc(self, name: str, words: int):
        if type(words) is not int or words < 0:
            raise ValueError("arena words must be nonnegative int")
        if name in self._live:
            raise ValueError("arena buffer already live: %s" % name)
        buf = [0.0] * words
        self._live[name] = buf
        size = words * 4
        self.allocated_bytes += size
        self.allocations += 1
        live = self.live_bytes()
        if live > self.peak_bytes:
            self.peak_bytes = live
        return buf

    def adopt(self, name: str, buf):
        """Track an already-allocated logical buffer without copying it."""
        if name in self._live:
            raise ValueError("arena buffer already live: %s" % name)
        if not hasattr(buf, "__len__"):
            raise ValueError("adopted buffer must have length")
        self._live[name] = buf
        size = len(buf) * 4
        self.allocated_bytes += size
        self.allocations += 1
        live = self.live_bytes()
        if live > self.peak_bytes:
            self.peak_bytes = live
        return buf

    def free(self, name: str):
        if name not in self._live:
            raise ValueError("arena buffer not live: %s" % name)
        buf = self._live.pop(name)
        self.reclaimed_bytes += len(buf) * 4
        self.reclamations += 1
        return None

    def live_bytes(self) -> int:
        return sum(len(buf) * 4 for buf in self._live.values())

    def report(self) -> dict:
        return {
            "logical_bytes_per_word": 4,
            "model_only": True,
            "measured": False,
            "allocated_bytes": self.allocated_bytes,
            "reclaimed_bytes": self.reclaimed_bytes,
            "peak_bytes": self.peak_bytes,
            "live_bytes": self.live_bytes(),
            "allocations": self.allocations,
            "reclamations": self.reclamations,
            "live_buffers": sorted(self._live),
        }


class _CarryRecorder:
    def __init__(self):
        self.hasher = hashlib.sha256()
        self.state_count = 0
        self.state_words = 0
        self.nonzero_state_words = 0

    def record6(self, values):
        if len(values) != 6:
            raise ValueError("carry state must have 6 words")
        self.state_count += 1
        self.state_words += 6
        for value in values:
            if value != 0.0:
                self.nonzero_state_words += 1
        self.hasher.update(struct.pack(
            "<6f", values[0], values[1], values[2],
            values[3], values[4], values[5]))

    def record_lines(self, state, active_lines):
        self.state_count += 1
        for line in active_lines:
            base = line * 6
            values = (
                state[base], state[base + 1], state[base + 2],
                state[base + 3], state[base + 4], state[base + 5])
            self.state_words += 6
            for value in values:
                if value != 0.0:
                    self.nonzero_state_words += 1
            self.hasher.update(struct.pack(
                "<6f", values[0], values[1], values[2],
                values[3], values[4], values[5]))

    def report(self) -> dict:
        return {
            "state_count": self.state_count,
            "state_words": self.state_words,
            "nonzero_state_words": self.nonzero_state_words,
            "sha256": self.hasher.hexdigest(),
        }


def tiling_plan(width, height, tile_width, tile_height) -> dict:
    """Non-divisible-capable 2-D tile geometry, seams and tail dimensions."""
    iir11._validate_dimensions(width, height)
    for name, value in (("tile_width", tile_width),
                        ("tile_height", tile_height)):
        if type(value) is not int or value <= 0:
            raise ValueError("invalid %s" % name)
    if tile_width > width or tile_height > height:
        raise ValueError("tile larger than image")
    x_ranges = []
    x = 0
    while x < width:
        x1 = min(width, x + tile_width)
        x_ranges.append((x, x1))
        x = x1
    y_ranges = []
    y = 0
    while y < height:
        y1 = min(height, y + tile_height)
        y_ranges.append((y, y1))
        y = y1
    x_seams = [x0 for x0, _ in x_ranges[1:]]
    y_seams = [y0 for y0, _ in y_ranges[1:]]
    tail_width = x_ranges[-1][1] - x_ranges[-1][0]
    tail_height = y_ranges[-1][1] - y_ranges[-1][0]
    row_words = width * 3
    col_words = height * 3
    return {
        "width": width,
        "height": height,
        "tile_width": tile_width,
        "tile_height": tile_height,
        "grid_cols": len(x_ranges),
        "grid_rows": len(y_ranges),
        "tile_count": len(x_ranges) * len(y_ranges),
        "x_ranges": [list(r) for r in x_ranges],
        "y_ranges": [list(r) for r in y_ranges],
        "x_boundaries": [0] + x_seams + [width],
        "y_boundaries": [0] + y_seams + [height],
        "x_seams": x_seams,
        "y_seams": y_seams,
        "seam_count": len(x_seams) + len(y_seams),
        "edge_tile_width": tail_width,
        "edge_tile_height": tail_height,
        "tail_width": tail_width,
        "tail_height": tail_height,
        "tail_word_count": tail_width * tail_height * 3,
        "first_row_words": row_words,
        "last_row_words": row_words,
        "first_column_words": col_words,
        "last_column_words": col_words,
        "row_words": row_words,
        "column_words": col_words,
    }


def synthetic_case(width=DEFAULT_WIDTH, height=DEFAULT_HEIGHT, *,
                   sigmas=DEFAULT_SIGMAS, active=DEFAULT_ACTIVE,
                   weight=DEFAULT_WEIGHT, seed=2026,
                   pattern="mixed") -> dict:
    """Build a synthetic iir11 input case (37x341 default, mixed seed 2026)."""
    case = iir11.input_arrays(
        width, height, iir11.PRIMARY_STRIP,
        sigmas=sigmas, active=active, weight=weight,
        pattern=pattern, seed=seed, fused_fma=True)
    return {
        "width": width,
        "height": height,
        "frame": case["frames"]["input"],
        "accumulator": case["frames"]["old_acc"],
        "sigmas": tuple(sigmas),
        "active": tuple(active),
        "weight": tuple(weight),
        "fused_fma": True,
    }


def default_case() -> dict:
    return synthetic_case()


def reference_full(frame, width, height, sigmas, active, weight=DEFAULT_WEIGHT,
                   accumulator=None, *, fused_fma=True) -> list:
    """Independent full-frame reference via iir11 public full-frame path."""
    return iir11.run_full_output(
        frame, width, height, sigmas, active, weight, accumulator,
        fused_fma=fused_fma)


def _state_values(w1, w2, w3):
    return (w1[0], w1[1], w2[0], w2[1], w3[0], w3[1])


def _state_set(state, base, w1, w2, w3):
    state[base] = w1[0]
    state[base + 1] = w1[1]
    state[base + 2] = w2[0]
    state[base + 3] = w2[1]
    state[base + 4] = w3[0]
    state[base + 5] = w3[1]


def _recurrence(df_mul_f, df_mul, df_add, coeffs_c, value,
                w1, w2, w3, fused_fma):
    B, B1, B2, B3 = coeffs_c
    v = df_mul_f(B, value, fused_fma)
    v = df_add(v, df_mul(B1, w1, fused_fma))
    v = df_add(v, df_mul(B2, w2, fused_fma))
    v = df_add(v, df_mul(B3, w3, fused_fma))
    return v


def run_tiled(frame, width, height, sigmas, active, weight=DEFAULT_WEIGHT,
              accumulator=None, *, tile_width=DEFAULT_TILE_WIDTH,
              tile_height=DEFAULT_TILE_HEIGHT, fused_fma=True,
              use_temp_file=False, temp_dir=None, fault=None,
              collect_carry_states=False) -> dict:
    """Run actual dual-axis tiled FP32 state-continuation prototype.

    Horizontal x tiles carry exact double-float forward and backward states
    across tile boundaries.  The horizontal plane is kept in reclaimable
    temporary storage (memory arena or optional TemporaryFile).  Vertical y
    tiles carry exact double-float forward and backward states across tile
    boundaries and mix with the old accumulator using iir11.mix_accumulate.
    """
    iir11._validate_dimensions(width, height)
    sigmas_v = iir11._validate_sigmas(sigmas)
    active_v = iir11._validate_active(active)
    weight_v = iir11._validate_weight(weight)
    iir11._validate_bool(fused_fma, "fused_fma")
    iir11._validate_bool(use_temp_file, "use_temp_file")
    iir11._validate_bool(collect_carry_states, "collect_carry_states")
    if fault not in FAULTS:
        raise ValueError("unknown fault: %r" % (fault,))
    if accumulator is not None and accumulator is frame:
        raise ValueError("old accumulator aliases input frame")
    has_accumulator = accumulator is not None
    arena = TempArena()
    frame_f = arena.adopt(
        "validated_frame",
        iir11._validate_buffer(frame, width, height, "frame"))
    acc_f = None
    if has_accumulator:
        acc_f = arena.adopt(
            "validated_accumulator",
            iir11._validate_buffer(
                accumulator, width, height, "accumulator"))
    tiling = tiling_plan(width, height, tile_width, tile_height)
    coeffs, active_eff = iir11._prepare_coefficients(sigmas_v, active_v)
    x_ranges = [tuple(r) for r in tiling["x_ranges"]]
    y_ranges = [tuple(r) for r in tiling["y_ranges"]]
    x_tiles = len(x_ranges)
    y_tiles = len(y_ranges)
    words = width * height * 3
    row_words = width * 3
    lines = row_words
    row_bytes = row_words * 4
    active_lines = [line for line in range(lines)
                    if active_eff[line % 3]]
    active_channels = [c for c in range(3) if active_eff[c]]
    df_mul_f = iir11._df_mul_f
    df_mul = iir11._df_mul
    df_add = iir11._df_add
    mix_accumulate = iir11.mix_accumulate
    rec_hf = _CarryRecorder()
    rec_hb = _CarryRecorder()
    rec_vf = _CarryRecorder()
    rec_vb = _CarryRecorder()
    carry_states = None
    if collect_carry_states:
        carry_states = {}
        for s in tiling["x_seams"]:
            carry_states[("x", "+", s)] = [0.0] * (height * 3 * 6)
            carry_states[("x", "-", s)] = [0.0] * (height * 3 * 6)
        for s in tiling["y_seams"]:
            carry_states[("y", "+", s)] = [0.0] * (width * 3 * 6)
            carry_states[("y", "-", s)] = [0.0] * (width * 3 * 6)
    hfile = None
    temp_file_bytes = 0
    temp_file_write_bytes = 0
    temp_file_closed = False
    hplane = None
    if use_temp_file:
        hfile = tempfile.TemporaryFile(mode="w+b", dir=temp_dir)
        horizontal_storage_mode = "tempfile"
    else:
        hplane = arena.alloc("horizontal_plane", words)
        horizontal_storage_mode = "memory_arena"
    row_buf = arena.alloc("horizontal_row", row_words)
    fwd_row = arena.alloc("horizontal_forward_row", row_words)
    try:
        # ------------------------------------------------------------
        # Horizontal pass: rows, x-tiled forward/backward state carries.
        # ------------------------------------------------------------
        for y in range(height):
            row_base = y * row_words
            for c in range(3):
                coeffs_c = coeffs[c]
                if not active_eff[c]:
                    for x in range(width):
                        row_buf[x * 3 + c] = frame_f[row_base + x * 3 + c]
                    continue
                w1 = w2 = w3 = (frame_f[row_base + c], 0.0)
                last_forward = 0.0
                for ti, (x0, x1) in enumerate(x_ranges):
                    if ti > 0:
                        state_vals = _state_values(w1, w2, w3)
                        rec_hf.record6(state_vals)
                        if carry_states is not None:
                            arr = carry_states[("x", "+", x0)]
                            off = (y * 3 + c) * 6
                            arr[off:off + 6] = state_vals
                    for x in range(x0, x1):
                        idx = row_base + x * 3 + c
                        v = _recurrence(
                            df_mul_f, df_mul, df_add, coeffs_c,
                            frame_f[idx], w1, w2, w3, fused_fma)
                        fwd_row[x * 3 + c] = v[0]
                        if x == width - 1:
                            last_forward = v[0]
                        w3, w2, w1 = w2, w1, v
                right_carry = None
                for ti in range(x_tiles - 1, -1, -1):
                    x0, x1 = x_ranges[ti]
                    if right_carry is None:
                        y1 = y2 = y3 = (last_forward, 0.0)
                    else:
                        y1, y2, y3 = right_carry
                        if fault in ("reset_x_carry", "reset_both"):
                            y1 = y2 = y3 = (last_forward, 0.0)
                    for x in range(x1 - 1, x0 - 1, -1):
                        B, B1, B2, B3 = coeffs_c
                        v = df_mul_f(B, fwd_row[x * 3 + c], fused_fma)
                        v = df_add(v, df_mul(B1, y1, fused_fma))
                        v = df_add(v, df_mul(B2, y2, fused_fma))
                        v = df_add(v, df_mul(B3, y3, fused_fma))
                        row_buf[x * 3 + c] = v[0]
                        y3, y2, y1 = y2, y1, v
                    right_carry = (y1, y2, y3)
                    if ti > 0:
                        state_vals = _state_values(y1, y2, y3)
                        rec_hb.record6(state_vals)
                        if carry_states is not None:
                            arr = carry_states[("x", "-", x0)]
                            off = (y * 3 + c) * 6
                            arr[off:off + 6] = state_vals
            if hfile is not None:
                blob = struct.pack("<%df" % row_words, *row_buf)
                hfile.write(blob)
                temp_file_write_bytes += len(blob)
            else:
                hplane[row_base:row_base + row_words] = row_buf
        arena.free("horizontal_row")
        arena.free("horizontal_forward_row")
        arena.free("validated_frame")
        frame_f = None
        if hfile is not None:
            temp_file_bytes = words * 4
            hfile.flush()
            hfile.seek(0)
        # ------------------------------------------------------------
        # Vertical pass: y-tiled forward/backward state carries.
        # ------------------------------------------------------------
        row_read = array.array("f", [0.0]) * row_words
        arena.adopt("row_read_buffer", row_read)
        row_read_view = memoryview(row_read).cast("B")

        def read_row(y):
            if hfile is not None:
                hfile.seek(y * row_bytes)
                got = hfile.readinto(row_read_view)
                if got != row_bytes:
                    raise RuntimeError("horizontal temp storage short read")
            else:
                start = y * row_words
                for i in range(row_words):
                    row_read[i] = hplane[start + i]
            return row_read

        def write_row(y, values):
            if hfile is not None:
                hfile.seek(y * row_bytes)
                blob = struct.pack("<%df" % row_words, *values)
                hfile.write(blob)
                return len(blob)
            start = y * row_words
            hplane[start:start + row_words] = values
            return 0

        vertical_row = arena.alloc("vertical_row", row_words)
        vf_state = arena.alloc("vertical_forward_state", lines * 6)
        bottom_forward = arena.alloc("vertical_bottom_forward", lines)
        # Vertical forward sweep stores the vertical forward plane by
        # overwriting the horizontal plane row-by-row in the same temp store.
        for ti, (y0, y1) in enumerate(y_ranges):
            if ti > 0:
                rec_vf.record_lines(vf_state, active_lines)
                if carry_states is not None:
                    arr = carry_states[("y", "+", y0)]
                    for line in active_lines:
                        base = line * 6
                        arr[base:base + 6] = vf_state[base:base + 6]
            for y in range(y0, y1):
                row = read_row(y)
                if y == 0:
                    for line in range(lines):
                        c = line % 3
                        if not active_eff[c]:
                            vertical_row[line] = row[line]
                            continue
                        base = line * 6
                        w1 = w2 = w3 = (row[line], 0.0)
                        v = _recurrence(
                            df_mul_f, df_mul, df_add, coeffs[c],
                            row[line], w1, w2, w3, fused_fma)
                        _state_set(vf_state, base, v, w1, w2)
                        vertical_row[line] = v[0]
                        if y == height - 1:
                            bottom_forward[line] = v[0]
                else:
                    for line in range(lines):
                        c = line % 3
                        if not active_eff[c]:
                            vertical_row[line] = row[line]
                            continue
                        base = line * 6
                        w1 = (vf_state[base], vf_state[base + 1])
                        w2 = (vf_state[base + 2], vf_state[base + 3])
                        w3 = (vf_state[base + 4], vf_state[base + 5])
                        v = _recurrence(
                            df_mul_f, df_mul, df_add, coeffs[c],
                            row[line], w1, w2, w3, fused_fma)
                        _state_set(vf_state, base, v, w1, w2)
                        vertical_row[line] = v[0]
                        if y == height - 1:
                            bottom_forward[line] = v[0]
                temp_file_write_bytes += write_row(y, vertical_row)
        arena.free("vertical_forward_state")
        if hfile is not None:
            hfile.flush()
            hfile.seek(0)
        backward_state = arena.alloc("vertical_backward_state", lines * 6)
        output = [0.0] * words
        for ti in range(y_tiles - 1, -1, -1):
            y0, y1 = y_ranges[ti]
            if ti == y_tiles - 1:
                for line in active_lines:
                    base = line * 6
                    bf = bottom_forward[line]
                    _state_set(backward_state, base,
                               (bf, 0.0), (bf, 0.0), (bf, 0.0))
            elif fault in ("reset_y_carry", "reset_both"):
                for line in active_lines:
                    base = line * 6
                    bf = bottom_forward[line]
                    _state_set(backward_state, base,
                               (bf, 0.0), (bf, 0.0), (bf, 0.0))
            for y in range(y1 - 1, y0 - 1, -1):
                row = read_row(y)
                out_off = y * lines
                for line in range(lines):
                    c = line % 3
                    if not active_eff[c]:
                        src = row[line]
                        val = (mix_accumulate(
                            acc_f[out_off + line], weight_v[c], src)
                            if acc_f is not None else src)
                        output[out_off + line] = val
                        continue
                    base = line * 6
                    y1p = (backward_state[base],
                           backward_state[base + 1])
                    y2p = (backward_state[base + 2],
                           backward_state[base + 3])
                    y3p = (backward_state[base + 4],
                           backward_state[base + 5])
                    B, B1, B2, B3 = coeffs[c]
                    v = df_mul_f(B, row[line], fused_fma)
                    v = df_add(v, df_mul(B1, y1p, fused_fma))
                    v = df_add(v, df_mul(B2, y2p, fused_fma))
                    v = df_add(v, df_mul(B3, y3p, fused_fma))
                    val = v[0]
                    if acc_f is not None:
                        val = mix_accumulate(
                            acc_f[out_off + line], weight_v[c], val)
                    output[out_off + line] = val
                    _state_set(backward_state, base, v, y1p, y2p)
            if ti > 0:
                rec_vb.record_lines(backward_state, active_lines)
                if carry_states is not None:
                    arr = carry_states[("y", "-", y0)]
                    for line in active_lines:
                        base = line * 6
                        arr[base:base + 6] = backward_state[base:base + 6]
        arena.free("vertical_backward_state")
        arena.free("vertical_row")
        arena.free("vertical_bottom_forward")
        arena.free("row_read_buffer")
        row_read_view = None
        row_read = None
        if has_accumulator:
            arena.free("validated_accumulator")
            acc_f = None
        if hfile is not None:
            hfile.close()
            temp_file_closed = True
            hfile = None
            temp_storage_bytes = temp_file_bytes
            temp_storage_reclaimed = True
        else:
            arena.free("horizontal_plane")
            hplane = None
            temp_storage_bytes = words * 4
            temp_storage_reclaimed = True
        if any(not math.isfinite(v) for v in output):
            raise ValueError("non-finite tiled output")
    finally:
        if hfile is not None and not hfile.closed:
            hfile.close()
            temp_file_closed = True
    carries = {
        "horizontal_forward": rec_hf.report(),
        "horizontal_backward": rec_hb.report(),
        "vertical_forward": rec_vf.report(),
        "vertical_backward": rec_vb.report(),
    }
    carries["total_state_count"] = sum(
        carries[k]["state_count"] for k in (
            "horizontal_forward", "horizontal_backward",
            "vertical_forward", "vertical_backward"))
    carries["total_state_words"] = sum(
        carries[k]["state_words"] for k in (
            "horizontal_forward", "horizontal_backward",
            "vertical_forward", "vertical_backward"))
    carries["total_nonzero_state_words"] = sum(
        carries[k]["nonzero_state_words"] for k in (
            "horizontal_forward", "horizontal_backward",
            "vertical_forward", "vertical_backward"))
    arena_report = arena.report()
    external_temp_bytes = temp_file_bytes if use_temp_file else 0
    total_external_arrays = words * 4 * (3 if has_accumulator else 2)
    arena_report["buffer_breakdown"] = {
        "logical_bytes_note": "logical buffer sizes; not all buffers are "
                              "simultaneously live",
        "validated_frame_copy_bytes": words * 4,
        "validated_accumulator_copy_bytes": (
            words * 4 if has_accumulator else 0),
        "horizontal_plane_memory_bytes": (
            0 if use_temp_file else words * 4),
        "horizontal_row_bytes": row_words * 4,
        "horizontal_forward_row_bytes": row_words * 4,
        "row_read_buffer_bytes": row_words * 4,
        "vertical_row_bytes": row_words * 4,
        "vertical_forward_state_bytes": lines * 6 * 4,
        "vertical_bottom_forward_bytes": lines * 4,
        "vertical_backward_state_bytes": lines * 6 * 4,
    }
    arena_report["includes"] = [
        "validated_frame_copy",
        "validated_accumulator_copy",
        "horizontal_row",
        "horizontal_forward_row",
        "row_read_buffer",
        "vertical_row",
        "vertical_forward_state",
        "vertical_bottom_forward",
        "vertical_backward_state",
    ] + (["horizontal_plane"] if not use_temp_file else [])
    arena_report["excludes"] = [
        "caller input/accumulator/output arrays",
        "external tempfile storage",
        "optional carry_states report map",
        "small Python bookkeeping/tuples",
    ]
    arena_report["horizontal_plane_accounted_here"] = not use_temp_file
    external = {
        "input_bytes": words * 4,
        "accumulator_bytes": words * 4 if has_accumulator else 0,
        "output_bytes": words * 4,
        "total_external_array_bytes": total_external_arrays,
        "temporary_storage_bytes": external_temp_bytes,
        "temporary_storage_mode": horizontal_storage_mode,
        "total_external_bytes": total_external_arrays + external_temp_bytes,
        "note": "caller arrays plus external tempfile storage only; "
                "memory-arena horizontal plane is counted in working_set, "
                "not here; no double counting; logical model bytes, "
                "not measured RSS",
    }
    temporary = {
        "mode": horizontal_storage_mode,
        "bytes": temp_storage_bytes,
        "accounted_in": (
            "external_storage" if use_temp_file else "working_set"),
        "reclaimed": temp_storage_reclaimed,
        "closed": True,
        "temp_file_bytes": temp_file_bytes,
        "temp_file_write_bytes": temp_file_write_bytes,
        "temp_file_closed": temp_file_closed if use_temp_file else None,
        "note": "memory arena buffer is freed after vertical pass and "
                "counted only in working_set; optional TemporaryFile is "
                "counted only in external_storage and closed/deleted by "
                "the OS tempfile API; horizontal plane is never double "
                "counted",
    }
    accounting = {
        "working_set_peak_bytes": arena_report["peak_bytes"],
        "external_array_bytes": total_external_arrays,
        "external_temp_bytes": external_temp_bytes,
        "combined_logical_bytes": (
            arena_report["peak_bytes"]
            + total_external_arrays + external_temp_bytes),
        "horizontal_plane_double_counted": False,
        "model_only": True,
        "measured": False,
        "note": "working_set includes validated copies, row/state buffers and "
                "memory-arena horizontal plane; external arrays and tempfile "
                "bytes are disjoint; combined adds working-set peak, caller "
                "arrays and external tempfile once; small Python "
                "bookkeeping/tuples are excluded",
    }
    report = {
        "schema": SCHEMA,
        "width": width,
        "height": height,
        "words": words,
        "tiling": tiling,
        "filter": {
            "sigmas": list(sigmas_v),
            "active": list(active_v),
            "weight": list(weight_v),
            "fused_fma": bool(fused_fma),
            "active_effective": list(active_eff),
        },
        "fault": fault,
        "cross_tile_carries": carries,
        "carry_states_collected": bool(collect_carry_states),
        "carry_state_report_bytes": (
            sum(len(v) * 4 for v in carry_states.values())
            if carry_states is not None else 0),
        "carry_state_report_note": (
            "optional debug/report edge-state map; not included in arena "
            "working_set or external_storage"),
        "carry_states": carry_states,
        "working_set": arena_report,
        "temporary_storage": temporary,
        "external_storage": external,
        "accounting": accounting,
        "endpoint_tail_seam": {
            "x_seams": list(tiling["x_seams"]),
            "y_seams": list(tiling["y_seams"]),
            "seam_count": tiling["seam_count"],
            "tail_width": tiling["tail_width"],
            "tail_height": tiling["tail_height"],
            "tail_word_count": tiling["tail_word_count"],
            "first_row_words": tiling["first_row_words"],
            "last_row_words": tiling["last_row_words"],
            "first_column_words": tiling["first_column_words"],
            "last_column_words": tiling["last_column_words"],
        },
        "math_reuse": (
            "iir11._prepare_coefficients/_df_mul_f/_df_mul/_df_add/"
            "mix_accumulate"),
        "reference": "independent full-frame iir11.run_full_output",
        "model_only": True,
        "measured": False,
        "budget_measured": False,
        "large_image_authorized": False,
        "no_spill_or_occupancy_claim": True,
        "spill_or_occupancy_inference": "none",
        "limitations": [
            "CPU Python prototype only; no GPU/Vulkan/device execution",
            "synthetic 37x341 small-image case only; no large-image "
            "authorization",
            "logical bytes are model accounting, not measured RSS or device "
            "memory; Python list overhead is excluded",
            "horizontal plane temporary storage scales O(width*height); "
            "memory mode keeps it in the arena and tempfile mode uses OS "
            "external temp storage",
            "tile plans do not use GPU caps, budgets or measured timings and "
            "are not a performance or memory measurement",
            "no spill, occupancy, bandwidth or large-image authorization "
            "claim",
            "bitwise equality is verified only against iir11 full-frame "
            "reference for the tested synthetic cases and tile geometries",
            "working-set/external accounting includes validated copies, row "
            "buffers and state buffers; horizontal plane is counted once "
            "with no double count; small Python bookkeeping/tuples are "
            "excluded",
        ],
    }
    return {"output": output, "report": report}


def _pack_f32(values) -> bytes:
    return struct.pack("<%df" % len(values), *values)


def _validate_f32_words(values, name) -> list:
    """Strictly validate finite, non-bool, non-overflow binary32 words."""
    if type(values) not in (list, tuple):
        raise ValueError("%s must be a list or tuple" % name)
    if len(values) == 0:
        raise ValueError("%s must be non-empty" % name)
    out = []
    for value in values:
        if type(value) not in (int, float):
            raise ValueError("%s contains bool or non-numeric value" % name)
        try:
            out.append(iir11.f32(value))
        except ValueError:
            raise ValueError(
                "%s contains non-finite or float32-overflow value" % name)
    return out


def bitwise_compare(actual, expected) -> dict:
    a_vals = _validate_f32_words(actual, "actual")
    e_vals = _validate_f32_words(expected, "expected")
    if len(a_vals) != len(e_vals):
        raise ValueError(
            "bitwise_compare word count mismatch: actual=%d expected=%d"
            % (len(a_vals), len(e_vals)))
    a_bytes = _pack_f32(a_vals)
    e_bytes = _pack_f32(e_vals)
    words = len(a_vals)
    mismatch_count = 0
    first = None
    for i in range(words):
        if a_bytes[i * 4:(i + 1) * 4] != e_bytes[i * 4:(i + 1) * 4]:
            mismatch_count += 1
            if first is None:
                first = i
    all_finite = (all(math.isfinite(v) for v in a_vals)
                  and all(math.isfinite(v) for v in e_vals))
    return {
        "exact": a_bytes == e_bytes,
        "words": words,
        "mismatch_count": mismatch_count,
        "first_mismatch_word": first,
        "all_finite": all_finite,
        "actual_sha256": hashlib.sha256(a_bytes).hexdigest(),
        "expected_sha256": hashlib.sha256(e_bytes).hexdigest(),
    }


def endpoint_tail_seam_report(actual, expected, width, height,
                              tile_width, tile_height) -> dict:
    """Bitwise endpoint/tail/seam report for tiled output vs full reference."""
    tiling = tiling_plan(width, height, tile_width, tile_height)
    geometry_words = width * height * 3
    a_vals = _validate_f32_words(actual, "actual")
    e_vals = _validate_f32_words(expected, "expected")
    if len(a_vals) != geometry_words or len(e_vals) != geometry_words:
        raise ValueError(
            "endpoint word count must equal 3*width*height=%d "
            "(actual=%d expected=%d)"
            % (geometry_words, len(a_vals), len(e_vals)))
    compare = bitwise_compare(a_vals, e_vals)
    a_bytes = _pack_f32(a_vals)
    e_bytes = _pack_f32(e_vals)
    word_exact = [
        a_bytes[i * 4:(i + 1) * 4] == e_bytes[i * 4:(i + 1) * 4]
        for i in range(geometry_words)
    ]
    row_words = width * 3
    col_words = height * 3

    def exact_word_ranges(ranges):
        return all(word_exact[i] for start, length in ranges
                   for i in range(start, start + length))

    def row_range(y):
        return [(y * row_words, row_words)]

    def col_range(x):
        return [(y * row_words + x * 3, 3) for y in range(height)]

    first_row = exact_word_ranges(row_range(0))
    last_row = exact_word_ranges(row_range(height - 1))
    first_col = exact_word_ranges(col_range(0))
    last_col = exact_word_ranges(col_range(width - 1))
    tail_x0 = tiling["x_ranges"][-1][0]
    tail_y0 = tiling["y_ranges"][-1][0]
    tail_width = width - tail_x0
    tail_height = height - tail_y0
    tail_ranges = []
    for y in range(tail_y0, height):
        tail_ranges.append((y * row_words + tail_x0 * 3, tail_width * 3))
    tail_exact = exact_word_ranges(tail_ranges)
    x_seams = []
    for boundary in tiling["x_seams"]:
        left = exact_word_ranges(col_range(boundary - 1))
        right = exact_word_ranges(col_range(boundary))
        x_seams.append({
            "boundary": boundary,
            "left_column_exact": left,
            "right_column_exact": right,
            "exact": left and right,
        })
    y_seams = []
    for boundary in tiling["y_seams"]:
        before = exact_word_ranges(row_range(boundary - 1))
        after = exact_word_ranges(row_range(boundary))
        y_seams.append({
            "boundary": boundary,
            "row_before_exact": before,
            "row_after_exact": after,
            "exact": before and after,
        })
    endpoint_exact = first_row and last_row and first_col and last_col
    seam_exact = (all(s["exact"] for s in x_seams)
                  and all(s["exact"] for s in y_seams))
    all_exact = bool(compare["exact"] and compare["all_finite"]
                     and endpoint_exact and tail_exact and seam_exact)
    return {
        "ok": True,
        "bitwise_exact": compare["exact"],
        "all_exact": all_exact,
        "compare": compare,
        "tiling": tiling,
        "endpoints": {
            "first_row_exact": first_row,
            "last_row_exact": last_row,
            "first_column_exact": first_col,
            "last_column_exact": last_col,
            "exact": endpoint_exact,
            "first_row_words": row_words,
            "last_row_words": row_words,
            "first_column_words": col_words,
            "last_column_words": col_words,
        },
        "tail": {
            "x0": tail_x0,
            "y0": tail_y0,
            "width": tail_width,
            "height": tail_height,
            "word_count": tail_width * tail_height * 3,
            "exact": tail_exact,
        },
        "seams": {
            "x": x_seams,
            "y": y_seams,
            "count": len(x_seams) + len(y_seams),
            "exact": seam_exact,
        },
    }


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tile-width", type=int,
                        default=DEFAULT_TILE_WIDTH)
    parser.add_argument("--tile-height", type=int,
                        default=DEFAULT_TILE_HEIGHT)
    parser.add_argument("--temp-file", action="store_true")
    parser.add_argument("--fault", choices=[f for f in FAULTS if f],
                        default=None)
    args = parser.parse_args(argv)
    case = default_case()
    result = run_tiled(
        case["frame"], case["width"], case["height"],
        case["sigmas"], case["active"], case["weight"],
        case["accumulator"], tile_width=args.tile_width,
        tile_height=args.tile_height, fused_fma=case["fused_fma"],
        use_temp_file=args.temp_file, fault=args.fault)
    reference = reference_full(
        case["frame"], case["width"], case["height"],
        case["sigmas"], case["active"], case["weight"],
        case["accumulator"], fused_fma=case["fused_fma"])
    report = endpoint_tail_seam_report(
        result["output"], reference, case["width"], case["height"],
        args.tile_width, args.tile_height)
    summary = {
        "schema": SCHEMA,
        "tiled_report": result["report"],
        "comparison": report,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if report["all_exact"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
