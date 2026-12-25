"""Check declarations independently of the array diagnostics. No product decisions here."""

import re
from math import isfinite


def _positive(value):
    return type(value) is int and value > 0


def _finite(value):
    return type(value) is int or type(value) is float and isfinite(value)


def _text(value):
    return (
        type(value) is str and re.fullmatch(r"(?:SYN|F)-[0-9]{2,5}", value) is not None
    )


def check_capture(row, *, frame, size, pv, mode, target=None, tolerance=None):
    """Return reasons for exclusion. Use independent expected values, never inferred defaults."""
    if not isinstance(row, dict):
        return ["record"]
    issues = []
    if not _text(frame) or frame != row.get("frame"):
        issues.append("frame")
    if (
        not isinstance(size, (tuple, list))
        or len(size) != 2
        or not all(map(_positive, size))
        or row.get("size") != size
        or not all(map(_positive, row["size"]))
        or row.get("scope") != "full_frame"
        or row.get("origin") != [0, 0]
        or not all(type(n) is int for n in row["origin"])
        or any(
            row.get(k) is not True for k in ("upright", "unscaled", "full_resolution")
        )
    ):
        issues.append("geometry")
    if (
        not _positive(pv)
        or pv not in (1, 2)
        or not _positive(row.get("pv"))
        or row["pv"] != pv
        or row.get("kernel") != ("RCD" if pv == 2 else "Malvar")
        or row.get("build") != "observed"
        or row.get("observation") != "dispatch"
        or row.get("raw_mode") != "compatible16"
        or row.get("headroom") is not False
    ):
        issues.append("route")
    if row.get("icc_equal") is not True or row.get("format") != "sRGB TIFF16":
        issues.append("output")
    if (
        mode not in ("default", "neutral", "recovery", "film")
        or row.get("mode") != mode
    ):
        issues.append("mode")
    if mode in ("neutral", "recovery") and (
        row.get("no_film") is not True or row.get("white_gray_matched") is not True
    ):
        issues.append("neutral")
    if mode == "recovery":
        # Values are measured normalized luminances, ordered shadow, grey, highlight.
        values = row.get("luminance")

        tol = tolerance
        if (
            row.get("target") != target
            or not _finite(tol)
            or not 0 <= tol < 1
            or not all(
                isinstance(v, list)
                and len(v) == 3
                and all(_finite(x) and 0 <= x <= 1 for x in v)
                for v in (values, target)
            )
            or not target[0] < target[1] < target[2]
            or any(abs(x - y) > tol for x, y in zip(values, target))
        ):
            issues.append("recovery")
    if mode == "film" and (
        row.get("stock") != "kodak_vision3_50d"
        or row.get("paper") != "kodak_2383"
        or not _positive(row.get("seed"))
        or row["seed"] != 211
        or any(
            row.get(k) is not False
            for k in ("no_film", "grain", "halation", "glare", "auto_exposure")
        )
    ):
        issues.append("film")
    for key in (
        "warm_peak",
        "restore_peak",
        "instrument_peak",
        "proof_peak",
        "preview_peak",
    ):
        peak = row.get(key)
        if (
            type(peak) is not int
            or not 0 <= peak <= 65535
            or (peak and (key != "preview_peak" or pv != 1))
        ):
            issues.append(key)
    return issues
