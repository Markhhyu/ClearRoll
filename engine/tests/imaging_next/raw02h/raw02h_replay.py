"""NumPy FP32 replay of engine/src/shaders/vulkan/spk_minilab.comp.

Research-only CPU arithmetic; synthetic/public inputs only.  Mirrors the
default (buffer) minilab shader path: recovered log-positive epilogue, right-
biased curve interpolation with shader endpoint/step rules, paper-CMY
trilinear table with row-major (S,S,S,3) layout (i=q0/channel0, j=q1/channel1,
k=q2/channel2), and the exact scalar evaluation order of the shader paper
formula.  No LUT correctness is assumed; formal data awaits its freeze.
"""
from __future__ import annotations

from collections.abc import Mapping
import numpy as np

_F32 = np.float32
_LOG2_10 = _F32(3.321928094887362)
_LOG_10 = _F32(np.log(_F32(10.0)))
_EPS10 = _F32(1e-10)
_ZERO = _F32(0.0)
_ONE = _F32(1.0)

REQUIRED_CONSTANTS = ("chd", "ixs", "base", "ep", "x", "inv", "y", "lo", "inv_span")
EPILOGUE_CONSTANTS = ("chd", "ixs", "base", "ep")
CURVE_CONSTANTS = ("x", "inv", "y")
TABLE_CONSTANTS = ("lo", "inv_span")
REPLAY_KEYS = ("a", "v", "positive", "raw", "clamped", "outside", "q", "cell",
               "frac", "paper", "vertices", "weights")
SAMPLE_KEYS = ("positive", "raw", "clamped", "outside", "q", "cell", "frac",
               "paper", "vertices", "weights")
EPILOGUE_KEYS = ("a", "v")
_RESIDUAL_KEYS = REPLAY_KEYS

__all__ = [
    "REQUIRED_CONSTANTS", "REPLAY_KEYS", "SAMPLE_KEYS", "EPILOGUE_KEYS",
    "replay", "sample", "epilogue", "interpolate", "stage_residuals",
    "residuals",
]


def _as_f32(name: str, value) -> np.ndarray:
    if value is None:
        raise ValueError(f"{name}: expected numeric float32 array")
    try:
        probe = np.asarray(value)
    except Exception:
        raise ValueError(f"{name}: expected numeric float32 array") from None
    if probe.dtype.kind == "c":
        raise ValueError(f"{name}: complex values are not supported")
    try:
        arr = np.asarray(value, dtype=np.float32)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name}: expected numeric float32 array") from None
    if not np.isfinite(arr).all():
        raise ValueError(f"{name}: non-finite values")
    return arr


def _vector(name: str, value) -> np.ndarray:
    arr = _as_f32(name, value)
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise ValueError(f"{name}: expected shape (N,3)")
    return arr


def _parse_constants(constants, required: tuple[str, ...]) -> dict:
    if not isinstance(constants, Mapping):
        raise ValueError("constants: expected mapping")
    parsed = {}
    for key in required:
        if key not in constants:
            raise ValueError(f"constants: missing {key}")
        arr = _as_f32(f"constants.{key}", constants[key])
        if arr.ndim != 1:
            raise ValueError(f"constants.{key}: must be flattened 1-D")
        parsed[key] = arr
    if "chd" in parsed:
        if parsed["chd"].size < 3 or parsed["chd"].size % 3:
            raise ValueError("constants.chd: length must be 3*NL")
        nl = parsed["chd"].size // 3
        parsed["NL"] = nl
        if "ixs" in parsed and parsed["ixs"].size != parsed["chd"].size:
            raise ValueError("constants.ixs: length must match chd")
        if "base" in parsed and parsed["base"].size != nl:
            raise ValueError("constants.base: length must equal NL")
    if "ixs" in parsed and "chd" not in parsed:
        if parsed["ixs"].size < 3 or parsed["ixs"].size % 3:
            raise ValueError("constants.ixs: length must be 3*NL")
    if "x" in parsed:
        if parsed["x"].size < 3 or parsed["x"].size % 3:
            raise ValueError("constants.x: length must be 3*K")
        k = parsed["x"].size // 3
        parsed["K"] = k
        x = parsed["x"].reshape(k, 3)
        if np.any(np.diff(x, axis=0) < 0):
            raise ValueError("constants.x: must be non-decreasing per channel")
        if "y" in parsed and parsed["y"].size != parsed["x"].size:
            raise ValueError("constants.y: length must match x")
        if "inv" in parsed and parsed["inv"].size != (k - 1) * 3:
            raise ValueError("constants.inv: length must be 3*(K-1)")
    if "inv" in parsed and "x" not in parsed:
        if parsed["inv"].size % 3:
            raise ValueError("constants.inv: length must be 3*(K-1)")
    if "y" in parsed and "x" not in parsed:
        if parsed["y"].size < 3 or parsed["y"].size % 3:
            raise ValueError("constants.y: length must be 3*K")
    if "ep" in parsed and parsed["ep"].size != 6:
        raise ValueError("constants.ep: length must be 6")
    if "lo" in parsed and parsed["lo"].size != 3:
        raise ValueError("constants.lo: length must be 3")
    if "inv_span" in parsed and parsed["inv_span"].size != 3:
        raise ValueError("constants.inv_span: length must be 3")
    if "inv_span" in parsed and np.any(parsed["inv_span"] <= _ZERO):
        raise ValueError("constants.inv_span: must be positive")
    return parsed


