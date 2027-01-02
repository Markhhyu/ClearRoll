"""Locked synthetic charts for R-13 G5. None of this metadata enters the estimator."""
import json

import numpy as np

import chart
from discriminator import AXES
from gap_scene import scene
from metrics import require
from replay import HERE, digest, old

SEALED = {"rv6": "90b3a6349f873d857e6387e2e54bd09023809d362fb896c9211f86ee3ae842af",
          "rv6x": "49b7c464a925b3b234179caa796be4db36525370e796a25e934db9b5e8d2dd12"}
TYPES = {"rv6": ("gap", "half", "full"), "rv6x": ("blue", "red", "full")}


def groups(name):
    path = HERE/(name+".json")
    require(digest(path) == SEALED[name], "sealed chart")
    rows = json.loads(path.read_bytes(), object_pairs_hook=old.decode_unique)["groups"]
    require(all(len(g) == (10 if name == "rv6" else 13) for g in rows)
            and sorted(g[0] for g in rows) == [0, 0, 1, 1, 2, 2, 3, 3]
            and sorted(g[0] for g in rows if g[8] == 0) == list(range(4))
            and sorted(g[8] for g in rows) == [0]*4+[1]*2+[2]*2
            and len({g[9] for g in rows}) == 8, "composition")
    return rows


def pattern(g, kind):
    truth, zones = scene(g[:10], kind)
    if len(g) == 13:
        dx, dy = AXES[g[0]]
        peak, sigma, shift = g[10:]
        distance = dx*chart.Y-dy*chart.X-g[7]-shift
        line = peak*np.exp(-.5*(distance/(sigma*np.hypot(dx, dy)))**2)
        vector = chart.RED if kind == "red" else np.array([-.0001, -.0001, .9999])
        truth += line[..., None]*vector
    return truth, zones


def generate(name):
    image, rows = np.empty(chart.SHAPE, dtype="<f4"), []
    for g in groups(name):
        noise = np.random.Generator(np.random.PCG64(g[9])).normal(0., .0015, (72, 72, 3))
        for kind in TYPES[name]:
            truth, areas = pattern(g, kind)
            for sign in (0, 1, -1):
                chart.tile(image, len(rows))[:] = truth+sign*noise
                rows.append((kind, sign, truth[chart.ROI], areas))
    require(len(rows) == 72 and 0 < image.min() < image.max() < 1, "panel")
    return image, rows
