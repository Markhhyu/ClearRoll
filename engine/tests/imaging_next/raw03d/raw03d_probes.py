"""RAW-03D synthetic low-light probes and CPU zero-origin classification.

Only synthetic linear FP32 values; no real image, path, hash or raw log.
"""
from __future__ import annotations

import math

import numpy as np

import raw03d_ops as ops

# Dense near-zero grayscale values around the 16-bit sRGB quantization floor.
GRAYSCALE_VALUES = [
    0.0, 1e-12, 1e-10, 1e-9, 5e-9, 1e-8, 5e-8, 1e-7, 2e-7, 4e-7,
    5.906e-7, 6e-7, 7e-7, 1e-6, 2e-6, 5e-6, 1e-5, 2e-5, 5e-5,
    1e-4, 2e-4, 5e-4, 1e-3, 2e-3, 5e-3, 0.01, 0.02, 0.05, 0.1, 0.18,
    0.5, 1.0,
]
SINGLE_CHANNEL_VALUES = [0.0, 1e-8, 1e-6, 1e-5, 1e-4, 1e-3, 0.01, 0.05, 0.18]
FIXED_COLOR_PATCHES = [
    (0.0, 0.0, 0.0), (0.18, 0.18, 0.18), (0.05, 0.05, 0.05),
    (0.01, 0.01, 0.01), (0.001, 0.001, 0.001), (1e-4, 1e-4, 1e-4),
    (1e-5, 1e-5, 1e-5), (1e-6, 1e-6, 1e-6),
    (0.01, 0.0, 0.0), (0.0, 0.01, 0.0), (0.0, 0.0, 0.01),
    (0.1, 0.05, 0.02), (0.02, 0.01, 0.005), (0.05, 0.02, 0.01),
    (0.18, 0.10, 0.05), (0.10, 0.18, 0.05), (0.05, 0.10, 0.18),
    (0.4, 0.1, 0.05), (0.05, 0.3, 0.2), (0.02, 0.01, 0.005),
    (0.5, 0.25, 0.1), (0.25, 0.5, 0.2), (0.2, 0.25, 0.55),
]


def near_zero_values(mode: int = 0) -> list[float]:
    thr = ops.min_resolvable_input(mode)
    return [0.0, thr * 0.25, thr * 0.5, thr * 0.75, thr * 0.99,
            thr * (1.0 - 1e-6), thr, thr * (1.0 + 1e-6),
            thr * 1.01, thr * 2.0, thr * 4.0,
            1e-9, 1e-8, 1e-7, 1e-6, 1e-5, 1e-4, 1e-3]


def negative_values() -> list[float]:
    return [-1e-12, -1e-10, -1e-8, -1e-6, -1e-4, -0.001, -0.01, -0.18, -0.5]


def grayscale_probe(mode: int = 0) -> np.ndarray:
    vals = sorted(set(GRAYSCALE_VALUES + near_zero_values(mode) + negative_values()))
    return np.repeat(np.array(vals, dtype=np.float32)[:, None], 3, axis=1)


def single_channel_probe() -> tuple[np.ndarray, list[str]]:
    rows = []
    names = []
    for ch, label in enumerate(("R", "G", "B")):
        for v in SINGLE_CHANNEL_VALUES + negative_values()[:3]:
            rgb = [0.0, 0.0, 0.0]
            rgb[ch] = v
            rows.append(rgb)
            names.append(f"{label}={v:g}")
    return np.array(rows, dtype=np.float32), names


def color_patch_probe() -> np.ndarray:
    return np.array(FIXED_COLOR_PATCHES, dtype=np.float32)


def _stage_counts(arr: np.ndarray, name: str) -> dict:
    a = np.asarray(arr)
    return {
        "stage": name,
        "finite": bool(np.all(np.isfinite(a))),
        "negative_elements": int(np.sum(a < 0.0)),
        "zero_elements": int(np.sum(a == 0.0)),
        "positive_elements": int(np.sum(a > 0.0)),
        "all_zero_pixels": int(np.sum(np.all(a == 0.0, axis=-1))),
        "single_channel_zero_pixels": int(np.sum(
            np.sum(a == 0.0, axis=-1) == a.shape[-1] - 1)),
        "min_value": float(np.min(a)) if a.size else 0.0,
        "min_positive": float(np.min(a[a > 0.0])) if np.any(a > 0.0) else None,
    }


