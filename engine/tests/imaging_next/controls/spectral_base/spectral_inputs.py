"""Independent checks on pinned 50D materials. No renderer or image input."""

import itertools
import json
import math
import struct

import numpy as np
from spectral_source import SOURCES, pinned

BANDS = np.arange(380, 781, 5, dtype=np.float64)
PROPHOTO = "ProPhoto RGB"
RGB = "sRGB"


def require(value, why):
    if not value:
        raise ValueError(why)


def close(observed, expected, name):
    a, b = np.asarray(observed), np.asarray(expected)
    require(a.shape == b.shape and np.isfinite(a).all() and np.isfinite(b).all(), name)
    require((np.abs(a - b) <= 2e-12 * (1 + np.abs(b))).all(), name)


def unpack(blob):
    magic, version, count = struct.unpack_from("<4s2I", blob)
    entry = struct.Struct("<64s6I2Q")
    total = 16 + count * entry.size
    require(magic == b"SPKR" and version == 1 and 0 < count and total < len(blob), "index")
    arrays = {}
    regions = []
    for row in range(count):
        key, dtype, ndim, *items = entry.unpack_from(blob, 16 + row * entry.size)
        name = key.split(b"\0", 1)[0].decode("ascii")
        require(name and name not in arrays and 0 < ndim <= 4 and dtype < 5, "key")
        dims, offset, size = items[:ndim], items[4], items[5]
        encoding = np.dtype(("<f8", "<f4", "<f2", "<i4", "u1")[dtype])
        require(
            min(dims) > 0
            and size == math.prod(dims) * encoding.itemsize
            and total <= offset <= len(blob) - size,
            "payload",
        )
        regions.append((offset, offset + size))
        arrays[name] = np.frombuffer(blob, encoding, math.prod(dims), offset).reshape(dims)
    regions.sort()
    require(all(b <= c for (_, b), (c, _) in itertools.pairwise(regions)), "overlap")
    return arrays


def xy(illumination, cmf):
    xyz = np.asarray(illumination, float) @ cmf
    require(xyz.shape == (3,) and np.isfinite(xyz).all() and np.min(xyz) > 0, "white")
    return xyz[:2] / xyz.sum()


def adapt(xy_from, xy_to, mat):
    mat = np.asarray(mat, dtype=np.float64)

    def xyz(point):
        x, y = np.asarray(point, dtype=np.float64)
        return np.array([x, y, 1 - x - y]) / y

    ratio = (mat @ xyz(xy_to)) / (mat @ xyz(xy_from))
    return np.linalg.solve(mat, ratio[:, None] * mat)


def rgb_matrix(arrays, space, point, cat="CAT16"):
    name = "colour/cs/" + space
    source = arrays[name + "/whitepoint"]
    transform = adapt(source, point, arrays["colour/cat/" + cat])
    return transform @ arrays[name + "/matrix_RGB_to_XYZ"]


def optical_window(params):
    left, sigma1, right, sigma2 = params
    require(sigma1 > 0 and sigma2 > 0 and left < right, "window")
    # erfc is also well conditioned on the low response tails.
    return np.array(
        [
            math.erfc((left - n) / (math.sqrt(2) * sigma1))
            * math.erfc((n - right) / (math.sqrt(2) * sigma2))
            / 4
            for n in BANDS
        ]
    )


def reconstruct(controls, profile):
    info, d = profile["info"], profile["data"]
    require(info["stock"] == "kodak_vision3_50d" and info["reference_illuminant"] == "D55", "profile")
    cmf = controls["colour/cmfs_1931_2deg"]
    raw = np.asarray(controls["colour/sd_illuminant/D55"], dtype=np.float64)
    logs = np.array(d["log_sensitivity"], dtype=float)
    require(
        np.array_equal(controls["spectral/wavelengths"], BANDS)
        and np.array_equal(d["wavelengths"], BANDS)
        and cmf.shape == logs.shape == (81, 3)
        and raw.shape == (81,)
        and np.isfinite(logs).all()
        and np.min(raw) > 0,
        "spectrum",
    )
    light = raw / raw.mean()
    point = xy(light, cmf)
    sensitivity = np.power(10.0, logs)
    win = optical_window(d["hanatos2025_adaptation_window_params"])
    filtered = sensitivity * win[:, None]
    weights = filtered * ((light @ sensitivity) / (light @ filtered))
    close(light @ weights, light @ sensitivity, "D55 level")
    require(np.isfinite(weights).all() and not np.array_equal(weights, sensitivity), "window missing")
    return {
        "wavelengths": BANDS.copy(),
        "light": light,
        "sensitivity": sensitivity,
        "weights": weights,
        "matrix": rgb_matrix(controls, PROPHOTO, point),
        "print_matrix": rgb_matrix(controls, RGB, point),
    }


def material(folder):
    def get(key):
        return pinned(folder / key, SOURCES[key])

    for key in SOURCES:
        if key not in ("profiles/kodak_vision3_50d.json", "spektrafilm_constants.bin"):
            get(key)
    controls = unpack(get("spektrafilm_constants.bin"))
    profile = json.loads(get("profiles/kodak_vision3_50d.json"))
    result = reconstruct(controls, profile)
    # Guard against uninformative tests before reading any captured values.
    white = xy(result["light"], controls["colour/cmfs_1931_2deg"])
    wrong = xy(controls["colour/sd_illuminant/D65"], controls["colour/cmfs_1931_2deg"])
    for matrix in (
        rgb_matrix(controls, PROPHOTO, white, "CAT02"),
        rgb_matrix(controls, PROPHOTO, wrong),
        result["print_matrix"],
        result["matrix"].T,
    ):
        require(np.max(np.abs(result["matrix"] - matrix)) > 1e-4, "weak matrix control")
    return result


def grey(matrix, table):
    """Original host 18.4% neutral with the B=C=1/3 bicubic written as two polynomials."""
    xyz = 0.184 * matrix.sum(axis=1)
    x, y, _ = xyz / xyz.sum()
    require(0 < x < 1 and 0 < y < 1 - x and table.shape == (192, 192, 3), "grey position")
    i, j = np.array([(1 - x) ** 2, y / (1 - x)]) * 191

    def axis(t):
        lo = int(t) - 1
        require(0 <= lo <= 188, "grey interior")
        distance = abs(np.arange(lo, lo + 4) - t)
        weights = np.where(
            distance < 1,
            ((21 * distance - 36) * distance**2 + 16) / 18,
            (((-7 * distance + 36) * distance - 60) * distance + 32) / 18,
        )
        return slice(lo, lo + 4), weights / weights.sum()

    s, a = axis(i)
    t, b = axis(j)
    return np.einsum("i,j,ijk->k", a, b, table[s, t]) * xyz.sum()
