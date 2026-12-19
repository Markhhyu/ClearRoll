"""B1 desktop verdicts. Only scalar diagnostics leave the local capture."""

import numpy as np
from composition import location
from raw_checks import Blind, Reject, check, compare, distance, weights

ALIASES = {
    "empty": "B0",
    "clear": "B0",
    "back": "C0",
    "undo": "C0",
    "restore": "C0",
    "repeat": "C0",
    "redo": "edit",
    "edit": "E0",
    "reset": "S0",
    "subject": "S0",
}
STEPS = (
    [a + str(i) for a in "BO" for i in range(4)]
    + ["empty"]
    + [
        "S0",
        "R0",
        "reset",
        "C0",
        "edit",
        "back",
        "redo",
        "undo",
        "clear",
        "restore",
        "repeat",
        "C1",
        "C2",
        "C3",
        "subject",
        "S1",
        "S2",
        "S3",
    ]
)
COLD = [a + str(i) for a in "BOC" for i in range(3)]


def steps(paired):
    return [s for s in STEPS if not paired or s not in ("R0", "reset")]


def local_stats(rgb, base, *, zones=False):
    try:
        return signal(rgb, base, brush=True, zones=zones)
    except Reject as error:
        return {"failure": str(error), **error.numbers}


def fresh(prev, current):
    for field in ("version", "draws", "count"):
        check(current[field] > prev[field], "no new presentation")
    check(
        current["presented"]
        and current["full"]
        and current["ready"]
        and not (current["busy"] or current["mock"] or current["errors"]),
        "not settled",
    )


def model(log, cold):
    n = log["inference"]
    check(
        log["segmenter"]
        and not log["fallback"]
        and n > 0
        and (log["direct"], log["cpu"]) in ((n, 0), (0, n)),
        "inference",
    )
    check(not cold or not log["cache"], "cold prediction")
    return "DirectML" if log["direct"] else "CPU"


def cache(label, cold, hit, extra):
    check(label in (COLD if cold else STEPS), "unknown cache step")
    if cold:
        check(hit is False, "cold hit")
    elif label == "repeat":
        check(hit is True and extra == 0, "repeat miss")
    else:
        check(hit is (label in ("B1", "B2", "B3")), "transition cache")


def non_subject(label, log, previous):
    """No subject activity before S0 or in standalone B/O processes."""
    if label == "clear":
        # This blank follows a combination. The log still includes older
        # inferences, so compare counters rather than requiring zero.
        check(log == previous, "clear inference")
    elif label[0] in "BO" or label == "empty":
        check(
            not log["segmenter"] and all(log[k] == 0 for k in ("inference", "direct", "cpu", "cache")),
            "unexpected subject activity",
        )


def layers(label, observed, saved, *, gpu=False):
    arm = "E" if label == "redo" else ALIASES.get(label, label)[0]
    expected = []
    if arm in "SCER":
        expected.append(("subject", -1))
    if arm in "OCE":
        expected.append(("brush", 0.75 if arm == "E" else 1.5))
    check(len(observed) == len(expected), "layer count")
    for layer, (kind, ev) in zip(observed, expected):
        check(
            layer["kind"] == kind
            and layer.get("exposure" if gpu else "ev") == ev
            and layer["feather"] == 0.35
            and not layer.get("invert")
            and layer.get("enabled", True),
            "layer state",
        )
        strokes = layer.get("strokes", [])
        if arm == "R":
            check(
                len(strokes) == 1
                and saved is not None
                and {k: v for k, v in strokes[0].items() if k != "erase"} == saved,
                "refinement",
            )
            continue
        if kind == "subject":
            check(not strokes, "unexpected refinement")
            continue
        check(len(strokes) == 1, "stroke count")
        pen = strokes[0]
        check(pen["radius"] == 0.08 and pen["feather"] == 0.35 and not pen.get("erase"), "tool")
        points = np.array(pen["points"])
        check(
            len(points) >= 2 and np.max(np.abs(points[[0, -1]] - [[0.22, 0.28], [0.26, 0.30]])) <= 0.005,
            "pointer placement",
        )
        check(np.max(distance(points[:, 0], points[:, 1], 1)) <= 0.005, "pointer path")
        check(saved is None or saved == pen, "changed stroke")
        return pen
    return saved


def mask_check(mask):
    support = mask >= 128
    area = float(support.mean())
    asymmetric = float(np.mean(support != support[:, ::-1]))
    check(0 < area < 1 and asymmetric > 0.001, "invalid or ellipse mask", area=area, asymmetric=asymmetric)
    return dict(area=area, asymmetric=asymmetric)


