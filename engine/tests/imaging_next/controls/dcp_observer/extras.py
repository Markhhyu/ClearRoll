"""Extra gates for the RAW-04 observer only. No host or fixture I/O."""

from __future__ import annotations

import math
import struct

KERNELS = [
    "spk_bayer_" + x
    for x in (
        "highlights",
        "rcd_direction",
        "rcd_green",
        "rcd_opposite",
        "rcd_rgb_strip",
        "chroma_defringe",
    )
]
OBSERVATIONS = {
    "G0": (True,),
    "C0": (False,),
    "Cplus": (False,),
    "Gplus": (False,),
    "Gz": (True,),
    "Gw": (False,),
    "R": (True, False, True, True),
}


def require(test, msg):
    if not test:
        raise ValueError(msg)


def words(values):
    """Reconstruct the little-endian float words, including the sign of zero."""
    try:
        return list(struct.unpack(f"<{len(values)}I", struct.pack(f"<{len(values)}f", *values)))
    except (struct.error, OverflowError) as error:
        raise ValueError("float32 overflow") from error


def vector(row, name, key, n):
    vals = row.get(name)
    bits = row.get(key)
    require(
        type(vals) is list
        and len(vals) == n
        and all(type(x) in (int, float) and abs(x) <= 3.4028235e38 and math.isfinite(x) for x in vals),
        name,
    )
    require(
        type(bits) is list
        and len(bits) == n
        and all(type(v) is int and 0 <= v <= 0xFFFFFFFF for v in bits)
        and words(vals) == bits,
        key,
    )
    return bits


def check_extra(row, arm, i):
    """Called after dcp_evidence checks labels, profile, matrix rank and full output bytes."""
    require(arm in OBSERVATIONS and type(i) is int and 0 <= i < len(OBSERVATIONS[arm]), "arm")
    gpu = OBSERVATIONS[arm][i]
    expected = {
        "i": i,
        "source_revision": i,
        "bayer": gpu,
        "rcd": int(gpu),
        "malvar": 0,
        "cpu": int(not gpu),
        "algorithm": "" if gpu else "ahd",
        "interpolations": int(not gpu),
        "warnings": 0,
        "cpu_upload": not gpu,
        "ahd_tiles": int(not gpu),
        "kernels": KERNELS if gpu else [],
        "flip": 0 if gpu else -1,
        "cfa_packed": 0x02010100 if gpu else 0,
    }
    for key, v in expected.items():
        require(type(row.get(key)) is type(v) and row[key] == v, key)
    wb = vector(row, "wb", "wb_u32", 4)
    mat = vector(row, "matrix", "matrix_u32", 9 if gpu else 12)
    params = vector(row, "bayer_parameters", "params_u32", 22 if gpu else 0)
    require(all(0 < x < 0x7F800000 for x in wb), "non-positive WB")
    if gpu:
        require(wb == words([1.0] * 4), "RGGB neutral gains")
        require(params[:8] == words([0.0] * 4 + [1.0 / 65535] * 4), "black and scale")
        require(params[8:17] == mat, "uploaded matrix")
        require(params[17:] == words([1.0] + [65535.0] * 4), "restore and white")
    return "gpu" if gpu else "cpu", (tuple(wb), tuple(mat), tuple(params))


def extend(refs, arm, rows):
    """Keep same-path floating-point words fixed, never equate CPU and GPU WB slots."""
    require(arm in OBSERVATIONS and len(rows) == len(OBSERVATIONS[arm]), "installations")
    for i, row in enumerate(rows):
        key, bits = check_extra(row, arm, i)
        require(refs.setdefault(key, bits) == bits, "effective parameters changed on " + key)
