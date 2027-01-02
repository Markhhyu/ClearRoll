"""RV1's fixed holdout. No feature or parameter selection on these inputs."""
import numpy as np

from metrics import EPS, errors, phase_failure, projection, require, rms, worse
from chart import tile, PURPLE
from model import opponents

Y, X = np.indices((72, 72))
EDGE = np.s_[26:37, 16:56]
ROI = np.s_[16:56, 16:56]
THETA = 2*np.pi*(X-Y)/8 + np.pi/5
GRAY = np.repeat(np.where(Y < 31, .59, .14)[..., None], 3, axis=2)


def scenes():
    c = .0036*np.cos(THETA)
    g = .127 - .0001*c
    slope = np.stack((g, g, g+c), axis=2)
    flat = np.full_like(slope, .127)
    z = 0x3a20f52e
    n = np.empty_like(slope)
    for i in range(n.size):
        z = (1664525*z + 1013904223) % 2**32
        n.flat[i] = .0015*((z >> 16)/32767.5-1)
    edges = [np.where((abs(Y-31) <= r)[..., None], [.205, .151, .205], GRAY) for r in (1, 2)]
    line = GRAY + (Y == 31)[..., None]*(.054*PURPLE)
    return np.array([*edges, line, slope, slope+n, slope-n, flat, flat+n, flat-n])


def measure(a, truth):
    edges, waves = [], []
    for j, width in enumerate((3, 5, 1, 1)):
        idx = min(j, 2)
        actual = tile(a, 63+idx)[EDGE].astype(float)
        target = (truth[idx] if j < 3 else GRAY)[EDGE]
        row = errors(actual, target)
        band = abs(Y[EDGE]-31) <= width//2
        row.update(tile=63+idx, artifact=j == 3, band_mae=float(abs((actual-target)[band]).mean()))
        edges.append(row)
    for i in (66, 69):
        clean, plus, minus = (tile(a, i+k)[ROI].astype(float) for k in range(3))
        signals = []
        for x in (clean, plus, minus):
            row = errors(x, truth[i-63][ROI])
            if i == 66:
                row.update(projection(opponents(x)[..., 1], THETA[ROI], .0036))
            signals.append(row)
        waves.append(dict(tile=i, signals=signals, noise=rms(opponents(plus-minus)/2),
                          bias=rms(opponents((plus+minus)/2-clean))))
    return dict(edges=edges, waves=waves)


def check(held, direct, decisions):
    if direct:
        for stage in ("O", "D", "F"):
            row = held[stage]["waves"][0]["signals"][0]
            target = .0036 * (1 if stage == "O" else np.cos(np.pi/8)**4)
            require(abs(row["in_phase"]-target) <= EPS and abs(row["quadrature"]) <= EPS,
                    "independent analytic control")
    for name, verdict in decisions.items():
        fails = []
        for b, v in zip(held["F"]["edges"], held[name]["edges"], strict=True):
            if worse(v, b, ("mae", "peak", "chroma", "band_mae")):
                fails.append(["artifact" if v["artifact"] else "edge", v["tile"]])
        for b, v in zip(held["F"]["waves"], held[name]["waves"], strict=True):
            i = v["tile"]
            if worse(v, b, ("noise", "bias")):
                fails.append(["noise_or_bias", i])
            for k, (ref, row) in enumerate(zip(b["signals"], v["signals"], strict=True)):
                if worse(row, ref, ("mae", "chroma")):
                    fails.append(["texture", i+k])
                if i == 66 and phase_failure(ref, row, .0036):
                    fails.append(["phase", i+k])
        verdict["held_violations"] = fails
        verdict["eligible"] = verdict["eligible"] and not fails
