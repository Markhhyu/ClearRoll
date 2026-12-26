"""Pure native-frame diagnostics. File names, coordinates and actual images stay local."""
from pathlib import Path
import math
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"raw02d"))
sys.path.insert(0, str(HERE.parent/"raw02"))
import compare
import diagnostics as diag

NAMES = ("detail", "warm", "light", "dark", "contrast", "color", "toe")
SIDE = 512


def select(reference):
    """Select disjoint boxes on H before looking at K. No after-the-fact crop selection."""
    boxes = compare.regions(reference, SIDE)
    used = {tuple(b[:2]) for b in boxes.values()}
    candidates = {}
    h, w = reference.shape[:2]
    for y in range(0, h-SIDE+1, SIDE):
        for x in range(0, w-SIDE+1, SIDE):
            if (x, y) in used:
                continue
            grid = reference[y:y+SIDE:4, x:x+SIDE:4]
            values = diag.luma(grid)
            candidates[x, y] = (float(np.ptp(grid, axis=2).mean()/65535),
                                 float(((values > 0) & (values < .09)).mean()))
    if len(candidates) < 2:
        raise ValueError("coverage")
    for i, name in enumerate(("color", "toe")):
        xy = max(candidates, key=lambda pt: candidates[pt][i])
        boxes[name] = (*xy, SIDE, candidates.pop(xy)[i])
    return boxes


def crop(a, box):
    x, y, size, _ = box
    if min(x, y) < 0 or size != SIDE or y+size > len(a) or x+size > a.shape[1]:
        raise ValueError("box")
    return a[y:y+size, x:x+size]


def edge_pairs(before, after):
    """Count strong opposing one-pixel pairs once, including strip boundaries."""
    count = total = 0
    for y in range(0, len(before), 192):
        end = min(y+192, len(before))
        a, b = [diag.luma(z[y:end+1]) for z in (before, after)]
        for axis in (0, 1):
            i, j = [np.diff(z if axis == 0 else z[:end-y], axis=axis) for z in (a, b)]
            edges = abs(i) >= .02
            total += int(edges.sum())
            count += int(np.count_nonzero(edges & (abs(j) >= .02) & (i*j < 0)))
    return dict(eligible=total, reversed=count)


def warm(before, after):
    c, d = [diag.colour(z) for z in (before, after)]
    hue = diag.hue_gap(c["hue"], d["hue"])
    distance = None
    if hue is not None:
        distance = math.hypot(d["chroma"]-c["chroma"]*math.cos(math.radians(hue)),
                              c["chroma"]*math.sin(math.radians(hue)))
    endpoints = int(np.count_nonzero(((after == 0) | (after == 65535)) & (after != before)))
    return dict(old=c, new=d, hue=hue, delta_ab=distance, new_channel_endpoints=endpoints,
                delta_e=None if distance is None else math.hypot(distance, c["light"]-d["light"]))


def full(reference, image):
    for a in (reference, image):
        compare.rgb(a, np.uint16, reference.shape)
    # Limit working memory to one luma plane plus strip temporaries.
    y = np.empty(image.shape[:2], float)
    black = old_black = kept = added = clipped = new_top = changed = peak = 0
    lifts, optical = [], []
    for i in range(0, len(image), 192):
        a, b = reference[i:i+192], image[i:i+192]
        values = diag.luma(b)
        y[i:i+192] = values
        baseline = a.max(axis=2) == 0
        zeros = b.max(axis=2) == 0
        black += int(zeros.sum())
        old_black += int(baseline.sum())
        kept += int((baseline & zeros).sum())
        added += int((zeros & ~baseline).sum())
        lifts.append(values[baseline & ~zeros])
        clipped += int((b.max(axis=2) == 65535).sum())
        new_top += int(((b == 65535) & (a != b)).sum())
        delta = abs(b.astype(np.int32)-a)
        changed += int(delta.any(axis=2).sum())
        peak = max(peak, int(delta.max()))
        optical.append(float(abs(values-diag.luma(a)).sum()))
    qs = np.percentile(y, [1, 5, 25, 50, 75, 95, 99], overwrite_input=True)
    lift = np.concatenate(lifts)
    return dict(pixels=int(y.size), black=black, old_black=old_black, kept=kept, new_black=added,
                lifted=len(lift), lift_p95=float(np.percentile(lift, 95)) if len(lift) else None,
                clipped=clipped, new_channel_top=new_top, changed=changed, peak_codes=peak,
                mean_abs_luma=sum(optical)/y.size, iqr=float(qs[4]-qs[2]), p50=float(qs[3]),
                percentiles=qs.tolist())


