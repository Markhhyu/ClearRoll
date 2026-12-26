"""RAW-02J. Bound the baseline Lab chroma available in a proposed support.

No fitted densities, solver, mutation or output LUT. The smooth bound is for the
real-valued interpolant of the stored F32 numbers, evaluated in double precision.
The production-order FP32 probes are reported separately.
"""
from itertools import product
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "raw02i"))
import assess as prior
import raw02i_diagnostics as original
from synthetic_grid import require
from raw02h_evidence import scan
from raw02h_replay import sample

BITS = np.array(list(product((0, 1), repeat=3)))
WHITE = np.array([.96422, 1., .82521])
DELTA = 6/29


def neighbors(vertices):
    """Incident cells *inside* the volume. A wall at index 0 has no other side."""
    vertices = np.asarray(vertices)
    require(vertices.ndim == 2 and vertices.shape[1] == 3 and len(vertices) and
            vertices.dtype.kind in "iu" and vertices.min() >= 0 and vertices.max() <= 12,
            "support outside preregistered box")
    c = (vertices[:, None].astype(int) - BITS).reshape(-1, 3)
    return np.unique(c[(c >= 0).all(axis=1)], axis=0)


def interpolate_corners(vertices, frac):
    w = np.where(BITS, frac[:, None], 1-frac[:, None]).prod(axis=-1)
    return w @ vertices


def upper_bound(density, k):
    """Enclose every point of each cell via a trilinear Jensen remainder.

    For a scalar V distributed over the eight corners with trilinear weights,
    |E[f(V)] - f(E[V])| <= max|f''| * range(V)^2 / 8.
    Apply first to spectral transmittance, then to the CIE Lab transfer.
    Use the absolute scanner weights to allow signed integration coefficients.
    """
    require(np.array_equal(k["scan_ep"], [1, 1, 1, 0, 0, 0]), "wrong scan epilogue")
    density = np.asarray(density, float)
    require(density.ndim == 3 and density.shape[1:] == (8, 3) and
            np.isfinite(density).all(), "bad subcell")
    absorption = density @ k["scan_chd"].reshape(81, 3).T + k["scan_base"]
    trans = np.power(10., -absorption)
    weights = k["scan_ixs"].reshape(81, 3).astype(float)
    tx_err = (np.log(10.)**2 / 8) * trans.max(axis=1) * np.ptp(absorption, axis=1)**2
    xyz_err = (tx_err @ abs(weights)) / WHITE
    xyz = trans @ weights
    require(xyz.min() >= 0, "unclipped reference vertices required")
    rel = (xyz + 1e-10) / WHITE
    f = np.where(rel > DELTA**3, np.cbrt(rel), rel / (3*DELTA**2) + 4/29)
    cx = 500 * (f[:, :, 0]-f[:, :, 1])
    cy = 200 * (f[:, :, 1]-f[:, :, 2])
    corner = np.hypot(cx, cy).max(axis=1)
    # Nonnegative clamp is 1-Lipschitz. The toe is affine and C1 at delta^3.
    curvature = np.where(rel.max(axis=1) <= DELTA**3, 0, 2/(9*DELTA**5))
    df = xyz_err/(3*DELTA**2) + curvature*np.ptp(rel, axis=1)**2/8
    extra = np.hypot(500*(df[:, 0]+df[:, 1]), 200*(df[:, 1]+df[:, 2]))
    return corner, corner+extra


def enclose(cells, vol, k, limit=3., depth=4):
    """Bisect only unresolved regions. An inconclusive bound is never a pass."""
    cells = np.asarray(cells)
    require(cells.ndim == 2 and cells.shape[1] == 3 and cells.dtype.kind in "iu"
            and len(cells) > 0 and cells.min() >= 0 and cells.max() < 64
            and 0 <= depth <= 6 and np.isfinite(limit) and limit > 0, "invalid cells or limits")
    points = cells[:, None]+BITS
    boxes = vol[tuple(points.transpose(2, 0, 1))].astype(float)
    split = ((BITS[:, None]+BITS[None, :])/2).reshape(-1, 3)
    largest = max_corner = 0.
    counts = []
    for level in range(depth+1):
        stats = [upper_bound(boxes[i:i+256], k) for i in range(0, len(boxes), 256)]
        lower, upper = [np.concatenate(row) for row in zip(*stats)]
        max_corner = max(max_corner, float(lower.max()))
        unresolved = upper >= limit
        counts.append([len(boxes), int(unresolved.sum())])
        if not unresolved.all():
            largest = max(largest, float(upper[~unresolved].max()))
        if not unresolved.any():
            return dict(enclosed=True, upper=largest, corner=max_corner, levels=counts)
        if max_corner >= limit or level == depth or unresolved.sum() > 8192:
            break
        boxes = interpolate_corners(boxes[unresolved], split).reshape(-1, 8, 3)
    return dict(enclosed=False, upper=max(largest, float(upper.max())),
                corner=max_corner, levels=counts)


