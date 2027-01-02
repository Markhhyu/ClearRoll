"""Deterministic scene-linear synthetic probes only. Axes are in (x, y)."""
import numpy as np

SIDE = 72
ROWS, COLS = 9, 8
SHAPE = (ROWS * SIDE, COLS * SIDE, 3)
Y, X = np.mgrid[-36:36, -36:36]
ROI = np.s_[18:54, 18:54]
LUMA = np.array([.2880, .7119, .0001])
# Keep Y fixed when applying a purple or a red opponent signal.
PURPLE = np.array([.7119, -.2881, .7119])
RED = np.array([.712, -.288, -.288])

# axis, support width, strength, background. Width one is evaluated twice
# against different targets. These two interpretations share actual bytes.
EDGES = tuple((axis, w, a, kind) for axis in ("x", "y") for w, a, kind in (
    (1, .06, "step"), (3, .06, "step"), (5, .06, "step"),
    (3, .06, "level"), (0, 0., "step"), (3, .06, "reverse"),
    (3, .02, "step"), (3, .06, "dark"), (1, .02, "step")))
# periods divide 36 exactly. Keep one achromatic control, and 14 frequencies/phases.
WAVES = ((0, 0, 0, 0),) + tuple(
    (dx, dy, p, q) for dx, dy in ((1, 0), (0, 1), (1, 1))
    for p in (4, 6) for q in (0, 1)) + ((1, 0, 12, 0), (0, 1, 12, 0))
N = len(EDGES) + 3 * len(WAVES)


def edge(spec, *, artifact=False):
    axis, w, strength, bg = spec
    u = X if axis == "x" else Y
    base = np.where(u <= 0, .18, .62)
    if bg == "level":
        base[:] = .18
    if bg == "reverse":
        base = np.where(u <= 0, .62, .18)
    if bg == "dark":
        base = np.where(u <= 0, .035, .25)
    band = abs(u) <= w // 2
    return base[..., None] + (0 if artifact else strength) * band[..., None] * PURPLE


def carrier(spec):
    dx, dy, period, q = spec
    return (dx * X + dy * Y) * (2 * np.pi / max(period, 1)) + q * np.pi / 2


def wave(spec):
    return .18 + (.004 if spec[2] else 0.) * np.cos(carrier(spec))[..., None] * RED


def tile(a, i):
    r, c = divmod(i, COLS)
    return a[r*SIDE:(r+1)*SIDE, c*SIDE:(c+1)*SIDE]


def atlas(held):
    if held.shape != (ROWS * COLS - N, SIDE, SIDE, 3) or held.dtype != np.dtype("<f4"):
        raise ValueError("holdout format")
    a = np.empty(SHAPE, dtype="<f4")
    for i, spec in enumerate(EDGES):
        tile(a, i)[:] = edge(spec)
    for j, spec in enumerate(WAVES):
        clean = wave(spec)
        # Independent channel noise with paired signs. Not a camera noise model.
        rng = np.random.Generator(np.random.PCG64(13000 + j))
        noise = rng.normal(0., .0015, clean.shape)
        for k, sign in enumerate((0, 1, -1)):
            tile(a, len(EDGES) + 3*j + k)[:] = clean + sign * noise
    for i, h in enumerate(held, N):
        tile(a, i)[:] = h
    if not np.isfinite(a).all() or a.min() < 0 or a.max() > 1:
        raise ValueError("atlas range")
    return a
