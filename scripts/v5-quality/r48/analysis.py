"""R-48: distinguish spatial structure from a joint RGB histogram."""
import json
from pathlib import Path
import sys

import numpy as np
from capture import H, W, PLANES, ORDER, SEEDS, chart, folder, inspect, plane, require, sha, verify

Y = np.array([.2126,.7152,.0722])
BANDS = ((0,4),(4,16),(16,64),(64,128),(128,512),(512,1024))
CELLS = ("00","10","01","11")
AXES = ("H0","H1","V0","V1","interaction")


def stats(v):
    a = v.reshape(-1,3)
    sigma = a.std(0)
    require((sigma > 0).all(), "zero variance")
    z = (a-a.mean(0))/sigma
    return dict(mean=a.mean(0),variance=sigma**2,skew=(z**3).mean(0),
                corr=np.corrcoef(a.T)[np.triu_indices(3,1)])


def spatial(v):
    h,w = v.shape[:2]
    power = abs(np.fft.fft2(v,axes=(0,1)))**2
    power[0,0] = 0
    radius = np.hypot(np.fft.fftfreq(h)[:,None],np.fft.fftfreq(w)[None,:])
    total = power.sum((0,1))
    require((total > 0).all(), "no power")
    def rho(a,b):
        x = a.reshape(-1,a.shape[-1])
        y = b.reshape(-1,b.shape[-1])
        return (((x-x.mean(0))*(y-y.mean(0))).mean(0)/x.std(0)/y.std(0))
    result = np.stack((power[radius<=.20].sum(0)/total,
                       rho(v[:,:-1],v[:,1:]),rho(v[:-1],v[1:])),axis=1)
    require(np.isfinite(result).all(), "spectrum")
    return result


def texture(delta, key, seed):
    original = stats(delta)
    rng = np.random.Generator(np.random.PCG64(seed))
    null = rng.permutation(delta.reshape(-1,3),axis=0).reshape(delta.shape)
    for k,b in stats(null).items():
        require(np.allclose(original[k],b,rtol=0,atol=1e-10), "joint histogram")
    def measure(v):
        if key == "linear":
            v = np.dstack([v,v @ Y])
        return spatial(v)
    real, shuffled = measure(delta), measure(null)
    return dict(moments=original, observed=real, shuffled=shuffled,
                passed=((real-shuffled) >= [.02,.05,.05]).all(axis=1))


def flat(read, key):
    off = read("F0",key)
    fields = {}
    for i,seed in enumerate(SEEDS):
        on = read("F"+str(i+1),key)
        rows = []
        for j,x in enumerate((425,1300,2175)):
            roi = np.s_[32:224,x-96:x+96]
            a,b = off[roi],on[roi]
            if key == "linear":
                require(min(a.min(),b.min()) > 0 and max(a.max(),b.max()) < 1, "range")
            rows.append(dict(off_mean=a.mean((0,1)),off_span=np.ptp(a,axis=(0,1)),
                             **texture(b-a,key,48000+10*i+j)))
        fields[str(seed)] = rows
    return fields


def differences(cells):
    a,b,c,d = (cells[t] for t in CELLS)
    return dict(zip(AXES,(b-a,d-c,c-a,d-b,d-b-c+a)))


