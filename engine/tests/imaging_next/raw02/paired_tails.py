"""RAW-02C. Compare two already registered, full-size, sRGB TIFF16 arrays.

Only the caller can bind the exposure, recipe, field of view and ICC. The
registration veto cannot certify those. Nothing here searches for input files.
"""
import numpy as np

from compare import rgb
from native import registration

TARGET = (0.10, 0.46, 0.90)
TOLERANCE = 0.03


def levels(image):
    """Encoded luma, not scene luminance. Count endpoints even on a target hit."""
    rgb(image, np.uint16)
    r, g, b = image.transpose(2, 0, 1)
    y = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 65535
    values = np.quantile(y, (0.05, 0.50, 0.95)).tolist()
    return {
        "target_levels": values,
        "in_target": all(abs(v - t) <= TOLERANCE for v, t in zip(values, TARGET)),
        "pixels": y.size,
        "clip": int(np.count_nonzero(image.max(axis=2) == 65535)),
        "black": int(np.count_nonzero(image.max(axis=2) == 0)),
    }


def compare_registered(reference, candidate):
    """Keep shared endpoints separate from new and cleared ones at the same sites."""
    alignment = registration(reference, candidate)
    a, b = reference.max(axis=2), candidate.max(axis=2)
    changes = {}
    for name, endpoint in (("clip", 65535), ("black", 0)):
        before, after = a == endpoint, b == endpoint
        shared = int(np.count_nonzero(before & after))
        changes[name] = {
            "both": shared,
            "reference_only": int(np.count_nonzero(before)) - shared,
            "candidate_only": int(np.count_nonzero(after)) - shared,
        }
    return {"registration": alignment, "endpoints": changes}
