"""Necessary long-exposure support for the fixed R-47 screen, never a pass."""
import numpy as np

import reference as ref


def _summarize(windows):
    both = [quad for quad, area, detail in windows if area and detail]
    return dict(area=sum(int(a) for _, a, _ in windows),
                detail=sum(int(d) for _, _, d in windows),
                joint=len(both), quadrants=len(set(both)))


def ceiling(long):
    """Bound the number of matchable windows before loading the short exposure.

    Same unrotated, black-subtracted four planes as reference.screen. Full-window
    energy precedes alignment. Erosion of any common mask is a subset of erosion
    of the long mask, irrespective of displacement. No such claim can be made
    about the unshifted short mask. Keep the original dtype and squared test.
    """
    rows, cols = ref.GRID
    h = ref.HALF
    if (long.ndim != 3 or long.shape[0] != 4 or
            long.shape[1] < rows*4*h or long.shape[2] < cols*4*h or
            long.dtype.kind != "f" or not np.isfinite(long).all()):
        raise ValueError("invalid long planes")
    groups = ([], [])
    for i, y in enumerate(np.linspace(2*h, long.shape[1]-2*h, rows, dtype=int)):
        for j, x in enumerate(np.linspace(2*h, long.shape[2]-2*h, cols, dtype=int)):
            group = (i+j) % 2
            patch = long[1+group, y-h:y+h, x-h:x+h]
            area = ref.interior(ref.inside(patch, .02, .90), 4).sum()
            d = ref.detail(patch, 1)
            groups[group].append(((i >= rows//2, j >= cols//2),
                                  area >= 2048, np.mean(d*d) >= .005**2))
    fit, check = map(_summarize, groups)
    possible = all(g["joint"] >= 8 and g["quadrants"] >= 3 for g in (fit, check))
    return dict(fit=fit, check=check, possible=possible)
