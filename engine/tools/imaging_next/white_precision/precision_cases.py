"""The only new inputs are internal compress specs at the CPU table boundary."""
from __future__ import annotations

import hashlib
import math
import re
import struct

DRIVER_SHA = "d7d962469f3b8a087a56329e7e85aec7b53cd0225f944cd600b48c8b23ad7ab9"
I = (0.00012345678901234567, 0.98765432101234567, 6.12345678901211)
LATE = dict(I=I[2], J=6.12345678901219, K=6.12345678901213,
            L=6.12345678901215, M=6.12345678901217)
HISTORIES = ("JIJ", "IPI", "PIP", "IQI", "QIQ", "IRI", "RIR", "nullbyte", "prefix", "zero",
             "offknee", "IJKLIMIJ")
MEASURE = """
        Json bits = Json::array();
        for (double value : k) {
            char word[17];
            std::snprintf(word, sizeof word, "%016llx",
                          static_cast<unsigned long long>(std::bit_cast<std::uint64_t>(value)));
            bits.push(Json(std::string(word)));
        }
        std::string hex;
        for (unsigned char ch : gamut.algorithm) {
            hex += "0123456789abcdef"[ch >> 4];
            hex += "0123456789abcdef"[ch & 15];
        }
        row.set("knee_bits", std::move(bits));
        row.set("algorithm_hex", Json(hex));
        row.set("algorithm_size", Json(double(gamut.algorithm.size())));"""
OVERRIDE = """
        if (spec.has("probe")) {
            const auto& probe = spec.at("probe");
            auto& compression = p.io.input_gamut_compress;
            compression.active = probe.at("active").as_bool();
            compression.algorithm = probe.at("algorithm").as_string();
            const auto& values = probe.at("knee").items();
            need(values.size() == 3, "three knee values");
            for (size_t i = 0; i < 3; ++i) {
                need(values[i].is_number() && std::isfinite(values[i].as_double()), "finite knee");
                compression.knee[i] = values[i].as_double();
            }
        }"""


def driver(source: bytes) -> bytes:
    raw = source.replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != DRIVER_SHA:
        raise ValueError("not the #421 driver")
    for anchor, extra in ((b'#include "blob.hpp"', "\n#include <cstdint>"),
                          (b'        controls(p, field("mode"));', OVERRIDE),
                          (b'        const auto& k = gamut.knee;', MEASURE)):
        if raw.count(anchor) != 1:
            raise ValueError("driver anchor")
        raw = raw.replace(anchor, anchor + extra.encode())
    raw = raw.replace(b"char text[160], key[64];", b"char text[256], key[64];")
    raw = raw.replace(b"std::snprintf(text, sizeof text, fmt,", b"const int n = std::snprintf(text, sizeof text, fmt,")
    raw = raw.replace(b"std::snprintf(key, sizeof key, fmt,",
                      b'need(n > 0 && size_t(n) < sizeof text, "full representation");\n'
                      b"        std::snprintf(key, sizeof key, fmt,")
    return raw


def vector(letter):
    if letter in LATE:
        return [*I[:2], LATE[letter]]
    index = "PQR".index(letter)
    values = list(I)
    values[index] = math.nextafter(values[index], math.inf)
    return values


def probe(name, letter):
    active, algorithm, knee = True, "xy", list(I)
    if name == "nullbyte":
        algorithm = "xy" if letter == "A" else "xy\0tail"
    elif name == "prefix":
        algorithm = "x" * 96 + letter
    elif name == "zero":
        knee[0] = 0.0 if letter == "A" else -0.0
    elif name == "offknee":
        active = False
        if letter == "B":
            algorithm, knee = "changed", [0.1, 0.99, 4.0]
    else:
        knee = vector(letter)
    return {"active": active, "algorithm": algorithm, "knee": knee}


def extend(cases):
    if len(cases) != 30 or cases[-1]["id"] != "knee" or sum(len(c["steps"]) for c in cases) != 112:
        raise ValueError("prior cases")
    template = cases[-1]["steps"][0]
    added = []
    for name in HISTORIES:
        seq = "ABA" if name.islower() else name
        steps = [dict(template, token="O" + letter, mode="normal", probe=probe(name, letter))
                 for letter in seq]
        added.append(dict(id=name, group="compression", steps=steps))
    all_cases = [*cases, *added]
    for case in all_cases:
        name = case["id"]
        if (not re.fullmatch(r"[a-zA-Z0-9_]+", name) or
                re.fullmatch("CON|NUL|AUX|PRN|COM[0-9]|LPT[0-9]", name.upper())):
            raise ValueError("invalid case directory")
    if len({case["id"].casefold() for case in all_cases}) != 42:
        raise ValueError("duplicate case id")
    return all_cases


def bits(values):
    return [struct.pack(">d", v).hex() for v in values]


def verify_compression(row, spec):
    """Read back the true bytes before comparing the old 63-byte text prefix."""
    algorithm, values = spec["algorithm"].encode("ascii"), spec["knee"]
    if not (row["algorithm"] == spec["algorithm"] and row["algorithm_hex"] == algorithm.hex() and
            type(row["algorithm_size"]) is int and row["algorithm_size"] == len(algorithm) and
            row["knee"] == values and row["knee_bits"] == bits(values) and
            row["compress"] is spec["active"]):
        raise ValueError("effective compress inputs")
    old = b"|c" + algorithm.split(b"\0")[0]
    old += b"".join(b"," + format(v, ".17g").encode("ascii") for v in values)
    if row["knee_key"].encode("ascii") != old[:63] or row["knee_text"].encode("ascii") != old:
        raise ValueError("parent representation")
