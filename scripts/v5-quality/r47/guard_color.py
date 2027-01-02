"""R-47G. Two local constraints on the continuous R-47E output, in RGB16."""
import numpy as np

import edge_color as edge
from shadow import LIMIT, WHITE, Y, encode, require

ROUNDS = 4
BORDER = edge.BORDER + ROUNDS
TOP = 65535 * encode(WHITE)
EPS = 1e-9
RADIUS = (LIMIT-1)/2


def chroma(x):
    return x - (x @ Y)[..., None]


def in_range(x):
    return ((x >= 1) & (x <= TOP)).all(axis=-1)


def links(q, p, active):
    """Enumerate each axial link once, oriented by the original channel signs."""
    z = np.arange(active.size).reshape(active.shape)
    u = np.concatenate([z[:-1].ravel(), z[:, :-1].ravel()])
    v = np.concatenate([z[1:].ravel(), z[:, 1:].ravel()])
    raw = q.reshape(-1, 3)
    hi, lo = np.where(raw[u, 0] > raw[v, 0], [u, v], [v, u])
    dif = raw[hi]-raw[lo]
    eligible = (active.ravel()[hi] & active.ravel()[lo] &
                ((dif >= 1) & (dif <= LIMIT)).all(axis=1))
    hi, lo = hi[eligible], lo[eligible]
    flat = p.reshape(-1, 3)
    d = (flat[hi]-flat[lo]) @ Y
    enough = (d >= 2-EPS) & (d <= LIMIT+EPS)
    return hi[enough], lo[enough], d[enough], int((~enough).sum())


def update(x, seed, hi, lo, d):
    """Simultaneous half-corrections. No endpoint can see an in-place update."""
    delta = x[hi]-x[lo]
    h = delta.min(axis=1)
    bad = h < 2-EPS
    a, b = hi[bad], lo[bad]
    change = ((2-h[bad])/(d[bad]-h[bad]))[:, None]*(d[bad, None]-delta[bad])/2
    move = np.zeros_like(x)
    np.add.at(move, a, change)
    np.add.at(move, b, -change)
    count = np.bincount(np.concatenate([a, b]), minlength=len(x))
    # Limit the entire vector by one factor, keeping its weighted sum zero.
    offset = x-seed + move/np.maximum(1, count[:, None])
    space = np.minimum(RADIUS, np.where(offset > 0, TOP-seed, seed-1))
    ratio = np.divide(space, abs(offset), out=np.ones_like(x), where=offset != 0)
    scale = np.clip(ratio.min(axis=1), 0, 1)
    return seed + offset*scale[:, None], int(bad.sum()), int((scale < 1).sum())


def correct(p, q, v, m, lost, anchor=True, weak=True):
    """p is continuous. q and v are the original and raised re-encodings."""
    require(p.shape == q.shape == v.shape == (*m.shape, 3) and m.ndim == 2
            and m.size > 0 and lost.shape == m.shape and lost.dtype == bool, "shape")
    require(all(np.isfinite(z).all() for z in (p, q, v, m))
            and not (lost & (m != 1)).any(), "invalid fields")
    seed = p.astype(float, order="C", copy=True)
    local = v + ((p-v) @ Y)[..., None]
    ok = lost & in_range(local)
    if anchor:
        seed[ok] = local[ok]
    active = (m == 1) & in_range(seed)
    hi, lo, d, skipped = links(q, p, active)
    origin = seed.reshape(-1, 3)
    x = origin.copy()
    trace = []
    if weak:
        for _ in range(ROUNDS):
            x, count, limited = update(x, origin, hi, lo, d)
            trace.append([count, limited])
    diff = x[hi]-x[lo]
    packed = np.rint(x[hi])-np.rint(x[lo])
    out = x.reshape(seed.shape)
    return out, dict(lost=int(lost.sum()), unavailable=int((lost & ~ok).sum()),
                     outside=int(((m == 1) & ~active).sum()),
                     anchor_error=float(abs(chroma(out[ok])-chroma(v[ok])).max(initial=0)),
                     weak=len(hi), skipped=skipped, steps=trace,
                     failed=int((diff.min(axis=1) <= 1).sum()),
                     reversed_or_zero=int((packed.min(axis=1) <= 0).sum()),
                     minimum=float(diff.min()) if len(hi) else None,
                     packed_min=int(packed.min()) if len(hi) else None,
                     movement=float(abs(x-origin).max()),
                     dy=float(abs((out-p) @ Y).max()),
                     packed_dy=float(abs((np.rint(out)-np.rint(p)) @ Y).max()))


def missing(q, m, used, refs):
    """An accepted reference across another strong step is also untrusted."""
    lost = np.zeros_like(m, dtype=bool)
    y, x, _, _ = edge.winners(q, m)
    lost[y, x] = True
    lost.flat[used] = edge.crossings(q, used, refs)
    return lost


def apply(src, raised, mode, anchor=True, weak=True):
    prepared = edge.prepare(src, raised)
    _, old, stats, used, refs = edge.apply_with_indices(src, prepared, mode)
    if mode == "off":
        return old, {}
    q, v = [z.reshape(src.shape) for z in prepared[2:]]
    m = prepared[0][1]
    lost = missing(q, m, used, refs)
    p = edge.continuous(old)
    result, info = correct(p, q, v, m, lost, anchor, weak)
    changed = (result != p).any(axis=2)
    z = result[changed]/65535
    out = old.copy()
    out[changed] = np.where(z <= .04045, z/12.92, ((z+.055)/1.055)**2.4)
    require(np.isfinite(out).all(), "nonfinite result")
    info.update(parent=stats, changed=int(changed.sum()))
    return out, info
