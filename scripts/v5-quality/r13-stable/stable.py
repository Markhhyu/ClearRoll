"""G6 offline estimator. Native sites, CFA layout and filtered RGB are the only inputs."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"r13"))

import chart
from joint_color import crossing, estimate, supported, variants as previous
from local_color import NORMALS, X, Y, direction, observations, fit
from metrics import require, rms
from model import purple, ramp

ARMS = ("X", "B", "S", "C", "T", "J")


def refine(initial, bounds, obs, split, project, *, monotone, log):
    """Return the best feasible iterate, or a chain of feasible non-increasing steps."""
    def inspect(z):
        a = project(z)
        residual = obs-z[0]*a[:, 0]
        ok = supported(a, obs, z[0], split) is not None
        return a, residual, [rms(residual), rms(residual[:split]), rms(residual[split:]), ok]

    z = best = np.clip(initial, *bounds)
    a, e, row = inspect(z)
    best_cost = row[0] if row[-1] else np.inf
    log.append(row)
    for _ in range(6):
        delta = np.linalg.solve(a.T @ a+1e-8*np.eye(3), a.T @ e)
        for j in range(9 if monotone else 1):
            trial = np.clip(z+(.85/(2**j))*delta, *bounds)
            matrix, error, record = inspect(trial)
            if monotone and (record[0] > row[0] or (row[-1] and not record[-1])):
                continue
            z, a, e, row = trial, matrix, error, record
            log.append(row)
            if row[-1] and row[0] < best_cost:
                best, best_cost = z, row[0]
            break
        else:
            break
    if monotone:
        require(all(q[0] <= p[0]+1e-12 for p, q in zip(log, log[1:])), "ascending step")
        return z
    log.append(inspect(best)[2])
    return best


def core_support(raw, channel, phase, p, ix, cross):
    """At the intersection, allow the primary color to vary under both hypotheses."""
    line, vector, _ = cross
    stripe = line[ix]*vector[channel]
    core = abs(p) < 2
    cleaned = raw-stripe
    _, fitted_axis, left, right, _, spread = direction(cleaned)
    if not np.array_equal(fitted_axis, p):
        return False
    lo, hi = min(left, right), max(left, right)
    # Medians over the tangent coordinate limit the influence of either hypothesis.
    v, w, params = fit(*observations(raw-stripe*(~core), phase, p, robust=True), lo, hi, color=True)
    c, width, peak, sigma = params.T[..., None]
    dist = p[core]-c
    gray = lo+(hi-lo)*(w @ np.clip(.5+dist/width, 0., 1.))
    h = (w @ (peak*np.exp(-.5*(dist/sigma)**2)))*chart.PURPLE[channel[core]]
    k = ix[core]
    norm = np.bincount(k, h*h)

    def residual(z):
        scale = np.clip(np.bincount(k, h*z)/np.maximum(norm, 1e-12), 0., 1.)
        return z-h*scale[k]

    sigma = max(.0002, spread/np.sqrt(2.), v)
    absent = residual(raw[core]-gray)
    present = residual(cleaned[core]-gray)
    # The difference of the fitted residuals determines first-order sensitivity
    # of the loss contrast. Part of the raw stripe is explained by the main line.
    separation = np.linalg.norm(absent-present)
    gain = absent @ absent-present @ present
    # A third hypothesis removes only the central row. Veto a through-line when
    # this explains the samples significantly better, without claiming that the
    # central row is always observable in a Bayer mosaic.
    centered = residual(cleaned[core]-gray+stripe[core]*(p[core] == 0))
    distance = np.linalg.norm(centered-present)
    if distance > 2*sigma and present @ present-centered @ centered > 3*distance*sigma:
        return False
    return bool(np.linalg.norm(stripe[core]) > 4*sigma and separation > 2*sigma
                and gain > 3*separation*sigma)


def bridge(raw, channel, p, ix, cross):
    """Test strips outside the crossing fit and a second, nearer, band."""
    signal, vector, _ = cross
    for side in (-1., 1.):
        strip = (side*p >= 4) & (side*p < 6)
        h = signal[ix[strip]]*vector[channel[strip]]
        z = raw[strip]-np.median(raw[side*p >= 6])
        if h @ h < 1e-6 or z @ h < .20*(h @ h):
            return False
    # A stripe may occupy both outer strips, yet be interrupted in the scored band.
    # Subtract the typical same-site level at each normal distance to remove the ramp.
    strip = (abs(p) >= 2) & (abs(p) < 4)
    h = signal[ix[strip]]*vector[channel[strip]]
    key = np.stack((p[strip], channel[strip]), axis=1)
    _, index = np.unique(key, axis=0, return_inverse=True)
    index = index.ravel()
    y = raw[strip]
    bg = np.array([np.median(y[index == j]) for j in range(index.max()+1)])
    return bool(h @ h >= 1e-6 and (y-bg[index]) @ h >= .15*(h @ h))


def constrain(base, delta, f):
    """Largest feasible scalar step on one RGB ray. Its direction is preserved."""
    cap = np.minimum(.95*np.minimum(f, 1.-f), .060)
    available = cap-np.sign(delta)*(base-f)
    scale = np.clip(np.min(available/np.maximum(abs(delta), 1e-12), axis=-1), 0., 1.)
    return base+scale[..., None]*delta


def correct(frame, f, p, ix, cross):
    """R-B is independent of the common purple component and of luminance."""
    amp, vector, variance = cross
    a = frame.astype(float)
    sign = 1. if vector[0] > vector[2] else -1.
    strength = ramp(1., 3., amp[ix]/np.sqrt(variance[ix]+.0002**2))
    strength *= 1.-ramp(2., 4., abs(p))
    current = a[..., 0]-a[..., 2]
    target = current+strength*(sign*amp[ix]-current)
    old = np.minimum(a[..., 0], a[..., 2])-a[..., 1]
    chroma = (old[..., None]*chart.PURPLE+np.maximum(target, 0.)[..., None]*chart.RED
              +np.minimum(target, 0.)[..., None]*(chart.RED-chart.PURPLE))
    delta = chroma+((a @ chart.LUMA)[..., None]-a)
    # Interpolating opposite signs across zero can create false purple if limited.
    b = constrain(a, delta, f)
    mismatch = abs((np.minimum(b[..., 0], b[..., 2])-b[..., 1])-old) > 1e-9
    b[mismatch] = a[mismatch]
    return b.astype("<f4")


def coordinate(frame, f, shift, p):
    """Contrast a fixed-Y redistribution and a diagnostic common shift on identical chroma."""
    a = frame.astype(float)
    # Stay on the same R-B axis. Moving along PURPLE leaves Y invariant.
    core = 1.-ramp(1.5, 3.5, abs(p))
    weight = core*ramp(.001, .005, abs(shift))
    cap = np.minimum(.002, .10*purple(a))
    move = weight*np.clip(shift/chart.LUMA[1], -cap, cap)
    fixed = constrain(a, move[..., None]*chart.PURPLE, f)
    common = weight*np.clip(shift, -.010, .010)
    diagnostic = constrain(fixed, np.repeat(common[..., None], 3, axis=2), f)
    return fixed.astype("<f4"), diagnostic.astype("<f4")


def variants(codes, phase, filtered):
    (f, g3, g4, u, x, _), (_, _, old_label) = previous(codes, phase, filtered)
    raw = codes.astype(float)/65535.
    i, p, *_ = direction(raw)
    info = dict(original=old_label, B=[], S=[], b=0, s=0, c=0, main=0.)
    if i >= 4:
        return (f, g3, u, x, x, x, x, x, x), info
    dx, dy = NORMALS[i]
    ix = dx*Y-dy*X+36
    channel = np.array(phase)[2*(Y % 2)+X % 2]
    args = raw, channel, phase, f, g4, ix

    def solve(name):
        def method(*inputs):
            return refine(*inputs, monotone=name == "S", log=info[name])
        fit = crossing(raw, channel, p, ix, np.hypot(dx, dy), solver=method)
        if fit is not None:
            info[name.lower()] = 1 if fit[1][0] > fit[1][2] else -1
        return fit

    best, stable = solve("B"), solve("S")
    b = estimate(*args, best)[0] if best else u
    s, joint, weight = estimate(*args, stable)
    if stable and bridge(raw, channel, p, ix, stable) and core_support(raw, channel, phase, p, ix, stable):
        info.update(c=info["s"], main=weight)
        c = correct(s, f.astype(float), p, ix, stable)
    else:
        c = u
        if stable:
            _, joint, _ = estimate(*args, None)
    shift = (joint.astype(float)-(s if info["c"] else u)) @ chart.LUMA
    t, j = coordinate(c, f.astype(float), shift, p)
    return (f, g3, u, x, b, s, c, t, j), info
