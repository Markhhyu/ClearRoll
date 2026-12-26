"""Supplementary diagnostics on existing photo grids and ROIs. No gate or new fit."""
import numpy as np

from raw02k_assess import d, prior
from raw02k_photo import diag


def _peak(a):
    return float(a.max()) if len(a) else None


def grid_color(old_xyz, new_xyz, old_paper, new_paper):
    """Classify by H Lab C*. Activation is a change in paper, not a change in Y."""
    for grid in (old_xyz, new_xyz, old_paper, new_paper):
        if (grid.ndim != 2 or grid.shape != old_xyz.shape or grid.shape[1] != 3 or
                not len(grid) or not np.isfinite(grid).all()):
            raise ValueError("unpaired or invalid grid")
    changed = (old_paper != new_paper).any(axis=1)
    if not np.array_equal(old_xyz[~changed], new_xyz[~changed]):
        raise ValueError("scan changed without a paper change")
    a, b = [prior.lab(x) for x in (old_xyz, new_xyz)]
    c, k = [np.linalg.norm(x[:, 1:], axis=1) for x in (a, b)]
    moderate = changed & (c >= 1.5)
    hue = np.degrees(abs(np.arctan2(a[:, 1]*b[:, 2]-b[:, 1]*a[:, 2],
                                   (a[:, 1:]*b[:, 1:]).sum(axis=1))))
    uv = np.linalg.norm(d.chromaticity(old_xyz)-d.chromaticity(new_xyz), axis=1)
    return dict(grid=len(c), active=int(changed.sum()), H_c3=int((c >= 3).sum()),
                H_c3_active=int((changed & (c >= 3)).sum()), H_c_peak=_peak(c[changed]),
                K_c_peak=_peak(k[changed]), cross_to_c3=int(((k >= 3) & (c < 3)).sum()),
                c15=int(moderate.sum()), hue=_peak(hue[moderate]),
                min_ratio=float(np.min(k[moderate]/c[moderate])) if moderate.any() else None,
                de_low=_peak(np.linalg.norm(a-b, axis=1)[changed & (c < 1.5)]),
                uv=_peak(uv[changed]))


def horizontal(old, new, optical):
    """Observe weaker adjacent horizontal steps relative to the paired optical path.

    Retain signs for the error against optical, even where magnitudes coincide.
    Values are scaled to 255 without quantizing. A tie is closer to neither arm.
    """
    for image in (old, new, optical):
        if (image.dtype != np.uint16 or image.shape != old.shape or image.ndim != 3 or
                image.shape[2] != 3 or image.shape[1] < 2 or not len(image)):
            raise ValueError("unpaired ROIs")
    a, b, o = [np.diff(diag.luma(im), axis=1)*255 for im in (old, new, optical)]
    h_error, k_error = abs(a-o), abs(b-o)
    weaker = abs(b) < abs(a)
    return dict(steps=a.size, changed=int((a != b).sum()), weaker=int(weaker.sum()),
                weaker_closer=int(((k_error < h_error) & weaker).sum()),
                weaker_further=int(((k_error > h_error) & weaker).sum()),
                delta_mae=[float(err.mean()) for err in (h_error, k_error)],
                max_diff=float(abs(b-a).max()))


def strict_positions(old, new):
    """Classify coincident positions, never just the net count. One maximum per CMY triple."""
    if old.shape != new.shape or not old.size or old.ndim != 1:
        raise ValueError("unpaired errors")
    for errors in (old, new):
        if not np.isfinite(errors).all() or errors.min() < 0:
            raise ValueError("invalid residual")
    a, b = old > 2.e-6, new > 2.e-6
    added = b & ~a
    summary = dict(grid=len(a), H=int(a.sum()), K=int(b.sum()), shared=int((a & b).sum()),
                   cleared=int((a & ~b).sum()), added=int(added.sum()), no_new=not added.any(),
                   hard_H=int((old > 1.e-5).sum()), hard_K=int((new > 1.e-5).sum()),
                   peak_H=_peak(old), peak_K=_peak(new))
    return added, summary


def paper_diagnostics(negative, paper, xyz, k, volumes):
    """Paired real-grid cross-check, using the original G probe (no device positive or q).

    All arms share their captured negative. The FP64 control freezes the *CPU*
    positive, so it cannot by itself locate a difference in the GPU unprojection.
    """
    grids = [negative, *paper, *xyz]
    if (len(paper) != 2 or len(xyz) != 2 or len(volumes) != 2 or
            any(g.shape != negative.shape or not np.isfinite(g).all() for g in grids)):
        raise ValueError("grid inputs")
    cpu = [d.replay(negative, k, volume) for volume in volumes]
    if not np.array_equal(cpu[0]["positive"], cpu[1]["positive"]):
        raise ValueError("different CPU input")
    errors = [abs(z["paper"].astype(float)-p).max(axis=1) for z, p in zip(cpu, paper)]
    added, summary = strict_positions(*errors)
    summary["new_points"] = None
    if added.any():
        detail = {}
        for i, arm in enumerate("HK"):
            data = cpu[i]
            scan = d.scan(data["paper"][added], k)
            scan_only = d.scan(paper[i][added], k)
            detail[arm] = dict(paper_min=float(errors[i][added].min()), paper_max=_peak(errors[i][added]),
                               xyz=d.peak(scan, xyz[i][added]), scan_only=d.peak(scan_only, xyz[i][added]),
                               at_cpu_positive=d.precision(data["positive"][added], k, volumes[i]))
        summary["new_points"] = detail
    return summary
