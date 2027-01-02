"""G7 local estimators. Inputs are raw codes, phase and filtered RGB, never chart metadata."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"r13-stable"))
from stable import variants, constrain, refine, chart
from joint_color import BLOCK, K, crossing
from local_color import X, Y, NORMALS, direction, observations, fit
from model import ramp, purple

ARMS = ("C", "M", "H", "D")


def profile(values, phase, p, channel):
    """Median over tangent positions at a given normal coordinate and CFA color."""
    _, normal, left, right, valid, _ = direction(values)
    if not valid or not np.array_equal(normal, p):
        return None
    lo, hi = sorted((left, right))
    samples = observations(values, phase, p, robust=True)
    residual, weights, params = fit(*samples, lo, hi, color=True)
    alternative = fit(*samples, lo, hi, color=False)[0]
    trust = (valid*ramp(.012, .024, weights @ params[:, 2])
             * ramp(.00055**2, .001**2, alternative**2-residual**2)
             * (1.-ramp(.0009, .0025, residual)))
    if not trust:
        return None
    c, width, peak, sigma = params.T[:, :, None, None]
    w = weights[:, None, None]
    band = np.sum(w*peak*np.exp(-.5*((p-c)/sigma)**2), axis=0)
    gray = lo+(hi-lo)*np.sum(w*np.clip(.5+(p-c)/width, 0., 1.), axis=0)
    delta = np.zeros_like(values)
    for normal, color, median in zip(*samples, strict=True):
        at = (p == normal) & (channel == color)
        delta[at] = median-values[at]
    # A one-sided stripe contaminates the standard deviation of a whole plateau.
    tail = np.where(p < 0, lo, hi)
    errors = (values-tail)[abs(p) >= 6]
    noise = max(.00025, residual, 1.4826*np.median(abs(errors-np.median(errors))))
    return band, gray, delta, trust, noise


def main_loss(ix, h, delta, noise, nuisance, variance):
    """Compare contiguous deficits to an intact line. Normalize the shared line uncertainty."""
    def total(z):
        return np.bincount(ix.ravel(), z.ravel(), minlength=len(K))
    power = total(h*h)
    var = (1.12*noise)**2*power + total(h*nuisance)**2*variance
    precision = power**2/np.maximum(1.e-20, var)
    loss = total(h*delta)/np.maximum(power, 1.e-15)
    strong = (power > 1.e-7) & (precision > 9.)
    support = BLOCK @ precision
    amount = BLOCK @ (precision*loss)/np.maximum(support, 1.e-12)
    bounded = np.clip(amount, 0., 1.)
    gain = bounded*(2.*amount-bounded)*support
    eligible = (BLOCK @ (~strong).astype(float)) == 0.
    if not eligible.any():
        return np.zeros_like(power)
    best = np.max(gain[eligible])
    # Keep uncertainty about the endpoints. A weak side row must not veto the center.
    prob = np.exp(.5*(np.minimum(gain, best)-best))*eligible
    prob /= prob.sum()
    retained = (1.-bounded)*ramp(1., 2.5, (1.-bounded)*np.sqrt(support))
    return ramp(3., 5., np.sqrt(best))*(prob*(1.-retained)) @ BLOCK


def central_weight(stripe, p, noise):
    """Two indistinguishable endpoints have a minimax midpoint in signed color difference."""
    return .5+.5*ramp(2., 6., np.linalg.norm(stripe[p == 0])/noise)


def restore(codes, phase, filtered, *, disable_crossing=False):
    frames, info = variants(codes, phase, filtered)
    _, g3, u, _, _, _, c, _, _ = frames
    label = info["c"]
    if disable_crossing:
        label, c = 0, u
    raw = codes.astype(float)/65535.
    index, p, *_ = direction(raw)
    if index >= 4:
        return (c, c, c, c), (g3, u, label, 1., 0.)
    dx, dy = NORMALS[index]
    ix = dx*Y-dy*X+36
    channel = np.array(phase)[2*(Y % 2)+X % 2]
    stripe = nuisance = np.zeros_like(raw)
    variance = np.zeros_like(K, dtype=float)
    if label:
        amp, vector, variance = crossing(raw, channel, p, ix, np.hypot(dx, dy),
                                         solver=lambda *a: refine(*a, monotone=True, log=[]))
        nuisance = vector[channel]
        stripe = amp[ix]*nuisance
    profile_fit = profile(raw-stripe, phase, p, channel)
    if profile_fit is None:
        return (c, c, c, c), (g3, u, label, 1., 0.)
    band, gray, delta, trust, noise = profile_fit
    h = band*chart.PURPLE[channel]*(abs(p) <= 4)
    deficit = main_loss(ix, h, delta, noise, nuisance, variance)
    active = ramp(.025, .15, deficit[ix])
    taper = 1.-ramp(1.5, 3.5, abs(p))
    base, f = c.astype(float), filtered.astype(float)
    predicted = band*(1.-deficit[ix])
    current = np.minimum(base[..., 0], base[..., 2])-base[..., 1]
    # An intact primary can be underestimated too. Restrict that alternative
    # to an accepted crossing with strong native support for the primary.
    power = np.bincount(ix.ravel(), (h*h).ravel(), minlength=len(K))
    intact = (ramp(6., 10., np.sqrt(power[ix])/noise) if label else 0.)
    scale = trust*taper*np.maximum(active, intact)
    scale *= ramp(1.5, 3.5, abs(predicted-current)/noise)
    move = scale*(predicted-current)
    m = constrain(base, move[..., None]*chart.PURPLE, f)

    factor = central_weight(stripe, p, noise) if label else 1.
    # Compress only the signed opponent at p=0. Leave the common color and Y unchanged.
    rb = m[..., 0]-m[..., 2]
    vector = np.where((rb >= 0)[..., None], chart.RED, chart.RED-chart.PURPLE)
    h_frame = constrain(m, ((p == 0)*(factor-1.)*rb)[..., None]*vector, f)

    # With fixed Y and R-B, the RGB absolute-loss optimum on the purple axis
    # matches the two outer channels to the estimated gray and line color.
    chroma = purple(h_frame)
    optimum = predicted+(gray-h_frame @ chart.LUMA)/chart.PURPLE[0]
    radius = np.minimum(noise, .10*np.minimum(chroma, predicted))
    move = scale*np.clip(optimum-chroma, -radius, radius)
    detail = constrain(h_frame, move[..., None]*chart.PURPLE, f)
    results = (c, *(v.astype("<f4") for v in (m, h_frame, detail)))
    return results, (g3, u, label, float(factor), float(deficit.max()))
