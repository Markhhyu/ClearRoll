"""Native-frame, same-position diagnostics. For local, paired H/K/O use only."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent/"raw02k"))
import raw02k_photo as photo


NAMES = ("low_texture", "floor", "bright")
SIZE = photo.SIDE


def _check(image):
    if (not isinstance(image, np.ndarray) or image.dtype != np.uint16 or image.ndim != 3 or
            image.shape[2] != 3 or min(image.shape[:2]) < SIZE):
        raise ValueError("RGB16 at native size required")


def _low(y):
    return (y >= .02) & (y < .18)


def _texture(y):
    valid = _low(y)
    return float((abs(np.diff(y, axis=1)) * (valid[:, 1:] & valid[:, :-1])).mean())


def extra_boxes(reference):
    """Rank on H only. Ties keep the earliest full tile in raster order."""
    _check(reference)
    h, w = reference.shape[:2]
    ranks = {}
    for y in range(0, h-SIZE+1, SIZE):
        for x in range(0, w-SIZE+1, SIZE):
            tile = reference[y:y+SIZE, x:x+SIZE]
            v = photo.diag.luma(tile)
            ranks[x, y] = ((_texture(v),), (int((tile.max(axis=2) == 0).sum()), int((v < .02).sum())),
                           (int((v >= .85).sum()), float(np.percentile(v, 99))))
    result = {}
    for i, name in enumerate(NAMES):
        at = max(ranks, key=lambda p: ranks[p][i])
        result[name] = [*at, SIZE, list(ranks[at][i])]
    return result


def texture(images):
    """Use the same horizontal and vertical H-derived edge masks for all arms."""
    planes = {k: photo.diag.luma(v) for k, v in images.items()}
    mask = _low(planes["H"])
    count = 0
    sums = dict.fromkeys("HKO", 0.)
    optical = dict.fromkeys("HK", 0.)
    for axis, valid in enumerate((mask[1:] & mask[:-1], mask[:, 1:] & mask[:, :-1])):
        count += int(valid.sum())
        signed = {t: np.diff(y, axis=axis)[valid] for t, y in planes.items()}
        for t in "HKO":
            sums[t] += float(abs(signed[t]).sum())
        for t in "HK":
            optical[t] += float(abs(signed[t]-signed["O"]).sum())
    return dict(edges=count, mean_abs_step={k: v/count if count else None for k, v in sums.items()},
                mean_step_error_to_optical={k: v/count if count else None for k, v in optical.items()},
                retention=sums["K"]/sums["H"] if sums["H"] else None)


def bands(images):
    """Full-frame paired cohorts. Black means all three channels zero."""
    names = ("black", "below_002", "at_least_085")
    totals = {name: {k: 0 for k in ("H", "K", "O", "retained", "entered", "left", "rgb_changed")}
              for name in names}
    shifts = {name: dict(signed=0., absolute=0., H_to_optical=0., K_to_optical=0.) for name in names}
    for i in range(0, len(images["H"]), 128):
        rows = {k: v[i:i+128] for k, v in images.items()}
        y = {k: photo.diag.luma(v) for k, v in rows.items()}
        changed = (rows["H"] != rows["K"]).any(axis=2)
        for name in names:
            if name == "black":
                masks = {k: a.max(2) == 0 for k, a in rows.items()}
            else:
                masks = {k: (v < .02 if name == "below_002" else v >= .85) for k, v in y.items()}
            h, k = masks["H"], masks["K"]
            for key, m in dict(**masks, retained=h & k, entered=k & ~h, left=h & ~k,
                               rgb_changed=changed & h).items():
                totals[name][key] += int(m.sum())
            if h.any():
                step = y["K"][h]-y["H"][h]
                shifts[name]["signed"] += float(step.sum())
                shifts[name]["absolute"] += float(abs(step).sum())
                for t in "HK":
                    shifts[name][t+"_to_optical"] += float(abs(y[t][h]-y["O"][h]).sum())
    for name, result in totals.items():
        n = result["H"]
        if result["retained"]+result["left"] != n or result["retained"]+result["entered"] != result["K"]:
            raise ValueError("band counts")
        result["means_on_H"] = {k: v/n if n else None for k, v in shifts[name].items()}
    return totals


def check(images, boxes):
    if set(images) != set("HKO") or set(boxes) != set(NAMES):
        raise ValueError("arm or region missing")
    for img in images.values():
        _check(img)
        if img.shape != images["H"].shape:
            raise ValueError("unaligned frame")
    if boxes != extra_boxes(images["H"]):
        raise ValueError("different H selection")
    regions = {}
    for name in NAMES:
        tiles = {t: photo.crop(img, boxes[name]) for t, img in images.items()}
        q = {t: photo.diag.luma(tile) for t, tile in tiles.items()}
        regions[name] = dict(metrics={t: photo.diag.region(v) for t, v in tiles.items()},
                             mae_to_optical={t: float(abs(q[t]-q["O"]).mean()) for t in "HK"},
                             bands=bands(tiles), texture=texture(tiles))
    return dict(full=bands(images), regions=regions,
                different_extra_boxes=len({tuple(box[:2]) for box in boxes.values()}))