def edge_profile(frame):
    # 192 rows cover all eight phases equally. Distance is normal to the edge.
    y = np.arange(-96,96)[:,None]
    x = np.arange(-W//2,W//2)[None,:]
    idx = 8*x-y
    m = np.abs(idx) < 1088*8
    a = frame[32:-32][m]
    bins = idx[m]+1088*8-1
    n = np.bincount(bins)
    require(np.all(n == 24), "phase support")
    rgb = np.stack([np.bincount(bins,weights=v)/n for v in a.T],axis=1)
    return (np.arange(len(n))-1088*8+1)/np.sqrt(65), rgb


def mtf(x, esf):
    # Finite-window edge transfer proxy. No sensor correction or extrapolation.
    cut = abs(x) <= 64
    lsf = np.diff(esf[cut])
    lsf *= np.hanning(len(lsf))
    require(abs(lsf.sum()) > 1e-6, "zero contrast")
    f = np.array([.1,.2,.3])
    return abs(np.exp(-2j*np.pi*f[:,None]*x[cut][None,1:]) @ lsf/lsf.sum())


def profile_delta(cells,dist,bands):
    out = {}
    for k,delta in differences(cells).items():
        i = int(abs(delta @ Y).argmax())
        out[k] = dict(worst_distance=dist[i],worst_rgb=delta[i],
                      bins=[delta[(dist>=a)&(dist<b)].mean(0) for a,b in bands])
    return out


def distinguish(effects):
    gaps = np.array([np.abs(effects["H"+s])-np.abs(effects["V"+s]) for s in "01"])
    separate = bool(np.all(gaps[:,0] > .0001) and np.all(gaps[:,3] < -.0001) or
                    np.all(gaps[:,0] < -.0001) and np.all(gaps[:,3] > .0001))
    return gaps, separate


def edge(cells):
    raw,normalized,levels = {},{},{}
    for key,v in cells.items():
        x, rgb = edge_profile(v)
        y = rgb @ Y
        lo, hi = [y[(x*s>=900)&(x*s<1024)].mean() for s in (-1,1)]
        require(hi-lo > .01, "edge range")
        raw[key] = rgb
        normalized[key] = (y-lo)/(hi-lo)
        levels[key] = dict(low=lo,high=hi,mtf=mtf(x,normalized[key]))
    effects = {}
    for k,v in differences(normalized).items():
        effects[k] = np.array([v[(x < -a)&(x >= -b)].mean() for a,b in BANDS])
    # Compare H at V=0/1 with V at H=0/1, holding the other factor off/on.
    gaps, separate = distinguish(effects)
    return dict(levels=levels,effects=effects,gaps=gaps,separate=separate,
                raw=profile_delta(raw,-x,[(a+1e-6,b+1e-6) for a,b in BANDS]))


def disk(cells):
    y,x = np.ogrid[-H//2:H//2,-W//2:W//2]
    radius = np.hypot(x,y)
    r = np.floor(radius).astype(int)
    m = radius < 96
    n = np.bincount(r[m])
    profiles = {key:np.stack([np.bincount(r[m],weights=c)/n for c in v[m].T],axis=1)
                for key,v in cells.items()}
    return profile_delta(profiles,np.arange(len(n)),((0,5),(5,9),(9,21),(21,48),(48,96)))


def collect(root):
    data = json.loads((root/"capture.json").read_bytes())
    verify(data["frames"])
    for i,arm in enumerate(ORDER):
        require(inspect(folder(root,i),arm) == data["frames"][i], "raw capture")
        require(data["build"]["scenes"][arm[0]] == sha(chart(arm[0]).tobytes()), "input")
    def read(arm,k):
        return plane(folder(root,ORDER.index(arm)),k).astype(float)
    data["flat"] = {k:flat(read,k) for k in PLANES}
    for kind,fn in (("E",edge),("D",disk)):
        data[kind] = fn({key:read(kind+key,"linear") for key in CELLS})
    with (root/"evidence.json").open("x",encoding="ascii",newline="\n") as f:
        json.dump(data,f,allow_nan=False,default=lambda a:a.tolist(),separators=(",",":"))
        f.write("\n")
    return data


def review(data):
    verify(data["frames"])
    require(set(data["flat"]) == set(PLANES), "domains")
    for k,rows in data["flat"].items():
        require(set(rows) == set(map(str,SEEDS)) and all(len(v)==3 for v in rows.values()),
                "seed or field")
        for i in range(3):
            vals = [rows[str(s)][i] for s in SEEDS]
            gaps = np.array([np.array(v["observed"])-v["shuffled"] for v in vals])
            require(gaps.shape == (3,4 if k == "linear" else 3,3) and np.isfinite(gaps).all(),
                    "field shape")
            flags = (gaps >= [.02,.05,.05]).all(axis=2)
            require(np.array_equal(flags,[v["passed"] for v in vals]), "classification")
            print(k,i,flags.sum(0),"minimum gaps",np.round(gaps.min(0),4).tolist())
    e = data["E"]
    require(set(e["effects"]) == set(e["raw"]) == set(data["D"]) == set(AXES)
            and set(e["levels"]) == set(CELLS), "optical coverage")
    gaps, separate = distinguish(e["effects"])
    require(np.array_equal(e["gaps"],gaps) and e["separate"] == separate,"separation")
    for k,v in data["E"]["effects"].items():
        print(k,np.round(v,7))
    print("distance separation",data["E"]["separate"])
    for k,v in data["E"]["levels"].items():
        print(k,np.round(v["mtf"],6))
    for k,v in data["D"].items():
        print(k,"disk",np.round(np.array(v["bins"]) @ Y,7))


if __name__ == "__main__":
    path = Path(sys.argv[1])
    review(collect(path) if path.is_dir() else json.loads(path.read_bytes()))
