"""Adversarial control: common random Fourier phase, same RGB cross spectra."""
import json
from pathlib import Path
import sys

import numpy as np
from analysis import spatial, stats, Y
from capture import folder, plane, require, sha, verify, SEEDS


def surrogate(v, seed):
    # The phase of real noise is Hermitian. Sharing it across RGB preserves
    # the complex cross spectrum at every frequency, including the DC term.
    fft = lambda a: np.fft.fft2(a,axes=(0,1))
    rng = np.random.Generator(np.random.PCG64(seed))
    n = fft(rng.standard_normal(v.shape[:2]))
    phase = n/abs(n)
    phase[0,0] = 1
    t = np.fft.ifft2(fft(v)*phase[:,:,None],axes=(0,1))
    require(abs(t.imag).max() < 1e-12, "not real")
    return t.real


def check(v, seed):
    u = surrogate(v,seed)
    def spectrum(a):
        f = np.fft.fft2(a,axes=(0,1))
        return f[:,:,:,None]*f[:,:,None,:].conj()
    require(np.allclose(spectrum(v),spectrum(u),rtol=1e-10,atol=1e-10), "cross spectrum")
    a,b = stats(v),stats(u)
    for k in ("mean","variance","corr"):
        require(np.allclose(a[k],b[k],rtol=0,atol=1e-10), k)
    x,y = v @ Y,u @ Y
    corr = np.corrcoef(x.ravel(),y.ravel())[0,1]
    require(abs(corr) < .1, "insufficient change")
    gaps = spatial(np.dstack((v,x)))-spatial(np.dstack((u,y)))
    return dict(correlation=corr,delta=gaps.tolist(),skew_delta=(a["skew"]-b["skew"]).tolist())


def assess(root):
    src = (root/"evidence.json").read_bytes()
    data = json.loads(src)
    verify(data["frames"])
    def read(i):
        p = folder(root,i)
        require(sha((p/"linear").read_bytes()) == data["frames"][i]["hashes"]["linear"], "frame")
        return plane(p,"linear").astype(float)
    off = read(0)
    rows = []
    for i,seed in enumerate(SEEDS):
        delta = read(i+1)-off
        for j,x in enumerate((425,1300,2175)):
            rows.append(dict(seed=seed,exposure=j,
                             **check(delta[32:224,x-96:x+96],48100+10*i+j)))
    return dict(source=sha(src),rows=rows)


def review(data):
    rows = data["rows"]
    require([(v["seed"],v["exposure"]) for v in rows] ==
            [(s,j) for s in SEEDS for j in range(3)], "coverage")
    gaps = np.array([r["delta"] for r in rows])
    require(gaps.shape == (9,4,3) and np.isfinite(gaps).all(), "metric shape")
    print("separated by original rule",int((gaps >= [.02,.05,.05]).all(2).sum()),"/ 36")
    print("max |delta|",abs(gaps).max((0,1)), "max |Y correlation|",
          max(abs(r["correlation"]) for r in rows))
    print("max |skew difference|",abs(np.array([r["skew_delta"] for r in rows])).max(0))


if __name__ == "__main__":
    p = Path(sys.argv[1])
    if p.is_dir():
        data = assess(p)
        with (p/"phase.json").open("x",encoding="ascii",newline="\n") as f:
            json.dump(data,f,allow_nan=False,indent=2)
            f.write("\n")
    else:
        data = json.loads(p.read_bytes())
        require(sha(p.with_name("evidence.json").read_bytes()) == data["source"], "different run")
    review(data)
