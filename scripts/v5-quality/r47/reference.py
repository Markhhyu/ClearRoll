"""R-47 local reference screen. Input: two arrays of four separate Bayer planes.

No image loading, demosaicing, gain estimation or RAW pipeline switches. The caller
supplies black-subtracted planes divided by the corresponding white minus black,
the four sensor offsets (y, x) in cell units, the shutter ratio and grey-mask gains.
Only synthetic inputs live in this repository. See R47-PAIR.md for limits.
"""
from itertools import combinations

import numpy as np

HALF = 48
GRID = (6, 8)
PHASE = np.array([[0., 0.], [0., .5], [.5, 0.], [.5, .5]])


def blur(v):
    """Separable 5-tap kernel. The outer two cells are never scored."""
    for axis in (0, 1):
        v = (np.roll(v, 2, axis) + 4*np.roll(v, 1, axis) + 6*v +
             4*np.roll(v, -1, axis) + np.roll(v, -2, axis))/16
    return v


def inside(v, lo, hi):
    return (v >= lo) & (v <= hi)


def interior(mask, radius):
    # Invalid sites cannot bleed into blurs, gradients or high-pass comparisons.
    for axis in (0, 1):
        mask = np.logical_and.reduce([np.roll(mask, i, axis) for i in range(-radius, radius+1)])
    mask[:radius] = mask[-radius:] = False
    mask[:, :radius] = mask[:, -radius:] = False
    return mask


def detail(plane, gain):
    ok = inside(plane, .006 if gain > 1 else .02, .90)
    log = np.log2(np.maximum(plane*gain, .005))
    low = blur(log)
    return (low-blur(low))*interior(ok, 4)


