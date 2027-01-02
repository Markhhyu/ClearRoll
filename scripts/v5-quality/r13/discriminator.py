"""R-13 G2: local classification given only CFA codes. No access to image labels or ISP output."""
import numpy as np

AXES = ((1, 0), (0, 1), (1, 1), (1, -1))
Y, X = np.mgrid[-18:18, -18:18]
CENTERS = np.arange(-30, 31)*.025
WIDTHS = np.arange(12, 37)*.1


def estimate(mosaic, phase):
    if (mosaic.shape != (36, 36) or mosaic.dtype != np.dtype("<u2")
            or tuple(phase) not in ((0, 1, 1, 2), (1, 0, 2, 1), (1, 2, 0, 1), (2, 1, 1, 0))):
        raise ValueError("expected one even-aligned 36x36 CFA crop")
    samples = mosaic.astype(float)/65535.
    color = np.array(phase)[2*(Y % 2)+X % 2]
    tails = []
    for dx, dy in AXES:
        p = (dx*X + dy*Y) / np.hypot(dx, dy)
        left, right = samples[p <= -6], samples[p >= 6]
        tails.append((left.var()+right.var(), p, left.mean(), right.mean()))
    direction = int(np.argmin([x[0] for x in tails]))
    _, p, lo, hi = tails[direction]
    if hi-lo < .1:
        return dict(label="?", direction=direction)
    zone = abs(p) <= 4
    # Project samples onto the edge normal, retaining colors separately even when
    # R and B move together in the simple forward model.
    keys, group = np.unique(np.stack((p[zone], color[zone]), axis=1), axis=0, return_inverse=True)
    group = group.ravel()
    obs = np.bincount(group, weights=samples[zone])/np.bincount(group)
    pos, channel = keys.T
    rb = (channel != 1).astype(float)
    x = pos[None, :] - CENTERS[:, None]
    u = x[:, None, :] / WIDTHS[None, :, None]
    base = lo+(hi-lo)*(.5+u)
    err = obs - np.clip(base, lo, hi)
    plain = float(np.sqrt(np.min(np.mean(err*err, axis=-1))))

    v = (float("inf"), 0.)
    for width in (.6, .8, 1., 1.2, 1.4, 1.6):
        term = (rb-.2881)*np.exp(-.5*(x/width)**2)
        a = (np.einsum("ijk,ik->ij", err, term)/(term**2).sum(axis=1)[:, None]).clip(0., .09)
        loss = np.mean((err-a[..., None]*term[:, None, :])**2, axis=-1)
        idx = np.argmin(loss)
        v = min(v, (float(np.sqrt(loss.flat[idx])), float(a.flat[idx])))
    c = (float("inf"), 0.)
    for a in range(0, 91, 5):
        pred = np.clip(base + .001*a*rb, lo, hi)
        c = min(c, (float(np.sqrt(np.mean((obs-pred)**2, axis=-1).min())), .001*a))
    (best, amp, label), (runner, _, _), _ = sorted([(plain, 0., "?"), (*v, "V"), (*c, "C")])
    if best > .003 or runner-best < .001 or amp < .015:
        label = "?"
    return dict(label=label, direction=direction, neutral=plain, v=v, c=c)