def _parse_lut(lut) -> tuple[np.ndarray, int]:
    arr = _as_f32("lut", lut)
    if arr.ndim != 4:
        raise ValueError("lut: expected shape (S,S,S,3)")
    s0, s1, s2, channels = arr.shape
    if channels != 3:
        raise ValueError("lut: last dimension must be 3")
    if s0 != s1 or s0 != s2 or s0 < 1:
        raise ValueError("lut: first three dimensions must be equal S>=1")
    return arr, int(s0)


def _epilogue_arrays(negative: np.ndarray, parsed: dict) -> tuple[np.ndarray, np.ndarray]:
    n = negative.shape[0]
    c0, c1, c2 = negative[:, 0], negative[:, 1], negative[:, 2]
    a0 = np.zeros(n, dtype=np.float32)
    a1 = np.zeros(n, dtype=np.float32)
    a2 = np.zeros(n, dtype=np.float32)
    chd = parsed["chd"].reshape(-1, 3)
    ixs = parsed["ixs"].reshape(-1, 3)
    base = parsed["base"]
    with np.errstate(over="ignore", invalid="ignore", divide="ignore", under="ignore"):
        for l in range(int(parsed["NL"])):
            d = c0 * chd[l, 0] + c1 * chd[l, 1] + c2 * chd[l, 2] + base[l]
            if not np.isfinite(d).all():
                raise ValueError("d: non-finite intermediate")
            exponent = (-d) * _LOG2_10
            if not np.isfinite(exponent).all():
                raise ValueError("epilogue exponent: non-finite intermediate")
            t = np.exp2(exponent)
            if not np.isfinite(t).all():
                raise ValueError("t: non-finite intermediate")
            a0 = a0 + t * ixs[l, 0]
            a1 = a1 + t * ixs[l, 1]
            a2 = a2 + t * ixs[l, 2]
        a = np.stack((a0, a1, a2), axis=1).astype(np.float32, copy=False)
        if not np.isfinite(a).all():
            raise ValueError("a: non-finite intermediate")
        ep = parsed["ep"]
        cols = []
        for ch in range(3):
            x = a[:, ch] * ep[ch] + ep[3 + ch]
            if not np.isfinite(x).all():
                raise ValueError("epilogue response: non-finite intermediate")
            x = np.maximum(x, _ZERO) + _EPS10
            if not np.isfinite(x).all():
                raise ValueError("epilogue response: non-finite intermediate")
            v = np.log(x) / _LOG_10
            cols.append(v.astype(np.float32, copy=False))
        v = np.stack(cols, axis=1).astype(np.float32, copy=False)
        if not np.isfinite(v).all():
            raise ValueError("v: non-finite intermediate")
    return a, v


def _interpolate_arrays(v: np.ndarray, parsed: dict) -> np.ndarray:
    n = v.shape[0]
    k = int(parsed["K"])
    x = parsed["x"].reshape(k, 3)
    inv = parsed["inv"].reshape(k - 1, 3)
    y = parsed["y"].reshape(k, 3)
    out = np.empty((n, 3), dtype=np.float32)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore", under="ignore"):
        for ch in range(3):
            xv, invv, yv = x[:, ch], inv[:, ch], y[:, ch]
            val = v[:, ch]
            res = np.empty(n, dtype=np.float32)
            lo_mask = val <= xv[0]
            hi_mask = (~lo_mask) & (val >= xv[-1])
            res[lo_mask] = yv[0]
            res[hi_mask] = yv[-1]
            interior = ~(lo_mask | hi_mask)
            idx = np.flatnonzero(interior)
            if idx.size:
                vals = val[idx]
                lo = np.zeros(idx.size, dtype=np.int64)
                hi = np.full(idx.size, k, dtype=np.int64)
                while np.any(lo < hi):
                    mid = lo + ((hi - lo) >> 1)
                    cond = xv[mid] <= vals
                    lo = np.where(cond, mid + 1, lo)
                    hi = np.where(cond, hi, mid)
                low = lo - 1
                if np.any((low < 0) | (low >= k - 1)):
                    raise ValueError("interpolate: x axis search out of range")
                fraction = (vals - xv[low]) * invv[low]
                y0 = yv[low]
                y1 = yv[low + 1]
                res[idx] = y0 + fraction * (y1 - y0)
            out[:, ch] = res
        if not np.isfinite(out).all():
            raise ValueError("positive: non-finite intermediate")
    return out


