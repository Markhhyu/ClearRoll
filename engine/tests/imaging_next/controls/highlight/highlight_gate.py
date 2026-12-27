"""Accept only the registered synthetic two-exposure chart. This module is not a RAW decoder."""

import hashlib
import json
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve()
sys.path[:0] = [str(BASE.parent), str(BASE.parents[2] / "raw03e")]
import raw03e_reference as metric
import registration

BLACK, WHITE = 64, 1088
CENTERS = ((25, 24), (86, 24), (25, 71), (86, 71))
GREY = tuple((x + i, y + j) for x, y in CENTERS for j in (-1, 0, 1) for i in (-1, 0, 1))
BRIGHT = tuple((x, y) for y in range(42, 54) for x in range(50, 62))
COORDS = GREY + BRIGHT
GREY_IDX = tuple(range(len(GREY)))
ROI_IDX = tuple(range(len(GREY), len(COORDS)))
GRID = metric.Grid(COORDS, "synthetic simultaneous RGB", 1, "unit-neutral")
PROFILE = "full-rgb-linear-rgb-uint16"
SCENE = ("static-rig", "fixed-lens", "manual-focus", 8, 100, "unit-neutral", PROFILE, 1, 64, 1088)
TARGET = np.array([[64, 128, 64], [128, 256, 128], [64, 128, 64]], np.int64)


@dataclass(frozen=True)
class Exposure:
    pixels: np.ndarray
    shutter: Fraction
    settings: tuple


@dataclass(frozen=True)
class Acceptance:
    shift: tuple[int, int]
    ref: metric.Reference
    lock: str


class Rejected(ValueError):
    """The fixed public chart protocol rejected a pair before scoring."""


def _support(s, t, shift):
    # Low-level centroids tolerate 1/16 px. These ideal patterns must also
    # equal the known chart, rejecting deformations that cancel at the centre.
    dx, dy = shift
    ix, fx = divmod(dx, 4)
    iy, fy = divmod(dy, 4)
    expected = np.full((13, 13), BLACK, np.int64)
    for j, wy in enumerate((4 - fy, fy)):
        for i, wx in enumerate((4 - fx, fx)):
            y = 5 + iy + j
            x = 5 + ix + i
            expected[y : y + 3, x : x + 3] += TARGET * wx * wy // 8
    for x, y in registration.FAR + registration.GUARDS:
        _need((s[y - 1 : y + 2, x - 1 : x + 2] == (BLACK + TARGET)[:, :, None]).all(), "source pattern")
        _need((t[y - 6 : y + 7, x - 6 : x + 7] == expected[:, :, None]).all(), "shifted pattern")
    # Guard every contributing gray pixel independently. Flat interpolated
    # codes alone can mask an alternating perturbation.
    for x, y in CENTERS:
        cols = (x - 1 - ix - int(fx > 0), x + 2 - ix)
        rows = (y - 1 - iy - int(fy > 0), y + 2 - iy)
        _need((s[rows[0] : rows[1], cols[0] : cols[1]] == 192).all(), "gray support")


def _need(value, reason):
    if not value:
        raise Rejected(reason)


def _aligned(frame, shutter):
    _need(
        type(frame) is Exposure and type(frame.shutter) is Fraction and frame.shutter == shutter, "shutter"
    )
    _need(type(frame.settings) is tuple and len(frame.settings) == len(SCENE), "settings")
    for value, wanted in zip(frame.settings, SCENE, strict=True):
        _need(type(value) is type(wanted) and value == wanted, "scene")
    data = frame.pixels
    _need(type(data) is np.ndarray and data.shape == (96, 112, 3) and data.dtype == np.uint16, "RGB sensor")
    return np.ascontiguousarray(data).copy()


def _point_ids(points):
    return tuple(zip(*((y, x) for x, y in points), strict=True))


def _digest(short, long, shift, ref):
    # The exact two exposures are kept only in memory. Include the entire
    # reference and pixel selection, independent of either submitted output.
    codes = [hashlib.sha256(q.astype("<u2", copy=False).tobytes()).hexdigest() for q in (short, long)]
    values = [
        "RAW-03F",
        SCENE,
        "1/200",
        "1/100",
        codes,
        COORDS,
        shift,
        ref.indices,
        ref.values,
        ref.rejected_short,
        ref.artifact_only,
    ]
    return hashlib.sha256(
        json.dumps(values, separators=(",", ":"), allow_nan=False).encode("ascii")
    ).hexdigest()


def receive(short, long, declared):
    """Fit only independent location marks. Warp short to the fixed long sampling grid."""
    s = _aligned(short, Fraction(1, 200))
    t = _aligned(long, Fraction(1, 100))
    shift = registration.estimate(s, t)
    _need(
        type(declared) is tuple
        and len(declared) == 2
        and all(type(i) is int for i in declared)
        and shift == declared,
        "translation mismatch",
    )
    _support(s, t, shift)
    numer, valid = registration.sample(s, COORDS, shift)
    target = t[_point_ids(COORDS)].astype(np.int64)
    ng = len(GREY)
    _need(
        valid[:ng].all() and (numer[:ng] == 16 * 192).all() and (target[:ng] == 320).all(), "neutral region"
    )
    has_signal = ((target > BLACK) & (target < WHITE)).any(axis=1)
    # Do not round or use an interpolated channel to unclip a failed source tap.
    use = valid & has_signal
    _need((numer[use] % 16 == 0).all(), "nonintegral chart sampling")
    aligned = numer // 16
    expected = np.minimum(WHITE, BLACK + 2 * (aligned[use] - BLACK))
    _need(np.array_equal(target[use], expected), "motion, lighting or transfer")
    # Feed the existing integer-only metric. An invalid interpolation stencil
    # becomes an explicit rejected short code, never a candidate-dependent mask.
    aligned[~valid] = BLACK
    _need(use[ng:].any(), "no eligible area")
    ref = metric.prepare(
        metric.Reading(GRID, aligned),
        metric.Reading(GRID, target),
        black=BLACK,
        white=WHITE,
        ratio=Fraction(2),
        gray_indices=GREY_IDX,
        region=ROI_IDX,
    )
    indices = tuple(i for i in ROI_IDX if use[i])
    if not (
        indices
        and ref.indices == indices
        and ref.rejected_short == np.count_nonzero(~valid)
        and ref.artifact_only == np.count_nonzero(valid & ~has_signal)
        and len(indices) + ref.rejected_short + ref.artifact_only == len(BRIGHT)
    ):
        raise RuntimeError("coverage mismatch")
    return Acceptance(shift, ref, _digest(s, t, shift, ref))


def score(short, long, declared, external, control, trial):
    """Recreate the reference before comparing either candidate to the same stored lock."""
    acceptance = receive(short, long, declared)
    _need(type(external) is str and acceptance.lock == external, "unbound reference")
    result = acceptance.ref.compare(control, trial)
    _need(np.isfinite(result["control"]) and np.isfinite(result["trial"]), "invalid metric")
    return result
