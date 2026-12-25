"""Offline RAW-02 exclusions. Check declarations separately from the pixel data."""

import re
from math import isfinite

PEAKS = ("warm_peak", "restore_peak", "instrument_peak", "proof_peak", "preview_peak")
COMMON = frozenset(PEAKS) | {
    "frame",
    "size",
    "origin",
    "scope",
    "upright",
    "unscaled",
    "full_resolution",
    "pv",
    "kernel",
    "observation",
    "build",
    "raw_mode",
    "headroom",
    "icc_equal",
    "format",
    "mode",
    "no_film",
}
FILM = {
    "stock": "kodak_vision3_50d",
    "paper": "kodak_2383",
    "seed": 211,
    "auto_exposure": False,
    "grain": False,
    "halation": False,
    "glare": False,
}
DEFAULTS = {
    "stock": "kodak_portra_400",
    "paper": "kodak_portra_endura",
    "seed": 211,
    "auto_exposure": True,
    "grain": True,
    "halation": True,
    "glare": True,
}


def _numbers(values, length, valid):
    return (
        type(values) in (tuple, list)
        and len(values) == length
        and all(valid(n) for n in values)
    )


def _unit(n):
    return type(n) in (int, float) and 0 <= n <= 1


def _match(row, fields):
    return all(type(row.get(k)) is type(v) and row[k] == v for k, v in fields.items())


def check_capture(
    row,
    *,
    frame,
    size,
    pv,
    mode,
    outlet="no_film",
    raw_mode="compatible16",
    target=None,
    tolerance=None,
):
    """Validate one observed arm. Empty means no declared exclusion, never a sign-off."""
    if type(row) is not dict or any(type(k) is not str for k in row):
        return ["record"]
    issues = []
    allowed = set(COMMON)
    if (
        type(frame) is not str
        or not re.fullmatch(r"(?:SYN|F)-[0-9]{2,5}", frame)
        or row.get("frame") != frame
    ):
        issues.append("frame")
    if (
        not all(
            _numbers(v, 2, lambda n: type(n) is int and n > 0)
            for v in (size, row.get("size"))
        )
        or tuple(size) != tuple(row["size"])
        or not _numbers(row.get("origin"), 2, lambda n: type(n) is int and n == 0)
        or row.get("scope") != "full_frame"
        or any(
            row.get(k) is not True for k in ("upright", "unscaled", "full_resolution")
        )
    ):
        issues.append("geometry")
    if (
        type(pv) is not int
        or pv not in (1, 2)
        or raw_mode not in ("compatible16", "headroom")
        or not _match(
            row,
            {
                "pv": pv,
                "kernel": "RCD" if pv == 2 else "Malvar",
                "build": "observed",
                "observation": "dispatch",
                "raw_mode": raw_mode,
                "headroom": raw_mode == "headroom",
            },
        )
    ):
        issues.append("route")
    if not _match(row, {"icc_equal": True, "format": "sRGB TIFF16"}):
        issues.append("output")
    if mode not in ("default", "neutral", "recovery") or row.get("mode") != mode:
        issues.append("mode")
    if outlet not in ("no_film", "film", "default") or row.get("no_film") is not (
        outlet == "no_film"
    ):
        issues.append("outlet")
    if (mode == "default") != (outlet == "default"):
        issues.append("default")
    if outlet in ("film", "default"):
        recipe = FILM if outlet == "film" else DEFAULTS
        allowed.update(recipe)
        if not _match(row, recipe):
            issues.append(outlet)
    if mode == "default" and raw_mode != "compatible16":
        issues.append("default_route")
    if mode in ("neutral", "recovery"):
        allowed.add("white_gray_matched")
        if row.get("white_gray_matched") is not True:
            issues.append("neutral")
    if mode == "recovery":
        allowed.update(("target", "luminance"))
        values = row.get("luminance")
        if (
            not _unit(tolerance)
            or tolerance == 1
            or not all(
                _numbers(v, 3, _unit) for v in (target, row.get("target"), values)
            )
            or tuple(row["target"]) != tuple(target)
            or not target[0] < target[1] < target[2]
            or any(abs(x - y) > tolerance for x, y in zip(values, target))
        ):
            issues.append("recovery")
    for key in PEAKS:
        peak = row.get(key)
        if (
            type(peak) is not int
            or not 0 <= peak <= 65535
            or (peak and (key != "preview_peak" or pv != 1))
        ):
            issues.append(key)
    if row.keys() - allowed:
        issues.append("unexpected_fields")
    return issues


# The public file is a record of this stopped study only. A future successful
# campaign needs a separate evidence contract and independent review.
MISSING = ["3584x2560_50D+2383", "7040x4704_50D+2383", "default", "recovery"]
PROHIBITED = [
    "quality_superiority",
    "full_replacement",
    "desktop_parity",
    "external_ranking",
    "B5_signoff",
]
CASES = [
    (512, 384, "no_film"),
    (3584, 2560, "no_film"),
    (7040, 4704, "no_film"),
    (512, 384, "50D+2383"),
]


