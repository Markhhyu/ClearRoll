"""R-13 G4. Test for a loss of color at a tangent coordinate independently of its flanks."""
import numpy as np

from chart import PURPLE
from local_color import NORMALS, X, Y, direction, fit, observations, reconstruct, restore
from model import ramp


def tangent_scores(raw, gray, predicted, k, support, noise):
    # No residual from an adjacent row enters the estimate at this k.
    index = k-k.min()
    template = predicted*support
    power = np.bincount(index.ravel(), weights=template.ravel()**2)
    dot = np.bincount(index.ravel(), weights=((raw-gray)*template).ravel())
    energy = np.sqrt(power)
    ratio = dot/np.maximum(power, 1e-12)
    reliable = ramp(.003, .007, energy)
    snr = energy/noise
    loss = (1.-ratio)*snr
    present = reliable*(1.-ramp(2., 4., abs(loss)))
    weak = reliable*ramp(3.5, 5., loss)*ramp(.08, .20, 1.-ratio)
    # Each side needs independent support. Silent coordinates at the ends
    # cannot provide evidence for an interior break.
    side = np.pad(present, 7)
    windows = np.lib.stride_tricks.sliding_window_view(side, 15)
    left, right = windows[:, :7].max(axis=1), windows[:, 8:].max(axis=1)
    joint = weak*left*right
    # Smoothly snap to zero and one only within the noise of those hypotheses.
    zero = ramp(1.5, 3., ratio*snr)
    one = 1.-ramp(1.5, 3., loss)
    amount = one+(1.-one)*zero*np.clip(ratio, 0., 1.)
    return index, amount, weak, joint, reliable


def separate(mosaic, phase, filtered, *, wide=False):
    """No target, tile ID, noise sign, tangent displacement or break size as input."""
    legacy, _ = restore(mosaic, phase, filtered)
    raw = mosaic.astype(float)/65535.
    i, p, l, r, valid, spread = direction(raw)
    if not valid:
        return legacy, legacy, 0.
    lo, hi = min(l, r), max(l, r)
    data = (*observations(raw, phase, p, robust=True), lo, hi)
    v, weights, params = fit(*data, color=True)
    c, _, _ = fit(*data, color=False)
    quality = (valid*ramp(.012, .024, weights @ params[:, 2])
               * ramp(.00055**2, .001**2, c*c-v*v)*(1.-ramp(.0009, .0025, v)))
    if not quality:
        return legacy, legacy, 0.
    center, width, peak, sigma = params.T[:, :, None, None]
    w = weights[:, None, None]
    gray = lo+(hi-lo)*np.sum(w*np.clip(.5+(p-center)/width, 0., 1.), axis=0)
    band = np.sum(w*peak*np.exp(-.5*((p-center)/sigma)**2), axis=0)
    native = PURPLE[np.array(phase)[2*(Y % 2)+X % 2]]
    dx, dy = NORMALS[i]
    noise = max(.0002, spread/np.sqrt(2.))
    ix, amount, _, joint, reliable = tangent_scores(raw, gray, band*native,
                                                   dx*Y-dy*X, abs(p) <= 4, noise)
    strength = float(quality*joint.max())
    if not strength:
        return legacy, legacy, 0.
    taper = 1.-ramp(2., 4., abs(p-weights @ params[:, 0]))
    target = reconstruct(filtered.astype(float), band*amount[ix], taper)
    # Restrict the change from G3 to the interrupted rows and their vicinity.
    # The geometric template and noise estimate still use the whole crop.
    if wide:
        influence = strength
    else:
        neighborhood = np.lib.stride_tricks.sliding_window_view(np.pad(joint, 5), 11)
        kernel = 1.-ramp(2., 5., abs(np.arange(-5, 6)))
        influence = quality*(neighborhood*kernel).max(axis=1)[ix]
    blend = (influence*reliable[ix])[..., None]
    result = (legacy.astype(float)*(1.-blend)+target*blend).astype("<f4")
    return result, legacy, strength
