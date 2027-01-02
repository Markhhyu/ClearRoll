"""Float64 replay and two independent offline interventions. No access to scene labels."""
import numpy as np

from chart import LUMA


def shift(a, dx, dy):
    h, w = a.shape[:2]
    return a[(np.arange(h) + dy).clip(0, h-1)[:, None],
             (np.arange(w) + dx).clip(0, w-1)]


def opponents(a):
    return a[..., ::2] - a[..., 1:2]


def purple(a):
    return np.maximum(0., np.minimum(a[..., 0], a[..., 2]) - a[..., 1])


def ramp(lo, hi, v):
    t = np.clip((v-lo) / (hi-lo), 0., 1.)
    return t*t*(3.-2.*t)


def correct(rgb, diff):
    d = np.zeros_like(rgb, dtype=float)
    d[..., ::2] = diff
    d -= (d @ LUMA)[..., None]
    limit = np.ones_like(d)
    room = np.where(d > 0, 1.-rgb, rgb)
    np.divide(room, np.abs(d), out=limit, where=np.abs(d) > 1e-8)
    return rgb + np.minimum(1., limit.min(axis=2, keepdims=True)) * d


def reference(original):
    """Independent batch computation of both shader exits from the same O."""
    o = original.astype(float)
    y = o @ LUMA
    c = opponents(o)
    level = np.clip(y, 0., 1.)
    yr = .004 + .035 * level
    cr = .006 + .045 * np.sqrt(level)
    weight = np.full_like(y, 4.)
    change = np.zeros_like(c)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if not (dx or dy):
                continue
            delta = shift(c, dx, dy) - c
            wy = 1.-ramp(.25*yr, yr, abs(shift(y, dx, dy)-y))
            wc = 1.-ramp(.5*cr, cr, abs(delta).max(axis=2))
            w = (1 if dx and dy else 2) * wy * wc
            change += w[..., None] * delta
            weight += w
    d = correct(o, change / weight[..., None])
    yc = np.maximum(0., d @ LUMA)
    floor = .002 + .01*yc
    excess = purple(d)
    corr = np.zeros_like(y)
    for dx, dy in ((2, 0), (0, 2), (2, 2), (-2, 2)):
        a, b = shift(o, dx, dy), shift(o, -dx, -dy)
        ya, yb = a @ LUMA, b @ LUMA
        level = np.maximum(0., np.maximum(ya, yb))
        e = ramp(.006 + .05*level, .020 + .18*level, abs(ya-yb))
        spike = np.maximum(0., excess - np.maximum(purple(a), purple(b)))
        corr = np.maximum(corr, spike*e*ramp(floor, .012+.025*yc, spike))
    return d, correct(d, -np.where(excess > floor, corr, 0.)[..., None])


def support(o, d, f):
    """H: veto removal if both immediate flanks support the color along the edge normal."""
    y, c = o.astype(float) @ LUMA, purple(o.astype(float))
    horizontal = abs(shift(y, 2, 0)-shift(y, -2, 0)) >= abs(shift(y, 0, 2)-shift(y, 0, -2))
    side = np.where(horizontal, np.minimum(shift(c, 1, 0), shift(c, -1, 0)),
                    np.minimum(shift(c, 0, 1), shift(c, 0, -1)))
    pc = purple(d.astype(float))
    protect = (pc > .002 + .01*y) & (side >= .5*pc)
    return np.where(protect[..., None], d, f)


def coherent(o, d, f):
    """T: average opponents along a coherent tangent in low-contrast neighborhoods."""
    c, y = opponents(o.astype(float)), o.astype(float) @ LUMA
    low = np.full_like(y, np.inf)
    high = np.zeros_like(y)
    span = np.zeros_like(y)
    best = np.zeros_like(c)
    for dx, dy in ((1, 0), (0, 1), (1, 1), (-1, 1)):
        total, power = c.copy(), np.sum(c*c, axis=2)
        for s in range(-6, 7):
            if s == 0:
                continue
            x = shift(c, s*dx, s*dy)
            total += x
            power += np.sum(x*x, axis=2)
            span = np.maximum(span, abs(shift(y, s*dx, s*dy) - y))
        mean = total/13
        var = np.maximum(0., power/13 - np.sum(mean*mean, axis=2))
        best = np.where((var < low)[..., None], mean, best)
        low, high = np.minimum(low, var), np.maximum(high, var)
    mask = (span <= .025) & (high >= .0014**2) & (low < .2*high) & (f == d).all(axis=2)
    smooth = correct(o.astype(float), best-c).astype("<f4")
    return np.where(mask[..., None], smooth, f)
