"""Post-observation necessary condition. No proposed replacement or fitted threshold."""
import numpy as np

from base_trial import EDGES, inputs, profiles
from separate import render, separate
from shadow import LIMIT, Y, channels, codes, encode, require
import capture


def inverse(v):
    x = np.clip(v / 65535, 0., 1.)
    return np.where(x <= .04045, x/12.92, ((x+.055)/1.055)**2.4)


def feasibility(linear, lo, hi):
    """Conservative rejection along a linear RGB ray. Return separate code witnesses."""
    color = np.clip(linear, 0, 1)
    v = color/max(float(color.max()), 1e-100)
    lower, upper = np.ceil(lo[:3]), np.floor(hi[:3])
    y0, y1 = lo[3], hi[3]
    require(np.all((0 <= lower) & (lower <= upper) & (upper <= 65535)), "empty RGB")
    positive = v > 0
    left = (inverse(lower-.5)[positive]/v[positive]).max(initial=0.)
    right = (inverse(upper+.5)[positive]/v[positive]).min(initial=1.)
    if (lower[~positive] > 0).any() or left > right + 1e-8:
        reason = "rgb"
    else:
        # Enlarge the scale interval before bounding weighted code values.
        # Extra 0.01 code covers the tiny downward step at the sRGB join.
        a = 65535*(encode(max(0., left-1e-8)*v) @ Y) - .51
        b = 65535*(encode(min(1., right+1e-8)*v) @ Y) + .51
        reason = "y" if max(a, y0) > min(b, y1) + 1e-6 else "open"
    near, far = lower @ Y, upper @ Y
    start, stop = max(y0, near), min(y1, far)
    witness = None
    if start <= stop:
        t = ((start+stop)/2-near)/(far-near) if far > near else 0.
        rgb = np.rint(lower + t*(upper-lower))
        if ((lower <= rgb) & (rgb <= upper)).all() and y0 <= rgb @ Y <= y1:
            witness = rgb.astype(int).tolist()
    return reason, witness


def diagnose(src, packed, zero, raised, edge, peak):
    j = EDGES[edge]
    p = src[np.r_[79:67:-1, 80:92].reshape(2, 12), j:j+48]
    q = channels(packed[:, j:j+48])
    far = np.stack([q[48:60].mean(0), q[100:112].mean(0)])[:, None, :, :]
    current = np.stack([q[79:67:-1], q[80:92]])
    low = far + np.minimum(0, np.minimum(zero, raised)) - LIMIT
    high = far + np.maximum(0, np.maximum(zero, raised)) + LIMIT
    failed = ((current < low) | (current > high)).any(axis=-1)
    low[..., :3] = np.maximum(0, low[..., :3])
    high[..., :3] = np.minimum(65535, high[..., :3])
    low[..., 3] = np.maximum(current[..., 3]-LIMIT, low[..., 3])
    high[..., 3] = np.minimum(current[..., 3]+LIMIT, high[..., 3])
    counts = dict(rgb=0, y=0, open=0, alternate=0, failed=int(failed.sum()))
    evidence = None
    for index in zip(*np.nonzero(failed)):
        reason, witness = feasibility(p[index], low[index], high[index])
        counts[reason] += 1
        counts["alternate"] += int(witness is not None and reason != "open")
        side, d, x = map(int, index)
        if (x+j, 80+d if side else 79-d) == (peak["x"], peak["y"]):
            evidence = dict(reason=reason, original=current[index].tolist(),
                            lo=low[index].tolist(), hi=high[index].tolist(), alternate=witness)
    require((evidence is not None) == (peak["count"] > 0), "missing peak")
    return dict(**counts, peak=evidence)


def collect(root, summary):
    result = {}
    for arm in "NP":
        (s, zero), (t, old) = inputs(root, arm)
        fields = separate(s, t)
        a, b = profiles(zero)[1], profiles(old)[1]
        for mode in ("base", "detail"):
            row = summary["paths"][arm][mode]
            img, _ = render(s, fields, mode)
            q = codes(img)
            require(capture.sha(q.astype("<u2").tobytes()) == row["packed"], "parent")
            result[arm+mode] = [diagnose(img, q, a[i], b[i], i, peak)
                                for i, peak in enumerate(row["witness"])]
    return result


def replay(result):
    require(set(result) == {a+k for a in "NP" for k in ("base", "detail")}, "modes")
    for label, items in result.items():
        require(len(items) == 2, "edges")
        for item in items:
            n = item["rgb"] + item["y"]
            require(0 <= item["alternate"] <= n <= item["failed"] <= 1152 and
                    item["failed"] == n + item["open"], "bounds")
            peak = item["peak"]
            if peak is not None and peak["alternate"] is not None:
                q = channels(np.array(peak["alternate"]))
                require(np.all((q >= peak["lo"]) & (q <= peak["hi"])), "witness")
            print(label, item["failed"], "infeasible", n, "code witnesses", item["alternate"])


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    args = [Path(a).resolve() for a in sys.argv[1:]]
    if len(args) == 1:
        replay(json.loads(args[0].read_bytes()))
    elif len(args) == 3:
        result = collect(args[0], json.loads(args[1].read_bytes()))
        replay(result)
        with args[2].open("x", encoding="ascii", newline="\n") as f:
            json.dump(result, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    else:
        raise SystemExit("FILE | DIR SUMMARY NEW_FILE")
