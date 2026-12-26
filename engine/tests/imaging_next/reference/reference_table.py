"""Reconstruct the registered 50D table from the original spectral basis, offline."""

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controls" / "spectral_base"))
from spectral_inputs import close, material, require, unpack, xy
from spectral_source import CONSTANTS, pinned

SIDE = 192


def grid(n):
    """Recover the xy simplex from the square storage domain, axes in file order."""
    require(type(n) is int and n >= 2, "side")
    u, v = np.indices((n, n), dtype=np.float64) / (n - 1)
    root = np.sqrt(u)
    return np.stack((1 - root, v * root), axis=2)


def band_locus(cmf):
    require(cmf.shape == (81, 3) and np.isfinite(cmf).all(), "observer")
    points = cmf[:65].astype(np.float64)
    sums = points.sum(axis=1, keepdims=True)
    require(np.min(sums) > 1e-12, "observer singularity")
    return points[:, :2] / sums


def cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def mapped(points, origin, locus):
    """Use the ray parameter for the original displacement, not an angle lookup."""
    require(
        points.ndim >= 1
        and points.shape[-1] == 2
        and origin.shape == (2,)
        and locus.ndim == 2
        and locus.shape[1] == 2
        and len(locus) >= 3
        and all(np.isfinite(x).all() for x in (points, origin, locus)),
        "gamut geometry",
    )
    delta = np.asarray(points, np.float64) - origin
    dist = np.sqrt(np.sum(delta * delta, axis=-1))
    away = dist >= 1e-9
    best = np.full_like(dist, np.inf, dtype=float)
    for start, end in zip(locus, np.roll(locus, -1, axis=0), strict=True):
        edge = end - start
        rel = start - origin
        determinant = cross(delta, edge)
        possible = away & (np.abs(determinant) > 1e-12 * dist)
        divisor = np.where(possible, determinant, 1.0)
        scale = cross(rel, edge) / divisor
        along = cross(rel, delta) / divisor
        keep = possible & (scale * dist > 1e-9) & (along >= 0) & (along <= 1)
        best = np.where(keep & (scale < best), scale, best)
    require(np.isfinite(best[away]).all(), "ray has no boundary")
    # best is a multiple of the vector to the sample. 1 / best = d / d_boundary.
    shrink = np.power(1 + np.power(1 / best, 6), -1 / 6)
    return np.where(away[..., None], origin + delta * shrink[..., None], points)


def square(points):
    t = 1 - points[..., 0]
    return np.stack((t * t, points[..., 1] / np.maximum(t, 1e-10)), axis=-1).clip(0, 1)


def interpolate(values, coords):
    n = len(values)
    require(
        values.shape == (n, n, 3) and n >= 2 and coords.shape[-1] == 2 and np.isfinite(coords).all(),
        "table dimensions",
    )
    uv = np.clip(coords, 0, 1) * (n - 1)
    low = np.floor(uv).astype(np.intp)
    high = np.minimum(low + 1, n - 1)
    i, j = low[..., 0], low[..., 1]
    k, l = high[..., 0], high[..., 1]
    s, t = (uv - low)[..., 0:1], (uv - low)[..., 1:2]
    top = (1 - t) * values[i, j] + t * values[i, l]
    bottom = (1 - t) * values[k, j] + t * values[k, l]
    return (1 - s) * top + s * bottom


def accumulate(spectra, weights):
    """Like the old bake, one double-rounded product and sum per wavelength, in order."""
    require(spectra.ndim == 3 and spectra.shape[2] == 81 and weights.shape == (81, 3), "bands")
    require(np.isfinite(spectra).all() and np.isfinite(weights).all(), "source")
    response = np.zeros((*spectra.shape[:2], 3), dtype=np.float64)
    for band in range(81):
        v = np.asarray(spectra[:, :, band], dtype=np.float64)
        response += v[..., None] * np.asarray(weights[band], dtype=np.float64)
    return response


