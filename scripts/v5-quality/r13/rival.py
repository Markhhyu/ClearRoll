"""Post hoc negative control on the 64 development tiles, never the eight sealed cases."""
import numpy as np

from discriminator import AXES, CENTERS, WIDTHS, X, Y
from metrics import require


def residual(codes, phase, direction, *, tied):
    """Compare the shared-shift explanation with two independent offsets on the same grid.

    At fixed ramp parameters the error is separable by CFA channel. Minimize
    each channel's sum before adding, or add before minimizing to bind R and B.
    """
    dx, dy = AXES[direction]
    p = dx*X+dy*Y
    unit = np.hypot(dx, dy)
    raw = codes.astype(float)/65535
    lo = raw[p <= -6*unit].mean()
    hi = raw[p >= 6*unit].mean()
    layout = np.asarray(phase).reshape(2, 2)
    color = layout[Y % 2, X % 2]
    losses = []
    n = 0
    for index in (0, 1, 2):
        mask = (color == index) & (abs(p) <= 4*unit)
        coords = np.unique(p[mask])
        n += len(coords)
        values = [raw[mask & (p == pos)].mean() for pos in coords]
        base = (coords[None, :]/unit - CENTERS[:, None])[:, None, :]/WIDTHS[None, :, None]
        ramp = lo+(hi-lo)*(.5+base)
        offsets = (0,) if index == 1 else range(0, 91, 5)
        losses.append(np.stack([((np.clip(ramp + a*.001, lo, hi)-values)**2).sum(axis=-1)
                                for a in offsets]))
    if tied:
        best = sum(losses).min()
    else:
        best = sum(loss.min(axis=0) for loss in losses).min()
    return float(np.sqrt(best/n))


def inspect(crops, phase, records):
    require(len(crops) == len(records) == 64, "exclude holdout")
    hits = []
    for i, (crop, row) in enumerate(zip(crops, records, strict=True)):
        pred = row["choice"]
        if pred["label"] != "V":
            continue
        before = residual(crop, phase, pred["direction"], tied=True)
        after = residual(crop, phase, pred["direction"], tied=False)
        require(abs(pred["c"][0]-before) < 1e-12 and after <= before+1e-12, "rival nesting")
        if after-pred["v"][0] < .001:
            hits.append([i, before, pred["v"][0], after])
    return hits
