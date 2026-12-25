"""Match the 135 short-edge desktop recipe after an upright full open, without crop."""

import math


def film_delta(width, height):
    if not all(type(n) is int and n > 0 for n in (width, height)):
        raise ValueError("dimensions")
    length = 24 * (max(width, height) / min(width, height))
    return {
        "film_stock": "kodak_vision3_50d", "print_stock": "kodak_2383",
        "grain_seed": 211, "auto_exposure": False, "exposure_compensation_ev": 0,
        "grain_active": False, "halation_active": False, "glare_active": False,
        "print_grain_amount": 0, "scan_film": False,
        "film_format_mm": min(200, length) if abs(length - 36) > 0.001 else 36,
        "grain_sublayers_active": False, "halation_renormalize": False,
        "filter_shift_scale": 40, "scanner_unsharp_amount": 0, "preview_long_edge": 2560,
    }


def matched(reference, opened, export, width, height):
    """Compare full resolved parameter sets and the submitted export delta, no file I/O."""
    if not all(type(o) is dict for o in (reference, opened, export)):
        return False
    fixed = film_delta(width, height)
    if reference.keys() != opened.keys() or not export.keys() <= reference.keys():
        return False
    if not fixed.keys() <= opened.keys() or not fixed.keys() - {"preview_long_edge"} <= export.keys():
        return False

    def same(left, right):
        if type(left) in (float, int) and type(right) in (float, int):
            return math.isclose(left, right, rel_tol=0, abs_tol=1e-5)
        return type(left) is type(right) and left == right

    return all(same(reference[k], v) for group in (fixed, opened, export) for k, v in group.items())