def thresholds(stats):
    """Per-frame checks against H. The optical route is diagnostic only."""
    h, k = stats["H"], stats["K"]
    boxes = stats["regions"]
    tests = {}
    tests["no_new_black"] = k["new_black"] == 0
    tests["no_new_clip"] = k["new_channel_top"] == 0
    tests["retain_black"] = (k["kept"] >= .99*k["old_black"] or
                             (k["lift_p95"] is not None and k["lift_p95"] <= .002)) if k["old_black"] else "N/A"
    tests["p50"] = abs(k["p50"] - h["p50"]) <= .01
    tests["iqr"] = k["iqr"] >= .95*h["iqr"] if h["iqr"] > 0 else "unknown"
    detail, dark = boxes["detail"], boxes["dark"]
    base = detail["H"]["gradient"]
    tests["texture"] = detail["K"]["gradient"] >= .95*base if base > 0 else "unknown"
    base = dark["H"]["residual"]
    tests["residual"] = ("N/A" if dark["H"]["black"] >= .1*SIDE**2 else
                         (dark["K"]["residual"] <= 1.25*base if base > 0 else "unknown"))
    tests["highlights"] = abs(boxes["light"]["K"]["p99"]-boxes["light"]["H"]["p99"]) <= .01
    for name in ("warm", "color"):
        info = boxes[name]["colors"]
        tests[name+"_hue"] = info["hue"] <= 3 if info["hue"] is not None else "unknown"
        tests[name+"_endpoints"] = info["new_channel_endpoints"] == 0
        tests[name+"_delta"] = (info["delta_ab"] <= .006 and info["delta_e"] <= .020
                                if min(info["old"]["chroma"], info["new"]["chroma"]) >= .015 else "N/A")
    tests["edges"] = stats["edges"]["reversed"] == 0 if stats["edges"]["eligible"] else "unknown"
    tests["effect_coverage"] = k["changed"] > 0 or "unknown"
    return tests


def optical_deltas(images):
    """Paired error on the full image and on changed pixels, in encoded sRGB luma.

    The latter is selected by differences in RGB16. It is descriptive, not a
    replacement for the H-only regions or for a held-out quality evaluation.
    """
    h, k, o = (images[name] for name in "HKO")
    total, count = h.shape[0]*h.shape[1], 0
    h_closer = k_closer = lowered = 0
    sums = np.zeros(6)
    for i in range(0, len(h), 128):
        start = slice(i, i+128)
        active = np.any(h[start] != k[start], axis=2)
        a, b, ref = [diag.luma(image[start]) for image in (h, k, o)]
        da, db = abs(a-ref), abs(b-ref)
        count += int(active.sum())
        h_closer += int(np.count_nonzero((da < db) & active))
        k_closer += int(np.count_nonzero((db < da) & active))
        lowered += int(np.count_nonzero((b < a) & active))
        sums += (da.sum(), db.sum(), da[active].sum(), db[active].sum(),
                 a[active].sum(), b[active].sum())
    return dict(full_mae=(sums[:2]/total).tolist(), changed=count,
                changed_mae=(sums[2:4]/count).tolist() if count else None,
                changed_luma=(sums[4:]/count).tolist() if count else None, darker=lowered,
                h_closer=h_closer, k_closer=k_closer, tied=count-h_closer-k_closer)


def compare_frames(images, boxes):
    if set(images) != set("HKO") or set(boxes) != set(NAMES):
        raise ValueError("paired inputs")
    stats = {label: full(images["H"], images[label]) for label in "HKO"}
    stats["edges"] = edge_pairs(images["H"], images["K"])
    stats["optical"] = optical_deltas(images)
    stats["regions"] = {}
    for name in NAMES:
        roi = {key: crop(img, boxes[name]) for key, img in images.items()}
        entry = {key: diag.region(a) for key, a in roi.items()}
        entry["changed"] = int(np.any(roi["H"] != roi["K"], axis=2).sum())
        if name in ("warm", "color"):
            entry["colors"] = warm(roi["H"], roi["K"])
        for arm in "HK":
            entry[arm]["mae_to_optical"] = float(abs(diag.luma(roi[arm])-diag.luma(roi["O"])).mean())
        stats["regions"][name] = entry
    stats["tests"] = thresholds(stats)
    stats["failed"] = [k for k, v in stats["tests"].items() if v is False]
    stats["unresolved"] = [k for k, v in stats["tests"].items() if v == "unknown"]
    return stats
