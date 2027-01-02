"""One R-47E candidate. No chart input, sampling masks or fitted coefficients."""
import numpy as np

from separate import neighbors, render, separate
from shadow import WHITE, Y, codes, encode, require

SMOOTH = 10
SEARCH = 14
BORDER = SMOOTH + SEARCH
JUMP = 6144


def triangular(src, q, m):
    """An autocorrelation kernel before range rejection and image truncation."""
    active = m > 0
    n = SMOOTH + 1
    total = src * n**2
    for i, j in neighbors(*m.shape, radius=SMOOTH):
        dy, dx = (abs(a.start-b.start) for a, b in zip(i, j))
        weight = (n-dy)*(n-dx)
        eligible = active[i] & active[j]
        for channel in q.transpose(2, 0, 1):
            eligible &= abs(channel[i]-channel[j]) <= JUMP
        w = weight*eligible
        for c in range(3):
            t, s = total[..., c], src[..., c]
            t[i] += s[j]*w
            t[j] += s[i]*w
    result = np.zeros_like(total)
    result[active] = total[active]/total[active].max(axis=1, keepdims=True)
    return result


def winners(q0, m):
    """Pick strongest axial crossing, then look inward on the pixel's side.

    Return candidate destinations, including those with no usable support.
    Never try a weaker edge after rejection.
    """
    h, w = m.shape
    best = np.full_like(m, JUMP)
    steps = np.zeros((2, h, w), dtype=int)
    jumps = [abs(np.diff(q0, axis=a)).max(axis=-1) for a in (0, 1)]
    for k in range(SEARCH):
        for axis, side in ((0, 1), (0, -1), (1, 1), (1, -1)):
            if k+1 >= m.shape[axis]:
                continue
            dst, src = [slice(None)]*2, [slice(None)]*2
            dst[axis] = slice(None, -k-1) if side == 1 else slice(k+1, None)
            src[axis] = slice(k, None) if side == 1 else slice(None, -k or None)
            score = jumps[axis][tuple(src)]
            prior = best[tuple(dst)]
            take = score > prior
            prior[take] = score[take]
            steps[axis][tuple(dst)][take] = side*(k-SEARCH)
            steps[1-axis][tuple(dst)][take] = 0
    y, x = np.where((m == 1) & (best > JUMP))
    r, c = y+steps[0, y, x], x+steps[1, y, x]
    return y, x, r, c


def references(q0, q20, m):
    h, w = m.shape
    y, x, r, c = winners(q0, m)
    inside = (r >= 0) & (r < h) & (c >= 0) & (c < w)
    a, b = (y*w+x)[inside], (r*w+c)[inside]
    flat = q20.reshape(-1, 3)
    good = (m.ravel()[b] == 1) & (abs(flat[a]-flat[b]).max(axis=1) <= 2*JUMP)
    return a[good], b[good], len(y)


def transport(p, ref, delta0, delta20):
    """Interpolate the native channel differences at the requested brightness."""
    lo = np.minimum(delta0, delta20)
    span = abs(delta20-delta0)
    d = (p-ref) @ Y
    denom = span @ Y
    t = np.divide(d-lo @ Y, denom, out=np.zeros_like(d), where=denom > 0)
    residual = lo + np.clip(t, 0, 1)[:, None]*span
    return ref + residual + (d-residual @ Y)[:, None]


def crossings(q, i, j):
    """Count additional strong steps between a pixel and its selected reference."""
    h, w = q.shape[:2]
    a, b = np.divmod(i, w)
    y, x = np.divmod(j, w)
    dy, dx = np.sign(y-a), np.sign(x-b)
    hit = np.zeros(len(i), dtype=bool)
    for _ in range(SEARCH):
        live = (a != y) | (b != x)
        r, c = a+dy*live, b+dx*live
        hit |= abs(q[a, b]-q[r, c]).max(axis=1) > JUMP
        a, b = r, c
    return hit


def continuous(image):
    return 65535*encode(np.clip(image, 0, 1))


def prepare(src, raised):
    _, m, b, f = separate(src, raised)
    q, v = codes(src), codes(raised)
    fields = triangular(src, q, m), m, b, f
    return fields, references(q, v, m), q.reshape(-1, 3), v.reshape(-1, 3)


def apply_with_indices(src, prepared, mode):
    fields, (i, j, detected), q, v = prepared
    image, limit = render(src, fields, mode)
    out = image.copy(order="C")
    if mode == "off":
        return image, out, {}, i[:0], j[:0]
    p = continuous(image).reshape(-1, 3)
    target = transport(p[i], p[j], q[i]-q[j], v[i]-v[j])
    valid = ((target >= 1) & (target <= 65535*encode(WHITE))).all(axis=1)
    z = target[valid]/65535
    decoded = np.where(z <= .04045, z/12.92, ((z+.055)/1.055)**2.4)
    out.reshape(-1, 3)[i[valid]] = decoded
    require(np.isfinite(out).all(), "transport")
    report = dict(detected=detected, eligible=len(i), used=int(valid.sum()),
                  limited=limit, outside=int((~valid).sum()),
                  crossed=int(crossings(q.reshape(src.shape), i[valid], j[valid]).sum()))
    return image, out, report, i[valid], j[valid]


def apply(src, prepared, mode):
    return apply_with_indices(src, prepared, mode)[:3]
