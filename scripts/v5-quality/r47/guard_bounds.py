"""Post-decision necessary conditions. No change to the R-47G outputs."""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

from edge_color import continuous
from guard_color import RADIUS, TOP, apply
from guard_trial import ARMS, chart, packed_hash, profile
from separate import separate
from shadow import LIMIT, Y, channels, codes, require

PIN = "fdc92fa1d29a111c85548d2560ec491ad98c1f8ccd1e9e7b23a08654501d4cce"
TOL = 1e-7


def feasible(y, lo, hi, radius=None, center=None):
    """Liberal outer bound, plus a constructive inner test on the same box.

    lo and hi are inclusive bounds on rounded RGBY. Rounding of every RGB
    component can change the weighted sum by at most half a code.
    """
    bottom = np.ceil(lo[..., :3]-TOL)
    top = np.floor(hi[..., :3]+TOL)
    a, b = np.ones_like(bottom), np.full_like(top, TOP)
    if radius is not None:
        a, b = np.maximum(a, center-radius), np.minimum(b, center+radius)
    left, right = np.maximum(a, bottom-.5), np.minimum(b, top+.5)
    ymin = np.maximum(left @ Y, lo[..., 3]-.5)
    ymax = np.minimum(right @ Y, hi[..., 3]+.5)
    impossible = ((left > right+TOL).any(axis=-1) |
                  (y+.01 < ymin-TOL) | (y-.01 > ymax+TOL))

    # Exhibit a point using a tighter box, then verify all four rounded values.
    left, right = np.maximum(a, bottom), np.minimum(b, top)
    span = right-left
    weight = np.divide(y-left @ Y, span @ Y, out=np.zeros_like(y), where=span @ Y > 0)
    mix = left + np.clip(weight, 0, 1)[..., None]*span
    packed = channels(np.rint(mix))
    valid = ((left <= right).all(axis=-1) & (abs(mix @ Y-y) <= TOL) &
             ((packed >= lo-TOL) & (packed <= hi+TOL)).all(axis=-1))
    require(not np.any(valid & impossible), "contradiction")
    return impossible, valid


def count(mask):
    return int(np.count_nonzero(mask))


def edge_bounds(q, v, outputs):
    zero, lift = [profile(t) for t in (q, v)]
    a, b = zero[0]-zero[1], lift[0]-lift[1]
    far = profile(np.rint(outputs["E"]))[1]
    low = far + np.minimum(0, np.minimum(a, b))
    high = far + np.maximum(0, np.maximum(a, b))
    y = profile(outputs["E"])[0][..., 3]
    center = profile(outputs["A"])[0][..., :3]
    x = profile(np.rint(outputs["AB"]))[0]
    excess = x - np.clip(x, low, high)
    failed = (abs(excess) > LIMIT).any(axis=-1)
    result = dict(pixels=count(failed), channels=abs(excess).max(axis=(0, 1, 2)).tolist())
    require(np.array_equal(np.argwhere(failed), [[0, i, 0] for i in range(12)]),
            "unaccounted edge")
    # Exact same-side reference. Include the original 257-code protection once.
    for label, radius in (("free", None), ("bounded", RADIUS)):
        impossible, valid = feasible(y, low-LIMIT, high+LIMIT, radius, center)
        result[label] = dict(impossible=count(impossible & failed),
                             witnesses=count(valid & failed),
                             unresolved=count(failed & ~valid & ~impossible))
    # Direct one-channel lower bound, unaffected by a choice of solver.
    distance = abs(center - np.clip(center, low[..., :3], high[..., :3])).max(axis=-1)
    result["least_radius"] = float((distance[failed]-LIMIT-.5).min())
    result["rows"] = [dict(y=i+31, target=float(y[0, i, 0]),
                           anchor=center[0, i, 0].tolist(), far=far[0, i, 0].tolist(),
                           excess=excess[0, i, 0].tolist()) for i in (0, 1)]
    return result