def _zero_origin(linear_in, grade, convert, code) -> list[str]:
    """Classify each channel sample: nonzero/true/negative/quantization."""
    lin = np.asarray(linear_in, dtype=np.float64)
    grd = np.asarray(grade, dtype=np.float64)
    cnv = np.asarray(convert, dtype=np.float64)
    c = np.asarray(code)
    labels = []
    for i in range(lin.shape[0]):
        for ch in range(lin.shape[1]):
            if int(c[i, ch]) != 0:
                labels.append("nonzero")
            elif lin[i, ch] < 0.0:
                labels.append("negative_clip_linear_in")
            elif grd[i, ch] < 0.0:
                labels.append("negative_clip_grade")
            elif cnv[i, ch] < 0.0:
                labels.append("negative_clip_convert")
            elif lin[i, ch] == 0.0 or grd[i, ch] == 0.0 or cnv[i, ch] == 0.0:
                labels.append("true_zero")
            else:
                labels.append("quantization_zero")
    return labels


CHANNEL_NAMES = ("R", "G", "B")


def _first_zero_and_reversal(linear_in, grade, convert, code) -> tuple[dict, dict]:
    """Per-channel first-zero stage and sign reversal across linear stages."""
    lin = np.asarray(linear_in, dtype=np.float64)
    grd = np.asarray(grade, dtype=np.float64)
    cnv = np.asarray(convert, dtype=np.float64)
    c = np.asarray(code)
    first = {ch: {} for ch in CHANNEL_NAMES}
    rev = {ch: {} for ch in CHANNEL_NAMES}
    for ch, name in enumerate(CHANNEL_NAMES):
        for i in range(lin.shape[0]):
            if int(c[i, ch]) != 0:
                stage = "nonzero"
            elif lin[i, ch] < 0.0:
                stage = "linear_in"
            elif grd[i, ch] < 0.0:
                stage = "grade"
            elif cnv[i, ch] < 0.0:
                stage = "convert"
            elif lin[i, ch] == 0.0 or grd[i, ch] == 0.0 or cnv[i, ch] == 0.0:
                stage = "true_zero"
            else:
                stage = "quantize"
            first[name][stage] = first[name].get(stage, 0) + 1
            vals = (("linear_in", lin[i, ch]), ("grade", grd[i, ch]),
                    ("convert", cnv[i, ch]))
            for (n0, v0), (n1, v1) in zip(vals, vals[1:]):
                if v0 != 0.0 and v1 != 0.0 and (v0 > 0.0) != (v1 > 0.0):
                    pair = f"{n0}->{n1}"
                    rev[name][pair] = rev[name].get(pair, 0) + 1
    return first, rev


def _threshold_context(linear_in, grade, convert, code, mode: int) -> dict:
    """Min/max positive values on both sides of the 16-bit quantization floor."""
    thr = ops.min_resolvable_input(mode)
    lin = np.asarray(linear_in, dtype=np.float64)
    grd = np.asarray(grade, dtype=np.float64)
    cnv = np.asarray(convert, dtype=np.float64)
    c = np.asarray(code)
    out = {"analytical_threshold": thr}
    for label, arr in (("linear_in", lin), ("convert", cnv)):
        per = {}
        for ch, name in enumerate(CHANNEL_NAMES):
            vals = arr[:, ch]
            codes = c[:, ch]
            if label == "linear_in":
                pos = (vals > 0.0) & (grd[:, ch] >= 0.0) & (cnv[:, ch] > 0.0)
            else:
                pos = vals > 0.0
            zero = pos & (codes == 0)
            nonzero = pos & (codes > 0)
            entry = {
                "positive_samples": int(np.sum(pos)),
                "below_threshold": int(np.sum(pos & (vals < thr))),
                "at_threshold": int(np.sum(pos & (vals == thr))),
                "above_threshold": int(np.sum(pos & (vals > thr))),
                "max_positive_zero_code": float(np.max(vals[zero])) if np.any(zero) else None,
                "min_positive_nonzero_code": float(np.min(vals[nonzero])) if np.any(nonzero) else None,
            }
            per[name] = entry
        zeros = [v for v in (per[n]["max_positive_zero_code"] for n in CHANNEL_NAMES) if v is not None]
        nonzeros = [v for v in (per[n]["min_positive_nonzero_code"] for n in CHANNEL_NAMES) if v is not None]
        out[label] = {
            "per_channel": per,
            "max_positive_zero_code": max(zeros) if zeros else None,
            "min_positive_nonzero_code": min(nonzeros) if nonzeros else None,
            "below_threshold": sum(per[n]["below_threshold"] for n in CHANNEL_NAMES),
            "at_threshold": sum(per[n]["at_threshold"] for n in CHANNEL_NAMES),
            "above_threshold": sum(per[n]["above_threshold"] for n in CHANNEL_NAMES),
        }
    return out


