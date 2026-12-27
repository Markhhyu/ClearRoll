"""Visible output codes only. The caller authenticates the cohort, surfaces and active GPU paths."""

import numpy as np

import print_math as pm
import print_measures as mm

MAIN = {"TA", "TC", "TQ", "UB", "TB"}
FULL = MAIN | {"US", "TS", "UF", "TF"}


def _decode(surface, key, data):
    scalar, channels = pm.FORMATS[surface]
    size = 144 * 192 * channels * np.dtype(scalar).itemsize
    mm.require(type(data) is bytes and len(data) == size, f"{key} native bytes")
    code = np.frombuffer(data, scalar).reshape(144, 192, channels)
    if channels == 4:
        mm.require((code[..., 3] == np.iinfo(scalar).max).all(), f"{key} alpha")
    return code[..., :3].astype(np.int32)


def _equal(label, left, right):
    mismatch = left != right
    if mismatch.any():
        witness = mm.point(int(mismatch.argmax()), 192, left, right)
        raise ValueError(f"{label} visible drift {witness}")


def _historical(surface, images):
    a, c, q = (images[arm] for arm in "ACQ")
    mm.require((a != c).any() and (a != q).any(), "inactive anchor contrast")
    check = pm.ck.response(c, q)
    centres = check["centres"]
    delta = c - q
    values = (
        int(np.any(delta, axis=2).sum()),
        int(np.count_nonzero(delta)),
        int(np.abs(delta).max()),
        *(round(point["mean_delta_green"], 3) for point in centres),
    )
    mm.require(values == (pm.OLD8 if surface == "proof" else pm.OLD16), "historical C/Q contrast")
    shift = np.array([point["xy"] for point in centres]) - [[0.24, 0.29], [0.76, 0.29]]
    check["max_axis_error"] = float(np.abs(shift).max())
    mm.require(check["max_axis_error"] <= 0.000122, "historical C/Q centre")
    return check


def analyze(surface, anchors, samples):
    """Compare one 192x144 endpoint using already unpacked little-endian pixels.

    Pass X as A/C/Q, and either all five main samples or all nine samples.
    Missing or inconsistent controls raise ValueError. A negative scientific
    result retains the full observations and sets visible_pass to False.
    """
    mm.require(type(surface) is str and surface in pm.FORMATS, "surface")
    mm.require(type(anchors) is dict and anchors.keys() == set("ACQ"), "anchor set")
    mm.require(type(samples) is dict and samples.keys() in (MAIN, FULL), "sample set")
    mechanism = samples.keys() == FULL
    images = {key: _decode(surface, key, data) for key, data in anchors.items()}
    shots = {key: _decode(surface, key, data) for key, data in samples.items()}
    for arm in "ACQ":
        _equal(f"T{arm}/X{arm}", shots["T" + arm], images[arm])
    for arm in "BSF" if mechanism else "B":
        images[arm] = shots["T" + arm]
        _equal(f"T{arm}/U{arm}", images[arm], shots["U" + arm])
    if mechanism:
        _equal("B/S", images["B"], images["S"])
    history = _historical(surface, images)
    masks = mm.regions()
    pairs = ("BA", "CB", "QB", "CA", "QA", "CQ")
    if mechanism:
        pairs += ("BS", "SF", "FA")
    d = {pair: images[pair[0]] - images[pair[1]] for pair in pairs}
    _equal("C/Q identity", d["CQ"], d["CA"] - d["QA"])
    if mechanism:
        _equal("mechanism identity", d["BA"], d["BS"] + d["SF"] + d["FA"])
    for arm in "CQ":
        _equal(f"{arm}/A identity", d[arm + "A"], d["BA"] + d[arm + "B"])
    observations = {
        pair: {zone: mm.summarize(images[pair[0]], images[pair[1]], mask) for zone, mask in masks.items()}
        for pair in pairs
    }
    cancellation = {
        arm: {zone: mm.cancellation(d["BA"], d[arm + "B"], mask) for zone, mask in masks.items()}
        for arm in "CQ"
    }
    local = {}
    for arm, own, other in (("C", "L_core", "R_core"), ("Q", "R_core", "L_core")):
        stats = observations[arm + "B"]
        far = stats["F"]  # F means the common far field in region keys only.
        green = stats[own]["rgb"]["G"]["signed_mean"]
        local[arm] = {
            "own_mean_green": green,
            "other_mean_green": stats[other]["rgb"]["G"]["signed_mean"],
            "direction_pass": green < 0,
            "far_pass": far["max_rgb"]["maximum"] == 0,
            "far_changed": far["changed"],
            "far_pixels": far["pixels"],
            "far_maximum": far["max_rgb"]["maximum"],
            "far_worst": far["worst"],
        }
    direction = all(location["direction_pass"] for location in local.values())
    far_pass = all(location["far_pass"] for location in local.values())
    return {
        "surface": surface,
        "channel_bits": 8 if surface == "proof" else 16,
        "mechanism_included": mechanism,
        "scope": "visible codes only",
        "difference": "first minus second, native code",
        "counts_order": ["negative", "zero", "positive"],
        "historical": history,
        "observations": observations,
        "cancellation": cancellation,
        "local": local,
        "direction_pass": direction,
        "far_pass": far_pass,
        "visible_pass": direction and far_pass,
    }
