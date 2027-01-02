"""Retrospective color / brightness contrast on the already-seen line only."""
import json
from pathlib import Path
import sys

import numpy as np

from base_chart import phase, region
from base_trial import inputs
from separate import render, separate
from shadow import channels, codes, require


def contrasts(root, summary, arm):
    (s, _), (t, _) = inputs(root, arm)
    roi = region(6)
    h, m, b, f = [v[roi] for v in separate(s, t)]
    require((m == 1).all(), "partial mask")
    direction = s[roi].mean((0, 1))
    constant = np.broadcast_to(direction/direction.max(), h.shape)
    line = phase(6)[16:64, 16:64]
    rows = {}
    for key, color in (("fixed", constant), ("local", h)):
        for prefix, target in (("flat", np.full_like(b, b.mean())), ("actual", b)):
            image, count = render(s[roi], (color, m, target, f), "base")
            require(count == 0, "clipping")
            q = codes(image)
            rows[key+"_"+prefix] = channels(
                q[line > 0].mean(0) - q[line < 0].mean(0)).tolist()
    require(rows["fixed_flat"] == [0.]*4, "constant")
    require(np.allclose(rows["local_actual"], summary["paths"][arm]["base"]["phase"]["6"],
                        rtol=0, atol=1e-8), "parent phase")
    base = render(s, separate(s, t), "base")[0]
    require(np.array_equal(q, codes(base[roi])), "parent pixels")
    return rows


def replay(data):
    for arm in "NP":
        r = data[arm]
        require(set(r) == {"fixed_flat", "fixed_actual", "local_flat", "local_actual"}
                and r["fixed_flat"] == [0.]*4, "cells")
        q = np.array([r[k] for k in ("fixed_flat", "fixed_actual", "local_flat", "local_actual")])
        require(q.shape == (4, 4) and np.isfinite(q).all(), "line")
        print(arm, r, "interaction", q[3]-q[2]-q[1]+q[0])


if __name__ == "__main__":
    args = [Path(a).resolve() for a in sys.argv[1:]]
    if len(args) == 1:
        replay(json.loads(args[0].read_bytes()))
    elif len(args) == 3:
        summary = json.loads(args[1].read_bytes())
        data = {a: contrasts(args[0], summary, a) for a in "NP"}
        replay(data)
        with args[2].open("x", encoding="ascii", newline="\n") as f:
            json.dump(data, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    else:
        raise SystemExit("FILE | DIR SUMMARY NEW_FILE")
