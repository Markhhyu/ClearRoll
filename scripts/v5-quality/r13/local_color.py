"""R-13 G3. A patch estimator for isolated straight edges, not an ISP."""
import numpy as np

from chart import LUMA, PURPLE
from model import ramp

Y, X = np.mgrid[-18:18, -18:18]
NORMALS = ((1, 0), (0, 1), (1, 1), (1, -1), (2, 1), (1, 2), (-1, 2), (-2, 1))
POS = np.stack([(dx*X+dy*Y)/np.hypot(dx, dy) for dx, dy in NORMALS])
PHASES = ((0, 1, 1, 2), (1, 0, 2, 1), (1, 2, 0, 1), (2, 1, 1, 0))


def observations(raw, phase, p, *, robust=False):
    color = np.array(phase)[2*(Y % 2) + X % 2]
    inside = abs(p) <= 4
    key, index = np.unique(np.stack((p[inside], color[inside]), axis=1),
                           axis=0, return_inverse=True)
    index = index.ravel()
    samples = raw[inside]
    if robust:
        return (*key.T, np.array([np.median(samples[index == j]) for j in range(len(key))]))
    return (*key.T, np.bincount(index, weights=samples)/np.bincount(index))


def fit(pos, channel, values, lo, hi, *, color):
    """Fit multiple initializations continuously. Last two parameters are either
    peak and sigma of true color, or independent red and blue displacements.
    """
    start = [(.04, .85), (.04, 1.35)] if color else [(.04, .04)]
    params = np.array([(c, w, *z) for c in (-.34, 0., .34)
                       for w in (1.6, 2.5, 3.4) for z in start])
    red, blue = (channel == 0).astype(float), (channel == 2).astype(float)
    opponent = red+blue-.2881
    for iteration in range(9):
        center, width, a, b = params.T[..., None]
        x = pos-center
        t = lo+(hi-lo)*(.5+x/width)
        if not color:
            t += a*red + b*blue
        pred = np.clip(t, lo, hi)
        # Continuous secant at the knees of the ramp. Fixed iterations and
        # positive damping avoid discrete stopping and singular normal equations.
        slope = (np.clip(t+.006, lo, hi)-np.clip(t-.006, lo, hi))/.012
        dc = -(hi-lo)*slope/width
        dw = dc*x/width
        if color:
            da = opponent*np.exp(-.5*(x/b)**2)
            pred += a*da
            dc += a*da*x/b**2
            db = a*da*x**2/b**3
        else:
            da, db = slope*red, slope*blue
        err = values-pred
        if iteration == 8:
            break
        jt = np.stack((dc, dw, da, db), axis=1)
        step = np.linalg.solve(jt @ jt.transpose(0, 2, 1) + 1e-5*np.eye(4),
                               jt @ err[..., None])[..., 0]
        params += .85*step
        params = np.clip(params, [-.85, 1.15, 0., .55 if color else 0.],
                         [.85, 3.9, .1, 1.7 if color else .1])
    loss = np.mean(err**2, axis=1)
    weights = np.exp((loss.min()-loss)/(.00035**2))
    return float(np.sqrt(loss.min())), weights/weights.sum(), params


def spatial(raw, phase, p, lo, hi, params, weights, band):
    """Check the fitted profile against native sites before filling between them."""
    center, width = params.T[:2, :, None, None]
    ramps = np.clip(.5+(p-center)/width, 0., 1.)
    gray = lo+(hi-lo)*np.sum(weights[:, None, None]*ramps, axis=0)
    channel = np.array(phase)[2*(Y % 2) + X % 2]
    discrepancy = raw-gray-band*PURPLE[channel]
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(discrepancy**2, 1, mode="edge"), (3, 3))
    mismatch = np.sqrt(windows.mean(axis=(-2, -1)))
    taper = 1.-ramp(2., 4., abs(p-float(weights @ params[:, 0])))
    return taper*(1.-ramp(.003, .008, mismatch))


def direction(raw):
    tails = []
    for p in POS:
        left, right = raw[p <= -6], raw[p >= 6]
        tails.append((np.hypot(left.std(), right.std()), left.mean(), right.mean()))
    i, other = np.argsort([row[0] for row in tails])[:2]
    spread, l, r = tails[i]
    # Direction changes must cross a zero-weight region.
    valid = (ramp(.10, .18, abs(r-l)) * ramp(.001, .004, tails[other][0]-spread)
             * (1.-ramp(.004, .012, spread)))
    p = POS[i] if r > l else -POS[i]
    return i, p, l, r, valid, spread


def reconstruct(f, target, amount):
    delta = (f @ LUMA)[..., None]+target[..., None]*PURPLE-f
    change = amount[..., None]*delta
    room = np.minimum(f, 1.-f)
    cap = np.minimum(.95*room, .060)
    scale = np.minimum(1., (cap/np.maximum(abs(change), 1e-12)).min(axis=2))
    return (f+scale[..., None]*change).astype("<f4")


def restore(mosaic, phase, filtered, *, uniform=False, linear_gap=False):
    """Input is even-aligned. The diagnostic label never selects the output."""
    if (mosaic.shape != X.shape or mosaic.dtype != np.dtype("<u2") or tuple(phase) not in PHASES
            or filtered.shape != (*X.shape, 3) or filtered.dtype != np.dtype("<f4")
            or not np.isfinite(filtered).all() or filtered.min() <= 0 or filtered.max() >= 1):
        raise ValueError("local input")
    raw = mosaic.astype(float)/65535.
    i, p, l, r, valid, _ = direction(raw)
    if not valid:
        return filtered.copy(), dict(label="?", confidence=0.)
    data = (*observations(raw, phase, p), min(l, r), max(l, r))
    v, w, params = fit(*data, color=True)
    c, _, _ = fit(*data, color=False)
    peak = float(w @ params[:, 2])
    amp = ramp(.012, .024, peak)
    gap = c*c-v*v
    margin = ramp(.0005, .0016, c-v) if linear_gap else ramp(.00055**2, .001**2, gap)
    confidence = float(valid*amp*margin*(1.-ramp(.0009, .0025, v)))
    label = "V" if confidence >= .5 else "C" if c < .001 and -gap >= .00055**2 else "?"
    center, _, a, sigma = params.T[:, :, None, None]
    bands = a*np.exp(-.5*((p-center)/sigma)**2)
    band = np.sum(bands*w[:, None, None], axis=0)
    f = filtered.astype(float)
    local = np.ones_like(p) if uniform else spatial(raw, phase, p, min(l, r), max(l, r), params, w, band)
    result = reconstruct(f, band, confidence*local)
    return result, dict(label=label, confidence=confidence, v=v, c=c, axis=int(i),
                        reverse=bool(l > r), peak=peak)
