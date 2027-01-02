"""G9 local estimators. No masks, positions of gaps or scene metadata."""
from pathlib import Path
import sys

import numpy as np

G8 = Path(__file__).resolve().parents[1]/"r13-weak"
sys.path.insert(0, str(G8))
import weak_color as g8
from weak_color import prior, chart, constrain, direction, NORMALS, X, Y, K, ramp
from stable import core_support, correct

ARMS = ("T", "B", "P", "L")


def total(ix, w):
    return np.bincount(ix.ravel(), w.ravel(), minlength=len(K))


def projection(ix, h, delta):
    power = total(ix, h*h)
    return total(ix, h*delta)/np.maximum(1e-15, power), np.sqrt(power)


def revisit(raw, phase, p, ix, channel, length, u, f, trace):
    """Revisit a failed bridge only. Predict the primary loss from disjoint sites."""
    cross = prior.crossing(raw, channel, p, ix, length,
                           solver=lambda *a: prior.refine(*a, monotone=True, log=[]))
    if cross is None:
        return None
    line, vector, variance = cross
    stripe = line[ix]*vector[channel]
    for side in (-1., 1.):
        w = (side*p >= 4) & (side*p < 6)
        a = stripe[w]
        y = raw[w]-np.median(raw[p*side >= 6])
        if a @ a < 1e-6 or y @ a < .20*(a @ a):
            return None
    if not core_support(raw, channel, phase, p, ix, cross):
        return None
    data = prior.profile(raw-stripe, phase, p, channel)
    if data is None:
        return None
    band, _, delta, trust, noise = data
    h = band*chart.PURPLE[channel]
    loss, power = projection(ix, h*(abs(p) < 2), delta)
    # The two estimates use the same stripe, but the correction never
    # estimates a loss by fitting to the very strip under test.
    inner = (abs(p) >= 2) & (abs(p) < 4)
    a = stripe[inner]
    if a @ a < 1e-6:
        return None
    support = trust*ramp(3., 6., power/noise)
    predicted = (support*np.clip(loss, 0., 1.))[ix]*h
    before = a @ (stripe-delta)[inner]/(a @ a)
    after = a @ (stripe-delta+predicted)[inner]/(a @ a)
    if trace is not None:
        trace.update(before=float(before), after=float(after))
    if after < .15:
        return None
    # Reuse the wing fit only after independent confirmation in the core.
    fixed = correct(u, f, p, ix, cross).astype(float)
    amount = prior.main_loss(ix, h*(abs(p) <= 4), delta, noise, vector[channel], variance)
    step = band*(1.-amount[ix])-common(fixed)
    weight = trust*(1.-ramp(1.5, 3.5, abs(p)))*ramp(3., 6., power[ix]/noise)
    b = constrain(fixed, (weight*step)[..., None]*chart.PURPLE, f)
    return b.astype("<f4"), (1 if vector[0] > vector[2] else -1)


def common(a):
    return np.minimum(a[..., 0], a[..., 2])-a[..., 1]


def asymmetry(raw, p):
    def count(samples):
        d = abs(samples-np.median(samples))
        return np.count_nonzero(d > max(.005, 5.*1.4826*np.median(d)))
    a, b = sorted(count(raw[p*side >= 6]) for side in (-1, 1))
    return a <= 1 and b >= 4


def restore(codes, phase, filtered, *, disable_crossing=False, trace=None):
    (_, _, _, t), info = g8.restore(codes, phase, filtered, disable_crossing=disable_crossing)
    g3, u, label, _, _ = info
    raw = codes.astype(float)/65535.
    axis, p, _, _, valid, _ = direction(raw)
    original = (t, t, t, t), (g3, u, label, label)
    if label or axis >= 4:
        return original
    dx, dy = NORMALS[axis]
    ix = dx*Y-dy*X+36
    channel = np.array(phase)[2*(Y % 2)+X % 2]
    f = filtered.astype(float)
    if not disable_crossing:
        recovery = revisit(raw, phase, p, ix, channel, np.hypot(dx, dy), u, f, trace)
        if recovery is not None:
            b, new = recovery
            return (t, b, b, b), (g3, u, label, new)
    if not valid or not asymmetry(raw, p):
        return original
    data = g8.median_profile(raw, phase, p, channel, valid, trace)
    if data is None:
        return original
    band, gray, delta, trust, noise = data
    h = band*chart.PURPLE[channel]*(abs(p) <= 4)
    loss, power = projection(ix, h, delta)
    # One transfer function for absent, partial AND intact primaries.
    # Confidence depends on observability, not on the inferred fraction.
    target = band*(1.-np.clip(loss[ix], 0., 1.))
    base = t.astype(float)
    weight = (ramp(.05, .40, trust)*ramp(2., 5., power[ix]/noise)
              * (1.-ramp(1.5, 3.5, abs(p))))
    # A projected deficit has standard error approximately noise / ||h||.
    # Do not move a plausible base estimate just to reproduce that noise.
    spread = noise*np.sqrt(.25+(band/np.maximum(power[ix], noise))**2)
    distance = target-common(base)
    move = weight*np.sign(distance)*np.maximum(0., abs(distance)-1.5*spread)
    primary = constrain(base, move[..., None]*chart.PURPLE, f)
    # Absolute RGB loss with Y and R-B fixed. Limit departure from the
    # inferred color to a fraction of it, capped in scene-linear units.
    radius = np.minimum(.002, .10*target)
    shift = (gray-base @ chart.LUMA)/chart.PURPLE[0]
    extra = weight*np.clip(shift, -radius, radius)
    limited = constrain(base, (move+extra)[..., None]*chart.PURPLE, f)
    if trace is not None:
        trace.update(peak=float(weight.max()), trust=float(trust), noise=float(noise))
    return (t, t, primary.astype("<f4"), limited.astype("<f4")), (g3, u, label, label)
