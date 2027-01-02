"""R-47G. One synthetic screen. No device capture or prior readbacks."""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

import edge_color as edge
from guard_color import BORDER, RADIUS, TOP, apply, chroma, correct
from shadow import LIMIT, Y, channels, codes, endpoints, require

ARMS = {"E": (False, False), "A": (True, False), "B": (False, True), "AB": (True, True)}
NAMES = ("combo", "ramp2", "ramp3", "ramp5", "cross")


def phase_pair(n):
    k = n[..., None]
    q = [1800., 1600., 1300.] + k*[126, 45, 8]
    v = [22000., 21000., 18000.] + k*[20, 5, -2]
    return q, v


def inputs(name):
    if name == "combo":
        a = np.arange(2)[None, :]
        q, v = phase_pair(a)
        p = v[:, :1] + 2048*np.array([.7152, -.2126, 0]) + a[..., None]*[20.5, 6, -2.5]
    else:
        a = np.indices((3, 3)).sum(axis=0) if name == "cross" else np.arange(int(name[-1]))[None, :]
        q = [1800., 1600., 1300.] + a[..., None]*[48, 36, 12]
        v = [22000., 21000., 18000.] + a[..., None]*[20, 6, -3]
        p = v.copy()
    return p, q, v, np.ones(a.shape), np.ones(a.shape, bool)


def witness(p, v):
    """Feasibility certificate only. Uses the entire small pattern."""
    common = chroma(v).mean(axis=(0, 1))
    out = (p @ Y)[..., None]+common
    dif = np.concatenate([np.diff(out, axis=i).reshape(-1, 3) for i in (0, 1)])
    bound = float(abs(chroma(out)-chroma(v)).max())
    require(bound <= RADIUS and abs((out-p) @ Y).max() < 1e-7 and
            out.min() >= 1 and out.max() <= TOP and dif.min() > 1, "infeasible witness")
    return dict(shift=bound, minimum=float(dif.min()), rgb=out.tolist())


def pattern(name):
    args = inputs(name)
    row = {"witness": witness(args[0], args[2])}
    for arm, switches in ARMS.items():
        out, stats = correct(*args, *switches)
        row[arm] = dict(rgb=out.tolist(), stats=stats)
    return row


def chart():
    """A known vertical step crossed by a one-row modulation."""
    y, x = np.indices((73, 97))
    q, v = phase_pair(y % 2)
    q[x >= 48] += 9000
    v[x >= 48] += 16000
    v[x == 47, 0] += 13000
    q[:3] = v[:3] = 48000

    def linear(u):
        z = u/65535
        return np.where(z <= .04045, z/12.92, ((z+.055)/1.055)**2.4)
    return linear(q), linear(v)


def profile(x):
    data = channels(x)[31:43]
    bands = [data[:, 47-np.arange(32)], data[:, 48+np.arange(32)]]
    far = np.stack([band[:, 20:].mean(axis=1) for band in bands])
    return np.stack([b[:, :12] for b in bands]), far[:, :, None, :]


def spill(q, v, x, old):
    z, raised, trial, fixed = [profile(t) for t in (q, v, x, old)]
    a, b = z[0]-z[1], raised[0]-raised[1]
    low, high = np.minimum(0, np.minimum(a, b)), np.maximum(0, np.maximum(a, b))

    def measure(far):
        diff = trial[0]-far
        err = abs(diff-np.clip(diff, low, high))
        return dict(peaks=err.max(axis=(1, 2, 3)).tolist(),
                    pixels=int((err.max(axis=3) > LIMIT).sum()))

    return dict(current=measure(trial[1]), fixed=measure(fixed[1]),
                far_shift=float(abs(trial[1]-fixed[1]).max()))


def blocks(src, raised, ref, margin):
    out = np.empty_like(src)
    reads = 0
    for y in range(0, len(src), 29):
        for x in range(0, src.shape[1], 31):
            i, j = max(y-margin, 0), max(x-margin, 0)
            cut = np.s_[i:y+29+margin, j:x+31+margin]
            tile, _ = apply(src[cut].copy(), raised[cut].copy(), "detail")
            reads += tile.shape[0]*tile.shape[1]
            out[y:y+29, x:x+31] = tile[y-i:y-i+29, x-j:x-j+31]
    diff = abs(codes(out)-ref)
    return dict(changed=int(np.count_nonzero(diff)), maximum=int(diff.max()), reads=reads)


