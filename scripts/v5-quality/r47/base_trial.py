"""R-47B. Measurement requires the original device gate. Replay is scalar-only."""
import json
from pathlib import Path
import sys

import numpy as np

import capture
from base_chart import chart, phase, region
from separate import RADIUS, render, separate, tiled
from shadow import LIMIT, Y, apply, channels, codes, judge, require, volume
from shadow_chart import DARK

EDGES = (16, 256)


def profiles(packed):
    """Two horizontal steps, top then bottom, increasing distance, same x on each side."""
    data = channels(packed)
    edges, profiles = [], []
    for left in EDGES:
        far, sides = [], []
        for origin, step in ((79, -1), (80, 1)):
            band = data[origin+step*np.arange(32), left:left+48]
            ref = band[20:].mean(axis=0)
            far.append(ref.mean(axis=0).tolist())
            sides.append(band[:12]-ref)
        edges.append(dict(far=far))
        profiles.append(sides)
    return edges, np.array(profiles)


def excursions(zero, lifted, proposed):
    """New excursions beyond the signed native envelope, not absolute edge height."""
    lo = np.minimum(0., np.minimum(zero, lifted))
    hi = np.maximum(0., np.maximum(zero, lifted))
    residual = proposed - np.clip(proposed, lo, hi)
    peaks, witnesses = [], []
    for i, block in enumerate(residual):
        peaks.append(abs(block).max(axis=(1, 2, 3)).tolist())
        side, d, x, c = map(int, np.unravel_index(abs(block).argmax(), block.shape))
        index = i, side, d, x, c
        witnesses.append(dict(x=EDGES[i]+x, y=79-d if not side else 80+d,
                              channel="RGBY"[c], values=[float(a[index]) for a in
                              (zero, lifted, proposed, residual)],
                              count=int((abs(block) > LIMIT).sum())))
    return peaks, witnesses


def decide(rows, mode):
    zero, old, trial = rows["0"], rows["20"], rows[mode]
    decision = judge(zero, old, trial)
    reasons = decision["reasons"]
    for i in (7, 8):
        if abs(trial["mean"][i]-old["mean"][i]) > LIMIT:
            reasons.append(f"noise-brightness:{i}")
    for i in range(2):
        if max(trial["halo"][i]) > LIMIT:
            reasons.append(f"halo:{i}")
        ref, now = (np.diff(row["edge"][i]["far"], axis=0) for row in (zero, trial))
        if np.any(ref*now < 0):
            reasons.append(f"edge-order:{i}")
    if mode == "detail":
        base = rows["base"]
        decision["both"] = [i for i in decision["wins"] if i in base["qualified"]
                            and trial["phase"][str(i)][3]-base["phase"][str(i)][3] > LIMIT]
        if not decision["both"]:
            reasons.append("no-detail")
    return decision


def ramp_check(zero, packed, live):
    """Necessary consequence of the adjacent-step test. Do not extrapolate to dark pads."""
    roi = region(14)
    fixed = np.flatnonzero(~live[roi].any(axis=0))
    if not fixed.size:
        return None
    offsets = ((packed[roi]-zero[roi]) @ Y).mean(axis=0)
    distance = abs(np.arange(48)[:, None]-fixed).min(axis=1)
    return float((abs(offsets)-1-LIMIT*distance).max())


def tile_check(src, lifted, packed):
    full, bordered = tiled(src, lifted, RADIUS)
    naked, bare = tiled(src, lifted, 0)
    diff = abs(packed - codes(naked))
    return dict(bordered=bordered, bare=bare, changed=int(np.count_nonzero(diff)),
                maximum=int(diff.max()), seams=int(np.count_nonzero(codes(full)-packed)))


def inputs(root, arm):
    idx = [capture.ORDER.index(arm + suffix) for suffix in ("0", "20")]
    return [(capture.plane(capture.folder(root, i), "target").astype(float),
             capture.plane(capture.folder(root, i), "rgba").astype(float)) for i in idx]