def _per_channel_stage_counts(arr) -> dict:
    a = np.asarray(arr)
    out = {}
    for ch, name in enumerate(CHANNEL_NAMES):
        v = a[:, ch]
        out[name] = {
            "negative_elements": int(np.sum(v < 0.0)),
            "zero_elements": int(np.sum(v == 0.0)),
            "positive_elements": int(np.sum(v > 0.0)),
            "min_value": float(np.min(v)) if v.size else 0.0,
            "min_positive": float(np.min(v[v > 0.0])) if np.any(v > 0.0) else None,
        }
    return out


def trace_no_film_probes(recipe: str, arm: str, *, mode: int = 0,
                         color: bool = True) -> dict:
    """CPU trace for no-film zero/restore4/pure15 probes."""
    if not ops.recipe_no_film(recipe):
        return {"recipe": recipe, "arm": arm, "requires_stage_dump": True}
    gray = grayscale_probe(mode)
    single, single_names = single_channel_probe()
    colors = color_patch_probe()
    all_rgb = np.concatenate([gray, single, colors], axis=0)
    adj = ops.RECIPES[recipe]["adjustments"]
    linear = all_rgb.astype(np.float32)
    grade = ops.grade_model(linear, adj, arm)
    convert = ops.linear_color_transform(grade) if color else grade
    code, enc = ops.quantize16(convert, mode)
    labels = _zero_origin(linear, grade, convert, code)
    from collections import Counter
    origins = dict(Counter(labels))
    per_channel_origins = {}
    for ch, name in enumerate(CHANNEL_NAMES):
        per_channel_origins[name] = dict(Counter(_zero_origin(
            linear[:, ch:ch + 1], grade[:, ch:ch + 1],
            convert[:, ch:ch + 1], code[:, ch:ch + 1])))
    first_zero, reversals = _first_zero_and_reversal(linear, grade, convert, code)
    threshold = _threshold_context(linear, grade, convert, code, mode)
    n_gray = len(gray)
    gray_code = code[:n_gray]
    gray_lin = linear[:n_gray]
    threshold_samples = []
    thr = ops.min_resolvable_input(mode)
    for i in range(len(gray)):
        v = float(gray[i, 0])
        if 0.5 * thr <= v <= 2.0 * thr:
            threshold_samples.append({"value": v, "code": int(gray_code[i, 0])})
    # Minimum positive linear_in that yields a nonzero 16-bit code.
    nonzero_mask = (code > 0) & (linear > 0.0)
    min_pos = None
    if np.any(nonzero_mask):
        min_pos = float(np.min(linear[nonzero_mask]))
    # For neutral grayscale only, compare against analytical floor.
    gray_nonzero = (gray_code > 0) & (gray_lin > 0.0)
    gray_min_pos = None
    if np.any(gray_nonzero):
        gray_min_pos = float(np.min(gray_lin[gray_nonzero]))
    return {
        "recipe": recipe, "arm": arm, "mode": mode, "color": color,
        "requires_stage_dump": False,
        "samples": int(linear.shape[0]),
        "channels": 3,
        "stages": {
            "linear_in": _stage_counts(linear, "linear_in"),
            "grade": _stage_counts(grade, "grade"),
            "convert": _stage_counts(convert, "convert"),
            "out16": {
                "stage": "out16",
                "zero_codes": int(np.sum(code == 0)),
                "nonzero_codes": int(np.sum(code > 0)),
                "all_zero_pixels": int(np.sum(np.all(code == 0, axis=-1))),
                "single_channel_zero_pixels": int(np.sum(
                    np.sum(code == 0, axis=-1) == 2)),
                "min_nonzero_code": int(np.min(code[code > 0])) if np.any(code > 0) else None,
                "max_code": int(np.max(code)),
            },
        },
        "zero_origins": origins,
        "per_channel_origins": per_channel_origins,
        "first_zero_by_channel": first_zero,
        "reversal_by_channel": reversals,
        "threshold": threshold,
        "threshold_samples": threshold_samples,
        "per_channel_stages": {
            "linear_in": _per_channel_stage_counts(linear),
            "grade": _per_channel_stage_counts(grade),
            "convert": _per_channel_stage_counts(convert),
        },
        "min_positive_linear_in_nonzero_out16": min_pos,
        "min_positive_linear_in_nonzero_out16_grayscale": gray_min_pos,
        "analytical_min_resolvable_input": ops.min_resolvable_input(mode),
        "grayscale_names": [f"gray:{v:g}" for v in gray[:, 0]],
        "single_channel_names": single_names,
    }