def packed_hash(q):
    return hashlib.sha256(q.astype("<u2").tobytes()).hexdigest()


def frame(mode):
    src, raised = chart()
    before = src.tobytes(), raised.tobytes()
    q, v = codes(src), codes(raised)
    _, parent, _ = edge.apply(src, edge.prepare(src, raised), mode)
    baseline = codes(parent)
    rows = {}
    for arm, switches in ARMS.items():
        image, stats = apply(src, raised, mode, *switches)
        x = codes(image)
        require(arm != "E" or parent.tobytes() == image.tobytes(), "parent changed")
        require(image[:3].tobytes() == src[:3].tobytes(), "bypass")
        cont = edge.continuous(image)-edge.continuous(parent)
        row = dict(sha=packed_hash(x), stats=stats, edge=spill(q, v, x, baseline),
                   endpoints=endpoints(q, x), dy=float(abs(cont @ Y).max()),
                   packed_dy=float(abs((x-baseline) @ Y).max()))
        # Six matched phase pairs along each of 97 columns, including both edge sides.
        signed = channels(x[31:43:2]-x[32:43:2])
        row.update(phase_min=signed.min(axis=(0, 1)).tolist(),
                   phase_bad=int((signed.min(axis=2) <= 0).sum()))
        rows[arm] = row
    if mode == "detail":
        rows["blocks"] = {str(b): blocks(src, raised, x, b) for b in (0, BORDER)}
    require(apply(src, raised, "off")[0].tobytes() == before[0], "off")
    require(apply(src, raised, mode)[0].tobytes() == image.tobytes(), "return")
    require(before == (src.tobytes(), raised.tobytes()), "input changed")
    return rows


def reasons(data):
    failures = []
    for kind in ("patterns", "frames"):
        for name, row in data[kind].items():
            a, r = row["A"]["stats"], row["AB"]["stats"]
            if a["anchor_error"] > 1e-7 or r["anchor_error"] > RADIUS+1e-7:
                failures.append(name+":anchor")
            if r["unavailable"] or r["outside"]:
                failures.append(name+":range")
            if not r["weak"] or r["failed"] or r["reversed_or_zero"]:
                failures.append(name+":weak")
            if r["dy"] > .01 or r["packed_dy"] > 1.01 or r["movement"] > RADIUS+1e-7:
                failures.append(name+":drift")
            if kind == "frames":
                img = row["AB"]
                if img["phase_bad"]:
                    failures.append(name+":phase")
                if img["edge"]["current"]["pixels"] or img["edge"]["fixed"]["pixels"]:
                    failures.append(name+":halo")
                if img["edge"]["far_shift"] > LIMIT or any(img["endpoints"]):
                    failures.append(name+":guard")
                if img["dy"] > .01 or img["packed_dy"] > 1.01:
                    failures.append(name+":encoding")
    return failures


def collect():
    data = dict(patterns={n: pattern(n) for n in NAMES},
                frames={mode: frame(mode) for mode in ("base", "detail")})
    data["rejected"] = reasons(data)
    return data


def replay(data):
    require(set(data["patterns"]) == set(NAMES) and
            set(data["frames"]) == {"base", "detail"}, "coverage")
    for name in NAMES:
        require(data["patterns"][name] == pattern(name), "drift "+name)
    combo = data["patterns"]["combo"]
    require(combo["A"]["stats"]["failed"] and combo["B"]["stats"]["anchor_error"] > RADIUS,
            "controls ineffective")
    for mode, frame_data in data["frames"].items():
        for arm in ARMS:
            stats = frame_data[arm]["stats"]
            require(stats["lost"] and stats["weak"], "inactive "+mode)
    tiles = data["frames"]["detail"]["blocks"]
    require(tiles["0"]["changed"] > 0 and tiles[str(BORDER)]["changed"] == 0, "tile support")
    require(data["rejected"] == reasons(data), "decision drift")
    print("rejected", data["rejected"])


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("measure", "verify"):
        raise SystemExit("measure NEW_FILE | verify SCREEN")
    path = Path(sys.argv[2])
    observed = collect()
    replay(observed)
    if sys.argv[1] == "measure":
        with path.open("x", encoding="ascii", newline="\n") as out:
            json.dump(observed, out, allow_nan=False, separators=(",", ":"))
            out.write("\n")
    else:
        require(json.loads(path.read_bytes()) == observed, "screen differs")
        print("matched complete screen")