def path(root, frames, arm):
    pairs = inputs(root, arm)
    (src, zero), (lifted, _) = pairs
    immutable = src.tobytes(), lifted.tobytes()
    rows, edges = {}, {}

    def add(k, image, packed):
        row = volume(image, packed, zero, region=region, phase=phase)
        row["edge"], edges[k] = profiles(packed)
        rows[k] = row
        return row

    for k, (raw, packed) in zip(("0", "20"), pairs):
        error = float(abs(codes(raw)-packed).max())
        require(error <= 1, "native encoding")
        digest = frames[capture.ORDER.index(arm+k)]["hashes"]["rgba"]
        add(k, raw, packed).update(error=error, packed=digest)
    bound = codes(apply(src, "bound", .30))
    rows["upper"] = [float((bound[region(i)] @ Y).mean()) for i in DARK]
    fields = separate(src, lifted)
    live = fields[1] > 0
    rows["flux"] = dict(total=float(fields[3].sum()), active=int(live.sum()),
                        maximum=float(abs(fields[3]).max()))
    for k in ("base", "detail"):
        image, clipped = render(src, fields, k)
        require(image[~live].tobytes() == src[~live].tobytes(), "bypass")
        q = codes(image)
        row = add(k, image, q)
        row.update(clipped=clipped, packed=capture.sha(q.astype("<u2").tobytes()),
                   ramp_excess=ramp_check(zero, q, live))
        row["halo"], row["witness"] = excursions(edges["0"], edges["20"], edges[k])
        row.update(decide(rows, k))
    require(render(src, fields, "off")[0].tobytes() == immutable[0], "off")
    require(render(src, separate(src, lifted), "detail")[0].tobytes() == image.tobytes(),
            "return")
    rows["tiles"] = tile_check(src, lifted, q)
    require((src.tobytes(), lifted.tobytes()) == immutable, "input changed")
    return rows


def collect(root):
    data = json.loads((root/"capture.json").read_bytes())
    actual = [capture.inspect(capture.folder(root, i), i, chart)
              for i in range(len(capture.ORDER))]
    capture.verify(actual)
    require(data["frames"] == actual, "native readback")
    data["paths"] = {arm: path(root, actual, arm) for arm in "NP"}
    return data


def replay(data):
    capture.verify(data["frames"])
    require(data["build"]["input"] == capture.sha(chart()[1].tobytes()), "chart")
    for arm in "NP":
        rows = data["paths"][arm]
        for k in ("0", "20"):
            frame = data["frames"][capture.ORDER.index(arm+k)]
            require(rows[k]["packed"] == frame["hashes"]["rgba"]
                    and 0 <= rows[k]["error"] <= 1, "native basis")
        print(arm, "previous ceiling minus +20 at line", rows["upper"][-1]-rows["20"]["mean"][6])
        for k in ("base", "detail"):
            row = rows[k]
            verdict = decide(rows, k)
            require(all(row[name] == result for name, result in verdict.items()), "decision drift")
            require(row["ramp_excess"] is None or row["ramp_excess"] <= 1e-7
                    or "ramp" in row["reasons"], "ramp contradiction")
            print(arm, k, verdict, "halo", row["halo"])
        tiles = rows["tiles"]
        require(tiles["bordered"] == (400+8*RADIUS)*(240+6*RADIUS)
                and tiles["bare"] == 400*240 and tiles["seams"] == 0
                and tiles["changed"] > 0 and tiles["maximum"] > 0, "tile protection")
        require(0 < rows["flux"]["active"] < 400*240 and rows["flux"]["maximum"] > 0
                and abs(rows["flux"]["total"]) < 1e-5, "inactive or asymmetric detail")
        print(arm, "tiles", tiles, "transport", rows["flux"])


if __name__ == "__main__":
    mode = sys.argv[1]
    args = [Path(a).resolve() for a in sys.argv[2:]]
    if mode == "measure" and len(args) == 3:
        capture.measure(*args, separate=True)
    elif mode == "collect" and len(args) == 2:
        result = collect(args[0])
        with args[1].open("x", encoding="ascii", newline="\n") as f:
            json.dump(result, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
        replay(result)
    elif mode == "replay" and len(args) == 1:
        replay(json.loads(args[0].read_bytes()))
    else:
        raise SystemExit("measure BUILD NEW_DIR GATE | collect DIR NEW_FILE | replay FILE")
