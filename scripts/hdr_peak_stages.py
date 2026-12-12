#!/usr/bin/env python3
"""Separate code rounding, gain JPEG and decoder differences in the WP-3J control."""
import numpy as np
from PIL import Image

from hdr_map_scale import gain_codes, measure
from hdr_peak import LIMIT, read_rgb
from hdr_readback import linear_base, read_profile, reconstruct


def validate(target, *planes):
    if (target.ndim != 3 or target.shape[2] != 3 or not target.size
            or any(p.shape != target.shape or not np.isfinite(p).all() for p in (target, *planes))):
        raise ValueError("expected matching finite RGB planes")


def recover(target, base, codes, stored):
    """Hold the encoder's base, offset and unrounded endpoints fixed for both reads."""
    validate(target, base, codes, stored)
    if codes.dtype != np.uint8 or stored.dtype != np.uint8:
        raise ValueError("expected RGB8 gain codes")
    offset = 1 / 64
    intent = np.clip(target, 0, LIMIT).astype("<f2").astype(float)
    stops = np.log2((intent + offset) / (base + offset))
    low = stops.min(axis=(0, 1))
    span = stops.max(axis=(0, 1)) - low
    if not np.all(span > 0):
        raise ValueError("no usable gain range")
    if not np.array_equal(codes, np.rint(255 * (stops - low) / span)):
        raise ValueError("codes differ from the encoding control")

    def decode(values):
        gain = np.exp2(low + (values.astype(float) / 255) * span)
        # Match the precision of the independent ISO read. Double round-off at
        # an exact endpoint of 4 must not turn into a spurious overflow.
        return ((base + offset) * gain - offset).astype(np.float32)

    return decode(codes), decode(stored)


def trace(target, codes, jpeg, iso, native):
    """One four-bit overflow history per pixel. Consecutive readers can disagree."""
    validate(target, codes, jpeg, iso, native)
    source = target.max(axis=2) > LIMIT
    goal = np.clip(target.astype(float), 0, LIMIT)
    result = {}
    groups = {"source_over": source, "source_within": ~source}
    for key, mask in groups.items():
        result[key] = dict(pixels=int(mask.sum()))
    history = np.zeros_like(source, dtype=np.uint8)
    previous = np.zeros_like(source)
    for name, rgb in (("codes", codes), ("jpeg", jpeg), ("iso", iso), ("native", native)):
        current = rgb.max(axis=2) > LIMIT
        history = (history << 1) | current
        error = np.abs(rgb - goal).sum(axis=2)
        for key, mask in groups.items():
            result[key][name] = dict(over=int((current & mask).sum()),
                                     entered=int((current & ~previous & mask).sum()),
                                     left=int((previous & ~current & mask).sum()),
                                     l1=float(error[mask].sum()))
        previous = current
    for key, mask in groups.items():
        counts = np.bincount(history[mask], minlength=16)
        result[key]["histories"] = {f"{i:04b}": int(n) for i, n in enumerate(counts) if n}
    return result


def read_stages(folder, target, codes, control):
    from host_hdr_feasibility import ycbcr_linear

    with Image.open(folder / "pair.jpg") as base, Image.open(folder / "pair.jpg") as gain:
        info, encoding = read_profile(base, gain)
        if (encoding != "RGB" or info.weight(LIMIT) != 1 or not np.all(info.gamma == 1)
                or not np.all(info.base_offset == 1/64) or not np.all(info.alternate_offset == 1/64)):
            raise ValueError("expected the WP-3J RGB profile")
        stored = np.asarray(gain)
        rounded, jpeg = recover(target, ycbcr_linear(base), codes, stored)
        iso = reconstruct(linear_base(np.asarray(base)), stored, info, 1)
    native = read_rgb(folder / "decoded.raw", target.shape)
    groups = trace(target, rounded, jpeg, iso, native)
    if sum(g["native"]["over"] for g in groups.values()) != control["decoded_over_four"]:
        raise ValueError("native control mismatch")
    return dict(control=control, **groups)


def evaluate(app, folder, target):
    """Vary gain JPEG quality only. Never feed corrected codes into the next run."""
    codes = gain_codes(folder, target)
    results = {}
    expected = None
    for quality in (95, 100):
        control, meta = measure(app, folder, target, codes, 1, quality=quality)
        if expected is not None and meta != expected:
            raise ValueError("gain metadata changed between qualities")
        expected = meta
        results[f"q{quality}"] = read_stages(folder, target, codes, control)
    return results
