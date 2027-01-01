"""R-47S. Capture with the native probe, compute from original planes, or replay decisions."""
import json
from pathlib import Path
import sys

import numpy as np

import capture
from shadow import LIMIT, Y, apply, codes, domain, fit, judge, require, volume
from shadow_chart import DARK, NOISE, chart, region


def candidate(src, kind, amount):
    before = src.tobytes()
    out = apply(src, kind, amount)
    require(apply(src, kind, 0).tobytes() == before and
            apply(src, kind, amount).tobytes() == out.tobytes() and
            src.tobytes() == before, "off or return")
    mask = domain(src)[2]
    require(out[~mask].tobytes() == src[~mask].tobytes(), "bypass")
    return out


def path(frames, branch, root):
    rows = {}
    for suffix in ("0", "20"):
        i = capture.ORDER.index(branch + suffix)
        d = capture.folder(root, i)
        raw = capture.plane(d, "target").astype(float)
        packed = capture.plane(d, "rgba").astype(float)
        error = float(abs(codes(raw)-packed).max())
        require(error <= 1, "encoding mismatch")
        if suffix == "0":
            src, zero = raw, packed
        row = volume(raw, packed, zero)
        rows[suffix] = dict(row, error=error, packed=frames[i]["hashes"]["rgba"])

    upper = codes(apply(src, "bound", .30))
    rows["upper"] = [float((upper[region(i)] @ Y).mean()) for i in DARK]
    for kind in ("A", "B"):
        amount = fit(src[region(0)], rows["20"]["mean"][0], kind)
        out = candidate(src, kind, amount)
        q = codes(out)
        require(np.all(q <= upper), "exceeded upper bound")
        row = volume(out, q, zero)
        rows[kind] = dict(row, **judge(rows["0"], rows["20"], row), parameter=amount,
                          packed=capture.sha(q.astype("<u2").tobytes()))
    return rows


def collect(root):
    data = json.loads((root/"capture.json").read_bytes())
    actual = [capture.inspect(capture.folder(root, i), i, chart)
              for i in range(len(capture.ORDER))]
    capture.verify(actual)
    require(actual == data["frames"], "readback changed")
    data["paths"] = {arm: path(actual, arm, root) for arm in "NP"}
    return data


def blend_bound(rows):
    """Necessary condition only, for one convex RGB16 mix with a final rounding."""
    target = rows["20"]
    alternatives = [rows[k] for k in ("0", "A", "B")]
    deficit = min(target["mean"][6] - r["mean"][6] for r in alternatives)
    # Unless every alternative is darker, the line gives no such restriction.
    weight = min(1., (LIMIT+.5)/deficit) if deficit > 0 else 1.
    gains = []
    for i in DARK:
        reference = target["phase"][str(i)][3]
        best = max(r["phase"][str(i)][3] - reference for r in alternatives)
        gains.append(1 + weight*max(0., best))
    return weight, gains


def replay(data):
    capture.verify(data["frames"])
    require(data["build"]["input"] == capture.sha(chart()[1].tobytes()), "input changed")
    for arm in "NP":
        rows = data["paths"][arm]
        base, old = rows["0"], rows["20"]
        for suffix in ("0", "20"):
            idx = capture.ORDER.index(arm + suffix)
            require(rows[suffix]["packed"] == data["frames"][idx]["hashes"]["rgba"]
                    and 0 <= rows[suffix]["error"] <= 1, "native basis")
        print(arm, "max attainable minus target",
              np.round(np.array(rows["upper"])-old["mean"][1:7], 2))
        weight, bounds = blend_bound(rows)
        print(arm, "max total non-20 weight", weight, "delta C bounds", np.round(bounds, 3))
        for kind in ("A", "B"):
            r = rows[kind]
            decision = judge(base, old, r)
            require(all(r[k] == v for k, v in decision.items()), "decision drift")
            require(all(r["mean"][i] <= rows["upper"][i-1]+1e-7 for i in DARK), "bound")
            print(arm+kind, r["parameter"], decision)
            for i in DARK:
                p = str(i)
                delta = r["mean"][i] - old["mean"][i]
                contrasts = [v["phase"][p][3] for v in (base, old, r)]
                print(i, round(delta, 2), "matched" if abs(delta) <= LIMIT else "miss",
                      np.round(contrasts, 2))
            for j, (noisy, clean) in enumerate(NOISE):
                print(noisy, clean, "noise vs +20",
                      np.round(np.array(r["noise"][j])-old["noise"][j], 2))


if __name__ == "__main__":
    mode = sys.argv[1]
    args = [Path(a).resolve() for a in sys.argv[2:]]
    if mode == "measure" and len(args) == 3:
        capture.measure(*args, shadow=True)
    elif mode == "collect" and len(args) == 2:
        result = collect(args[0])
        replay(result)
        with args[1].open("x", encoding="ascii", newline="\n") as f:
            json.dump(result, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    elif mode == "replay" and len(args) == 1:
        replay(json.loads(args[0].read_bytes()))
    else:
        raise SystemExit("measure BUILD NEW_DIR GATE | collect DIR NEW_FILE | replay FILE")
