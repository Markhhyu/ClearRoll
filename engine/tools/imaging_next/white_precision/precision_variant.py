"""Pure transform of the pinned M source, reusing #421's fields intervention."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

_PARENT = Path(__file__).resolve().parents[1] / "white_key/variant.py"
_spec = importlib.util.spec_from_file_location("white_key_variant", _PARENT)
_parent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_parent)

ARMS = ("fields", "precise")
FIELDS_SHA = "b6eddab0d54c3ce5f74d8df556210d9a96431c385292761f19c71f1719bc95f3"
_OLD = b"""        std::snprintf(buf, sizeof buf, "|c%s,%.17g,%.17g,%.17g", compress.algorithm.c_str(),
                      compress.knee[0], compress.knee[1], compress.knee[2]);
        key += buf;"""
_PRECISE = b"""        static_assert(sizeof(double) == 8);
        key += "|c:" + std::to_string(compress.algorithm.size()) + ":";
        key += compress.algorithm;
        for (const double& value : compress.knee)
            key.append(reinterpret_cast<const char*>(&value), sizeof(value));"""


def render(source: bytes, arm: str) -> bytes:
    if arm not in ARMS:
        raise ValueError("unknown precision arm")
    fields = _parent.render(source, "fields")
    raw = fields.replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != FIELDS_SHA or raw.count(_OLD) != 1:
        raise ValueError("fields drift")
    if arm == "fields":
        return fields
    result = raw.replace(_OLD, _PRECISE)
    return result if fields == raw else result.replace(b"\n", b"\r\n")