def _sample_parsed(positive: np.ndarray, parsed: dict, lut: np.ndarray,
                   s: int) -> dict:
    n = positive.shape[0]
    lo = parsed["lo"]
    inv_span = parsed["inv_span"]
    with np.errstate(over="ignore", invalid="ignore", divide="ignore", under="ignore"):
        raw = (positive - lo) * inv_span
        if not np.isfinite(raw).all():
            raise ValueError("raw: non-finite intermediate")
        clamped = np.clip(raw, _ZERO, _ONE).astype(np.float32, copy=False)
        outside = (raw < _ZERO) | (raw > _ONE)
        q = (clamped * _F32(s - 1)).astype(np.float32, copy=False)
        if not np.isfinite(q).all():
            raise ValueError("q: non-finite intermediate")
        cell = np.floor(q).astype(np.int64)
        frac = (q - cell.astype(np.float32)).astype(np.float32, copy=False)
        i0, j0, k0 = cell[:, 0], cell[:, 1], cell[:, 2]
        last = np.int64(s - 1)
        i1 = np.minimum(i0 + 1, last)
        j1 = np.minimum(j0 + 1, last)
        k1 = np.minimum(k0 + 1, last)
        corners = []
        for di, dj, dk in ((0, 0, 0), (0, 0, 1), (0, 1, 0), (0, 1, 1),
                           (1, 0, 0), (1, 0, 1), (1, 1, 0), (1, 1, 1)):
            ii = i1 if di else i0
            jj = j1 if dj else j0
            kk = k1 if dk else k0
            corners.append(lut[ii, jj, kk, :])
        vertices = np.stack(corners, axis=1).astype(np.float32, copy=False)
        fx, fy, fz = frac[:, 0], frac[:, 1], frac[:, 2]
        w0 = (_ONE - fx).astype(np.float32, copy=False)
        w1 = fx
        vv0 = (_ONE - fy).astype(np.float32, copy=False)
        vv1 = fy
        u0 = (_ONE - fz).astype(np.float32, copy=False)
        u1 = fz
        weights = np.stack((
            w0 * vv0 * u0, w0 * vv0 * u1, w0 * vv1 * u0, w0 * vv1 * u1,
            w1 * vv0 * u0, w1 * vv0 * u1, w1 * vv1 * u0, w1 * vv1 * u1,
        ), axis=1).astype(np.float32, copy=False)
        paper_cols = []
        for ch in range(3):
            c000, c001, c010, c011 = (vertices[:, 0, ch], vertices[:, 1, ch],
                                      vertices[:, 2, ch], vertices[:, 3, ch])
            c100, c101, c110, c111 = (vertices[:, 4, ch], vertices[:, 5, ch],
                                      vertices[:, 6, ch], vertices[:, 7, ch])
            c00 = c000 * u0 + c001 * u1
            c01 = c010 * u0 + c011 * u1
            c10 = c100 * u0 + c101 * u1
            c11 = c110 * u0 + c111 * u1
            paper_ch = (c00 * vv0 + c01 * vv1) * w0 + (c10 * vv0 + c11 * vv1) * w1
            paper_cols.append(paper_ch.astype(np.float32, copy=False))
        paper = np.stack(paper_cols, axis=1).astype(np.float32, copy=False)
        if not np.isfinite(paper).all():
            raise ValueError("paper: non-finite intermediate")
    return {
        "positive": positive,
        "raw": raw.astype(np.float32, copy=False),
        "clamped": clamped,
        "outside": outside,
        "q": q,
        "cell": cell,
        "frac": frac,
        "paper": paper,
        "vertices": vertices,
        "weights": weights,
    }


def replay(negative, constants, lut) -> dict[str, np.ndarray]:
    """Replay the minilab shader for an Nx3 negative density input.

    ``negative`` is Nx3 CMY density; ``lut`` is (S,S,S,3) FP32 with axes
    (q0,q1,q2,channel); ``constants`` maps flattened FP32 arrays named after
    the Vulkan bindings (chd, ixs, base, ep, x, inv, y, lo, inv_span).
    Returns a, v, positive, raw (unclamped normalized), clamped, outside,
    q (grid units), cell (int64 base point), frac, paper, vertices
    (N,8,3 in 000,001,...111 order), weights (N,8 same order).
    """
    neg = _vector("negative", negative)
    parsed = _parse_constants(constants, REQUIRED_CONSTANTS)
    lut_arr, s = _parse_lut(lut)
    a, v = _epilogue_arrays(neg, parsed)
    positive = _interpolate_arrays(v, parsed)
    down = _sample_parsed(positive, parsed, lut_arr, s)
    return {"a": a, "v": v, **down}