def scalar_cell(spectra, weights, cmf, white, i, j):
    """Independent geometry and high-accuracy sum for representative storage positions."""
    n = len(spectra)
    r = math.sqrt(i / (n - 1))
    ray = np.array([1 - r, j * r / (n - 1)]) - white
    radius = math.hypot(*ray)
    require(radius > 1e-9, "scalar center")
    unit = ray / radius
    locus = cmf[:65]
    near = []
    for m, p in enumerate(locus):
        q = locus[(m + 1) % 65]
        a = p[:2] / math.fsum(p)
        b = q[:2] / math.fsum(q)
        matrix = np.column_stack((unit, a - b))
        if abs(np.linalg.det(matrix)) > 1e-12:
            t, s = np.linalg.solve(matrix, a - white)
            if t > 1e-9 and 0 <= s <= 1:
                near.append(t)
    require(near, "no intersection")
    radius2 = (radius**-6 + min(near) ** -6) ** (-1 / 6)
    x, y = white + unit * radius2
    pos = np.clip([(1 - x) ** 2, y / max(1e-10, 1 - x)], 0, 1) * (n - 1)
    a, b = map(int, pos)
    values = []
    for c in range(3):
        items = []
        for u in (a, a + 1):
            for v in (b, b + 1):
                scale = (1 - abs(u - pos[0])) * (1 - abs(v - pos[1]))
                row = spectra[min(n - 1, u), min(n - 1, v)]
                items.append(
                    scale * math.fsum(float(z) * float(w) for z, w in zip(row, weights[:, c], strict=True))
                )
        values.append(math.fsum(items))
    return np.array(values)


def build(resources):
    """No access to the captured table. The only input directory is the pinned resource pack."""
    folder = Path(resources)
    model = material(folder)
    c = unpack(pinned(folder / "spektrafilm_constants.bin", CONSTANTS))
    spectra = c["hanatos/spectra_lut"]
    require(spectra.shape == (SIDE, SIDE, 81) and spectra.dtype.str == "<f2", "basis")
    cmf = np.asarray(c["colour/cmfs_1931_2deg"], dtype=np.float64)
    white = xy(model["light"], cmf)
    grid_xy = grid(SIDE)
    uv = square(mapped(grid_xy, white, band_locus(cmf)))
    before = accumulate(spectra, model["weights"])
    table = interpolate(before, uv)
    check = []
    i0, j0 = np.floor(square(white) * (SIDE - 1)).astype(int)
    indices = [
        (0, 0),
        (0, 191),
        (1, 1),
        (33, 180),
        (89, 93),
        (96, 96),
        (130, 24),
        (191, 0),
        (191, 191),
        (1, 37),
        (37, 1),
        (95, 96),
        (96, 95),
        (i0, j0),
        (i0 + 1, j0),
        (i0, j0 + 1),
        (i0 + 1, j0 + 1),
    ]
    require(len(set(indices)) == 17 and (table[0] == table[0, 0]).all(), "geometry controls")
    for i, j in indices:
        ref = scalar_cell(spectra, model["weights"], cmf, white, i, j)
        close(table[i, j], ref, "scalar sample")
        check.append(float(abs(table[i, j] - ref).max()))

    # Every control must be distinguishable from the correctly generated table.
    def delta(arr):
        require(arr.shape == table.shape and np.isfinite(arr).all(), "control shape")
        d = abs(arr - table)
        require(d.max() > 1e-5, "weak negative")
        return {
            "abs_max": float(d.max()),
            "f32_diff": int(np.sum(arr.astype("<f4") != table.astype("<f4"))),
        }

    differences = {"bypass": delta(before), "swap": delta(table.transpose(1, 0, 2))}
    for key, w in (
        ("nominal", model["sensitivity"]),
        ("double_white", model["weights"] * model["light"][:, None]),
        ("reversed", model["weights"][::-1]),
    ):
        differences[key] = delta(interpolate(accumulate(spectra, w), uv))
    return (
        table,
        model["matrix"],
        {"controls": differences, "scalar_max": max(check), "white": white.tolist()},
    )


def compare(generated, expected, label):
    """Both a numerical tolerance and exact bits after the real upload precision boundary."""
    require(
        generated.shape == expected.shape and generated.dtype == expected.dtype == np.dtype("<f8"), label
    )
    require(np.isfinite(generated).all() and np.isfinite(expected).all(), label)
    d = abs(generated - expected)
    pos = np.unravel_index(np.argmax(d), d.shape)
    bits = lambda x: x.astype("<f4").view("<u4")
    return {
        "name": label,
        "count": d.size,
        "max_abs": float(d[pos]),
        "argmax": [int(i) for i in pos],
        "outside": int(np.sum(d > 2e-12 * (1 + abs(expected)))),
        "upload_diff": int(np.sum(bits(generated) != bits(expected))),
    }
