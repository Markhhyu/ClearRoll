"""R-13 G2 fixture. All spatial parameters are in synthetic pixels."""
import numpy as np
import chart
from discriminator import AXES

# lo, hi, center offset, ramp width, opponent peak, color-line sigma
BASE = ((.16, .58, -.17, 1.85, .060, .90), (.19, .43, .38, 2.73, .035, 1.15))


def panel(axis, params, kind, *, normals=AXES):
    dx, dy = normals[axis]
    lo, hi, center, width, peak, sigma = params
    u = (dx*chart.X + dy*chart.Y) / np.hypot(dx, dy) - center
    def ramp(offset):
        return lo + (hi-lo)*np.clip(.5+(u+offset)/width, 0., 1.)
    gray = np.repeat(ramp(0.)[..., None], 3, axis=-1)
    band = peak*np.exp(-.5*(u/sigma)**2)
    if kind == "V":
        rgb = gray+band[..., None]*chart.PURPLE
        return rgb, rgb, u
    if kind == "gray":
        return gray, gray, u
    if kind == "dip":
        rgb = gray-.2881*band[..., None]
        return rgb, rgb, u
    if kind not in ("C", "unequal", "ambiguous"):
        raise ValueError(kind)
    shift = peak*width/(hi-lo)
    rgb = np.stack((ramp(shift), ramp(0.), ramp(shift*(.4 if kind == "unequal" else 1.))), axis=-1)
    return rgb, gray, u


def generate(held):
    entries = []
    for axis in range(4):
        for j, params in enumerate(BASE):
            rng = np.random.Generator(np.random.PCG64(23130 + 2*axis + j))
            noise = rng.normal(0., .0015, (72, 72, 3))
            for kind in ("V", "C"):
                image, target, u = panel(axis, params, kind)
                for sign in (0, 1, -1):
                    entries.append((axis, kind, sign, image+sign*noise, target, u))
    for axis in range(4):
        for kind in ("gray", "dip", "unequal", "ambiguous"):
            entries.append((axis, kind, 0, *panel(axis, BASE[0], kind)))
    for axis, params, kind in held:
        entries.append((axis, kind, 0, *panel(axis, params, kind)))
    if len(entries) != 72:
        raise ValueError("holdout coverage")
    image = np.empty(chart.SHAPE, dtype="<f4")
    for i, row in enumerate(entries):
        chart.tile(image, i)[:] = row[3]
    if not np.isfinite(image).all() or not (0 < image.min() < image.max() < 1):
        raise ValueError("invalid scene")
    return image, entries
