"""Replay a single synthetic process, without starting an engine or opening paths.

Callers supply their own locally captured byte streams. No event, shared-memory
slot or progress frame is admissible in these synchronous cases.
"""

import io
import json
import struct

import cases


def unique(items):
    data = dict(items)
    cases.require(len(data) == len(items), "duplicate header member")
    return data


def reject_constant(_):
    raise ValueError("invalid JSON number")


def frame(stream, request=False):
    def read(length):
        data = stream.read(length)
        cases.require(len(data) == length, "truncated frame")
        return data

    n, size = struct.unpack("<II", read(8))
    cases.require(
        1 < n < 8 * 1024**2 and size in (0, cases.AREA) and not (request and size), "frame length"
    )
    value = json.loads(read(n).decode("utf8"), object_pairs_hook=unique, parse_constant=reject_constant)
    cases.require(type(value) is dict, "header type")
    json.dumps(value, allow_nan=False)
    return value, read(size)


def transcript(role, incoming, outgoing, diagnostics, *, device, photo, models, offsets):
    """Recompute wire evidence only. Check health, exit, cache and bindings separately."""
    left = io.BytesIO(incoming)
    right = io.BytesIO(outgoing)

    def call(expected):
        sent, _ = frame(left, request=True)
        cases.same(sent, expected, "request mismatch")
        return frame(right)

    info, masks, radial = cases.run(role, call, device, photo, models)
    cases.require(not left.read(1) and not right.read(1), "trailing data")
    info["trace"] = cases.execution(info, diagnostics, models[cases.MISSING], models[cases.BROKEN])
    if role in cases.B:
        cases.associate(role, diagnostics, offsets, info["requests"])
    return info, masks, radial
