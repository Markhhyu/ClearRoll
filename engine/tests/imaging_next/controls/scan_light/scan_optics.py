"""Offline B2 checks for Endura scan light, viewing light and the original gray frame.

The caller supplies the original spectra on the 380:5:780 nm grid. No prepared
shader weights, display transforms or image files are consumed here.
"""

import numpy as np


def _array(name, values, shape, *, dyes=False):
    if type(values) is not np.ndarray or values.dtype != np.float64:
        raise TypeError(f"{name} must be a float64 array")
    if values.shape != shape:
        raise ValueError(f"{name} must have shape {shape}")
    if np.isinf(values).any() or (not dyes and np.isnan(values).any()):
        raise ValueError(f"invalid {name} value")


def _illuminant(lamp, cmf):
    _array("lamp", lamp, (81,))
    _array("cmf", cmf, (81, 3))
    # Keep signed CMF values in the integral, including the small Z lobe.
    if np.any(lamp <= 0) or np.any(cmf[:, 1] < 0):
        raise ValueError("expected positive spectral power and nonnegative Y weights")
    weighted = lamp[:, None] * cmf
    if not np.isfinite(weighted).all():
        raise ValueError("non-finite illuminant weights")
    return weighted


def _white_y(weighted):
    y = weighted[:, 1].sum()
    if not np.isfinite(y) or y <= 0:
        raise ValueError("invalid illuminant normalizer")
    return y


def white(lamp, cmf):
    """Return the XYZ white of the light on all 81 rows, with Y = 1."""
    with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
        weighted = _illuminant(lamp, cmf)
        y = _white_y(weighted)
        result = np.array([weighted[:, 0].sum() / y, 1.0, weighted[:, 2].sum() / y])
    if not np.isfinite(result).all() or np.any(result <= 0):
        raise ValueError("invalid XYZ white")
    return result


def integrate(cmy, base, dyes, lamp, cmf, *, truncate=False):
    """Return (N,3) linear XYZ, before adaptation, for N paper CMY densities.

    CMY may be a float32 capture. All calculations use float64. As in
    baseline/scan_spectral.cpp, any missing dye removes the entire wavelength
    from the numerator, even at zero CMY. Only the deliberately wrong control
    truncate=True also removes these rows from the normalizing white Y.
    """
    if type(truncate) is not bool:
        raise TypeError("truncate must be bool")
    if type(cmy) is not np.ndarray or cmy.dtype not in (np.float32, np.float64):
        raise TypeError("cmy must be a float32 or float64 array")
    if cmy.ndim != 2 or not cmy.shape[0] or cmy.shape[1] != 3 or not np.isfinite(cmy).all():
        raise ValueError("expected finite, nonempty (N,3) CMY")
    _array("base", base, (81,))
    _array("dyes", dyes, (81, 3), dyes=True)
    valid = np.isfinite(dyes).all(axis=1)
    wavelengths = np.arange(380, 781, 5)
    if not np.array_equal(valid, (wavelengths >= 405) & (wavelengths <= 695)):
        raise ValueError("unexpected Endura coverage")

    with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
        weighted = _illuminant(lamp, cmf)
        weights = weighted[valid]
        normalizer = _white_y(weights if truncate else weighted)
        channels = dyes[valid].T
        fog = base[valid]
        result = np.empty(cmy.shape, np.float64)
        # Bound temporaries independently of frame size.
        for start in range(0, len(cmy), 2048):
            block = cmy[start : start + 2048].astype(np.float64, copy=False)
            density = block @ channels + fog
            if not np.isfinite(density).all():
                raise ValueError("non-finite spectral density")
            result[start : start + len(block)] = np.power(10.0, -density) @ weights
        result /= normalizer
    if not np.isfinite(result).all():
        raise ValueError("non-finite scan integral")
    return np.maximum(result, 0.0) + 1e-10


def matrix(scan_white, view_white, rgb_white, xyz_to_rgb, cat02):
    """Return a mathematical left multiplier M. Apply to rows with xyz @ M.T.

    pipeline.cpp builds RGB_from_XYZ @ CAT(scan, RGB white) @ CAT(scan, view).
    Both CATs use the scan white as source. Adapting view back to RGB white
    instead would cancel the proofing effect. Inputs are row-major, before
    the transpose used for the shader upload.
    """
    for name, w in (("scan", scan_white), ("view", view_white), ("rgb", rgb_white)):
        _array(name, w, (3,))
        if np.any(w <= 0) or abs(w[1] - 1.0) > 64 * np.finfo(np.float64).eps:
            raise ValueError(f"{name} white must have positive XYZ and Y=1")
    for name, m in (("xyz_to_rgb", xyz_to_rgb), ("cat02", cat02)):
        _array(name, m, (3, 3))
        if np.linalg.matrix_rank(m) != 3:
            raise ValueError(f"singular {name}")

    def cone(w):
        response = cat02 @ (w / w[1])
        if not np.isfinite(response).all() or np.any(response <= 0):
            raise ValueError("invalid CAT02 cone response")
        return response

    def adapt(source, target):
        # Solve C A = diag(target / source) C in the common cone basis.
        return np.linalg.solve(cat02, (target / source)[:, None] * cat02)

    with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
        source, view, rgb = map(cone, (scan_white, view_white, rgb_white))
        result = xyz_to_rgb.copy()
        scan_xy = scan_white[:2] / scan_white.sum()
        rgb_xy = rgb_white[:2] / rgb_white.sum()
        # Only the scan-to-colourspace check uses colour.cpp's allclose2.
        if not np.allclose(scan_xy, rgb_xy, rtol=1e-5, atol=1e-8):
            result = result @ adapt(source, rgb)
        if not np.array_equal(scan_white, view_white):
            result = result @ adapt(source, view)
    if not np.isfinite(result).all():
        raise ValueError("invalid adaptation matrix")
    return result


def gray_checks(base, scan, both, view_a):
    """Exact comparisons of full-frame RGB means for the 128x128 gray-160 test.

    Arguments are uint16 RGB frames in the same order as worker.scan_metrics.
    Divide signed_sums by denominator for the signed differences of means.
    """

    def totals(frame):
        if type(frame) is not np.ndarray or frame.dtype != np.uint16:
            raise TypeError("expected uint16 RGB")
        if frame.shape != (128, 128, 3):
            raise ValueError("expected the entire 128x128 RGB frame")
        return frame.sum(axis=(0, 1), dtype=np.int64)

    default, d65, same, a = map(totals, (base, scan, both, view_a))
    sums = {"scan": d65 - default, "view": a - default, "no_double_adaptation": same - d65}
    denominator = 128 * 128 * 65535
    return {
        "scan": 500 * int(np.abs(sums["scan"]).max()) > denominator,
        "view": 100 * int(np.abs(sums["view"]).max()) > denominator,
        "no_double_adaptation": 5000 * int(np.abs(sums["no_double_adaptation"]).max()) < denominator,
        "signed_sums": {k: v.tolist() for k, v in sums.items()},
        "denominator": denominator,
    }
