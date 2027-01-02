"""Predeclared primary outcomes. Rows retain each phase and each noise sign."""
import math

import numpy as np

import chart
from model import coherent, opponents, purple, support

EPS = 3e-6
STAGES = ("O", "D", "F", "H", "T")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rms(a):
    return float(np.sqrt(np.mean(a*a)))


def errors(a, target):
    e = a-target
    return dict(mae=float(abs(e).mean()), peak=float(abs(e).max()),
                chroma=rms(opponents(e)), y_peak=float(abs(e @ chart.LUMA).max()))


def projection(signal, theta, target):
    re = float(2*np.mean(signal*np.cos(theta)))
    im = float(-2*np.mean(signal*np.sin(theta)))
    amp = math.hypot(re, im)
    return dict(in_phase=re, quadrature=im, amplitude=amp,
                phase_deg=math.degrees(math.atan2(im, re)) if amp > EPS else None,
                vector_error=math.hypot(re-target, im))


def phase_failure(b, v, target):
    if v["vector_error"] > b["vector_error"] + EPS or v["in_phase"] < -EPS:
        return True
    if b["in_phase"] > EPS and v["in_phase"] <= EPS:
        return True
    if b["phase_deg"] is None:
        return False
    return (v["phase_deg"] is None or
            target * math.radians(abs(v["phase_deg"]) - abs(b["phase_deg"])) > EPS)


def edge_rows(a):
    for i, spec in enumerate(chart.EDGES):
        axis, width, strength, bg = spec
        u = (chart.X if axis == "x" else chart.Y)[chart.ROI]
        v = chart.tile(a, i)[chart.ROI].astype(float)
        for artifact in ([False, True] if width == 1 else [False]):
            target = chart.edge(spec, artifact=artifact)[chart.ROI]
            # Same seven-column/row window even when the stripe has width 1.
            zone = abs(u) <= 3
            row = errors(v[zone], target[zone])
            row.update(tile=i, axis=axis, width=width, kind=bg, strength=strength,
                       artifact=artifact, center=float(purple(v[u == 0]).mean()),
                       band_mae=float(abs((v-target)[abs(u) <= width//2]).mean()))
            yield row


def wave_rows(a):
    for j, spec in enumerate(chart.WAVES):
        i = len(chart.EDGES) + 3*j
        truth = chart.wave(spec)[chart.ROI]
        clean, plus, minus = (chart.tile(a, i+k)[chart.ROI].astype(float) for k in range(3))
        signals = []
        for x in (clean, plus, minus):
            e = errors(x, truth)
            if spec[2]:
                e.update(projection(opponents(x)[..., 0], chart.carrier(spec)[chart.ROI], .004))
            signals.append(e)
        yield dict(tile=i, carrier=list(spec), signals=signals,
                   noise=rms(opponents(plus-minus)/2),
                   bias=rms(opponents((plus+minus)/2-clean)))


def summarize(a, orig):
    dy = abs((a.astype(float)-orig) @ chart.LUMA)
    return dict(edges=list(edge_rows(a)), waves=list(wave_rows(a)),
                y_max=float(dy.max()), bounds=int(np.count_nonzero((a <= 0) | (a >= 1))))


def worse(row, base, keys):
    return any(row[key] > base[key]+EPS for key in keys)


def decide(stages, name):
    base, cur = stages["F"], stages[name]
    failures, primary = [], []
    require(name in ("H", "T"), "unknown candidate")
    for ref, row in zip(base["edges"], cur["edges"], strict=True):
        i = row["tile"]
        if name == "H" and row["kind"] == "step" and row["width"] == 3 and row["strength"] == .06:
            primary.append([i, ref["mae"], row["mae"]])
        if worse(row, ref, ("mae", "peak", "chroma", "band_mae")):
            failures.append(["artifact" if row["artifact"] else "edge", i])
    for ref, row in zip(base["waves"], cur["waves"], strict=True):
        i = row["tile"]
        dx, dy, p, _ = row["carrier"]
        if name == "T" and p == 6 and dx+dy == 1:
            primary.append([i, ref["signals"][0]["vector_error"], row["signals"][0]["vector_error"]])
        if worse(row, ref, ("noise", "bias")):
            failures.append(["noise_or_bias", i])
        for k, (b, v) in enumerate(zip(ref["signals"], row["signals"], strict=True)):
            if worse(v, b, ("mae", "chroma")):
                failures.append(["texture", i+k])
            if p and phase_failure(b, v, .004):
                failures.append(["phase", i+k])
    require(len(primary) == (2 if name == "H" else 4), "primary coverage")
    gain = all(before > EPS and after <= .9*before for _, before, after in primary)
    return dict(primary=primary, gain=gain, violations=failures, eligible=gain and not failures)


def check_direct(stages):
    for s in ("O", "D", "F"):
        for row in stages[s]["waves"][1:]:
            dx, dy, p, _ = row["carrier"]
            gain = 1 if s == "O" else (math.cos(math.pi*dx/p)*math.cos(math.pi*dy/p))**2
            x = row["signals"][0]
            require(abs(x["in_phase"]-.004*gain) <= EPS and abs(x["quadrature"]) <= EPS,
                    "analytic transfer")
    for row in stages["F"]["edges"]:
        if row["strength"] == .06 and row["kind"] in ("step", "level"):
            expected = .06 if row["width"] == 5 or row["kind"] == "level" else 0.
            require(abs(row["center"]-expected) <= EPS, "edge control")


def analyze(frames, direct=False):
    o, d, f = frames
    h, t = support(o, d, f), coherent(o, d, f)
    stages = {}
    for s, a in zip(STAGES, (o, d, f, h, t), strict=True):
        require(a.shape == chart.SHAPE and np.isfinite(a).all(), "invalid frame")
        stages[s] = summarize(a, o)
        require(stages[s]["y_max"] <= 2e-6, "Y drift")
        require(not np.any(((a <= 0) | (a >= 1)) & (o > 0) & (o < 1)), "new boundary")
    if direct:
        check_direct(stages)
    return dict(stages=stages, decisions={s: decide(stages, s) for s in ("H", "T")}), (h, t)
