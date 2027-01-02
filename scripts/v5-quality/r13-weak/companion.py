"""Second native CFA observation at known phase, on a shared integer grid."""
import numpy as np

from weak_color import X, Y, NORMALS, K, chart, direction, constrain, prior

SITE = 2*(Y % 2)+X % 2


def fit_stripe(raw, phase, p, ix, length):
    channel = np.array(phase)[SITE]
    result = prior.crossing(raw, channel, p, ix, length,
                            solver=lambda *a: prior.refine(*a, monotone=True, log=[]))
    if result is None:
        return None
    line, vector, _ = result
    return line, vector, channel


def prepare(codes, phase, filtered):
    """Run G7 once. Never select an observation by testing its result."""
    (_, m, h, _), (_, u, label, factor, _) = prior.restore(codes, phase, filtered)
    first = dict(h=h, u=u, m=m, f=filtered, codes=codes, phase=phase, request=1)
    if not label or factor >= 1.:
        return first
    raw = codes.astype(float)/65535.
    axis, p, *_ = direction(raw)
    dx, dy = NORMALS[axis]
    ix, length = dx*Y-dy*X+36, np.hypot(dx, dy)
    line, vector, _ = fit_stripe(raw, phase, p, ix, length)
    center = p == 0

    def strength(offset):
        channel = np.array(phase)[SITE[center] ^ offset]
        return np.linalg.norm(line[ix[center]]*vector[channel])

    first.update(p=p, ix=ix, length=length, line=line, vector=vector,
                 request=max((1, 2, 3), key=strength))
    return first


def likelihood(raw, phase, first):
    """Profile out a separate primary strength on each tangent row for both hypotheses."""
    p, ix = first["p"], first["ix"]
    if not np.array_equal(direction(raw)[1], p):
        return None
    fit = fit_stripe(raw, phase, p, ix, first["length"])
    if fit is None:
        return None
    line, vector, channel = fit
    if not np.array_equal(vector, first["vector"]):
        return None
    if np.linalg.norm(line-first["line"]) > .25*np.linalg.norm(first["line"]):
        return None
    stripe = line[ix]*vector[channel]
    fitted = prior.profile(raw-stripe*(p != 0), phase, p, channel)
    if fitted is None:
        return None
    band, gray, _, _, noise = fitted
    # Check the normal registration against the shared luminance estimate.
    ref = first["f"].astype(float) @ chart.LUMA
    if np.max(abs(gray-ref)) > .025:
        return None
    center = p == 0
    strength = np.linalg.norm(stripe[center])/noise
    if strength < 6.:
        return None
    core = abs(p) < 3
    h = (band*chart.PURPLE[channel])[core]
    k = ix[core]
    power = np.bincount(k, h*h, minlength=len(K))

    def energy(present):
        z = (raw-gray-stripe*((~center) | present))[core]
        scale = np.bincount(k, h*z, minlength=len(K))/np.maximum(power, 1e-15)
        residual = z-h*np.clip(scale[k], 0., 1.)
        return residual @ residual

    return (energy(False)-energy(True))/(noise**2)


def combine(first, codes, phase):
    fallback = first["h"]
    if "p" not in first or (tuple(phase) == tuple(first["phase"])
                            and np.array_equal(codes, first["codes"])):
        return fallback, "keep"
    score = likelihood(codes.astype(float)/65535., phase, first)
    if score is None or abs(score) < 9.:
        return fallback, "keep"
    if score > 0.:
        return first["m"], "through"
    a = fallback.astype(float)
    rb = a[..., 0]-a[..., 2]
    axis = np.where((rb >= 0)[..., None], chart.RED, chart.RED-chart.PURPLE)
    delta = (-rb*(first["p"] == 0))[..., None]*axis
    return constrain(a, delta, first["f"].astype(float)).astype("<f4"), "gap"
