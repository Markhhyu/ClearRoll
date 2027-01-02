"""Controlled, paired counterfactuals with the same filtered input on both arms."""
from collections import defaultdict
import numpy as np

from signal_color import ARMS, restore, chart, purple
from panels import old, wings
from discriminator import AXES
from joint_scene import groups, pattern
from metrics import require, EPS


def rb(v):
    return v[..., 0].astype(float)-v[..., 2]


def band(delta):
    maximum = int(abs(delta).max())
    return "same" if not maximum else "one" if maximum == 1 else "distinct"


def checked(codes, phase, f):
    frames, info = restore(codes, phase, f)
    for v in frames:
        require(0 < v.min() < v.max() < 1 and abs(v-f).max() <= .060+EPS
                and abs((v.astype(float)-f) @ chart.LUMA).max() <= 2e-6, "controlled range")
    return frames, info


def interpolate(broken, full, mask, signal):
    """Compare putative center policies, using U only to count new filling."""
    (cm, im), (cf, fi) = broken, full
    y = rb(signal[mask])
    peak = abs(y).max()
    if peak < EPS:
        raise ValueError("empty signal")
    near = abs(y) >= peak/2
    um, uf = rb(im[1][mask]), rb(fi[1][mask])
    pairs = {"reject": (np.zeros_like(y), np.zeros_like(y)),
             "half": (rb(cm[0][mask])/2, rb(cf[0][mask])/2),
             "U": (um, uf)}
    for key, a, b in zip(ARMS, cm, cf, strict=True):
        pairs[key] = (rb(a[mask]), rb(b[mask]))
    result = {}
    for key, (a, b) in pairs.items():
        worst = max(abs(a).max(), abs(b-y).max())
        result[key] = dict(added=int(np.any(abs(a) > abs(um)+EPS)),
                           absent=float(abs(a).max()), through=float(abs(b-y).max()),
                           missed=int(np.any(b[near]*np.sign(y[near]) <= EPS)),
                           response=float(np.mean(b[near]*np.sign(y[near]))),
                           worst=float(worst), half_distance=float(peak/2), difference=float(worst-peak/2))
    return result


def summarize(rows):
    return {arm: {name: (sum(v) if isinstance(v[0], int) else float(np.mean(v)))
                  for name in fields if (v := [r[arm][name] for r in rows])}
            for arm, fields in rows[0].items()}


def controlled():
    pairs, main = defaultdict(list), defaultdict(list)
    stops = defaultdict(lambda: dict(n=0, accepted=0, added=0))
    for g in groups("rv6x"):
        base, areas = pattern(g[:10], "half")
        dx, dy = AXES[g[0]]
        p = (dx*chart.X+dy*chart.Y)/np.hypot(dx, dy)
        d = (dx*chart.Y-dy*chart.X-g[7]-g[12])/(np.hypot(dx, dy)*g[11])
        vector = chart.RED if wings.color(g) == 1 else np.array([-.0001, -.0001, .9999])
        line = (g[10]*np.exp(-.5*d*d))[..., None]
        stripe = line*vector
        f = base[chart.ROI].astype("<f4")
        neutral = np.repeat((base[chart.ROI] @ chart.LUMA)[..., None], 3, axis=2).astype("<f4")
        noise = np.random.Generator(np.random.PCG64(g[9])).normal(0., .0015, base.shape)
        mask = areas["D"] & (p[chart.ROI] == 0)
        targets = [(pattern(g[:10], tag)[0]+stripe)[chart.ROI] for tag in ("gap", "half", "full")]
        for sign in (0, 1, -1):
            for role, phase in old.LAYOUTS.items():
                def sample(rgb):
                    return old.sample_image(role, (rgb+sign*noise[chart.ROI]).astype("<f4"))[0]
                raw = [sample(t) for t in targets]
                obs = [checked(v, phase, neutral) for v in raw]
                if mask.any():
                    codes = sample((base+(p != 0)[..., None]*stripe)[chart.ROI])
                    subset = band(raw[1].astype(int)-codes)
                    broken = checked(codes, phase, f)
                    intact = checked(raw[1], phase, f)
                    if subset == "same":
                        require(all(np.array_equal(a, b) for a, b in zip(broken[0], intact[0], strict=True)),
                                "identical codes")
                    pairs[subset].append(interpolate(broken, intact, mask, stripe[chart.ROI]))
                for index in range(2):
                    subset = band(raw[index].astype(int)-raw[index+1])
                    row = {}
                    for j, arm in enumerate(ARMS):
                        a, b = [purple(v[0][j].astype(float)) for v in obs[index:index+2]]
                        ta, tb = [purple(v) for v in targets[index:index+2]]
                        area = areas["D"]
                        e = (b-a)-(tb-ta)
                        row[arm] = dict(reverse=int(np.mean((b-a)[area]) < -EPS),
                                        any_reverse=int(np.any((b-a)[area] < -EPS)),
                                        flat=int(abs(np.mean((b-a)[area])) <= EPS),
                                        low=float(abs(a-ta)[area].mean()), high=float(abs(b-tb)[area].mean()),
                                        contrast=float(abs(e)[area].mean()),
                                        left=float(abs(e)[areas["L"]].mean()),
                                        right=float(abs(e)[areas["R"]].mean()))
                    main[str(index)+"-"+subset].append(row)
                for name, term in (("far", (abs(p) >= 6)[..., None]*stripe),
                                   ("near", (abs(p) >= 4)[..., None]*stripe),
                                   ("core", (abs(p) >= 2)[..., None]*stripe),
                                   ("rival", line*((p <= -6)[..., None]*vector
                                            +(p >= 6)[..., None]*(chart.PURPLE-vector)))):
                    frames, (_, u, label, _, _) = checked(sample((base+term)[chart.ROI]), phase, f)
                    inner = areas["D"] & (abs(p[chart.ROI]) < 2)
                    t = stops[name]
                    t["n"] += 1
                    t["accepted"] += int(label != 0)
                    t["added"] += int(np.any(abs(rb(frames[2][inner])) > abs(rb(u[inner]))+EPS))

    def report(data):
        return {k: dict(n=len(rows), arms=summarize(rows)) for k, rows in data.items()}
    require(sum(map(len, pairs.values())) == 84 and sum(map(len, main.values())) == 192, "coverage")
    return dict(center=report(pairs), main=report(main), controls=dict(stops))
