"""Exploratory analytic curves on 380..780 nm inclusive, in 5 nm steps.

All coefficients are invented for synthetic stress cases. The group names
describe shapes only. No measured light, material or camera data are used.
"""

import numpy as np


def _gaussian(nm, center, sigma):
    return np.exp(-0.5 * ((nm - center) / sigma) ** 2)


def _rise(nm, center, width):
    return 1.0 / (1.0 + np.exp((center - nm) / width))


# Distant tails of narrow peaks can underflow. Every such term is added
# to a positive baseline. Keep all other floating-point errors visible.
@np.errstate(under="ignore")
def lights():
    """Three strictly positive relative spectra, each float64[81] with mean 1."""
    nm = np.arange(380, 781, 5, dtype=np.float64)
    # A small positive pedestal keeps the narrow sources defined at every bin.
    curves = {
        "narrow_led": 0.002 + _gaussian(nm, 455, 8),
        "rgb_led": (
            0.003 + 0.75 * _gaussian(nm, 450, 10) + _gaussian(nm, 535, 13) + 0.85 * _gaussian(nm, 625, 11)
        ),
        "mixed": (
            0.12 + 0.55 * _gaussian(nm, 440, 15) + 0.70 * _gaussian(nm, 570, 86) + 0.40 * _rise(nm, 630, 45)
        ),
    }
    for curve in curves.values():
        curve /= curve.mean()
        if not np.isfinite(curve).all() or np.any(curve <= 0):
            raise ValueError("invalid synthetic light")
    return curves


def _check_reflectance(rows):
    if (
        type(rows) is not np.ndarray
        or rows.dtype != np.float64
        or rows.ndim != 2
        or rows.shape[1] != 81
        or rows.shape[0] == 0
    ):
        raise ValueError("expected nonempty float64[N, 81] reflectances")
    if not np.isfinite(rows).all() or np.any((rows < 0) | (rows > 1)):
        raise ValueError("reflectance must be finite and in [0, 1]")


@np.errstate(under="ignore")
def surfaces():
    """Eight synthetic shape groups, four float64 reflectance rows per group."""
    nm = np.arange(380, 781, 5, dtype=np.float64)

    def g(center, sigma):
        return _gaussian(nm, center, sigma)

    def s(center, width):
        return _rise(nm, center, width)

    def portrait(base, lift, dip):
        # Broad rising continuum with two local troughs. Each row changes
        # the slopes and troughs as well as the overall reflectance.
        return np.stack(
            [
                base
                + lift * s(545 + 6 * j, 54 - 3 * j)
                + 0.14 * lift * g(475 + 5 * j, 33)
                - dip * ((1.0 - 0.1 * j) * g(540, 10) + (0.6 + 0.1 * j) * g(575, 12))
                for j in range(4)
            ]
        )

    groups = {
        "near_black": np.stack(
            [
                np.full_like(nm, 1e-6),
                1e-5 + 9e-5 * g(425, 33),
                1e-4 + 9e-4 * s(620, 32),
                0.001 + 0.004 * g(525, 50),
            ]
        ),
        "neutral_gray": np.stack([np.full_like(nm, value) for value in (0.0184, 0.184, 0.5, 1.0)]),
        "blue_violet": np.stack(
            [
                0.015
                + (0.60 - 0.05 * j) * g(405 + 15 * j, 17 + 3 * j)
                + (0.08 + 0.05 * j) * g(670 - 5 * j, 32)
                for j in range(4)
            ]
        ),
        "red_lip": np.stack(
            [
                0.025 + (0.05 + 0.02 * j) * g(440, 35) + (0.30 + 0.08 * j) * s(580 + 8 * j, 13 + 2 * j)
                for j in range(4)
            ]
        ),
        "green_leaf": np.stack(
            [
                0.015 + (0.10 + 0.03 * j) * g(535 + 5 * j, 26) + (0.45 + 0.07 * j) * s(695 + 7 * j, 9)
                for j in range(4)
            ]
        ),
        "light_skin": portrait(0.16, 0.50, 0.065),
        "dark_skin": portrait(0.035, 0.23, 0.015),
        # Local features on either side of the extension interval, an
        # interior peak and a separated doublet. All peaks lie on the grid.
        "narrow_band": np.stack(
            [
                0.01 + 0.85 * g(385, 5),
                0.01 + 0.85 * g(770, 5),
                0.01 + 0.85 * g(520, 5),
                0.01 + 0.52 * g(430, 5) + 0.78 * g(675, 6),
            ]
        ),
    }
    for rows in groups.values():
        _check_reflectance(rows)
    return groups


def extend(spectra, mode):
    """Copy [N, 81] reflectances, retaining the inclusive 400..700 nm interval.

    full keeps the original wings, zero fills them with zero, and flat
    replicates each row's nearest boundary value across each wing.
    """
    if type(mode) is not str or mode not in ("full", "zero", "flat"):
        raise ValueError("expected full, zero or flat")
    _check_reflectance(spectra)
    result = spectra.copy()
    if mode == "zero":
        result[:, :4] = 0.0
        result[:, 65:] = 0.0
    elif mode == "flat":
        result[:, :4] = spectra[:, 4:5]
        result[:, 65:] = spectra[:, 64:65]
    return result
