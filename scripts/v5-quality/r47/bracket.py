"""R-47 bracket diagnostics. Does not change the reference verdict or read files."""
from collections import Counter

import numpy as np

import reference as ref


def backward(short, long, gain=4):
    """Independent reverse search. The *short* 96-cell patch is the template."""
    a, b = ref.detail(short, gain), ref.detail(long, 1)
    scores = ref.correlate(a, b)
    y, x = np.unravel_index(scores.argmax(), scores.shape)
    peak = scores[y, x]
    if peak < .80 or min(x, y) == 0 or max(x, y) == 96:
        return None
    other = scores.copy()
    other[max(0, y-3):y+4, max(0, x-3):x+4] = -np.inf
    if peak-other.max() < .02:
        return None
    use = ref.interior(ref.inside(short, .006, .90) &
                       ref.inside(long[y:y+96, x:x+96], .02, .90), 4)
    if use.sum() < 2048:
        return None
    u, v = a[use], b[y:y+96, x:x+96][use]
    if min(ref.energy(a), ref.energy(u), ref.energy(v)) < .005 or ref.cosine(u, v) < .8:
        return None

    def refine(left, middle, right):
        denom = 2*middle-left-right
        return .5*(right-left)/denom if denom > 0 else 0.

    return complex(x-48+refine(*scores[y, x-1:x+2]), y-48+refine(*scores[y-1:y+2, x]))


def closure(long, short, model, held, gain):
    points, shifts, regions = [], [], set()
    for quad, z, _, (y, x) in held:
        back = backward(short[y-48:y+48, x-48:x+48], long[y-96:y+96, x-96:x+96], gain)
        if back is not None:
            points.append(z)
            shifts.append(back)
            regions.add(quad)
    out = dict(matches=len(points), regions=len(regions), median=None, maximum=None)
    if len(points) >= 8 and len(regions) >= 3:
        z = np.array(points)
        slope, shift = np.linalg.lstsq(np.column_stack([z, np.ones(len(z))]),
                                       shifts, rcond=None)[0]
        returned = (1+slope)*(model[0]*z+model[1])+shift
        error = abs(returned-z)
        out.update(median=float(np.median(error)), maximum=float(error.max()))
    return out


def site_counts(a, b, valid, wb, gain=4):
    """Conditional counts in a stable tile. No scoring outside the reference masks."""
    safe = valid.all(2)
    clipped, usable = a >= .995, ref.inside(a, .02, .90)
    partial = safe & clipped.any(2) & usable.any(2)
    supported = partial & ((b*gain >= 1.02) | ~clipped).all(2)
    same = abs(np.log2(np.maximum(b*gain, 1e-9)/np.maximum(a, 1e-9))) <= .15
    consistent = supported & (same | ~usable).all(2)
    mid = ref.interior(safe & usable.all(2), 3)
    lo, hi = ref.blur(a), ref.blur(b*gain)
    balance = lo*wb
    grey = mid & ref.inside(lo.mean(2), .08, .55) & (balance.max(2) <= balance.min(2)*1.2)
    dark = mid & ref.inside(lo.mean(2), .025, .18)
    err = np.log2(hi[mid]/lo[mid])
    chroma = np.median(err, axis=0)
    return dict(safe=int(safe.sum()), all_clipped=int((safe & clipped.all(2)).sum()),
                partial=int(partial.sum()), supported=int(supported.sum()),
                consistent=int(consistent.sum()), planes=clipped[consistent].sum(0).tolist(),
                mid=int(mid.sum()), neutral=int(grey.sum()), low=int(dark.sum()),
                worst_bias=float(abs(chroma).max()), span=float(np.ptp(chroma)),
                p90=float(np.percentile(abs(err).max(1), 90)))


def audit(long, short, offsets, wb, *, gain=4):
    """Use the original verdict. Measure denominators and controls at the supplied shutter ratio."""
    verdict = ref.screen(long, short, offsets, gain, wb)
    phase = [complex(x, y) for y, x in offsets]
    _, h, w = long.shape
    groups = [[], []]
    rejected = [[], []]
    avail = [dict(long=0, short=0, detail=0) for _ in groups]
    for i, y in enumerate(np.linspace(96, h-96, 6, dtype=int)):
        for j, x in enumerate(np.linspace(96, w-96, 8, dtype=int)):
            group = (i+j) % 2
            k = 1+group
            a = long[k, y-48:y+48, x-48:x+48]
            b = short[k, y-96:y+96, x-96:x+96]
            row = avail[group]
            row["long"] += int(ref.interior(ref.inside(a, .02, .90), 4).sum() >= 2048)
            row["short"] += int(ref.interior(ref.inside(b[48:-48, 48:-48], .006, .90), 4).sum() >= 2048)
            row["detail"] += int(ref.energy(ref.detail(a, 1)) >= .005)
            d = ref.match(a, b, gain, rejected=rejected[group])
            if d is not None:
                groups[group].append(((i >= 3, j >= 4), complex(x-.5, y-.5)+phase[k], d, (y, x)))
    for windows, errors, row in zip(groups, rejected, avail, strict=True):
        assert len(windows)+len(errors) == 24
        row["regions"] = len({q for q, *_ in windows})
        row["rejected"] = dict(Counter(errors))
    status, counts, model, held = ref.geometry(*groups)
    assert counts == verdict["geometry"]
    report = dict(verdict=verdict, available=avail, held_error=None, reverse=None,
                  stable_sites=[], wrong_gain_stable=None)
    if status != "pass":
        assert status == verdict["reason"] and verdict["local"] is None
        return report

    scale, shift = model
    error = [abs(z+d-(scale*z+shift)) for _, z, d, _ in groups[1]]
    report["held_error"] = [float(np.median(error)), float(max(error))]
    report["reverse"] = closure(long[2], short[2], model, held, gain)
    wrong = [0, 0]
    tally = dict(stable=0, grey=0, highlight=0, dark=0)
    quadrants = set()
    for quadrant, _, _, (y, x) in held:
        yy, xx = np.mgrid[y-48:y+48, x-48:x+48]
        a = long[:, y-48:y+48, x-48:x+48].transpose(1, 2, 0)
        planes = [ref.warp(short[k], scale*(xx+1j*yy+p)+shift-p) for k, p in enumerate(phase)]
        b, ok = (np.stack(items, axis=2) for items in zip(*planes, strict=True))
        result = ref.tile(a, b, ok, gain, wb)
        for key in result:
            tally[key] += int(result[key])
        if result["stable"]:
            quadrants.add(quadrant)
            sites = site_counts(a, b, ok, wb, gain)
            assert (sites["consistent"] >= 32) == result["highlight"]
            report["stable_sites"].append(sites)
        for i, mult in enumerate([gain/2, gain*2]):
            wrong[i] += int(ref.tile(a, b, ok, mult, wb)["stable"])
    assert dict(tally, quadrants=len(quadrants)) == verdict["local"]
    report["wrong_gain_stable"] = wrong
    return report
