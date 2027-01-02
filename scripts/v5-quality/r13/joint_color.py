"""G5. Local line hypotheses on native CFA samples, with no access to the fixture."""
from functools import lru_cache

import numpy as np

import chart
from gap_color import separate
from local_color import X, Y, NORMALS, direction, observations, fit
from model import ramp

BLUE = chart.PURPLE-chart.RED
# Fixed bounds in integer tangent coordinates, including two flanking sites.
K = np.arange(-36, 37)
START, END = np.array([(j, j+w) for j in range(-12, 13)
                       for w in range(7) if j+w <= 12]).T
BLOCK = ((K >= START[:, None]) & (K <= END[:, None])).astype(float)


@lru_cache(maxsize=2)
def profiles(n):
    center, sigma = np.meshgrid(np.arange(-11., 11.01, .25), n*np.arange(.55, 1.56, .1))
    g = np.exp(-.5*((K-center.reshape(-1, 1))/sigma.reshape(-1, 1))**2)
    return center.ravel(), sigma.ravel(), g


def supported(a, obs, amp, split):
    """Both plateaus must support one stripe, independently of the solver."""
    noise = max(.0002, np.sqrt(np.mean((obs-amp*a[:, 0])**2)))
    if amp < .010 or noise > .003 or np.linalg.norm(amp*a[:, 0]) < 8*noise:
        return None
    for side in (slice(None, split), slice(split, None)):
        h = a[side, 0]
        norm = np.linalg.norm(h)
        if norm < .01 or h @ obs[side] < max(4*noise*norm, .5*amp*norm**2):
            return None
    return noise


def crossing(raw, channel, p, ix, n, *, solver=None):
    """Fit on both plateaus only. Remove the two unknown pedestal levels."""
    wings = (p <= -6, p >= 6)
    obs = np.concatenate([raw[w]-raw[w].mean() for w in wings])
    candidates = []
    centers, widths, g = profiles(n)
    for vector in (BLUE, chart.RED):
        site = vector[channel]
        dot = np.zeros(len(K))
        power = np.zeros(len(K))
        correction = 0.
        for w in wings:
            h = site[w]
            dot += np.bincount(ix[w], h*(raw[w]-raw[w].mean()), minlength=len(K))
            power += np.bincount(ix[w], h*h, minlength=len(K))
            correction += (g @ np.bincount(ix[w], h, minlength=len(K)))**2/len(h)
        norm2 = np.maximum((g*g) @ power-correction, 1e-12)
        match = (g @ dot)/np.sqrt(norm2)
        j = match.argmax()
        candidates.append((match[j], vector, centers[j], widths[j], match[j]/np.sqrt(norm2[j])))
    score, vector, center, width, amp = max(candidates, key=lambda c: c[0])
    noise = max(.0002, np.median(abs(obs-np.median(obs)))*1.4826)
    if score < 7*noise or amp < .008:
        return None

    def jacobian():
        x = (K-center)/width
        bell = np.exp(-.5*x*x)
        return np.stack((bell, amp*bell*x/width, amp*bell*x*x/width), axis=-1)

    def project(trial=None):
        nonlocal amp, center, width
        if trial is not None:
            amp, center, width = trial
        h = jacobian()[ix]*vector[channel][..., None]
        return np.concatenate([h[w]-h[w].mean(axis=0) for w in wings])

    bounds = ([.0, -11., .48*n], [.080, 11., 1.7*n])
    if solver is None:
        for _ in range(6):
            a = project()
            delta = np.linalg.solve(a.T @ a+1e-8*np.eye(3), a.T @ (obs-amp*a[:, 0]))
            amp, center, width = np.clip([amp, center, width]+.85*delta, *bounds)
    else:
        amp, center, width = solver(np.array([amp, center, width]), bounds, obs, wings[0].sum(), project)
    a = project()
    noise = supported(a, obs, amp, wings[0].sum())
    if noise is None:
        return None
    # Propagate the covariance of wing parameters into the line estimate.
    cov = noise**2*np.linalg.inv(a.T @ a+1e-8*np.eye(3))
    j = jacobian()
    return amp*j[:, 0], vector, np.sum((j @ cov)*j, axis=1)