def correlate(a, b):
    # 96-cell template and double-width search. Keep only full overlaps.
    shape = b.shape
    fft = np.fft.rfft2
    corr = np.fft.irfft2(fft(b)*np.conj(fft(a, s=shape, axes=(0, 1))), s=shape, axes=(0, 1))
    h = a.shape[0]
    t = np.pad(np.square(b, dtype=float), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    local = t[h:, h:]-t[h:, :-h]-t[:-h, h:]+t[:-h, :-h]
    return corr[:h+1, :h+1]/np.sqrt(np.maximum(1e-20, (a*a).sum()*local))


def match(long, short, gain, *, rejected=None):
    """Return the short-minus-long displacement, in CFA cell coordinates."""
    def stop(cause):
        if rejected is not None:
            rejected.append(cause)
        return None

    a, b = detail(long, 1), detail(short, gain)
    if np.mean(a*a) < .005**2:
        return stop("detail")
    scores = correlate(a, b)
    y, x = np.unravel_index(scores.argmax(), scores.shape)
    if min(x, y) == 0 or max(x, y) == 2*HALF:
        return stop("boundary")
    if scores[y, x] < .80:
        return stop("peak")
    competitors = scores.copy()
    competitors[max(0, y-3):y+4, max(0, x-3):x+4] = -np.inf
    if scores[y, x]-competitors.max() < .02:
        return stop("ambiguity")
    patch = short[y:y+2*HALF, x:x+2*HALF]
    mask = interior(inside(long, .02, .90) & inside(patch, .006, .90), 4)
    if mask.sum() < 2048:
        return stop("overlap")
    u, v = a[mask], b[y:y+2*HALF, x:x+2*HALF][mask]
    if min(np.mean(u*u), np.mean(v*v)) < .005**2 or cosine(u, v) < .8:
        return stop("agreement")

    def refine(line, i):
        left, mid, right = line[i-1:i+2]
        den = 2*mid-left-right
        return i-HALF+(.5*(right-left)/den if den > 0 else 0.)

    return complex(refine(scores[y], x), refine(scores[:, x], y))


def cosine(x, y):
    return float((x*y).sum()/max(1e-20, np.sqrt((x*x).sum()*(y*y).sum())))


def geometry(fit, check):
    """Each row is (quadrant, sensor centre, observed shift, centre in plane)."""
    stats = {"fit": len(fit), "check": len(check), "consensus": 0, "held": 0}
    if len(fit) < 8:
        return "fit", stats, None, []
    z = np.array([r[1] for r in fit])
    d = np.array([r[2] for r in fit])
    if len({r[1] for r in fit+check}) != len(fit)+len(check):
        raise ValueError("duplicate centres")
    best = (0, -np.inf)
    for j, k in combinations(range(len(z)), 2):
        slope = (d[j]-d[k])/(z[j]-z[k])
        errors = abs(d-(d[j]+slope*(z-z[j])))
        score = (int((errors <= .5).sum()), -float(np.median(errors)))
        if score > best:
            best, good = score, errors <= .5
    if best[0] < 8:
        stats["consensus"] = best[0]
        return "fit", stats, None, []
    slope, shift = np.linalg.lstsq(np.column_stack([z[good], np.ones(good.sum())]),
                                   d[good], rcond=None)[0]
    scale = 1+slope

    def residual(row):
        return abs(row[2]-slope*row[1]-shift)

    used = [r for r in fit if residual(r) <= .5]
    stats["consensus"] = len(used)
    if len(used) < 8 or len({r[0] for r in used}) < 3:
        return "fit", stats, None, []
    if abs(abs(scale)-1) > .005 or abs(np.angle(scale)) > .005:
        return "view", stats, None, []
    held = [r for r in check if residual(r) <= .25]
    stats["held"] = len(held)
    if (len(held) < 8 or len({r[0] for r in held}) < 3 or 4*len(held) < 3*len(check)
            or np.median([residual(r) for r in check]) > .15):
        return "holdout", stats, None, []
    return "pass", stats, (scale, shift), held


def warp(plane, z):
    """Interpolate within one physical colour plane. Never mix CFA phases."""
    h, w = plane.shape
    x, y = z.real, z.imag
    j, i = np.floor(x).astype(int), np.floor(y).astype(int)
    out = np.zeros(z.shape)
    valid = np.ones(z.shape, bool)
    for di in (0, 1):
        for dj in (0, 1):
            u, v = i+di, j+dj
            weight = (1-abs(y-u))*(1-abs(x-v))
            use = weight > 0
            ok = inside(u, 0, h-1) & inside(v, 0, w-1)
            values = plane[u.clip(0, h-1), v.clip(0, w-1)]
            valid &= ~use | (ok & inside(values, .006, .90))
            out += np.where(use, values*weight, 0)
    return out, valid


def gradient(v):
    return np.stack([(np.roll(v, -1, k)-np.roll(v, 1, k))*.5 for k in (0, 1)], axis=2)


def energy(v):
    return float(np.sqrt(np.mean(v*v)))


def tile(long, short, valid, gain, wb):
    """Independent spatial validation. Arrays here are H x W x 4 in R,G,G,B order."""
    result = dict(stable=False, grey=False, highlight=False, dark=False)
    # Keep interpolated endpoints out of every filter footprint.
    safe = valid.all(2)
    mid = interior(safe & inside(long, .02, .90).all(2), 3)
    if mid.sum() < 1024:
        return result
    scaled = short*gain
    a, b = blur(long), blur(scaled)
    errors = np.log2(np.maximum(b, 1e-9)/np.maximum(a, 1e-9))
    med = np.median(errors[mid], axis=0)
    g, h = a[:, :, 1:3].mean(2), b[:, :, 1:3].mean(2)
    u, v = gradient(g), gradient(h)
    if (cosine(g[mid]-g[mid].mean(), h[mid]-h[mid].mean()) < .95 or
            abs(med).max() > .10 or np.ptp(med) > .08 or
            np.percentile(abs(errors[mid]).max(1), 90) > .25 or
            not .8 <= energy(v[mid])/max(energy(u[mid]), 1e-12) <= 1.25):
        return result
    result["stable"] = True
    balance = a*wb
    grey = mid & inside(a.mean(2), .08, .55) & (balance.max(2) <= 1.2*balance.min(2))
    result["grey"] = bool(grey.sum() >= 64 and abs(np.median(errors[grey], axis=0)).max() <= .08)

    # Require all clipped phases supported and all other usable phases consistent.
    clipped, ok = long >= .995, inside(long, .02, .90)
    same = abs(np.log2(np.maximum(scaled, 1e-9)/np.maximum(long, 1e-9))) <= .15
    bright = (safe & clipped.any(2) & ok.any(2) & (~clipped | (scaled >= 1.02)).all(2)
              & (~ok | same).all(2))
    result["highlight"] = bool(bright.sum() >= 32)

    dark = mid & inside(a.mean(2), .025, .18)
    result["dark"] = bool(dark.sum() >= 128 and min(energy(u[dark]), energy(v[dark])) >= .002
                          and cosine(u[dark], v[dark]) >= .85
                          and abs(np.median(errors[dark], axis=0)).max() <= .10
                          and all(cosine(gradient(a[:, :, k])[dark], gradient(b[:, :, k])[dark]) >= .85
                                  for k in range(4)))
    return result


def screen(long, short, offsets, gain, wb):
    """Only return aggregate feasibility, never return spatial data or camera fields."""
    if (long.ndim != 3 or long.shape != short.shape or long.shape[0] != 4 or
            not np.isfinite(gain) or gain < 2 or np.shape(offsets) != (4, 2) or
            set(map(tuple, offsets)) != set(map(tuple, PHASE)) or
            not (abs(np.subtract(offsets[0], offsets[3])) == .5).all() or
            not (abs(np.subtract(offsets[1], offsets[2])) == .5).all() or
            np.shape(wb) != (4,) or not np.isfinite(wb).all() or min(wb) <= 0 or
            not np.isfinite(long).all() or not np.isfinite(short).all()):
        raise ValueError("unusable pair")
    _, height, width = long.shape
    if height < GRID[0]*4*HALF or width < GRID[1]*4*HALF:
        raise ValueError("overlapping windows")
    fit, check = [], []
    phase = [complex(x, y) for y, x in offsets]
    for i, y in enumerate(np.linspace(2*HALF, height-2*HALF, GRID[0], dtype=int)):
        for j, x in enumerate(np.linspace(2*HALF, width-2*HALF, GRID[1], dtype=int)):
            k = 1+(i+j) % 2
            d = match(long[k, y-HALF:y+HALF, x-HALF:x+HALF],
                      short[k, y-2*HALF:y+2*HALF, x-2*HALF:x+2*HALF], gain)
            if d is not None:
                quad = (i >= GRID[0]//2, j >= GRID[1]//2)
                (fit if k == 1 else check).append((quad, complex(x-.5, y-.5)+phase[k], d, (y, x)))
    status, counts, model, held = geometry(fit, check)
    out = dict(reason=status, geometry=counts, local=None, bright=False, shadow=False)
    if status != "pass":
        return out
    scale, shift = model
    results, quadrants = [], set()
    for quad, _, _, (y, x) in held:
        a = long[:, y-HALF:y+HALF, x-HALF:x+HALF].transpose(1, 2, 0)
        yy, xx = np.mgrid[y-HALF:y+HALF, x-HALF:x+HALF]
        z = xx+1j*yy
        planes = [warp(short[k], scale*(z+p)+shift-p) for k, p in enumerate(phase)]
        b, valid = (np.stack(s, axis=2) for s in zip(*planes, strict=True))
        row = tile(a, b, valid, gain, wb)
        if row["stable"]:
            quadrants.add(quad)
        results.append(row)
    n = {key: sum(r[key] for r in results) for key in ("stable", "grey", "highlight", "dark")}
    n["quadrants"] = len(quadrants)
    out["local"] = n
    if n["stable"] < 4 or len(quadrants) < 3:
        out["reason"] = "stability"
    elif n["grey"] < 2:
        out["reason"] = "grey"
    else:
        out.update(bright=n["highlight"] >= 2, shadow=n["dark"] >= 2)
        out["reason"] = "provisional" if out["bright"] or out["shadow"] else "support"
    return out
