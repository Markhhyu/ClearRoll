"""Offline B2 factorial. Known spectra only, no estimation from rendered frames."""

import itertools
import json
from pathlib import Path

import numpy as np

if __package__:
    from . import scan_fixture as f
    from . import scan_optics as optics
else:
    import scan_fixture as f
    import scan_optics as optics

TOL = 2e-12
FLOOR = 1e-4
LEVELS = (0.0, 0.0625, 0.25, 0.5, 1.0, 1.75, 2.5)
SIZE = len(LEVELS) ** 3
LIGHTS = ("D50", "D65")
CONTROL = (1.0, 0.18, 0.02)
BANDS = np.arange(380, 781, 5)
VALID = (BANDS >= 405) & (BANDS <= 695)


def high(x):
    f.must(np.isfinite(x).all(), "nonfinite")
    return np.abs(x).max(axis=-1)


def terms(z):
    """Indices are [sample, physical light, reference white, RGB]."""
    f.must(
        z.ndim == 4 and z.shape[1:] == (2, 2, 3) and z.dtype == np.float64 and np.isfinite(z).all(),
        "four cells",
    )
    a, b, c, d = z[:, 0, 0], z[:, 0, 1], z[:, 1, 0], z[:, 1, 1]
    l0, l1, w0, w1 = c - a, d - b, b - a, d - c
    net = d - a
    cross = l1 - l0
    effects = np.stack((l0, l1, w0, w1, cross, net), axis=1)
    for error in (net - (l0 + w1), net - (l1 + w0), cross - (w1 - w0)):
        f.must(high(error).max() <= TOL, "four-cell closure")
    lamp = effects[:, :2]
    balance = effects[:, [3, 2]]
    opposed = ((lamp > TOL) & (balance < -TOL)) | ((lamp < -TOL) & (balance > TOL))
    weak = opposed & (np.abs(net[:, None, :]) < np.abs(lamp) - TOL)
    gap = high(net)[:, None] - high(lamp)
    point = np.select([gap < -TOL, gap > TOL], [-1, 1], default=0).astype(np.int8)
    return effects, weak, point


def _neutral(xyz_weighted, mask, reflectance):
    white = xyz_weighted[:, :, 1].sum(axis=1)
    row = xyz_weighted[:, mask, :].sum(axis=1) / white[:, None]
    return reflectance[:, None, None] * row[None, :, :]


def _padded(x):
    return np.maximum(x, 0.0) + 1e-10


def factor(materials):
    m = materials
    cmy = np.array(list(itertools.product(LEVELS, repeat=3)), dtype=np.float64)

    def scan(lamp, short):
        return optics.integrate(cmy, m["base"], m["dyes"], m[lamp], m["cmf"], truncate=short)

    real = np.stack([scan(l, False) for l in LIGHTS], axis=1)
    wrong_y = np.stack([scan(l, True) for l in LIGHTS], axis=1)
    white = np.stack([optics.white(m[l], m["cmf"]) for l in LIGHTS])
    actual = np.stack([optics.matrix(w, w, m["white"], m["rgb"], m["cat"]) for w in white])
    # Unconditionally adapt, even if the source and target xy match to
    # within the colour-space shortcut. This is an ideal control only.
    cone = m["cat"]
    inverse = np.linalg.inv(cone)
    target = cone @ m["white"]
    ideal = np.stack([m["rgb"] @ inverse @ np.diag(target / (cone @ w)) @ cone for w in white])
    weights = np.stack([m[l][:, None] * m["cmf"] for l in LIGHTS])
    # Match D50 Y before the common nonnegative clamp and black offset.
    y0 = weights[0, VALID, 1]
    spectral = np.power(10.0, -(cmy @ m["dyes"][VALID].T + m["base"][VALID]))
    rho = (spectral @ y0) / y0.sum()
    f.must(np.isfinite(rho).all() and np.min(rho) > 0, "reflectance")
    matched = _padded(_neutral(weights, VALID, rho))
    f.must(high((matched[:, 0, 1] - real[:, 0, 1])[:, None]).max() <= TOL, "equal Y")
    full = _neutral(weights, slice(None), np.array(CONTROL))
    limited = _neutral(weights, VALID, np.array(CONTROL))
    xyz = np.concatenate((real, matched, full, limited, _padded(full), _padded(limited)))
    ideal_full = np.einsum("nic,irc->nir", full, ideal)
    f.must(high(ideal_full[:, 1] - ideal_full[:, 0]).max() <= TOL, "ideal neutral")
    z = np.einsum("nic,jrc->nijr", xyz, actual)
    effects, weak, point = terms(z)
    real_net = effects[:SIZE, 5]
    flat_net = effects[SIZE : 2 * SIZE, 5]
    separate = np.stack((high(real_net - flat_net), np.abs(high(real_net) - high(flat_net))), axis=1)
    diagonal = np.stack((z[:SIZE, 0, 0], z[:SIZE, 1, 1]), axis=1)
    wrong = np.array(
        [
            high(item).max()
            for item in (
                real @ m["rgb"].T - diagonal,
                np.einsum("nic,icr->nir", real, actual) - diagonal,
                wrong_y - real,
            )
        ]
    )
    f.must((wrong > FLOOR).all(), "insensitive control")
    return {
        "cmy": cmy,
        "white": white,
        "matrix": actual,
        "ideal": ideal,
        "equal_y": rho,
        "xyz": xyz,
        "z": z,
        "effects": effects,
        "weak": weak,
        "point": point,
        "ideal_full": ideal_full,
        "separate": separate,
        "wrong": wrong,
    }


def summarize(data):
    effect, point, weak = (data[name] for name in ("effects", "point", "weak"))
    peaks = high(effect)

    def part(ix):
        p = point[ix]
        w = weak[ix]
        a = peaks[ix]
        return {
            "points": len(p),
            "net": [float(np.median(a[:, 5])), float(a[:, 5].max())],
            "medians": np.median(a, axis=0).tolist(),
            "maxima": a.max(0).tolist(),
            "interaction": int(np.sum(a[:, 4] > TOL)),
            "by_path": [(p == v).sum(axis=0).tolist() for v in (-1, 0, 1)],
            "both": int((p < 0).all(1).sum()),
            "channels": w.sum(axis=0).tolist(),
        }

    a = data["cmy"]
    equal = np.flatnonzero((a == a[:, :1]).all(axis=1))
    m = data["separate"]
    rows = 2 * SIZE
    return {
        "material": part(slice(SIZE)),
        "equal_dye": part(equal),
        "matched": part(slice(SIZE, 2 * SIZE)),
        "n_shape": int((m[:, 0] > FLOOR).sum()),
        "magnitude": int((m[:, 1] > FLOOR).sum()),
        "max_delta": m.max(0).tolist(),
        "median_delta": np.median(m, axis=0).tolist(),
        "wrong": data["wrong"].tolist(),
        "ideal_delta": float(high(data["ideal_full"][:, 0] - data["ideal_full"][:, 1]).max()),
        "y_error": float(np.abs(data["xyz"][:SIZE, 0, 1] - data["xyz"][SIZE:rows, 0, 1]).max()),
        "controls": peaks[rows:, 5].reshape(4, 3).tolist(),
        "neutral_projection": effect[equal, 5].tolist(),
    }


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        raise ValueError("expected the approved merged resource directory")
    print(json.dumps(summarize(factor(f.material(Path(sys.argv[1])))), allow_nan=False))
