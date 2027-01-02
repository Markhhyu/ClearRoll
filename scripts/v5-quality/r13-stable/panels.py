"""RV7 reserved charts. Legacy charts stay regression-only."""
import json
from pathlib import Path
import sys

import numpy as np

from stable import chart

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent/"r13-review"))
import wings
from joint_scene import pattern
from metrics import require
from replay import digest, old

SEALS = {"rv7": "7ea94ecec7bf2f5e0d7f9f9bbd780592c90a048a865127c6ec652520e15160ac",
         "rv7w": "bc0939688755fdf9dec0044c4874246eb985da4c51904a7dc6e3b996cb86d9b5"}


def parameters(name):
    path = ROOT/(name+".json")
    require(digest(path) == SEALS[name], "sealed recipe")
    params = json.loads(path.read_bytes(), object_pairs_hook=old.decode_unique)["groups"]
    require(all(len(g) == 13 and .58 <= g[11] <= 1.30 and .022 <= g[10] <= .050
                and abs(g[12]) <= .65 and 2 <= abs(g[7]) <= 6 for g in params)
            and sum(g[11] <= .8 for g in params) >= 4
            and sorted(g[0] for g in params) == [0, 0, 1, 1, 2, 2, 3, 3]
            and sorted(g[0] for g in params if g[8] == 0) == list(range(4))
            and sorted(g[8] for g in params) == [0]*4+[1]*2+[2]*2
            and len({g[9] for g in params}) == 8, "coverage")
    return params


def crossing_chart(params):
    image, entries = np.empty(chart.SHAPE, dtype="<f4"), []
    for g in params:
        noise = np.random.Generator(np.random.PCG64(g[9])).normal(0., .0015, (72, 72, 3))
        for kind in ("blue", "red", "full"):
            truth, zones = pattern(g, kind)
            for sign in (0, 1, -1):
                chart.tile(image, len(entries))[:] = truth+sign*noise
                entries.append((kind, sign, truth[chart.ROI], zones))
    require(len(entries) == 72 and 0 < image.min() < image.max() < 1, "chart")
    return image, entries


def make(name, params):
    return wings.chart_data(params) if name == "rv7w" else crossing_chart(params)