def refinement(original, modified, pen):
    check(original.shape == modified.shape, "mask shape")
    h, w = original.shape
    sub = original[int(0.29 * h), int(0.24 * w)] >= 128
    check(pen.get("erase", False) == bool(sub), "refinement mode")
    delta = modified.astype(np.int16) - original
    if sub:
        delta = -delta
    # mask_preview samples its refined grid, so allow a 1-code edge difference.
    peak, n = int(delta.max()), int((delta > 1).sum())
    check(peak >= 4 and n >= 64, "empty refinement", peak=peak, n=n)
    return dict(peak=peak, n=n)


def equal(a, b):
    delta = compare(a, b, None, None)
    check(delta["unequal"] == 0, "different RGB", maximum=delta["max"], unequal=delta["unequal"])
    return dict(maximum=0, unequal=0)


def signal(a, b, brush=False, subject=False, *, zones=False):
    w = weights(a, b)
    height, width = w.shape
    peak, nz = int(w.max()), int(np.count_nonzero(w))
    limit = 256 if a.itemsize == 2 else 4
    stats = dict(peak=peak, nz=nz, pixels=w.size)
    if subject and (peak < limit or not 0.02 <= nz / w.size <= 0.85):
        raise Blind("subject signal", **stats)
    if not zones:
        check(peak >= limit and nz >= 64, "missing signal", **stats)
    if brush:
        x = (np.arange(width) + 0.5) / width
        # Chunk the far-field check even for full-resolution TIFF16.
        far = far_n = near_peak = near_n = 0
        for j in range(0, height, 128):
            band = w[j : j + 128]
            y = (np.arange(j, j + len(band))[:, None] + 0.5) / height
            dist = distance(x, y, height / width)
            outside = dist > 0.08 + max(0.04, 6 / min(height, width))
            if zones:
                inside = band[dist <= 0.08]
                near_peak = max(near_peak, int(inside.max(initial=0)))
                near_n += int(np.count_nonzero(inside))
                far_n += int(np.count_nonzero(band[outside]))
            far = max(far, int(band[outside].max(initial=0)))
        if zones:
            stats.update(near_peak=near_peak, near_n=near_n, far_n=far_n)
            check(near_peak >= limit and near_n >= 64, "missing near signal", far=far, **stats)
        cx, cy = location(w)
        d = float(distance(cx, cy, height / width))
        check(far == 0 and d <= 0.08, "stroke location", far=far, d=d, **stats)
        stats.update(far=far, d=d)
    return stats


def iou(a, b):
    union = int((a | b).sum())
    check(union > 0, "empty overlap")
    return int((a & b).sum()) / union


def follow(original, current, index):
    check(original.shape == current.shape, "subject shape")
    a, b = original > 0, current > 0
    if index == 1:
        aligned = iou(a[:, ::-1], b)
        x = location(original)[0]
        y = location(current)[0]
        stats = dict(aligned=aligned, offset=abs(x - 0.5), mirror_error=abs(x + y - 1), motion=abs(x - y))
        check(
            aligned >= 0.85
            and (stats["offset"] < 0.05 or (stats["mirror_error"] <= 0.06 and stats["motion"] >= 0.08)),
            "mirror",
            **stats,
        )
    else:
        h, w = a.shape
        dx, dy = round(w / 3), round(h / 6)
        b = b[:-dy, :-dx]
        aligned = iou(a[dy:, dx:], b)
        stationary = iou(a[:-dy, :-dx], b)
        stats = dict(aligned=aligned, stationary=stationary)
        check(aligned >= 0.80 and aligned > stationary, "pan", **stats)
    return stats


def surface(images, label, rgb, cold):
    target = ALIASES.get(label, label)
    if cold or label in ALIASES and label != "edit" or label.endswith("3"):
        ref = label if cold else label[0] + "0" if label.endswith("3") else target
        return equal(images[ref], rgb)
    arm, i = target
    if arm == "B":
        means = []
        for k in range(int(i)):
            other = images["B" + str(k)]
            check(rgb.shape == other.shape and rgb.dtype == other.dtype, "blank shape")
            mean = float(np.abs(rgb.astype(np.int32) - other).mean())
            check(mean > (64 if rgb.itemsize == 2 else 64 / 257), "unchanged blank", mean=mean)
            means.append(mean)
        return dict(means=means)
    blank = images["B" + i]
    if arm == "O":
        return signal(rgb, blank, brush=True)
    if arm == "S":
        result = signal(rgb, blank, subject=True)
        if i != "0":
            result.update(follow(weights(images["S0"], images["B0"]), weights(rgb, blank), int(i)))
        if i != "0" and "C" + i in images:
            result["pen"] = signal(images["C" + i], rgb, brush=True)
        return result
    if arm == "R":
        return signal(rgb, images["S0"], brush=True)
    if arm == "E":
        return signal(rgb, images["C0"], brush=True)
    result = dict(total=signal(rgb, blank), subject=signal(rgb, images["O" + i]))
    if "S" + i in images:
        result["pen"] = signal(rgb, images["S" + i], brush=True)
    return result
