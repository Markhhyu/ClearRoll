"""Independent RV5/RV5S configurations, made visible after method freeze."""
import hashlib
import json

import numpy as np

import chart
from discriminator import AXES
from metrics import require
from replay import HERE, old

DIGESTS = {"rv5": "044418b0b45967955e13349b53dd232075934709044cd1bb9c7f768caa33e723",
           "rv5s": "e2582bd8ef481cc81e63b14788dd17ec541902ce189786ae2578b89cb8921150"}
GROUPS = {"rv5": ("gap", "half", "full"), "rv5s": ("curve", "tint", "cross")}


def masks(u, distance, radius):
    core = abs(u) <= 1.5
    regions = dict(D=core & (abs(distance) <= radius),
                   L=core & (distance == -radius-1),
                   R=core & (distance == radius+1),
                   A=core & (abs(distance) > radius),
                   W=abs(u) <= 3.5)
    require(all(r.any() for r in regions.values()), "empty scored area")
    return regions


def scene(params, kind):
    axis, lo, hi, offset, width, peak, sigma, center, radius, _ = params
    dx, dy = AXES[axis]
    n = np.hypot(dx, dy)
    k = dx*chart.Y-dy*chart.X
    dist = k-center
    u = (dx*chart.X+dy*chart.Y)/n-offset
    if kind == "curve":
        u = u-.003*(k/n)**2
    gray = lo+(hi-lo)*np.clip(.5+u/width, 0., 1.)
    fraction = {"half": .5, "full": 1.}.get(kind, 0.)
    band = peak*np.exp(-.5*(u/sigma)**2)*np.where(abs(dist) <= radius, fraction, 1.)
    truth = gray[..., None]+band[..., None]*chart.PURPLE
    if kind == "tint":
        truth += .012*chart.RED
    if kind == "cross":
        blue = .034*np.exp(-.5*(dist/(.8*n))**2)
        truth += blue[..., None]*np.array([-.0001, -.0001, .9999])
    return truth, masks(u[chart.ROI], dist[chart.ROI], radius)


def generate(name):
    buf = (HERE/(name+".json")).read_bytes()
    require(hashlib.sha256(buf).hexdigest() == DIGESTS[name], "panel digest")
    groups = json.loads(buf, object_pairs_hook=old.decode_unique)["groups"]
    require(sorted(g[0] for g in groups) == [0, 0, 1, 1, 2, 2, 3, 3]
            and sorted(g[-2] for g in groups) == [0, 0, 0, 0, 1, 1, 2, 2]
            and len({g[-1] for g in groups}) == 8, "composition")
    image = np.empty(chart.SHAPE, dtype="<f4")
    entries = []
    for params in groups:
        noise = np.random.Generator(np.random.PCG64(params[-1])).normal(0., .0015, (72, 72, 3))
        for kind in GROUPS[name]:
            truth, areas = scene(params, kind)
            for sign in (0, 1, -1):
                chart.tile(image, len(entries))[:] = truth+sign*noise
                entries.append((kind, sign, truth[chart.ROI], areas))
    require(len(entries) == 72 and np.isfinite(image).all() and 0 < image.min() < image.max() < 1, "panel")
    return image, entries
