"""Synthetic full-RGB sensor codes only. Known static marks determine short-to-long translation."""

import numpy as np

HEIGHT, WIDTH = 96, 112
BLACK, WHITE = 64, 1088
FAR = ((12, 12), (99, 12), (12, 83), (99, 83))
GUARDS = ((40, 32), (72, 32), (40, 64), (72, 64))
RADIUS = 6
LONG_ENERGY = 2048


class RegistrationRejected(ValueError):
    """An input or registration check failed, distinct from an unexpected implementation error."""


def _require(condition, reason):
    if not condition:
        raise RegistrationRejected(reason)


def _frame(data):
    _require(
        type(data) is np.ndarray and data.shape == (HEIGHT, WIDTH, 3) and data.dtype == np.uint16,
        "expected 96 by 112 by 3 uint16",
    )


def _moments(frame, *, short):
    """Integer first moments relative to each fixed window centre, shape (8, 3, 2)."""
    _frame(frame)
    r = RADIUS
    marks = (
        np.stack([frame[y - r : y + r + 1, x - r : x + r + 1] for x, y in FAR + GUARDS]).astype(np.int64)
        - BLACK
    )
    energy, peak, extent = (1024, 256, 1) if short else (LONG_ENERGY, 512, 3)
    _require((marks >= 0).all() and (marks <= peak).all(), "mark signal range")
    _require((marks.sum(axis=(1, 2)) == energy).all(), "mark energy")
    axis = np.arange(-r, r + 1, dtype=np.int64)
    outside = np.abs(axis) > extent
    _require(not marks[:, outside].any() and not marks[:, :, outside].any(), "mark support")
    # A displacement of a 3x3 spot spreads its support to at most four bins per axis.
    # At a fractional centroid the two adjacent integer centres can both contribute.
    moments = []
    for collapse in (1, 2):
        line = marks.sum(axis=collapse).transpose(0, 2, 1)
        first = line @ axis
        _require(
            not line[np.abs(energy * axis - first[..., None]) >= 2 * energy].any(), "displaced support"
        )
        moments.append(first)
    if short:
        _require(np.array_equal(marks, marks[:, ::-1, ::-1]), "short mark symmetry")
    return np.stack(moments, axis=2)


def estimate(short, long):
    """Return (dx4, dy4) in quarter pixels. Only the distant marks select the grid point."""
    origin = _moments(short, short=True)
    _require(not origin.any(), "short centroids")
    motion = _moments(long, short=False)
    far = motion[: len(FAR)].reshape(-1, 2)
    step, tolerance = LONG_ENERGY // 4, LONG_ENERGY // 16
    divisor = step * len(far)
    candidate = (far.sum(axis=0) + divisor // 2) // divisor
    _require((np.abs(candidate) <= 8).all(), "translation range")
    _require((np.abs(motion - step * candidate) <= tolerance).all(), "quarter-grid residual")
    _require((np.ptp(motion, axis=(0, 1)) <= tolerance).all(), "centroid disagreement")
    return int(candidate[0]), int(candidate[1])


def _pair(value, label):
    _require(type(value) is tuple and len(value) == 2, label)
    for item in value:
        _require(type(item) is int or (isinstance(item, np.integer) and item.dtype.kind in "iu"), label)
    return int(value[0]), int(value[1])


def sample(short, points, shift):
    """Inverse project integer long positions. Return raw-code numerators /16 and a validity mask.

    Every nonzero-weight source sample must be strictly between black and white
    in all channels. Even invalid positions retain their exact integer numerators.
    """
    _frame(short)
    dx, dy = _pair(shift, "integer quarter shift")
    _require(abs(dx) <= 8 and abs(dy) <= 8, "translation range")
    _require(type(points) is tuple and points, "nonempty tuple of points")
    source = []
    for point in points:
        x, y = _pair(point, "integer (x, y)")
        _require(0 <= x < WIDTH and 0 <= y < HEIGHT, "long coordinate")
        sx, sy = 4 * x - dx, 4 * y - dy
        _require(0 <= sx <= 4 * (WIDTH - 1) and 0 <= sy <= 4 * (HEIGHT - 1), "short coordinate")
        source.append((sx, sy))
    origin, frac = np.divmod(np.asarray(source, dtype=np.int64), 4)
    output = np.zeros((len(points), 3), dtype=np.int64)
    valid = np.ones(len(points), dtype=np.bool_)
    for j, wy in enumerate((4 - frac[:, 1], frac[:, 1])):
        for i, wx in enumerate((4 - frac[:, 0], frac[:, 0])):
            weight = wx * wy
            used = weight != 0
            x, y = origin[used].T
            pixel = short[y + j, x + i].astype(np.int64)
            output[used] += weight[used, None] * pixel
            valid[used] &= ((pixel > BLACK) & (pixel < WHITE)).all(axis=1)
    return output, valid
