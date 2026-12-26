"""Signed output-code observations for PRun2. O is algebraic, never a rendered optical blank."""

import numpy as np

CHANNELS = "RGB"
CENTRES = (0.24, 0.76)
PAIRS = ("CA", "QA", "CQ", "OA", "CO", "QO")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def radii(height, width):
    y, x = np.indices((height, width), dtype=np.float64)
    x = (x + 0.5) / width
    y = (y + 0.5) / height
    return tuple(np.hypot(x - centre, y - 0.29) for centre in CENTRES)


def regions():
    ldist, rdist = radii(144, 192)
    left, right = ldist <= 0.20, rdist <= 0.20
    far = ~(left | right)
    lc, rc = ldist <= 0.02, rdist <= 0.02
    require(not (left & right).any() and far.sum() == 20706 and lc.sum() == rc.sum() == 35, "areas")
    return {
        "all": np.ones_like(far),
        "L": left,
        "R": right,
        "F": far,
        "L_core": lc,
        "R_core": rc,
        "L_ring": left & ~lc,
        "R_ring": right & ~rc,
    }


def absolute(values):
    """Ascending absolute order statistic at ceil(0.95*n), including all zeros."""
    magnitude = np.abs(values)
    k = (95 * magnitude.size - 1) // 100
    return {
        "mae": int(magnitude.sum(dtype=np.int64)) / magnitude.size,
        "p95": int(np.partition(magnitude, k)[k]),
        "maximum": int(magnitude.max()),
    }


def point(index, width, left, right):
    y, x, c = map(int, np.unravel_index(index, (left.shape[0], width, 3)))
    a, b = int(left[y, x, c]), int(right[y, x, c])
    return {"x": x, "y": y, "channel": CHANNELS[c], "left": a, "right": b, "delta": a - b}


def summarize(left, right, mask):
    """Use row-major source coordinates even for masked zones with holes."""
    a = left[mask].astype(np.int32)
    b = right[mask].astype(np.int32)
    delta = a - b
    locations = np.flatnonzero(mask)
    n = locations.size
    require(n > 0 and delta.shape == (n, 3), "empty or non-RGB region")

    def witness(index):
        return point(3 * locations[index // 3] + index % 3, mask.shape[1], left, right)

    def extremes(values, indices):
        ab = np.abs(values)
        worst = int(ab.argmax())
        if ab[worst] == 0:
            return {"first": None, "worst": None, "ties": 0}
        return {
            "first": witness(indices(int((ab != 0).argmax()))),
            "worst": witness(indices(worst)),
            "ties": int((ab == ab[worst]).sum()),
        }

    channels = {}
    for i, channel in enumerate(CHANNELS):
        values = delta[:, i]
        counts = [int(np.count_nonzero(op)) for op in (values < 0, values == 0, values > 0)]
        channels[channel] = dict(
            counts=counts,
            fractions=[value / n for value in counts],
            signed_mean=int(values.sum(dtype=np.int64)) / n,
            **absolute(values),
            **extremes(values, lambda j, i=i: 3 * j + i),
        )
    maxima = np.abs(delta).max(axis=1)
    changed = int(np.count_nonzero(maxima))
    return dict(
        pixels=n,
        changed=changed,
        fraction=changed / n,
        components=3 * n,
        changed_components=int(np.count_nonzero(delta)),
        rgb=channels,
        max_rgb=absolute(maxima),
        **extremes(delta.ravel(), lambda j: j),
    )


def cancellation(base, local, mask):
    """Count opposing nonzero signs without multiplying two uint16-sized differences."""
    a, b = base[mask].astype(np.int64), local[mask].astype(np.int64)
    opposed = ((a > 0) & (b < 0)) | ((a < 0) & (b > 0))
    full = opposed & (a + b == 0)

    def count(bits):
        return {"components": int(bits.sum()), "rgb": bits.sum(axis=0).tolist()}

    return {
        "components": a.size,
        "per_channel": len(a),
        "opposing": count(opposed),
        "complete": count(full),
    }


def observe(a, c, q):
    """Each endpoint is analyzed independently. No cross-endpoint or image-quality claim."""
    masks = regions()
    for values in (a, c, q):
        require(values.shape == (144, 192, 3), "RGB dimensions")
        require(values.dtype == a.dtype and values.dtype in (np.dtype("u1"), np.dtype("<u2")), "RGB codes")
    images = {key: value.astype(np.int32) for key, value in zip("ACQ", (a, c, q), strict=True)}
    # The opposite stroke stays active elsewhere in the same image. Its common response survives.
    images["O"] = np.where(masks["L"][..., None], images["Q"], images["C"])
    d = {key: images[key[0]] - images[key[1]] for key in PAIRS}
    require(not d["CQ"][masks["F"]].any(), "C/Q far field")
    require(np.array_equal(d["CA"] - d["QA"], d["CQ"]), "same-channel identity")
    require(np.array_equal(d["CA"][masks["F"]], d["QA"][masks["F"]]), "common field")
    opposing = {}
    for arm, side, sign in (("C", "L", 1), ("Q", "R", -1)):
        local = d[arm + "O"]
        require(np.array_equal(d[arm + "A"], d["OA"] + local), "signed sum")
        require(np.array_equal(local, np.where(masks[side][..., None], sign * d["CQ"], 0)), "cross")
        opposing[arm] = {zone: cancellation(d["OA"], local, mask) for zone, mask in masks.items()}
    stats = {
        pair: {zone: summarize(images[pair[0]], images[pair[1]], mask) for zone, mask in masks.items()}
        for pair in PAIRS
    }
    far = stats["CA"]["F"]
    k, n = far["changed"], far["pixels"]
    return {
        "common_far": {
            "changed": k,
            "pixels": n,
            "status": "none" if k == 0 else "all" if k == n else "partial",
        },
        "observations": stats,
        "cancellation": opposing,
    }
