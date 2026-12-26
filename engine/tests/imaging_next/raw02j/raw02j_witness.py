"""Interval certificates on fixed H coordinates. Never evaluates an edited LUT."""
import numpy as np

from raw02j_chroma import BITS, require, sample, scan

PIVOT = (8, 8, 8)
BOX = .45
STEP = -5e-6


def spectral_bounds(k, vol, q, support):
    """D0 and positive influence weights for real interpolation at given FP32 q."""
    q = np.asarray(q, float)
    cell = np.floor(q).astype(int)
    require(q.ndim == 2 and q.shape[1] == 3 and cell.min() >= 0 and cell.max() < 64,
            "invalid q")
    idx = cell[:, None]+BITS
    frac = (q-cell)[:, None]
    w = np.where(BITS, frac, 1-frac).prod(axis=2)
    influence = np.array([[tuple(v) in support for v in block] for block in idx])
    weights = (w*influence).sum(axis=1)
    cmy = vol[tuple(idx.transpose(2, 0, 1))]
    require(cmy.min() >= 0 and cmy.max() <= 5, "density bounds")
    paper = (w[:, :, None]*cmy).sum(axis=1)
    chd = k["scan_chd"].astype(float).reshape(81, 3)
    base = k["scan_base"].astype(float)
    wy = k["scan_ixs"].astype(float).reshape(81, 3)[:, 1]
    require(np.array_equal(k["scan_ep"], [1, 1, 1, 0, 0, 0]) and
            wy.min() >= 0 and np.isfinite(wy).all(), "scanner assumptions")
    return paper @ chd.T + base, weights, BOX*abs(chd).sum(axis=1), wy


def pair(k, vol, support, parts=4096):
    """Two +.005 directions inside one cell share their only editable corner.

    Relax the three CMY freedoms to 81 independent changes t of absorber
    density. At a fixed wavelength all four terms use the SAME t. Within
    each interval use opposite bounds for positive and negative terms,
    then maximize independently at each wavelength. This encloses the
    whole box, not just the discrete interval endpoints.
    """
    require(1 <= parts <= 65536 and isinstance(parts, int), "interval count")
    q = np.array([[8.25, 8.25, 7.25], [8.25, 8.75, 7.25]], "f")
    p = q/(64*k["inv_span"])+k["lo"]
    a = sample(np.stack((p, p+.005), axis=1).reshape(-1, 3), k, vol)
    require(np.all(a["cell"] == [8, 8, 7]) and
            {tuple(x) for x in a["cell"][0]+BITS}.intersection(support) == {PIVOT},
            "single editable corner required")
    rho, w, radius, wy = spectral_bounds(k, vol, a["q"], support)
    co = np.array([-.9, .9, -.1, .1])
    # Real-valued interval arithmetic evaluated in float64. Use separate
    # allowances for the four FP32 outputs; the common +1e-10 cancels.
    maxima = np.full(81, -np.inf)
    for i in range(0, parts, 256):
        edges = (2*np.arange(i, min(i+256, parts)+1)/parts-1)[:, None]*radius
        bounds = sum(c*10.**(-base-weight*(edges[:-1] if c > 0 else edges[1:]))
                     for c, base, weight in zip(co, rho, w))
        maxima = np.maximum(maxima, bounds.max(axis=0))
    upper = float(maxima @ wy)
    # Round-to-nearest normal arithmetic. The three trilinear levels have
    # at most nine roundings along a positive path including 1-f. Absolute
    # dot-product errors use absolute spectral coefficients. Convert the
    # exp2 argument error to base-10 density; assume <= 2^-20 relative
    # exp2 error. These assumptions concern offline replay, not GPU drivers.
    def gamma(n):
        nu = n*2.**-24
        return nu/(1-nu)
    ch = np.abs(k["scan_chd"].astype(float).reshape(81, 3)).sum(axis=1)
    mx = 5*ch+np.abs(k["scan_base"].astype(float))
    density_err = gamma(9)*5*ch + gamma(7)*(mx+gamma(9)*5*ch)
    mag = 10.**(-rho+w[:, None]*radius)
    lower = 10.**(-rho-w[:, None]*radius) @ wy
    require(lower.min() > .005, "scan pedestal bound")
    rel = 10.**density_err * (1+2.**-20)*(1+gamma(85))-1
    require(np.isfinite(mag).all() and np.isfinite(rel).all(), "invalid error budget")
    err = float(abs(co) @ ((mag*rel) @ wy)) + 1e-10
    dy = np.diff(scan(a["paper"], k)[:, 1].astype(float).reshape(2, 2), axis=1)
    return dict(cell=[8, 8, 7], variable=PIVOT, q=a["q"].tolist(), weight=w.tolist(),
                baseline_steps=dy.ravel().tolist(), min_unclipped_y=float(lower.min()),
                mixing=[.9, .1], parts=parts,
                threshold=STEP, real_upper=upper, fp32_allowance=err,
                conditional_upper=upper+err, conflict=upper+err < STEP)


def single(k, vol, items, support):
    """Necessary bound using independent optimistic endpoint extrema.

    Relax every editable vertex independently per wavelength AND endpoint.
    Only profile drawdowns. A peak need not remain a peak for this pairwise
    necessary condition to hold.
    """
    rows = [r for r in items if r["family"].endswith("/fall")]
    q = np.array([[r["q0"][0], r["q1"][0]] for r in rows]).reshape(-1, 3)
    rho, w, radius, wy = spectral_bounds(k, vol, q, support)
    y_min = 10.**(-rho[::2]-w[::2, None]*radius) @ wy
    y_max = 10.**(-rho[1::2]+w[1::2, None]*radius) @ wy
    return [dict(family=r["family"], index=r["index"], min_drop=float(drop))
            for r, drop in zip(rows, y_min-y_max)
            if drop > (1e-5 if r["family"].startswith("offset") else 2e-6)]