def pair_bounds(q, outputs, stats):
    # The x step is either zero or 9000, so only vertical links can qualify.
    require(not (((abs(np.diff(q, axis=1)) >= 1) &
                  (abs(np.diff(q, axis=1)) <= LIMIT)).all(axis=-1)).any(), "horizontal")
    sign = np.sign(np.diff(q, axis=0)[..., :1])

    def diff(z):
        return np.diff(z, axis=0)*sign

    source = diff(q)
    d = diff(outputs["E"]) @ Y
    raw = ((source >= 1) & (source <= LIMIT)).all(axis=-1)
    use = raw & (d >= 2-1e-9) & (d <= LIMIT+1e-9)
    before = diff(outputs["A"]).min(axis=-1)
    after = diff(outputs["AB"]).min(axis=-1)
    packed = diff(np.rint(outputs["AB"])).min(axis=-1)
    failed = use & ((after <= 1) | (packed <= 0))
    impossible = use & (before + 2*RADIUS <= 1-TOL)
    require(count(use) == stats["weak"] and count(use & (after <= 1)) == stats["failed"]
            and count(use & (packed <= 0)) == stats["reversed_or_zero"]
            and not (impossible & ~failed).any(), "weak mask")
    rows = []
    for i, j in np.argwhere(failed):
        rows.append(dict(x=int(j), y=int(i), d=float(d[i, j]),
                         seed=float(before[i, j]), final=float(after[i, j]),
                         packed=int(packed[i, j]), impossible=bool(impossible[i, j])))
    return dict(rows=rows, impossible=count(impossible), reversed=count(use & (packed < 0)),
                ties=count(use & (packed == 0)), excluded=count(raw & ~use))


def excluded(q, outputs, fields):
    """Account for source-coherent links outside the declared weak guard."""
    _, mask, y20, flux = fields
    sign = np.sign(np.diff(q, axis=0)[..., 0])

    def directed(a):
        return np.diff(a, axis=0)*sign

    native = np.diff(q, axis=0)*sign[..., None]
    live = ((native >= 1) & (native <= LIMIT)).all(axis=-1)
    dy = directed(outputs["E"] @ Y)
    out = directed(outputs["AB"] @ Y)
    skip = live & ((dy < 2-1e-9) | (dy > LIMIT+1e-9))
    require(count(skip) and (mask[:-1][skip] == 1).all()
            and (mask[1:][skip] == 1).all(), "mask")
    a, b = directed(y20), directed(flux)
    e = float(max(abs((d-a-b)[skip]).max() for d in (dy, out)))
    require(e <= .01, "unexplained brightness")
    i, j = np.unravel_index(np.where(skip, dy, np.inf).argmin(), dy.shape)
    packed = directed(np.rint(outputs["AB"]) @ Y)
    rgb = np.diff(np.rint(outputs["AB"]), axis=0)*sign[..., None]
    return dict(total=count(skip), negative=count(skip & (dy < 0)),
                negative_after=count(skip & (out < 0)), packed_y=count(skip & (packed < 0)),
                packed_rgb_any=count(skip & (rgb.min(axis=2) < 0)),
                bounds=[float(dy[skip].min()), float(dy[skip].max())],
                error=e, worst=dict(y=int(i), x=int(j), raised=float(a[i, j]),
                                    texture=float(b[i, j]), total=float(dy[i, j])))


def ramp(data):
    # Four blue deficits 2 - (-3). Endpoint nodes have one neighbor, interiors two.
    deficits = np.full(4, 5.)
    history = [deficits.tolist()]
    for _ in range(4):
        require(deficits.min() > 0, "inactive pair")
        flow = np.r_[0, deficits]-np.r_[deficits, 0]
        deficits = deficits-np.diff(flow/[2, 4, 4, 4, 2])
        history.append(deficits.tolist())
    values = np.asarray(data["patterns"]["ramp5"]["AB"]["rgb"])[0, :, 2]
    require(abs(np.diff(values)-(2-deficits)).max() < TOL, "recurrence")
    return history


def analyze(file):
    raw = file.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == PIN, "parent")
    data = json.loads(raw)
    results = dict(deficits=ramp(data))
    src, raised = chart()
    q, v = codes(src), codes(raised)
    for mode in ("base", "detail"):
        outputs = {}
        rows = data["frames"][mode]
        for arm in ("E", "A", "AB"):
            img, _ = apply(src, raised, mode, *ARMS[arm])
            require(packed_hash(codes(img)) == rows[arm]["sha"], "image changed")
            outputs[arm] = continuous(img)
        results[mode] = dict(pairs=pair_bounds(q, outputs, rows["AB"]["stats"]),
                             edges=edge_bounds(q, v, outputs))
    results["excluded"] = excluded(q, outputs, separate(src, raised))
    require(results["excluded"]["total"] == results["detail"]["pairs"]["excluded"], "counts")
    return results


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("SCREEN NEW_BOUNDS")
    report = analyze(Path(sys.argv[1]))
    with Path(sys.argv[2]).open("x", encoding="ascii", newline="\n") as out:
        json.dump(report, out, allow_nan=False, separators=(",", ":"))
        out.write("\n")
    for mode in ("base", "detail"):
        print(mode, "incompatible pairs", report[mode]["pairs"]["impossible"],
              "edge", report[mode]["edges"]["bounded"])
