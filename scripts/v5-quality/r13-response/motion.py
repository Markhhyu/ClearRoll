"""A single companion phase for eight tiles. Synthetic shifts precede native sampling."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

from response import chart
from companion import prepare, combine, SITE, fit_stripe, prior
from extra_study import check
from pairs import rb, summarize, band, EPS, require, pattern, AXES, wings, old


def vote(states):
    """Each first-frame tile votes with its predicted center visibility. No target masks."""
    score = np.zeros(3)
    for src in states:
        if "p" not in src:
            continue
        center = src["p"] == 0
        a = src["line"][src["ix"][center]]
        for offset in (1, 2, 3):
            h = src["vector"][np.array(src["phase"])[SITE[center] ^ offset]]
            score[offset-1] += min(1., np.linalg.norm(a*h)/.012)
    return int(np.argmax(score))+1


def render(g, through, *, normal=0., tangent=0., local=0.):
    """Evaluate the scene at shifted coordinates. Widths of masks use half-site boundaries."""
    axis, lo, hi, center, width, peak, sigma, k0, radius, _, amplitude, spread, bias = g
    dx, dy = AXES[axis]
    n = np.hypot(dx, dy)
    p = (dx*chart.X+dy*chart.Y)/n-normal
    k = dx*chart.Y-dy*chart.X-k0-tangent*n
    u = p-center
    gray = lo+(hi-lo)*np.clip(.5+u/width, 0., 1.)
    chroma = peak*np.exp(-.5*(u/sigma)**2)*np.where(abs(k) < radius+.5, .5, 1.)
    base = gray[..., None]+chroma[..., None]*chart.PURPLE
    shift = local*np.exp(-.5*(p/1.5)**2)
    d = (k-bias-shift*n)/(n*spread)
    color = chart.RED if wings.color(g) == 1 else chart.PURPLE-chart.RED
    stripe = (amplitude*np.exp(-.5*d*d))[..., None]*color
    visible = through | (abs(p)*n >= .5)
    return base+stripe*visible[..., None], stripe


def offsets():
    yield "still", {}
    for direction in ("normal", "tangent", "local"):
        for size in (.25, .75, 1.):
            for sign in (-1, 1):
                yield direction+str(size), {direction: size*sign}
    yield "exposure", dict(gain=1.03)


def take(rgb, phase):
    name = next(k for k, v in old.LAYOUTS.items() if tuple(v) == tuple(phase))
    return old.sample_image(name, rgb[chart.ROI].astype("<f4"))[0]


def capture(g, phase, sign):
    base, areas = pattern(g[:10], "half")
    dx, dy = AXES[g[0]]
    center = dx*chart.X+dy*chart.Y == 0
    mask = areas["D"] & center[chart.ROI]
    noise = np.random.default_rng(g[9]).normal(0., .0015, base.shape)
    additional = np.random.default_rng([g[9], 8]).normal(0., .0015, base.shape)
    frames = []
    for present in (False, True):
        v, stripe = render(g, present)
        expected = base+stripe*(present | ~center)[..., None]
        require(abs(v-expected).max() < 1e-12, "unshifted scene")
        codes = take(expected+sign*noise, phase)
        frames.append(prepare(codes, phase, base[chart.ROI].astype("<f4")))
    return frames, additional, mask, rb(stripe[chart.ROI][mask])


def guard(src, codes, phase, decision):
    """Compare a stationary explanation against local lateral displacement."""
    if decision == "keep":
        return True
    raw = codes.astype(float)/65535.
    p, ix = src["p"], src["ix"]
    for side in (-1, 1):
        w = p*side >= 6
        if abs(np.median(raw[w])-np.median(src["codes"][w])/65535.) > .005:
            return False
    line, vector, channel = fit_stripe(raw, phase, p, ix, src["length"])
    stripe = line[ix]*vector[channel]
    band, gray, _, _, noise = prior.profile(raw-stripe*(p != 0), phase, p, channel)
    core = abs(p) < 3
    z = (raw-gray)[core]
    k = ix[core]
    h = (band*chart.PURPLE[channel])[core]
    power = np.bincount(k, h*h, minlength=len(line))
    site = vector[channel[core]]
    off = p[core] != 0

    def energy(signal):
        error = z-signal*site
        a = np.bincount(k, h*error, minlength=len(line))/np.maximum(power, 1e-15)
        residual = error-np.clip(a[k], 0., 1.)*h
        return residual @ residual

    fixed = energy(line[k]*(off | (decision == "through")))
    for shift in (-1.5, -1., -.5, .5, 1., 1.5):
        # Test a rigid translation and a local one, keeping the original
        # fitted wings fixed. These fits only veto; they never paint pixels.
        for taper in (1., 1.-abs(p[core])/3.):
            moved = np.interp(k-src["length"]*shift*taper, np.arange(len(line)), line)
            if min(energy(moved), energy(moved*off)) + 6*noise**2 < fixed:
                return False
    return True


def assess(states, mask, goal, extra, guarded=False):
    out = [combine(s, *z) for s, z in zip(states, extra, strict=True)]
    if guarded:
        out = [pair if guard(src, codes, phase, pair[1]) else (src["h"], "keep")
               for src, (codes, phase), pair in zip(states, extra, out, strict=True)]
    for src, (frame, _) in zip(states, out, strict=True):
        check(frame, src)
    same = (np.array_equal(states[0]["codes"], states[1]["codes"])
            and extra[0][1] == extra[1][1] and np.array_equal(extra[0][0], extra[1][0]))
    if same:
        require(np.array_equal(out[0][0], out[1][0]), "identical input")
    a, b = (rb(x[0][mask]) for x in out)
    u = rb(states[0]["u"][mask])
    worst = max(abs(a).max(), abs(b-goal).max())
    if same:
        require(worst+EPS >= abs(goal).max()/2, "half-distance")
    peak = abs(goal) >= abs(goal).max()/2
    answer = b[peak]*np.sign(goal[peak])
    ref = [abs(rb(s["h"][mask])-y).max() for s, y in zip(states, (0., goal), strict=True)]
    error = [abs(a).max(), abs(b-goal).max()]
    return dict(joint=int(same), acted=sum(tag != "keep" for _, tag in out),
                false_through=int(out[0][1] == "through"), false_gap=int(out[1][1] == "gap"),
                added=int(np.any(abs(a) > abs(u)+EPS)), missed=int(np.any(answer <= EPS)),
                reversed=int(np.any(answer < -EPS)), absent=float(error[0]), through=float(error[1]),
                worse=int(np.sum(np.array(error) > np.array(ref)+EPS)), worst=float(worst))


def study(recipes):
    rows, motion = defaultdict(list), defaultdict(list)
    by_band = defaultdict(lambda: defaultdict(list))
    votes = Counter()
    for sign in (0, 1, -1):
        for phase in old.LAYOUTS.values():
            blocks = [capture(g, phase, sign) for g in recipes]
            # Alternate fixed partners. Change only one target tile between endpoints.
            field = [pair[i % 2] for i, (pair, *_) in enumerate(blocks)]
            for i, (states, noise, mask, goal) in enumerate(blocks):
                if not mask.any():
                    continue
                tag = band(states[0]["codes"].astype(int)-states[1]["codes"])
                chosen = [vote(field[:i]+[s]+field[i+1:]) for s in states]
                votes.update(chosen)
                require(tag != "same" or chosen[0] == chosen[1], "same field")
                static = {}
                for kind, shift in offsets():
                    gain = shift.get("gain", 1.)
                    scene = [gain*render(recipes[i], endpoint, **{k: v for k, v in shift.items()
                                                                 if k != "gain"})[0]+noise
                             for endpoint in (False, True)]

                    def measure(indices, guarded=False):
                        # Only the scored tile is reconstructed. Other disjoint tiles
                        # would sample the same phase and cannot affect this result.
                        obs = []
                        for frame, offset in zip(scene, indices, strict=True):
                            dest = tuple(phase[j ^ offset] for j in range(4))
                            obs.append((take(frame, dest), dest))
                        return assess(states, mask, goal, obs, guarded)

                    if kind == "still":
                        static["H"] = assess(states, mask, goal, [(s["codes"], tuple(phase)) for s in states])
                        for off, label in enumerate(("repeat", "x", "y", "xy")):
                            static[label] = measure([off]*2)
                        static["local"] = measure([s["request"] for s in states])
                        static["vote"] = measure(chosen)
                        static["guard"] = measure(chosen, guarded=True)
                        rows[tag].append(static)
                    else:
                        trial = dict(vote=measure(chosen), guard=measure(chosen, guarded=True))
                        for arm, result in trial.items():
                            result["vs_still"] = int(result["worst"] > static[arm]["worst"]+EPS)
                        motion[kind].append(trial)
                        by_band[kind][tag].append(trial)
    count = sum(map(len, rows.values()))
    require(len(recipes) == 8 and count and len(motion) == 10, "coverage")
    require(all(len(v) == count*(1 if k == "exposure" else 2) for k, v in motion.items()), "motion")

    def report(series):
        return {k: dict(n=len(v), arms=summarize(v)) for k, v in series.items()}

    return dict(n=count, votes={str(k): votes[k] for k in (1, 2, 3)},
                static=report(rows), motion=report(motion),
                by_band={k: report(v) for k, v in by_band.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reserved", action="store_true")
    args = parser.parse_args()
    if args.reserved:
        from response_run import parameters
        charts = ("rv10", "rv10w")
    else:
        from weak_run import parameters
        charts = ("rv9", "rv9w")
    report = {key: study(parameters(key)) for key in charts}
    with args.output.open("x", encoding="utf-8", newline="\n") as fp:
        json.dump(report, fp, indent=1, allow_nan=False)
        fp.write("\n")