def _fields(obj, keys):
    if type(obj) is not dict or obj.keys() != set(keys.split()):
        raise ValueError("fields")


def _integers(obj, keys):
    _fields(obj, keys)
    if any(type(n) is not int or n < 0 for n in obj.values()):
        raise ValueError("integer")


def _stopped(resource):
    _fields(resource, "stock_full_film research_heap real_photo_runs stops")
    if not _match(
        resource,
        {
            "stock_full_film": "not_admitted",
            "research_heap": "synthetic_only",
            "real_photo_runs": 0,
        },
    ):
        return False
    drain, monitor, idle = resource["stops"]
    _fields(drain, "stage idle limit peak tail")
    _fields(monitor, "stage gap_s")
    _fields(idle, "stage points time_s cpu_pct required_below_pct vram_min vram_max")
    if [s["stage"] for s in (drain, monitor, idle)] != [
        "synthetic_drain",
        "monitor",
        "host_free_admission",
    ]:
        return False
    if any(type(drain[k]) is not int for k in ("idle", "limit", "peak", "tail")):
        return False
    if any(
        type(idle[k]) is not int
        for k in ("points", "vram_min", "vram_max", "required_below_pct")
    ):
        return False
    if any(
        type(n) not in (int, float) or not isfinite(n)
        for n in (monitor["gap_s"], idle["cpu_pct"], idle["time_s"])
    ):
        return False
    return (
        0 < drain["idle"] == drain["limit"] - 128
        and drain["limit"] < drain["tail"] <= drain["peak"]
        and monitor["gap_s"] > 1
        and idle["points"] > 0
        and 0 < idle["time_s"] < 10
        and 0 < idle["vram_min"] <= idle["vram_max"]
        and idle["required_below_pct"] == 40
        and 40 <= idle["cpu_pct"] <= 100
    )


def _case(row, expected):
    width, height, outlet = expected
    keys = "width height outlet scope stock_compared pv1 pv2 vram_mib"
    if width == 3584:
        keys += " vma_nonlocal_peak_bytes"
        peaks = row["vma_nonlocal_peak_bytes"]
        _integers(peaks, "pv1 pv2")
        if not all(0 < n <= 7168 * 2**20 for n in peaks.values()):
            return False
    _fields(row, keys)
    if not _match(
        row,
        {
            "width": width,
            "height": height,
            "outlet": outlet,
            "scope": "full_frame",
            "stock_compared": width != 7040,
        },
    ):
        return False
    v = row["vram_mib"]
    _integers(v, "idle peak end")
    if not (
        0 < v["idle"] <= 3415
        and v["idle"] <= v["peak"] <= v["idle"] + 2560
        and 0 < v["end"] <= min(v["peak"], v["idle"] + 128)
    ):
        return False
    for pv in ("pv1", "pv2"):
        a = row[pv]
        _integers(a, "l1 over peak proof_peak")
        if a["proof_peak"] or (pv == "pv2" and any(a.values())):
            return False
        n = width * height
        peak, over = a["peak"], a["over"]
        if over > n or peak > 65535 or (peak >= 514) != (over > 0):
            return False
        low = peak + 514 * max(0, over - 1)
        high = 3 * (over * peak + (n - over) * min(peak, 513))
        if not low <= a["l1"] <= high:
            return False
    return True


def check_summary(data):
    """Check the stopped-batch schema and consistency, not the truth of input measurements."""
    try:
        _fields(
            data,
            "product_eligible verdict engineering_parity resource_feasibility quality_evidence "
            "external_benchmark prohibited_claims synthetic_host baselines "
            "per_process_drain_verified missing_synthetic_stages",
        )
        if (
            not _match(
                data,
                {
                    "product_eligible": False,
                    "verdict": "NOT_SUBSTITUTABLE",
                    "per_process_drain_verified": False,
                    "engineering_parity": "synthetic_host_only",
                    "quality_evidence": "unverified",
                },
            )
            or data["baselines"] != {"research": "ef9a98e", "main": "824f5f5"}
            or data["prohibited_claims"] != PROHIBITED
            or data["missing_synthetic_stages"] != MISSING
            or data["external_benchmark"]
            != dict.fromkeys(
                ("Lightroom Classic", "Capture One", "DxO PhotoLab"),
                "DEFERRED_EXTERNAL",
            )
        ):
            return ["claims"]
        if not _stopped(data["resource_feasibility"]):
            return ["stops"]
        if not all(
            _case(row, case)
            for row, case in zip(data["synthetic_host"], CASES, strict=True)
        ):
            return ["synthetic_host"]
    except (KeyError, ValueError, TypeError, OverflowError):
        return ["schema"]
    return []
