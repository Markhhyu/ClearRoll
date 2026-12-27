"""Create an isolated two-version fixture without installing a content pack."""

from __future__ import annotations

import json
from pathlib import Path

A = "kodak_vision3_50d"
BASE = "cache_trial"
IDS = "ABCDEF"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def name(tag):
    require(len(tag) == 1 and tag in IDS, "id")
    return BASE if tag in "AB" else BASE + "_" + tag.lower()


def light(tag):
    return "D65" if tag in "BC" else "D55"


def unique(pairs):
    doc = dict(pairs)
    require(len(doc) == len(pairs), "duplicate")
    return doc


def parse(data):
    def reject(value):
        raise ValueError(value)

    return json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject)


def change(raw, key, src, dst):
    before = ('"' + key + '": "' + src + '"').encode()
    after = ('"' + key + '": "' + dst + '"').encode()
    require(src.isascii() and dst.isascii() and raw.count(before) == 1, "field")
    return raw.replace(before, after)


def make(raw):
    doc = parse(raw)
    require(
        doc["info"]["stock"] == A
        and doc["info"]["reference_illuminant"] == "D55"
        and "derived_from" not in doc
        and "metadata" in doc
        and "data" in doc,
        "input",
    )
    variants = {}
    for k in IDS:
        variant = change(change(raw, "stock", A, name(k)), "reference_illuminant", "D55", light(k))
        restored = change(change(variant, "stock", name(k), A), "reference_illuminant", light(k), "D55")
        require(restored == raw and parse(restored) == doc, "only two fields")
        out = parse(variant)
        require(
            out["info"]["stock"] == name(k) and out["info"]["reference_illuminant"] == light(k), "meaning"
        )
        variants[k] = variant
    require(change(variants["A"], "reference_illuminant", "D55", "D65") == variants["B"], "pair")
    require(change(variants["B"], "stock", BASE, name("C")) == variants["C"], "name control")
    return variants


def write_new(dest: Path, raw: bytes):
    variants = make(raw)
    dest.mkdir()
    for tag, data in variants.items():
        root = dest / tag
        root.mkdir()
        with (root / (name(tag) + ".json")).open("xb") as f:
            f.write(data)
        if tag in "AB":
            # Deliberate conflict in both extra roots: a bundled name must still load as D55.
            with (root / (A + ".json")).open("xb") as f:
                f.write(change(raw, "reference_illuminant", "D55", "D65"))
    bad = dest / "negative"
    bad.mkdir()
    item = parse(variants["A"])
    item["data"]["wavelengths"][0] += 1
    for tag, doc in (("grid", item), ("alias", {"derived_from": A, "info": {"stock": BASE}})):
        with (bad / (tag + ".json")).open("xb") as f:
            f.write(json.dumps(doc, allow_nan=False).encode())