def sample(positive, constants, lut) -> dict[str, np.ndarray]:
    """Sample the paper table from already-interpolated log-positive values.

    ``positive`` is Nx3; ``constants`` must provide lo and inv_span (other
    constants keys are accepted and ignored); ``lut`` is (S,S,S,3) FP32.
    Returns positive, raw, clamped, outside, q, cell, frac, paper, vertices,
    weights (same conventions as replay).
    """
    pos = _vector("positive", positive)
    parsed = _parse_constants(constants, TABLE_CONSTANTS)
    lut_arr, s = _parse_lut(lut)
    return _sample_parsed(pos, parsed, lut_arr, s)


def epilogue(negative, constants) -> dict[str, np.ndarray]:
    """Return the pre-curve stages a (N,3) and v (N,3) for stage residuals."""
    neg = _vector("negative", negative)
    parsed = _parse_constants(constants, EPILOGUE_CONSTANTS)
    a, v = _epilogue_arrays(neg, parsed)
    return {"a": a, "v": v}


def interpolate(v, constants) -> np.ndarray:
    """Evaluate the per-channel curve v -> positive (N,3), shader semantics."""
    vals = _vector("v", v)
    parsed = _parse_constants(constants, CURVE_CONSTANTS)
    return _interpolate_arrays(vals, parsed)


def _finite_or_int(arr: np.ndarray) -> bool:
    if arr.dtype.kind in "biu":
        return True
    return bool(np.isfinite(arr).all())


def stage_residuals(result, reference, keys=None) -> dict[str, dict]:
    """Per-stage residual summary between two replay/stage dictionaries.

    Default compares common keys in REPLAY_KEYS.  Each stage reports
    shape_ok, exact, differing_count, total_count, max_abs, mean_abs,
    result_finite, reference_finite, finite and dtypes.  Bool/int stages use
    inequality counts; float stages use FP64 magnitude of the FP32 difference.
    """
    if not isinstance(result, Mapping) or not isinstance(reference, Mapping):
        raise ValueError("stage_residuals: expected mappings")
    if keys is None:
        keys = [k for k in _RESIDUAL_KEYS if k in result and k in reference]
        if not keys:
            raise ValueError("stage_residuals: no common stage keys")
    elif isinstance(keys, str):
        keys = [keys]
    else:
        keys = list(keys)
        if not keys:
            raise ValueError("stage_residuals: empty keys")
        for key in keys:
            if key not in result or key not in reference:
                raise ValueError(f"stage_residuals: missing stage {key}")
    out = {}
    for key in keys:
        if key not in result or key not in reference:
            raise ValueError(f"stage_residuals: missing stage {key}")
        a = np.asarray(result[key])
        b = np.asarray(reference[key])
        shape_ok = a.shape == b.shape
        if not shape_ok:
            out[key] = {
                "shape_ok": False, "exact": False,
                "result_shape": list(a.shape), "reference_shape": list(b.shape),
                "differing_count": None, "total_count": None,
                "max_abs": None, "mean_abs": None,
                "result_finite": None, "reference_finite": None, "finite": False,
                "result_dtype": str(a.dtype), "reference_dtype": str(b.dtype),
            }
            continue
        total = int(a.size)
        result_finite = _finite_or_int(a)
        reference_finite = _finite_or_int(b)
        finite = result_finite and reference_finite
        if total == 0:
            out[key] = {
                "shape_ok": True, "exact": True, "differing_count": 0,
                "total_count": 0, "max_abs": 0.0, "mean_abs": 0.0,
                "result_finite": result_finite, "reference_finite": reference_finite,
                "finite": finite, "result_dtype": str(a.dtype),
                "reference_dtype": str(b.dtype),
            }
            continue
        diff = a != b
        differing = int(np.sum(diff))
        if finite:
            da = a.astype(np.float64) - b.astype(np.float64)
            absd = np.abs(da)
            max_abs = float(np.max(absd))
            mean_abs = float(np.mean(absd))
        else:
            max_abs = None
            mean_abs = None
        out[key] = {
            "shape_ok": True, "exact": bool(np.array_equal(a, b)),
            "differing_count": differing, "total_count": total,
            "max_abs": max_abs, "mean_abs": mean_abs,
            "result_finite": result_finite, "reference_finite": reference_finite,
            "finite": finite, "result_dtype": str(a.dtype),
            "reference_dtype": str(b.dtype),
        }
    return out


residuals = stage_residuals
