"""Check a file-only counterexample search without paths, hashes, or photos.

The rows are distinct source files, ordered chronologically, with a total
ordering for equal times. Inputs are local. This is never a holdout selector.
"""
import numpy as np


def screen(prior, gap, corr, signs, exposure, scores):
    """Fail closed on missing data. All pair matrices are (files, excluded files)."""
    if (prior.ndim != 1 or prior.dtype != np.bool_ or not prior.any() or
            scores.shape != (len(prior), 3) or not np.isfinite(scores).all() or
            (scores < 0).any() or (scores > 1).any()):
        raise ValueError("population")
    shape = (len(prior), int(prior.sum()))
    if any(a.shape != shape or not np.isfinite(a).all() for a in (gap, corr, signs, exposure)):
        raise ValueError("comparison matrix")
    if ((gap < 0).any() or (exposure < 0).any() or (np.abs(corr) > 1+1e-12).any() or
            (signs < 0).any() or (signs > 1).any()):
        raise ValueError("invalid scale")
    edge = ((gap <= 120) | (corr >= .85) | (signs >= .82) |
            ((gap <= 300) & (exposure <= 1) & (corr >= .60)))
    direct = ~prior & edge.any(axis=1)
    suspect = ~prior & ~direct & ((corr >= .75) | (signs >= .76)).any(axis=1)
    eligible = np.flatnonzero(~(prior | direct | suspect))
    counts = dict(excluded_prior=int(prior.sum()), excluded_direct=int(direct.sum()),
                  excluded_suspect=int(suspect.sum()), file_only_eligible=len(eligible))
    if not len(eligible):
        return None, counts
    candidates = scores[eligible]
    weak = ((candidates[:, None] >= candidates[None, :]).sum(axis=1) * (candidates > 0))
    # Ascending lexsort and final winner. Prefer the earlier row for an exact tie.
    order = np.lexsort((-eligible, gap[eligible].min(axis=1), weak.sum(axis=1), weak.min(axis=1)))
    return int(eligible[order[-1]]), counts
