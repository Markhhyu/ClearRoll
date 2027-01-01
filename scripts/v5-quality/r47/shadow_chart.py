"""Synthetic camera input for R-47S. Indices, phases and noise are fixed before capture."""
import numpy as np

from pattern import BLACK, WHITE, CFA, H, W, region

GRAY = (.04,) * 3
WARM = (.056, .034, .026)
PADS = (
    ("anchor", GRAY, 0),
    ("grayX", GRAY, .09),
    ("grayY", GRAY, .09),
    ("warmX", WARM, .07),
    ("warmY", WARM, .07),
    ("cool", (.019, .024, .032), .12),
    ("line", (.011, .008, .006), .25),
    ("noisyGray", GRAY, 0),
    ("noisyWarm", WARM, .07),
    ("middle", (.16,) * 3, .06),
    ("light", (.73, .54, .40), .06),
    ("redClip", (1.22, .68, .55), .06),
    ("floor", (.00001,) * 3, .10),
    ("ceiling", (1.2,) * 3, .10),
    ("ramp", None, None),
)
DARK = tuple(range(1, 7))
TEXTURE = DARK + (9, 10, 11)
NOISE = ((7, 0), (8, 3))


def phase(i, cross=False):
    y, x = np.indices((80, 80))
    period = 24 if i in (2, 4) else 12
    t = (y if (i in (2, 4, 6)) ^ cross else x) % period
    if i == 6:
        return np.where(np.isin(t, (4, 5)), -1, np.isin(t, (0, 1, 8, 9)).astype(int))
    return np.where(t < period//2, 1, -1)


def chart():
    ideal = np.empty((H, W, 3))
    for i, (_, rgb, depth) in enumerate(PADS[:-1]):
        p = phase(i)
        if i == 6:
            p = np.minimum(0, p)
        ideal[region(i, 0)] = np.array(rgb) * (1 + depth * p[..., None])
    ideal[region(14, 0)] = np.linspace(.02, .94, 80)[None, :, None]
    y, x = np.indices((H, W))
    raw = ideal[y, x, CFA[y % 2, x % 2]]
    codes = np.floor(BLACK + (WHITE-BLACK)*np.clip(raw, 0, 1) + .5)
    rng = np.random.Generator(np.random.PCG64(4719))
    for i, _ in NOISE:
        codes[region(i, 0)] += rng.integers(-12, 13, (80, 80), dtype=np.int64)
    return ideal, codes.astype("<u2")
