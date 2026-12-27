"""Complete binary CPU table readback with explicit negative controls. No renderer."""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np
from material_slots import PAIR, S, compact, exact_json, require, shape, strict

SIDE = 65
COUNT = SIDE**3 * 3
HEADER = struct.Struct("<I6f")
TABLE = "f0_p_srgb.lut3d"
MISSING = "no_fixture.lut3d"
FILE_ERROR = "minilab: missing, changed or corrupt table "
DOMAIN_ERROR = "minilab: invalid log-positive domain"
NONFINITE = "minilab: nonfinite payload"
REGULAR = "regular"
F16, F32, DEFAULT = "float16", "float32", "omitted"
OVERFLOW = "overflow_span"
INVERSE = "overflow_inverse"
MAX_F32 = float(np.finfo(np.float32).max)


@dataclass(frozen=True)
class Trial:
    name: str
    dtype: str = F16
    domain: str = REGULAR
    error: str = ""
    audit: str = ""
    side: int = 65
    count: int = COUNT


TRIALS = (
    Trial("half_all"),
    Trial("single", F32),
    Trial("omitted", DEFAULT),
    Trial("tail_repin", F32),
    Trial("tail_stale", F32, error=FILE_ERROR + TABLE, audit="table-hash", side=0, count=0),
    Trial("half_inf", error=NONFINITE),
    Trial("single_nan", F32, error=NONFINITE),
    Trial("missing", error=FILE_ERROR + MISSING, audit="table-missing", side=0, count=0),
    Trial("short", error=FILE_ERROR + TABLE, audit="table-size", side=0, count=0),
    Trial("omitted_half", DEFAULT, error=FILE_ERROR + TABLE, audit="table-size", side=0, count=0),
    Trial(
        "null_dtype",
        "null",
        error="minilab: unsupported dtype '' for " + TABLE,
        audit="entry-dtype",
        side=0,
        count=0,
    ),
    Trial("equal", error=DOMAIN_ERROR, audit="table-header", count=0),
    Trial("normal_min"),
    Trial("normal_max"),
    Trial("span", domain=OVERFLOW),
    Trial("inverse", domain=INVERSE),
)
RED = {
    "equal": (0, 0),
    "normal_min": (0, 2**-126),
    "normal_max": (0, MAX_F32),
    "span": (-3e38, 3e38),
    "inverse": (0, 2**-128),
}


