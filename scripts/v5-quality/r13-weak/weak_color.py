"""G8. Keep G7 M and the crossing decision fixed. Adjust common color only."""
from pathlib import Path
import sys

import numpy as np

G7 = Path(__file__).resolve().parents[1]/"r13-signal"
sys.path.insert(0, str(G7))
import signal_color as prior
from signal_color import chart, constrain, main_loss, ramp, K, X, Y, NORMALS, direction, observations, fit

ARMS = ("M", "W", "R", "T")


def median_profile(values, phase, p, channel, valid, trace):
    """G7 profile with the two pedestal means replaced by medians."""
    lo, hi = np.median(values[p <= -6]), np.median(values[p >= 6])
    if hi <= lo:
        return None
    samples = observations(values, phase, p, robust=True)
    residual, weights, params = fit(*samples, lo, hi, color=True)
    alternative = fit(*samples, lo, hi, color=False)[0]
    if trace is not None:
        trace["median_fit"] = [float(residual), float(alternative)]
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


def restore(codes, phase, filtered, *, disable_crossing=False, trace=None):
    (c, m, _, _), info = prior.restore(codes, phase, filtered, disable_crossing=disable_crossing)
    unchanged = (m, m, m, m), info
    if info[2]:
        return unchanged
    raw = codes.astype(float)/65535.
    axis, p, _, _, valid, _ = direction(raw)
    if axis >= 4 or not valid:
        return unchanged
    # Only revisit a profile in the presence of asymmetric contamination.
    # A full stripe would normally have been assigned to the crossing path.
    def outliers(samples):
        d = abs(samples-np.median(samples))
        return np.count_nonzero(d > max(.005, 5.*1.4826*np.median(d)))

    left, right = sorted(outliers(raw[p*side >= 6]) for side in (-1, 1))
    if left > 1 or right < 4:
        return unchanged
    dx, dy = NORMALS[axis]
    ix = dx*Y-dy*X+36
    channel = np.array(phase)[2*(Y % 2)+X % 2]
    data = prior.profile(raw, phase, p, channel)
    rescue = data is None
    if trace is not None:
        trace.update(rejected=rescue, valid=float(valid))
        lo, hi = (raw[p*side >= 6].mean() for side in (-1, 1))
        samples = observations(raw, phase, p, robust=True)
        trace["original_fit"] = [float(fit(*samples, lo, hi, color=t)[0]) for t in (True, False)]
    if rescue:
        data = median_profile(raw, phase, p, channel, valid, trace)
        if data is None:
            return unchanged
    band, _, delta, trust, noise = data
    h = band*chart.PURPLE[channel]*(abs(p) <= 4)
    pooled = main_loss(ix, h, delta, noise, np.zeros_like(raw), np.zeros(len(K)))

    def total(x):
        return np.bincount(ix.ravel(), x.ravel(), minlength=len(K))

    power = total(h*h)
    loss = total(h*delta)/np.maximum(1e-15, power)
    snr = np.sqrt(power)/noise
    z = loss*snr
    # Keep the interval model for long gaps. At an isolated site test the
    # native projection once. Retained color must itself have support.
    both = np.minimum(z, snr-z)
    # Demand evidence for at least the entire proposed quarter-step.
    # Introduce it over a margin of half a step to avoid a hard switch.
    direct = (ramp(2., 2.5, both)*ramp(.25, .375, loss)
              * (1.-ramp(.10, .35, pooled))*(abs(K) <= 12))
    base = c.astype(float)
    current = np.minimum(base[..., 0], base[..., 2])-base[..., 1]
    taper = trust*(1.-ramp(1.5, 3.5, abs(p)))
    prediction = band*(1.-pooled[ix])
    scale = ramp(.025, .15, pooled[ix])*ramp(1.5, 3.5, abs(prediction-current)/noise)
    old = scale*(prediction-current)
    single = np.minimum(0., .75*band-current)
    if rescue:
        # Estimate the remaining shortfall across the core, not per pixel.
        # Limit restored color to one small step on a strongly supported row.
        inside = abs(p) <= 1.5
        missing = total(inside*(prediction-current))/np.maximum(1., total(inside))
        support = ramp(.12, .30, pooled[ix])*ramp(.1, .3, 1.-pooled[ix])
        # A rescued template may reinforce existing color, but it must
        # not be the sole reason to color a completely neutral row.
        visible = np.zeros(len(K))
        np.maximum.at(visible, ix, inside*prior.purple(filtered.astype(float)))
        old = support*ramp(0., .002, visible[ix])*np.clip(missing[ix], 0., .004)
        taper = inside*ramp(.15, .5, trust)
        direct[:] = 0.
    move = taper*(old+direct[ix]*np.minimum(0., single-old))

    def project(x):
        return constrain(base, x[..., None]*chart.PURPLE, filtered.astype(float)).astype("<f4")

    r = project(taper*old) if rescue else m
    t = np.where((direct[ix] > 0.)[..., None], project(move), r)
    if trace is not None:
        # Removing individual sites is a diagnostic only. It can also
        # remove most of the available signal on a narrow diagonal.
        residual = total(h*delta)[ix]-h*delta
        norm = np.sqrt(np.maximum(power[ix]-h*h, 1e-15))
        support_min = np.full(len(K), np.inf)
        np.minimum.at(support_min, ix, residual/(noise*norm))
        trace.update(ix=ix, trust=float(trust), noise=float(noise), direct=direct, loss=loss, loo=support_min,
                     snr=snr, pooled=pooled, scale=scale, taper=taper, requested=move,
                     realized=(t[..., 0]-base[..., 0])/chart.PURPLE[0])
    return (m, m if rescue else t, r, t), info
