"""R-47E. The old-image screen can reject the candidate, never qualify it."""
import json
from pathlib import Path
import sys

import numpy as np

import base_trial as parent
import capture
from base_chart import phase, region
from edge_color import BORDER, apply, continuous, prepare
from separate import render, separate
from shadow import LIMIT, Y, codes, require, volume

MODES = ("base", "detail")
PIN = "5947cad27e811930dd678d250b927627b55c491daf9a48e2f2f9a9e2e7451408"


def far_values(row):
    return np.array([edge["far"] for edge in row["edge"]])


def assess(rows, prev, key):
    """Run both comparisons against their own F=0 arm, plus the old far reference."""
    mode = key.split("_")[-1]
    trial = rows[key]
    args = {"0": rows["0"], "20": rows["20"], mode: trial}
    if mode == "detail":
        args["base"] = rows[key.replace("detail", "base")]
    decision = parent.decide(args, mode)
    shift = abs(far_values(trial)-far_values(prev[mode])).max()
    decision["far_shift"] = float(shift)
    if shift > LIMIT:
        decision["reasons"].append("far-shift")
    if min(trial["phase"]["6"]) <= 0:
        decision["reasons"].append("line-sign")
    return decision


def tiled(src, raised, expected, border):
    height, width = 61, 83
    out = np.empty_like(src)
    reads = 0
    for y in range(0, src.shape[0], height):
        for x in range(0, src.shape[1], width):
            top, left = max(0, y-border), max(0, x-border)
            cut = np.s_[top:y+height+border, left:x+width+border]
            a, b = src[cut].copy(), raised[cut].copy()
            reads += a.shape[0]*a.shape[1]
            _, img, _ = apply(a, prepare(a, b), "detail")
            u, v = y-top, x-left
            out[y:y+height, x:x+width] = img[u:u+height, v:v+width]
    diff = abs(codes(out)-expected)
    return dict(reads=reads, changed=int(np.count_nonzero(diff)), maximum=int(diff.max()))


def delta_y(a, b):
    return float(abs((a-b) @ Y).max())


def screen(src, raised, zero, old, prev):
    rows = {k: prev[k] for k in ("0", "20")}
    before = src.tobytes(), raised.tobytes()
    prep = prepare(src, raised)
    fields = separate(src, raised)
    for a, b in zip(prep[0][1:], fields[1:]):
        require(a.tobytes() == b.tobytes(), "lift or texture changed")
    bypass = prep[0][1] == 0
    ref, plus = parent.profiles(zero)[1], parent.profiles(old)[1]
    for mode in MODES:
        original = codes(render(src, fields, mode)[0])
        require(capture.sha(original.astype("<u2").tobytes()) == prev[mode]["packed"], "old")
        mixed, out, stats = apply(src, prep, mode)
        stats["continuous"] = delta_y(continuous(out), continuous(mixed))
        stats["packed"] = delta_y(codes(out), codes(mixed))
        require(stats["continuous"] <= .01 and stats["packed"] <= 1.01, "brightness changed")
        for key, image in (("smooth_"+mode, mixed), (mode, out)):
            require(image[bypass].tobytes() == src[bypass].tobytes(), "bypass")
            q = codes(image)
            row = volume(image, q, zero, region=region, phase=phase)
            row["packed"] = capture.sha(q.astype("<u2").tobytes())
            row["edge"], profile = parent.profiles(q)
            row["halo"], row["witness"] = parent.excursions(ref, plus, profile)
            # Change only the near rows, keeping the old per-column far windows.
            frozen = q.copy()
            frozen[48:60], frozen[100:112] = original[48:60], original[100:112]
            frozen_profile = parent.profiles(frozen)[1]
            row["fixed_halo"] = parent.excursions(ref, plus, frozen_profile)[0]
            if key == mode:
                row["transport"] = stats
            rows[key] = row
            row.update(assess(rows, prev, key))
    require(apply(src, prep, "off")[1].tobytes() == before[0], "off")
    require(apply(src, prepare(src, raised), "detail")[1].tobytes() == out.tobytes(), "return")
    rows["tiles"] = {str(n): tiled(src, raised, codes(out), n) for n in (0, 7, BORDER)}
    require(before == (src.tobytes(), raised.tobytes()), "source changed")
    return rows


def previous():
    raw = Path(__file__).with_name("separation.json").read_bytes()
    require(capture.sha(raw) == PIN, "previous digest")
    return json.loads(raw)


def collect(root):
    reference = previous()
    native = parent.collect(root)
    require(native == reference, "readback or parent changed")
    paths = {}
    for arm in "NP":
        (src, zero), (raised, old) = parent.inputs(root, arm)
        paths[arm] = screen(src, raised, zero, old, reference["paths"][arm])
    return dict(parent=PIN, paths=paths)


def replay(data):
    reference = previous()
    parent.replay(reference)
    require(data["parent"] == PIN and set(data["paths"]) == set("NP"), "screen")
    rejected = []
    for arm in "NP":
        prev, rows = reference["paths"][arm], data["paths"][arm]
        require(all(prev[k] == rows[k] for k in ("0", "20")), "reference")
        for mode in MODES:
            for key in ("smooth_"+mode, mode):
                r = rows[key]
                result = assess(rows, prev, key)
                require(all(r[k] == v for k, v in result.items()), "decision drift")
                print(arm, key, r["reasons"], "wins", r.get("both", r["wins"]),
                      "edge", r["halo"], "line", r["phase"]["6"])
            t = rows[mode]["transport"]
            require(0 < t["used"] <= t["eligible"] <= t["detected"] <= 96000
                    and t["eligible"] == t["used"]+t["outside"]
                    and 0 <= t["crossed"] <= t["used"]
                    and 0 <= t["continuous"] <= .01 and 0 <= t["packed"] <= 1.01, "inactive")
        for b in (0, 7, BORDER):
            tile = rows["tiles"][str(b)]
            require(tile["reads"] == (400+8*b)*(240+6*b), "tile reads")
            if b == BORDER:
                require(tile["changed"] == tile["maximum"] == 0, "seam")
            elif b == 0:
                require(min(tile["changed"], tile["maximum"]) > 0, "idle control")
        if rows["detail"]["reasons"]:
            rejected.append(arm)
    print("rejected paths", rejected)
    return not rejected


if __name__ == "__main__":
    args = [Path(a).resolve() for a in sys.argv[1:]]
    if len(args) == 1:
        replay(json.loads(args[0].read_bytes()))
    elif len(args) == 2:
        data = collect(args[0])
        with args[1].open("x", encoding="ascii", newline="\n") as file:
            json.dump(data, file, allow_nan=False, separators=(",", ":"))
            file.write("\n")
        replay(data)
    else:
        raise SystemExit("SCREEN | PARENT_DIR NEW_FILE")
