"""New R-47B holdout. Logical labels follow R-47S, physical neighbors differ."""
import numpy as np

from pattern import BLACK, WHITE, CFA, H, W, region as block

SLOTS = (0, 1, 2, 3, 4, 10, 6, 7, 5, 9, 8, 11, 12, 13, 14)
GRAY = (.037,) * 3
WARM = (.053, .031, .024)
PADS = (
    (GRAY, 0), (GRAY, .10), (GRAY, .10), (WARM, .08), (WARM, .08),
    ((.020, .026, .036), .11), ((.010, .008, .006), .28),
    (GRAY, 0), (WARM, .08), ((.154,)*3, .065),
    ((.71, .52, .39), .055), ((1.24, .65, .50), .055),
    ((.000012,)*3, .11), ((1.18,)*3, .11),
)


def region(i, margin=16):
    return block(SLOTS.index(i), margin)


def phase(i, cross=False):
    y, x = np.indices((80, 80))
    period = 12 if i == 6 else (8 if i in (1, 4) else 16)
    t = ((y if (i in (2, 4, 6)) ^ cross else x) + 2) % period
    if i == 6:
        return np.where(np.isin(t, (4, 5)), -1, np.isin(t, (0, 1, 8, 9)).astype(int))
    return np.where(t < period//2, 1, -1)


def chart():
    ideal = np.empty((H, W, 3))
    for i, (rgb, depth) in enumerate(PADS):
        p = phase(i)
        if i == 6:
            p = np.minimum(0, p)
        ideal[region(i, 0)] = np.array(rgb) * (1 + depth * p[..., None])
    ideal[region(14, 0)] = np.linspace(.018, .93, 80)[None, :, None]
    y, x = np.indices((H, W))
    raw = ideal[y, x, CFA[y % 2, x % 2]]
    codes = np.floor(BLACK + (WHITE-BLACK)*np.clip(raw, 0, 1) + .5)
    rng = np.random.Generator(np.random.PCG64(473221))
    for i, bound in ((7, 15), (8, 19)):
        codes[region(i, 0)] += rng.integers(-bound, bound+1, (80, 80), dtype=np.int64)
    return ideal, codes.astype("<u2")