def half():
    # 31,744 positive and 31,744 negative finite encodings, in bit order within sign.
    n = np.arange(COUNT, dtype="<u4") % 63488
    return ((n % 31744) | ((n // 31744) << 15)).astype("<u2")


def gradient():
    return (np.arange(COUNT, dtype="<f4") - np.float32(412000)) * np.float32(2**-20)


def raw_table(t: Trial):
    require(t in TRIALS, "unregistered")
    if t.name == "missing":
        return None
    lo, hi = RED.get(t.name, (-1, 3))
    header = HEADER.pack(65, lo, -0.5, 0.25, hi, 1, 5.25)
    if t.dtype == F32 or t.name == "omitted":
        words = gradient().view("<u4")
        if t.name == "single_nan":
            words[-1] = 0x7FC00001
        if t.name in {"tail_repin", "tail_stale"}:
            words[-1] += 1
    else:
        words = half()
        if t.name == "half_inf":
            words[-1] = 0x7C00
    data = header + words.tobytes()
    return data[:-1] if t.name == "short" else data


def fixture(original, t: Trial, digest):
    """Return synthetic bytes only. Never write or repin installed inputs."""
    require(shape(original) == "ok", "fixture shape")
    doc = strict(original)
    require(set(doc["pairs"]) == {"F0|P", "F1|P", "FA|P"}, "fixture pairs")
    slot = doc["pairs"][PAIR][S]
    require(slot["file"] == TABLE and slot["dtype"] == F16, "fixture only")
    raw = raw_table(t)
    if raw is None:
        slot["file"] = MISSING
    elif t.name == "tail_stale":
        slot["hash"] = digest(raw_table(TRIALS[1]))
    else:
        slot["hash"] = digest(raw)
    if t.dtype == DEFAULT:
        del slot["dtype"]
    else:
        slot["dtype"] = None if t.dtype == "null" else t.dtype
    return compact(doc).encode(), raw


def check_request(row, ident, pair, space, trial=None):
    error = trial.error if trial else ""
    want = {
        "id": ident,
        "request": pair,
        "lookup": pair,
        "film_base": "",
        "paper_base": "",
        "output": space,
        "stage": "load" if error else "selected",
        "error": error,
        "side": trial.side if trial else SIDE,
        "count": trial.count if trial else COUNT,
    }
    require(exact_json(row, want), ("selection", row, want))


def decode(data: bytes, dtype: str, domain=REGULAR):
    require(type(data) is bytes and dtype in {F16, F32, DEFAULT}, "input")
    require(domain in {REGULAR, OVERFLOW, INVERSE}, "class")
    width = 2 if dtype == F16 else 4
    require(len(data) == HEADER.size + width * COUNT, "source length")
    require(struct.unpack_from("<I", data)[0] == SIDE, "source side")
    bounds = np.frombuffer(data, "<f4", count=6, offset=4).reshape(2, 3)
    lo, hi = bounds
    require(np.all(np.isfinite(bounds)) and np.all(lo < hi), "domain endpoints")
    with np.errstate(over="ignore", under="ignore"):
        span = np.subtract(hi, lo, dtype=np.float32)
        inverse = np.divide(np.float32(1), span, dtype=np.float32)
    if domain != REGULAR:
        target = RED["span" if domain == OVERFLOW else "inverse"]
        require(
            data[:28] == HEADER.pack(SIDE, target[0], -0.5, 0.25, target[1], 1, 5.25), "exception endpoints"
        )
    require(
        np.array_equal(np.isposinf(span), [domain == OVERFLOW, False, False]) and np.all(span > 0), "span"
    )
    require(
        np.array_equal(np.isposinf(inverse), [domain == INVERSE, False, False])
        and np.array_equal(inverse == 0, [domain == OVERFLOW, False, False])
        and not np.any(np.signbit(inverse))
        and not np.any(np.isnan(inverse)),
        "inverse",
    )
    words = np.frombuffer(data, "<f2" if width == 2 else "<f4", offset=HEADER.size).astype(
        "<f4", copy=False
    )
    require(np.isfinite(words).all(), "source values")
    return data[:16] + inverse.astype("<f4", copy=False).tobytes(), words


def difference(expected, observed):
    require(
        expected.shape == observed.shape == (COUNT,)
        and expected.dtype == observed.dtype == np.dtype("<f4"),
        "vector",
    )
    a, b = expected.view("<u4"), observed.view("<u4")
    ix = np.flatnonzero(a != b)
    return {
        "changed": int(ix.size),
        "first": int(ix[0]) if ix.size else None,
        "last": int(ix[-1]) if ix.size else None,
        "zero_sign_changes": int(np.count_nonzero(((a ^ b) == 0x80000000) & (expected == 0))),
    }


def verify(data: bytes, got: bytes, dtype: str, domain=REGULAR):
    header, values = decode(data, dtype, domain)
    require(type(got) is bytes and len(got) == HEADER.size + 4 * COUNT, "readback length")
    require(header == got[: HEADER.size], "readback header")
    native = np.frombuffer(got, "<f4", offset=HEADER.size)
    require(np.isfinite(native).all(), "readback values")
    diff = difference(values, native)
    require(not diff["changed"], ("payload", diff))
    bits = native.view("<u4")
    return {
        "checked": COUNT,
        "usable": domain == REGULAR,
        "positive_zero": int(np.count_nonzero(bits == 0)),
        "negative_zero": int(np.count_nonzero(bits == 0x80000000)),
        "lo": list(struct.unpack_from("<3I", header, 4)),
        "inverse": list(struct.unpack_from("<3I", header, 16)),
        "first": bits[:3].tolist(),
        "last": bits[-3:].tolist(),
        "changed": diff["changed"],
        "zero_sign_changes": diff["zero_sign_changes"],
    }
