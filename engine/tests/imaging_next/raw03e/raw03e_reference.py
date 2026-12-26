"""Fixed synthetic RGB control in a known linear domain, never a Bayer decoder."""
from dataclasses import dataclass
from fractions import Fraction
import numpy as np


@dataclass(frozen=True)
class Grid:
    # Coordinates label the same scene samples in every arm. No geometric fitting here.
    points: tuple[tuple[int, int], ...]
    camera: str
    orientation: int
    white_point: str
    space: str = "linear-rgb"


@dataclass(frozen=True)
class Reading:
    grid: Grid
    values: np.ndarray


def _check_grid(grid):
    if (type(grid) is not Grid or grid.space != "linear-rgb" or
            type(grid.camera) is not str or not grid.camera.strip() or
            type(grid.white_point) is not str or not grid.white_point.strip() or
            type(grid.orientation) is not int or grid.orientation not in (1, 3, 6, 8) or
            type(grid.points) is not tuple or not grid.points or
            any(type(p) is not tuple or len(p) != 2 or
                any(type(q) is not int or q < 0 for q in p) for p in grid.points) or
            len(set(grid.points)) != len(grid.points)):
        raise ValueError("fixed linear RGB grid required")


def _check(reading, grid, *, codes):
    if type(reading) is not Reading:
        raise ValueError("missing data")
    _check_grid(reading.grid)
    if reading.grid != grid:
        raise ValueError("different sampling coordinates or path")
    v = reading.values
    valid = "iu" if codes else "f"
    if (type(v) is not np.ndarray or v.dtype.kind not in valid or
            v.shape != (len(grid.points), 3) or not np.isfinite(v).all()):
        raise ValueError("unmasked finite samples required")
    if codes and (np.any(v < 0) or np.any(v > 65535)):
        raise ValueError("unsigned codes outside 16 bits")
    x = v.astype(np.float64)
    if not np.isfinite(x).all():
        raise ValueError("nonfinite conversion")
    return x


@dataclass(frozen=True)
class Reference:
    grid: Grid
    values: tuple[tuple[float, ...], ...]
    indices: tuple[int, ...]
    rejected_short: int
    artifact_only: int

    def compare(self, control, trial):
        """Paired metric. Both observations have to supply the entire locked grid."""
        h, k = (_check(a, self.grid, codes=False) for a in (control, trial))
        expected = np.asarray(self.values, dtype=np.float64)
        n = len(self.indices)
        if n == 0:
            raise ValueError("no reference coverage")
        if (expected.shape != (n, 3) or not np.isfinite(expected).all() or
                np.any(expected <= 0) or len(set(self.indices)) != n or
                any(type(i) is not int or not 0 <= i < len(h) for i in self.indices)):
            raise ValueError("bad reference")
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            scale = np.abs(expected).sum()
            results = [float(np.abs(frame[list(self.indices)] - expected).sum()/scale)
                       for frame in (h, k)]
        return {"valid_pixels": n, "excluded_short": self.rejected_short,
                "artifact_only": self.artifact_only, "control": results[0], "trial": results[1]}


def prepare(short, long, *, black, white, ratio, gray_indices, region):
    """Synthetic references use exact neutral codes and predefined, disjoint regions.

    A single short-exposure endpoint invalidates that entire reference triplet.
    A long-exposure triplet with no signal is only an artifact control.
    This strict equality check is not a tolerance for a noisy sensor.
    """
    if (type(black) is not int or type(white) is not int or
            not 0 <= black < white <= 65535 or type(ratio) is not Fraction or ratio < 2):
        raise ValueError("invalid levels or exposure ratio")
    if type(short) is not Reading:
        raise ValueError("missing reference")
    grid = short.grid
    _check_grid(grid)
    s, t = (_check(a, grid, codes=True) for a in (short, long))
    for index in (gray_indices, region):
        if (type(index) is not tuple or not index or
                any(type(i) is not int or not 0 <= i < len(s) for i in index) or
                len(set(index)) != len(index)):
            raise ValueError("explicit unique coordinates required")
    if set(gray_indices) & set(region):
        raise ValueError("gray and test region overlap")
    for i in gray_indices:
        if any(np.any(g <= black) or np.any(g >= white) or np.any(g != g[0]) for g in (s[i], t[i])):
            raise ValueError("invalid independent neutral reading")
        if Fraction(int(t[i, 0]) - black, int(s[i, 0]) - black) != ratio:
            raise ValueError("shutter and neutral reference disagree")
    reference, used = [], []
    rejected = artifact = 0
    for i in region:
        if np.any((s[i] <= black) | (s[i] >= white)):
            rejected += 1
        elif not np.any((t[i] > black) & (t[i] < white)):
            artifact += 1
        else:
            used.append(i)
            reference.append(tuple(float(Fraction(int(x) - black, white - black) * ratio) for x in s[i]))
    return Reference(grid, tuple(reference), tuple(used), rejected, artifact)
