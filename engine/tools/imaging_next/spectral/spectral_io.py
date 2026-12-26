"""Preregistered S2 inputs and exact unit handling. Never downloads anything."""

import hashlib
import math
import stat
import sys
from pathlib import Path

import numpy as np

# Command is run from a pinned repository root, including for offline replay.
REPO = Path.cwd()
REF = REPO / "engine/tests/imaging_next/reference"
ORIGIN = REF.parent / "controls/spectral_base"
sys.path[:0] = [str(REF), str(ORIGIN)]
from spectral_inputs import BANDS, PROPHOTO, close, require, rgb_matrix, xy

HP1_SHA256 = "035e09d62b27f4b1e362ff1ba99a50235f0d7886c2781c50d49851b6e4bb4552"
NAMES = ("D55", "D65", "A", "narrow_led", "rgb_led", "mixed", "HP1")
SHAPES = (
    "near_black",
    "neutral_gray",
    "blue_violet",
    "red_lip",
    "green_leaf",
    "light_skin",
    "dark_skin",
    "narrow_band",
)
MODES = ("full", "zero", "flat")
MODELS = ("H", "N", "H0", "N0", "L", "L65")
SCALES = ("frozen", "own")


def hp1_table(blob):
    """Raw CIE HP1 values. Column and check values from the public official metadata."""
    require(type(blob) is bytes and 0 < len(blob) <= 64 * 1024, "lamp bytes")
    values = [line.split(",") for line in blob.decode("ascii").splitlines()]
    require(len(values) == 81 and all(len(row) == 6 for row in values), "lamp format")
    a = np.asarray(values, dtype=np.float64)
    require(np.isfinite(a).all() and (a >= 0).all(), "lamp range")
    require(np.array_equal(a[:, 0], BANDS), "lamp wavelengths")
    close(
        np.array([math.fsum(col) for col in a.T]),
        [46980, 2534.73, 4929.55, 3329.71, 3591.43, 3885.13],
        "lamp sums",
    )
    require(np.array_equal(a[28], np.array([520, 2.10, 20.02, 34.22, 34.45, 48.70])), "lamp identity")
    return a[:, 1].copy()


def hp1(path):
    p = Path(path).absolute()
    require(p.name == "CIE_illum_HPs.csv" and p.resolve(strict=True) == p, "lamp location")
    s = p.lstat()
    require(
        stat.S_ISREG(s.st_mode)
        and not getattr(s, "st_file_attributes", 0) & 0x400
        and s.st_nlink == 1
        and 0 < s.st_size <= 65536,
        "lamp file",
    )
    with p.open("rb") as f:
        data = f.read(65537)
    require(len(data) == s.st_size and hashlib.sha256(data).hexdigest() == HP1_SHA256, "lamp identity")
    return hp1_table(data)


def illuminate(light):
    e = np.asarray(light, dtype=np.float64)
    require(e.shape == (81,) and np.isfinite(e).all() and np.min(e) >= 0 and np.max(e) > 0, "lamp")
    mean = math.fsum(e) / 81
    require(math.isfinite(mean) and mean > 0, "lamp average")
    return e / mean


def verify_color(result, controls):
    """Invert the white adaptation in cone space, independently of the forward matrix builder."""
    src = np.asarray(controls["colour/cs/" + PROPHOTO + "/whitepoint"], dtype=np.float64)
    reference = np.array([src[0] / src[1], 1.0, (1.0 - src[0] - src[1]) / src[1]])
    primaries = np.asarray(controls["colour/cs/" + PROPHOTO + "/matrix_RGB_to_XYZ"], dtype=np.float64)
    cat = np.asarray(controls["colour/cat/CAT16"], dtype=np.float64)
    values = np.vstack((result["white"][3:], result["absolute"][:, 3:])) / result["white"][4]
    cones = cat @ values.T
    scale = (cat @ reference) / cones[:, 0]
    relative_xyz = np.linalg.solve(cat, cones * scale[:, None])
    rgb = np.linalg.solve(primaries, relative_xyz).T
    close(rgb[0], result["inverse_white"], "white witness")
    close(rgb[1:] / rgb[0], result["rgb"], "chromatic witness")


def predict_inputs(spectra, light, cmf, sensitivity, controls):
    """5 nm bins, white-relative film targets and common linear ProPhoto signals."""
    r = np.asarray(spectra)
    require(r.ndim == 2 and r.dtype == np.float64 and r.shape[1] == 81 and len(r) > 0, "spectra")
    require(np.isfinite(r).all() and (r >= 0).all() and (r <= 1).all(), "reflectance")
    e = illuminate(light)
    require(
        cmf.shape == sensitivity.shape == (81, 3) and cmf.dtype == sensitivity.dtype == np.float64,
        "channels",
    )
    require(np.isfinite(cmf).all() and np.isfinite(sensitivity).all() and (sensitivity > 0).all(), "finite")
    # Check the registered observer separately in the input binding. No clamping at 650 nm.
    weights = e[:, None] * np.column_stack((sensitivity, cmf))
    integral = 5.0 * np.vstack((np.ones(81), r)) @ weights
    require(
        np.isfinite(integral).all() and np.min(integral[0]) > 0 and np.min(integral[:, :3]) >= 0,
        "integrals",
    )
    point = xy(e, cmf)
    matrix = rgb_matrix(controls, PROPHOTO, point)
    require(np.isfinite(matrix).all() and np.linalg.cond(matrix) <= 1e6, "white conditioning")
    xyz = integral[:, 3:] / integral[0, 4]
    linear = np.linalg.solve(matrix, xyz.T).T
    close(linear @ matrix.T, xyz, "inverse")
    require(np.min(linear[0]) > 0, "reference white")
    signal = linear[1:] / linear[0]
    require(np.isfinite(signal).all(), "input")
    result = {
        "white": integral[0],
        "absolute": integral[1:],
        "target": integral[1:, :3] / integral[0, :3],
        "rgb": signal,
        "inverse_white": linear[0],
        "condition": float(np.linalg.cond(matrix)),
    }

    verify_color(result, controls)
    return result


def scalar_check(spectra, light, cmf, sensitivity, result):
    """Recalculate every layer and the white using a separate wavelength-wise expression."""
    mean = math.fsum(float(a) for a in light) / 81
    for index, r in enumerate([np.ones(81), *spectra]):
        expected = [
            5
            * math.fsum(
                float(z) * float(a) * float(x) / mean for z, a, x in zip(r, light, band, strict=True)
            )
            for band in (*sensitivity.T, *cmf.T)
        ]
        close(result["white"] if not index else result["absolute"][index - 1], expected, "integral control")