def coverage(cells, vertices, vol, k):
    """Count only strict interior probes with nonzero editable corner weight."""
    frac = np.array(list(product((.125, .25, .375, .5, .625, .75, .875), repeat=3)), "f")
    cells = np.asarray(cells)
    require(np.array_equal(cells, neighbors(vertices)), "incomplete incidence")
    mask = np.zeros(vol.shape[:3], bool)
    mask[tuple(np.asarray(vertices).T)] = True
    out = []
    for start in range(0, len(cells), 32):
        q = (cells[start:start+32, None, :]+frac).astype("f").reshape(-1, 3)
        result = sample(q, original.UNITS, vol)
        v = result["cell"][:, None]+BITS
        influence = (result["weights"]*mask[tuple(v.transpose(2, 0, 1))]).sum(axis=1)
        require(influence.min() > 0, "probe cannot sense support")
        ab = prior.lab(scan(result["paper"], k))[:, 1:]
        out.append(np.column_stack((q, influence, np.linalg.norm(ab, axis=1))))
    x = np.concatenate(out)
    high = x[:, 4] >= 3
    return dict(n=len(x), c15=int((x[:, 4] >= 1.5).sum()), c3=int(high.sum()),
                peak_c=float(x[:, 4].max()), peak_at=x[x[:, 4].argmax(), :3].tolist(),
                max_c3_weight=float(x[high, 3].max()) if high.any() else None)


def panel(vol, k, support):
    """Frozen 4-per-sector preference and ordered fill, counted by actual sector."""
    grid = np.array(list(product(range(13), repeat=3)))
    lab = prior.lab(scan(vol[:13, :13, :13].reshape(-1, 3), k))
    c = np.linalg.norm(lab[:, 1:], axis=1)
    sector = ((np.degrees(np.arctan2(lab[:, 2], lab[:, 1]))+360) % 360 // 60).astype(int)
    m, spread = grid.max(axis=1), np.ptp(grid, axis=1)
    result = {}
    for name, tier in (("moderate", (m <= 9) & (c >= 1.5) & (c < 3)), ("high", c >= 3)):
        order = sorted(np.flatnonzero(tier & (spread >= 2)),
                       key=lambda i: (m[i], spread[i], -c[i], tuple(grid[i])))
        chosen = [i for s in range(6) for i in [x for x in order if sector[x] == s][:4]]
        chosen += [i for i in order if i not in chosen][:24-len(chosen)]
        require(len(set(chosen)) == 24, "insufficient controls")
        result[name] = dict(pool=len(order), sectors=np.bincount(sector[chosen], minlength=6).tolist(),
                            active=sum(tuple(grid[i]) in support for i in chosen),
                            vertices=grid[chosen].tolist())
    return result


def strata(old, other=None):
    """Only compare an existing table. No color pass can be inferred for J."""
    a = prior.lab(old)[:, 1:]
    ca = np.linalg.norm(a, axis=1)
    result = dict(n=len(a))
    for key, threshold in (("c15", 1.5), ("c3", 3)):
        mask = ca >= threshold
        out = dict(n=int(mask.sum()), status="coverage_only" if mask.any() else "N/A")
        if other is not None and mask.any():
            b = prior.lab(other)[:, 1:]
            cb = np.linalg.norm(b, axis=1)
            hue = np.degrees(abs(np.arctan2(a[:, 0]*b[:, 1]-a[:, 1]*b[:, 0], (a*b).sum(1))))
            uv = np.linalg.norm(original.chromaticity(old)-original.chromaticity(other), axis=1)
            ratio = cb[mask]/ca[mask]
            out.update(status="prior_I", mean_ratio=float(cb[mask].mean()/ca[mask].mean()),
                       min_ratio=float(ratio.min()), max_deg=float(hue[mask].max()),
                       max_uv=float(uv[mask].max()),
                       ratio_fails=int((ratio < (.5 if key == "c15" else .6)).sum()),
                       hue_fails=int((hue[mask] > (25 if key == "c15" else 20)).sum()),
                       uv_fails=int((uv[mask] > .015).sum()))
        result[key] = out
    return result


def tiers(e, vertices, compare=False):
    """The original table defines both strata. Include all closed cells."""
    cells = neighbors(vertices)
    v = np.array(vertices)
    q = np.array(list(product((.25, .75), repeat=3)), "f")
    interior = (cells[:, None]+q).reshape(-1, 3).astype("f")
    probes = dict(vertices=v[np.ptp(v, axis=1) >= 2], interiors=interior)
    return {name: strata(*(scan(sample(points.astype("f"), original.UNITS, e[key])["paper"],
                                 e["constants"]) for key in (("old", "new") if compare else ("old",))))
            for name, points in probes.items()}
