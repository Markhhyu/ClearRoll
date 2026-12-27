"""Offline S2 controls on the 380..780 nm grid, in increasing 5 nm steps.

The estimated templates, estimated sensor and ridge fit follow the equations in
engine/src/core/camera_ssf.cpp. Inputs are supplied in memory as float64 arrays.
"""

from hashlib import sha256

import numpy as np

# The sole signed CMF exception registered in reference/direct_integral.py (S1).
_CMF_SHA256 = "67353d5763477a0c39ea061f37b46c4c7bfc768f963aebd151ec0830f62903a1"
_Z_650 = -1.2705494208814505e-21


def _check(x, shape, label):
    if type(x) is not np.ndarray or x.dtype != np.float64 or x.shape != shape:
        raise ValueError(f"{label} requires a float64 array of shape {shape}")
    if not np.isfinite(x).all():
        raise ValueError(f"nonfinite {label}")


def _gauss(nm, center, width):
    d = (nm - center) / width
    return np.exp(-0.5 * d * d)


def _sigmoid(nm, center, width):
    return 1.0 / (1.0 + np.exp(-(nm - center) / width))


def templates():
    """Return the 24 estimated reflectance spectra in colorchecker_spectrum order."""
    nm = np.arange(380, 781, 5, dtype=np.float64)

    def g(center, width):
        return _gauss(nm, center, width)

    def s(center, width):
        return _sigmoid(nm, center, width)

    patches = [
        0.05 + 0.09 * s(560, 38) + 0.04 * s(640, 25),
        0.14 + 0.34 * s(540, 30) + 0.08 * g(435, 35),
        0.08 + 0.28 * g(465, 48) + 0.08 * s(690, 22),
        0.05 + 0.14 * g(542, 35) + 0.04 * s(695, 18),
        0.14 + 0.30 * g(452, 42) + 0.14 * s(650, 28),
        0.12 + 0.44 * g(515, 52),
        0.05 + 0.56 * s(575, 22),
        0.06 + 0.34 * g(445, 38) + 0.06 * s(685, 25),
        0.07 + 0.46 * s(595, 20) + 0.04 * g(440, 30),
        0.05 + 0.18 * g(435, 36) + 0.18 * s(655, 26),
        0.06 + 0.46 * s(535, 25) * (1.0 - 0.15 * s(660, 35)),
        0.06 + 0.60 * s(550, 20),
        0.04 + 0.30 * g(442, 34),
        0.05 + 0.34 * g(535, 34),
        0.04 + 0.58 * s(608, 16),
        0.07 + 0.72 * s(520, 18),
        0.10 + 0.24 * g(440, 40) + 0.44 * s(605, 22),
        0.08 + 0.38 * g(482, 50),
    ]
    patches.extend(np.full(81, grey) for grey in (0.90, 0.59, 0.36, 0.19, 0.09, 0.032))
    return np.clip(np.stack(patches), 0.01, 0.98)


def sensor():
    """Estimated sony_a7m4 linear RGB sensitivities, each peak set to 1 offline."""
    nm = np.arange(380, 781, 5, dtype=np.float64)
    window = _sigmoid(nm, 396, 5.5) * (1.0 - _sigmoid(nm, 682, 9))
    b = _gauss(nm, 458, 31) + 0.02 * _gauss(nm, 520, 22)
    g = _gauss(nm, np.where(nm > 532, 532 + 0.10 * 18, 532), 38)
    r = _gauss(nm, 608, 34) + 0.08 * _gauss(nm, 450, 24)
    raw = np.column_stack((r + 0.10 * g, g + 0.16 * r + 0.14 * b, b + 0.09 * g))
    raw = np.maximum(0.0, raw * window[:, None])
    return raw / raw.max(axis=0)


def fit(a, b):
    """Fit 24 white-relative linear ProPhoto RGB and film RGB rows in [0, 1].

    For each row the prediction is a @ M.T. The returned M preserves neutral
    white. Reject degenerate training data before adding the fixed ridge.
    """
    for data, label in ((a, "training RGB"), (b, "training film")):
        _check(data, (24, 3), label)
        if np.any((data < 0) | (data > 1)):
            raise ValueError(f"{label} outside [0, 1]")
    try:
        with np.errstate(all="raise"):
            if np.linalg.matrix_rank(a) < 3 or np.linalg.matrix_rank(b) < 3:
                raise ValueError("rank-deficient training data")
            gram = a.T @ a + 1e-4 * np.eye(3)
            m = np.linalg.solve(gram, a.T @ b).T
            sums = m.sum(axis=1, keepdims=True)
            if np.any(np.abs(sums) <= 1e-9):
                raise ValueError("degenerate white response")
            m = m / sums
            _check(m, (3, 3), "fit")
            if np.linalg.matrix_rank(m) < 3:
                raise ValueError("rank-deficient fit")
            if not np.allclose(m.sum(axis=1), 1.0, rtol=0, atol=2e-12):
                raise ValueError("unstable white normalization")
            return m
    except (ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError("invalid fit") from exc


def pair(light, cmf):
    """Project the fixed 550 nm pulse onto the joint illuminated RGB/XYZ nullspace.

    light is a strictly positive relative spectral power distribution. cmf has
    columns X, Y, Z. The two returned rows are unitless reflectance fractions.
    """
    _check(light, (81,), "light")
    _check(cmf, (81, 3), "CMF")
    if np.any(light <= 0):
        raise ValueError("light must be strictly positive")
    if np.any(cmf < 0) and not (
        np.count_nonzero(cmf < 0) == 1
        and cmf[54, 2] == _Z_650
        and sha256(cmf.astype("<f8", copy=False).tobytes(order="C")).hexdigest() == _CMF_SHA256
    ):
        raise ValueError("unregistered negative CMF")
    if np.any(cmf.max(axis=0) <= 0):
        raise ValueError("empty CMF channel")
    try:
        with np.errstate(all="raise"):
            # Nonzero column scaling and the common 5 nm factor leave the
            # nullspace unchanged. Weight both observers by the light once.
            columns = np.column_stack((sensor(), cmf))
            columns /= columns.max(axis=0)
            columns *= (light / light.max())[:, None]
            u, s, _ = np.linalg.svd(columns, full_matrices=False)
            eps = np.finfo(np.float64).eps * max(columns.shape)
            if s[-1] <= eps * s[0]:
                raise ValueError("rank-deficient RGB/XYZ constraints")
            v = -(u @ u[34])
            v[34] += 1.0
            peak = np.max(np.abs(v))
            if peak <= eps:
                raise ValueError("degenerate 550 nm projection")
            v /= peak
            if np.any(np.abs(v @ columns) > 2e-12 * np.linalg.norm(columns, axis=0)):
                raise ValueError("unstable RGB/XYZ projection")
            result = np.stack((0.5 + 0.4 * v, 0.5 - 0.4 * v))
            _check(result, (2, 81), "reflectance pair")
            if np.any((result < 0) | (result > 1)):
                raise ValueError("invalid reflectance fraction")
            return result
    except (ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError("invalid projection") from exc
