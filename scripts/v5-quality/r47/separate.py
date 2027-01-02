"""Offline two-readback prototype. No chart, coordinates, fitted parameters or seed."""
import numpy as np

from shadow import Y, WHITE, codes, domain, encode, require

RADIUS = 7
AREA = (2*RADIUS+1)**2


def neighbors(h, w, *, radius=RADIUS):
    """Visit each unordered pair once. No external padding at the image boundary."""
    for dy in range(min(h, radius+1)):
        for dx in range(-min(w-1, radius) if dy else 1, min(w, radius+1)):
            x, u = max(-dx, 0), min(w-dx, w)
            yield np.s_[0:h-dy, x:u], np.s_[dy:h, x+dx:u+dx]


def separate(src, lifted):
    """Return the shared color base, raw lift and antisymmetric detail transport."""
    require(src.shape == lifted.shape and src.ndim == 3 and src.shape[2] == 3, "shape")
    require(src.dtype == lifted.dtype == np.float64, "linear f64")
    q = codes(src)
    a, b = q @ Y, codes(lifted) @ Y
    d = a - b
    m = np.clip((24576-a)/8192, 0, 1)*domain(src)[2]
    acc = src.copy()
    flux = np.zeros_like(a)
    for i, j in neighbors(*a.shape):
        active = np.minimum(m[i], m[j])
        # Vectorize each offset without materializing a full H x W x 225 window.
        valid = active > 0
        for channel in q.transpose(2, 0, 1):
            valid &= abs(channel[i]-channel[j]) <= 6144
        step = d[i] - d[j]
        flow = step * np.minimum(1., (step/512)**2) * active * valid
        flux[i] += flow
        flux[j] -= flow
        for s, v in zip(src.transpose(2, 0, 1), acc.transpose(2, 0, 1)):
            v[i] += s[j]*valid
            v[j] += s[i]*valid
    # Dividing the mean by its peak cancels the number of accepted samples.
    color = np.zeros_like(src)
    used = m > 0
    color[used] = acc[used] / acc[used].max(axis=1, keepdims=True)
    return color, m, b, flux / AREA


def render(src, fields, mode):
    require(mode in ("off", "base", "detail"), "mode")
    out = src.copy()
    if mode == "off":
        return out, 0
    color, m, b, flux = fields
    used = m > 0
    h, weight = color[used], m[used, None]
    target = b[used].copy()
    if mode == "detail":
        target += flux[used]
    lo, hi = np.zeros_like(target), np.full_like(target, WHITE)
    clipped = (target < 0) | (target > 65535*(encode(h*WHITE) @ Y))
    for _ in range(32):
        mid = (lo+hi)/2
        low = 65535*(encode(h*mid[:, None]) @ Y) < target
        lo, hi = np.where(low, mid, lo), np.where(low, hi, mid)
    out[used] = (1-weight)*src[used] + weight*h*((lo+hi)/2)[:, None]
    require(np.isfinite(out).all(), "output")
    return out, int(clipped.sum())


def tiled(src, lifted, border, width=83, height=61):
    """Run each tile from its own two linear inputs. Only keep the output core."""
    h, w = src.shape[:2]
    out = np.empty_like(src)
    reads = 0
    for y in range(0, h, height):
        for x in range(0, w, width):
            top, left = max(0, y-border), max(0, x-border)
            cut = np.s_[top:y+height+border, left:x+width+border]
            a, b = src[cut].copy(), lifted[cut].copy()
            reads += a.shape[0]*a.shape[1]
            image, _ = render(a, separate(a, b), "detail")
            out[y:y+height, x:x+width] = image[y-top:y-top+height, x-left:x-left+width]
    return out, reads