def probe_report(mode: int = 0) -> dict:
    arms = {}
    for recipe in ops.RECIPES:
        for arm in ops.ARMS:
            key = f"{recipe}:{arm}"
            arms[key] = trace_no_film_probes(recipe, arm, mode=mode)
    return {
        "schema": "raw03d-cpu-probes-v1",
        "mode": mode,
        "cctf": ops.CCTF_MODES.get(mode, "unknown"),
        "analytical_min_resolvable_input": ops.min_resolvable_input(mode),
        "probes": arms,
    }


def identity_selftest() -> dict:
    """Original identity self-test: zero grade A/D2 and zero input stay identity."""
    failures = []
    mode = 0
    # Zero-grade A/D2 must be exact identity for positive/negative probes.
    vals = np.array(
        [0.0, 1e-12, 1e-9, 1e-7, 5.906e-7, 1e-6, 1e-5, 1e-4, 0.001, 0.01,
         0.18, 0.5, 1.0, -1e-9, -0.001], dtype=np.float32)
    rgb = np.repeat(vals[:, None], 3, axis=1)
    for arm in ops.ARMS:
        out = ops.apply_operator(rgb, arm, 0.0)
        if not np.array_equal(out, rgb):
            failures.append(f"zero contrast {arm} not identity")
    # Zero recipe through grade_model and stage trace.
    for arm in ops.ARMS:
        grade = ops.grade_model(rgb, ops.RECIPES["zero"]["adjustments"], arm)
        if not np.array_equal(grade, rgb):
            failures.append(f"zero recipe {arm} grade not identity")
        trace = trace_no_film_probes("zero", arm, mode=mode, color=False)
        if trace["stages"]["linear_in"]["all_zero_pixels"] != 5:
            failures.append(f"zero recipe {arm} all-zero input count")
        if trace["stages"]["out16"]["all_zero_pixels"] < 1:
            failures.append(f"zero recipe {arm} all-zero output lost")
        # Negative input must clip only at output quantization, not in grade.
        if (trace["stages"]["grade"]["negative_elements"]
                != trace["stages"]["linear_in"]["negative_elements"]):
            failures.append(f"zero recipe {arm} negative grade identity count")
    # All-zero RGB and single-channel zero.
    zero = np.zeros((1, 3), dtype=np.float32)
    for arm in ops.ARMS:
        if not np.array_equal(ops.apply_operator(zero, arm, 0.0), zero):
            failures.append(f"{arm} all-zero identity")
        code, _ = ops.quantize16(zero, mode)
        if int(code[0, 0]) != 0:
            failures.append(f"{arm} all-zero code")
    return {"ok": not failures, "failures": failures,
            "mode": mode, "arms": list(ops.ARMS),
            "analytical_min_resolvable_input": ops.min_resolvable_input(mode)}


def min_resolvable_by_mode() -> dict:
    return {mode: ops.min_resolvable_input(mode) for mode in sorted(ops.CCTF_MODES)}
