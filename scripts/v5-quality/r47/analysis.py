"""Rebuild region measurements from the synthetic planes, or replay the published summary."""
import json
from pathlib import Path
import sys

import numpy as np

from pattern import PADS, H, W, BLACK, WHITE, chart, phase, region
from capture import ARMS, ORDER, RAW, FILM, OUT, folder, inspect, plane, sha, verify, require

Y = np.array([2126,7152,722])


def describe(frame, i, upper=1):
    """Keep raw channel means and contrasts. Do not assign a display luma to densities."""
    crop = frame[region(i)]
    masks = [phase(i, orth)[16:64,16:64] for orth in (False,True)]
    if crop.ndim == 2:
        # RGGB reduced only for reporting; do not merge the two greens.
        crop = np.stack([crop[y::2,x::2] for y in range(2) for x in range(2)], axis=2)
        masks = [m[::2,::2] for m in masks]
    q = crop.astype(np.float64)
    require(np.isfinite(q).all(), "invalid plane")
    c, cross = [q[m>0].mean(0) - q[m<0].mean(0) for m in masks]
    dx, dy = [np.abs(np.diff(q,axis=k)).mean((0,1)) for k in (1,0)]
    bits = np.ascontiguousarray(crop).view(np.uint8).reshape(*crop.shape[:2],-1)
    flat = bool(np.all(bits == bits[0,0]))
    return dict(mean=q.mean((0,1)).tolist(), c=c.tolist(), cross=cross.tolist(),
                dx=dx.tolist(), dy=dy.tolist(), flat=flat,
                low=(q<=0).sum((0,1)).tolist(), high=(q>=upper).sum((0,1)).tolist())


def contrast(v):
    return float(np.dot(v,Y)/10000)


def decision(a, b, i):
    c0, c1 = [contrast(row["c"]) for row in (a,b)]
    d = c1-c0
    flags = []
    if d < -257:
        flags.append("loss")
    if c0 > 0 > c1:
        flags.append("reverse")
    if PADS[i][0] in ("flat","floor","white") and not (a["flat"] and b["flat"]):
        flags.append("false-detail")
    if any(b.get("new_low", [])) or any(b.get("new_high", [])) or any(
            x < y for k in ("low","high") for x,y in zip(a[k],b[k],strict=True)):
        flags.append("new-endpoint")
    x0, x1 = [abs(contrast(row["cross"])) for row in (a,b)]
    if x1 > 257 and (x0 <= 257 or x1 > abs(c1)):
        flags.append("cross")
    if PADS[i][0] in ("warmX","warmY","light"):
        def order(row, left, right):
            return row["mean"][left] - row["mean"][right]
        if any(order(a,j,k)*order(b,j,k) < 0 for j,k in ((0,1),(1,2),(0,2))):
            flags.append("hue-order")
    return c0, c1, d, flags


def diagnostics(a, b, i):
    # Supplemental observations, separate from the predeclared Y' threshold.
    flips = {}
    for k in OUT:
        for channel, x, y in zip("RGB",a[k][i]["c"],b[k][i]["c"],strict=True):
            if x*y < 0:
                flips.setdefault(channel,k)
    return dict(first_channel_reversal=flips,
                first_flat_from_base=next((k for k in OUT if b[k][i]["flat"]),None))


def review(data):
    verify(data["frames"])
    for i,(name,*_) in enumerate(PADS):
        result = [name]
        for branch in ("N","P"):
            a,b = [data["stats"][branch+x] for x in ("0","20")]
            pair = [a["rgba"][i], b["rgba"][i]]
            c0,c1,d,flags = decision(*pair,i)
            label = "gain" if d > 257 and c1 > 257 else "weak"
            result.append(dict(before=c0,after=c1,delta=d,
                               mean_change=contrast(pair[1]["mean"])-contrast(pair[0]["mean"]),
                               status=flags or [label], **diagnostics(a,b,i)))
        print(json.dumps(result,allow_nan=False))


def endpoints(before, after):
    return dict(new_low=((before > 0) & (after == 0)).sum((0,1)).tolist(),
                new_high=((before < 65535) & (after == 65535)).sum((0,1)).tolist())


def collect(root):
    data = json.loads((root/"capture.json").read_bytes())
    rows = data["frames"]
    verify(rows)
    require(rows == [inspect(folder(root,i),i) for i in range(14)], "archive drift")
    require(data["build"]["input"] == sha(chart()[1].tobytes()), "input")
    def summarize(a, upper=1):
        return [describe(a,i,upper) for i in range(len(PADS))]
    ideal, codes = chart()
    data["ideal"] = summarize(ideal)
    data["sensor"] = summarize((codes.astype(float)-BLACK)/(WHITE-BLACK))
    data["stats"] = {}
    for arm in ARMS:
        d = folder(root, ORDER.index(arm))
        stages = RAW + (FILM if arm.startswith("P") else []) + OUT
        data["stats"][arm] = {k:summarize(plane(d,k),65535 if k == "rgba" else 1) for k in stages}
    for stem in ("N","P"):
        a,b = [plane(folder(root, ORDER.index(stem+x)), "rgba") for x in ("0","20")]
        for i,row in enumerate(data["stats"][stem+"20"]["rgba"]):
            row.update(endpoints(a[region(i)],b[region(i)]))
    with (root/"evidence.json").open("x",encoding="ascii",newline="\n") as f:
        json.dump(data,f,allow_nan=False,separators=(",",":"))
        f.write("\n")
    return data


if __name__ == "__main__":
    path = Path(sys.argv[1])
    review(collect(path) if path.is_dir() else json.loads(path.read_bytes()))