def interval(ix, h, obs, noise, nuisance, variance):
    """Pool evidence over possible interrupted runs. Do not pool across the gap ends."""
    def total(x):
        return np.bincount(ix.ravel(), x.ravel(), minlength=len(K))
    power = total(h*h)
    var = noise**2*power+total(h*nuisance)**2*variance
    precision = power**2/np.maximum(var, 1e-20)
    value = total(h*obs)/np.maximum(power, 1e-12)
    z = (1.-value)*np.sqrt(precision)
    support = ramp(4., 7., np.sqrt(precision))*(1.-ramp(2., 4., abs(z)))
    both = support[START+35]*support[END+37]
    weight = BLOCK @ precision
    deficit = BLOCK @ (precision*(1.-value))
    loss = np.clip(deficit/np.maximum(weight, 1e-12), 0., 1.)
    gain = loss*(2.*deficit-loss*weight)
    # Relative weights avoid an abrupt argmax when one end is uncertain.
    eligible = (both > 0) & (BLOCK @ (power < 1e-6).astype(float) == 0)
    if not eligible.any():
        return np.ones(len(K)), 0.
    best = gain[eligible].max()
    prob = both*np.exp(.5*(np.minimum(gain, best)-best))*eligible
    prob /= prob.sum()
    kept = (1.-loss)*ramp(3., 4.5, (1.-loss)*np.sqrt(weight))
    strength = ramp(4., 6., np.sqrt(best))*float(prob @ (both*ramp(.08, .20, loss)))
    return 1.-(prob*(1.-kept)) @ BLOCK, strength


def render(f, target, gray, blend):
    """Same chroma. J may move Y within the remaining common RGB headroom."""
    if not np.all(abs(target @ chart.LUMA) <= 1e-12):
        raise ValueError("target must be a luminance-neutral color difference")
    cap = np.minimum(np.minimum(f, 1.-f)*.95, .060)
    y = f @ chart.LUMA
    delta = blend[..., None]*(y[..., None]+target-f)
    delta *= np.minimum(1., (cap/np.maximum(abs(delta), 1e-12)).min(axis=2))[..., None]
    fixed = f+delta
    shift = np.clip(blend*(gray-y), (-cap-delta).max(axis=2), (cap-delta).min(axis=2))
    return fixed.astype("<f4"), (fixed+shift[..., None]).astype("<f4")


def estimate(raw, channel, phase, f, legacy, ix, cross):
    line, vector, variance = cross if cross is not None else (np.zeros_like(K), BLUE, 0.)
    nuisance = vector[channel]
    cleaned = raw-line[ix]*nuisance
    i, p, l, r, valid, spread = direction(cleaned)
    if not valid or i >= 4 or i != direction(raw)[0]:
        return legacy, legacy, 0.
    lo, hi = min(l, r), max(l, r)
    data = (*observations(cleaned, phase, p, robust=True), lo, hi)
    v, weights, params = fit(*data, color=True)
    c, _, _ = fit(*data, color=False)
    prob = (valid*ramp(.012, .024, weights @ params[:, 2])
            * ramp(.00055**2, .001**2, c*c-v*v)*(1.-ramp(.0009, .0025, v)))
    if not prob:
        return legacy, legacy, 0.
    center, width, peak, sigma = params.T[:, :, None, None]
    w = weights[:, None, None]
    gray = lo+(hi-lo)*np.sum(w*np.clip(.5+(p-center)/width, 0., 1.), axis=0)
    band = np.sum(w*peak*np.exp(-.5*((p-center)/sigma)**2), axis=0)
    h = band*chart.PURPLE[channel]*(abs(p) <= 4)
    kept, strength = interval(ix, h, cleaned-gray, max(.0002, spread/np.sqrt(2.), v),
                              nuisance, variance)
    if cross is None and not strength:
        return legacy, legacy, 0.
    # A crossing need not interrupt the main line. The intact alternative is explicit.
    if cross is not None:
        kept = 1.-strength*(1.-kept)
        strength = 1.
    blend = 1.-ramp(2., 4., abs(p-weights @ params[:, 0]))
    target = (band*kept[ix])[..., None]*chart.PURPLE + line[ix][..., None]*vector
    fixed, joint = render(f.astype(float), target, gray, blend)
    weight = prob*strength

    def mix(frame):
        return (legacy.astype(float)*(1.-weight)+frame.astype(float)*weight).astype("<f4")
    return mix(fixed), mix(joint), float(weight)


def variants(codes, phase, filtered):
    g4, g3, _ = separate(codes, phase, filtered)
    raw = codes.astype(float)/65535.
    i, p, *_ = direction(raw)
    if i >= 4:
        return (filtered, g3, g4, g4, g4, g4), (0., 0., 0)
    dx, dy = NORMALS[i]
    ix = dx*Y-dy*X+36
    channel = np.array(phase)[2*(Y % 2)+X % 2]
    args = raw, channel, phase, filtered, g4, ix
    u, joint, wu = estimate(*args, None)
    cross = crossing(raw, channel, p, ix, np.hypot(dx, dy))
    if cross is None:
        x, wx, label = u, wu, 0
    else:
        x, joint, wx = estimate(*args, cross)
        label = 1 if cross[1] is chart.RED else -1
    return (filtered, g3, g4, u, x, joint), (wu, wx, label)
