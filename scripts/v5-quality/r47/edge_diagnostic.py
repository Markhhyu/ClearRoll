"""Post-screen accounting at the observed settings. No threshold or output changes."""
import json
from pathlib import Path
import sys

import numpy as np

from base_chart import phase, region
from base_trial import EDGES, inputs, profiles
from capture import sha
from edge_color import JUMP, SEARCH, apply, continuous, crossings, prepare
from shadow import LIMIT, WHITE, Y, codes, require


def line_terms(image, h):
    """Exact linear-direction identity on the nonlinear power branch of sRGB."""
    require(np.all((image > .0031308) & (image < WHITE)), "wrong transfer branch")
    power = h ** (1/2.4)
    k = power/(power @ Y)[..., None]
    q = continuous(image)
    y = (q @ Y)[..., None]
    offset = 65535*.055
    err = float(abs((q+offset)-k*(y+offset)).max())
    require(err < 1e-7, "direction identity")
    p = phase(6)[16:64, 16:64]

    def contrast(x):
        return x[p > 0].mean(0) - x[p < 0].mean(0)

    km = k.mean((0, 1))
    ym = y.mean()
    light = km*contrast(y)
    color = (ym+offset)*contrast(k)
    interaction = contrast((k-km)*(y-ym))
    actual = contrast(q)
    require(abs(actual-light-color-interaction).max() < 1e-7, "line identity")
    return dict(light=light.tolist(), color=color.tolist(), interaction=interaction.tolist(),
                continuous=actual.tolist(), packed=contrast(codes(image)).tolist(), error=err)


def locate(q, raised, m, y, x):
    """Trace the decision at a failed pixel without trying a replacement reference."""
    best, witness = JUMP, None
    for k in range(SEARCH):
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            a, b = y+k*dy, x+k*dx
            if not (0 <= a+dy < len(q) and 0 <= b+dx < q.shape[1]):
                continue
            jump = abs(q[a+dy, b+dx]-q[a, b]).max()
            if jump > best:
                best = jump
                witness = (y+(k-SEARCH)*dy, x+(k-SEARCH)*dx)
    if witness is None or m[y, x] != 1:
        return dict(gate="inactive")
    r, c = witness
    if not (0 <= r < len(q) and 0 <= c < q.shape[1] and m[r, c] == 1):
        return dict(gate="support")
    change = int(abs(raised[y, x]-raised[r, c]).max())
    return dict(gate="distance" if change > 2*JUMP else "used",
                dy=r-y, dx=c-x, change=change)


def inspect(arm, root, rows):
    (src, zero), (lifted, plus) = inputs(root, arm)
    params = prepare(src, lifted)
    (color, m, _, _), (i, j, _), _, _ = params
    used = np.zeros_like(m, dtype=bool)
    used.flat[i] = True
    signal = codes(src)
    crossed = np.zeros_like(used)
    crossed.flat[i] = crossings(signal, i, j)
    roi = region(6)
    require((m[roi] == 1).all() and not used[roi].any(), "not an interior line")
    line = {}
    for key in ("base", "detail"):
        intermediate, image, stats = apply(src, params, key)
        out = codes(image)
        require(stats["outside"] == 0 and stats["used"] == len(i), "check fallback map")
        require(sha(out.astype("<u2").tobytes()) == rows[key]["packed"], "parent")
        line[key] = line_terms(image[roi], color[roi])
        require(line[key]["packed"] == rows[key]["phase"]["6"][:3], "line sign")
    a, b, c = [profiles(value)[1] for value in (zero, plus, out)]
    spill = c - np.clip(c, np.minimum(0, np.minimum(a, b)), np.maximum(0, np.maximum(a, b)))
    edges = []
    raised = codes(lifted)
    for e, left in enumerate(EDGES):
        cut = np.s_[68:92, left:left+48]
        bad = abs(spill[e]) > LIMIT
        require(int(bad.sum()) == rows["detail"]["witness"][e]["count"], "count")
        peaks = []
        for side, dist, column in zip(*np.nonzero(bad.any(axis=-1))):
            x, y = int(left+column), int(80+dist if side else 79-dist)
            result = locate(signal, raised, m, y, x)
            require(used[y, x] == (result["gate"] == "used"), "routing")
            require(used[y, x] or np.array_equal(image[y, x], intermediate[y, x]), "fallback")
            peaks.append(dict(x=x, y=y, **result))
        edges.append(dict(used=int(used[cut].sum()), crossed=int(crossed[cut].sum()),
                          failed=peaks))
    return dict(line=line, edges=edges)


def replay(data):
    for arm in "NP":
        r = data[arm]
        require(len(r["edges"]) == 2, "edge count")
        for key in ("base", "detail"):
            line = r["line"][key]
            total = np.sum([line[k] for k in ("light", "color", "interaction")], axis=0)
            require(abs(total-line["continuous"]).max() < 1e-7 and
                    abs(np.subtract(line["continuous"], line["packed"])).max() <= 1+1e-7,
                    "line terms")
            print(arm, key, "continuous", total, "blue terms",
                  [line[k][2] for k in ("light", "color", "interaction")])
        for edge in r["edges"]:
            failed = edge["failed"]
            require(all((f["change"] > 2*JUMP) == (f["gate"] == "distance")
                        for f in failed if "change" in f), "gate")
            print(arm, "used", edge["used"], "crossed", edge["crossed"],
                  "failed", len(failed), "gates", sorted({f["gate"] for f in failed}))


if __name__ == "__main__":
    args = [Path(a).resolve() for a in sys.argv[1:]]
    if len(args) == 1:
        replay(json.loads(args[0].read_bytes()))
    elif len(args) == 3:
        screen = json.loads(args[1].read_bytes())
        data = {arm: inspect(arm, args[0], screen["paths"][arm]) for arm in "NP"}
        replay(data)
        with args[2].open("x", encoding="ascii", newline="\n") as file:
            json.dump(data, file, allow_nan=False, separators=(",", ":"))
            file.write("\n")
    else:
        raise SystemExit("FILE | PARENT_DIR SCREEN NEW_FILE")
