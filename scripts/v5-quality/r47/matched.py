"""Local linear gain counterfactual at the last RGB plane, never an edit recipe."""
import json
from pathlib import Path
import sys

import numpy as np
from capture import ORDER, folder, plane, require, sha, verify
from pattern import PADS, phase, region

Y = np.array([.2126,.7152,.0722])
REFERENCE = "0048e9477e00a811bedf263df0cb91f95debe246dd34a98b6c6be283684e203f"


def codes(v):
    require(np.isfinite(v).all() and v.min() > 0 and v.max() < 1, "out of range")
    return np.rint(65535*np.where(v <= .0031308, 12.92*v, 1.055*v**(1/2.4)-.055))


def match(src, target):
    lo, hi = 0., 1/src.max()
    for _ in range(48):
        mid = (lo+hi)/2
        if (codes(src*mid) @ Y).mean() < target:
            lo = mid
        else:
            hi = mid
    gain = min((lo,hi), key=lambda k: abs((codes(k*src) @ Y).mean()-target))
    out = codes(gain*src)
    require(abs((out @ Y).mean()-target) <= 1 and out.min() > 0 and out.max() < 65535,
            "brightness or clipping")
    return gain, out


def describe(q, linear, mask):
    c = q[mask>0].mean(0)-q[mask<0].mean(0)
    m = linear.mean((0,1))
    return dict(mean=float((q @ Y).mean()), contrast=float(c @ Y), rgb=c.tolist(),
                ratios=(m[[0,2]]/m[1]).tolist())


def compare(pairs, i):
    errors = []
    for src,q in pairs:
        errors.append(float(np.max(abs(codes(src)-q))))
        require(errors[-1] <= 1 and q.min() > 0 and q.max() < 65535, "original encoding")
    (zero,a),(shadow,b) = pairs
    mask = phase(i)[16:64,16:64]
    gain, q = match(zero, (b @ Y).mean())
    return dict(gain=float(gain), errors=errors, zero=describe(a,zero,mask),
                matched=describe(q,zero*gain,mask), shadow=describe(b,shadow,mask))


def collect(root):
    ref = Path(__file__).with_name("evidence.json").read_bytes()
    require(sha(ref) == REFERENCE, "R47 reference")
    frames = json.loads(ref)["frames"]
    verify(frames)
    results = {}
    for branch in "NP":
        pairs = []
        for suffix in ("0","20"):
            j = ORDER.index(branch+suffix)
            d = folder(root,j)
            arrays = []
            for k in ("target","rgba"):
                require(sha((d/k).read_bytes()) == frames[j]["hashes"][k], k)
                arrays.append(plane(d,k).astype(float))
            pairs.append(arrays)
        for i in (5,6,7,8):
            results[branch+PADS[i][0]] = compare([[a[region(i)] for a in pair] for pair in pairs],i)
    return results


if __name__ == "__main__":
    data = collect(Path(sys.argv[1]))
    with Path(sys.argv[2]).open("x",encoding="ascii",newline="\n") as f:
        json.dump(data,f,allow_nan=False,indent=2)
        f.write("\n")
    for name,r in data.items():
        a,b = r["matched"],r["shadow"]
        print(name,*(round(x,3) for x in (r["gain"],a["mean"]-b["mean"],a["contrast"],
                                         b["contrast"],b["contrast"]-a["contrast"])),
              [k for k,x,y in zip("RGB",a["rgb"],b["rgb"]) if x*y<0],
              np.round(np.array(b["ratios"])/a["ratios"]-1,4))
