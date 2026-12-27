"""Check the relative changes made by three batch editors on synthetic records.

The second reader independently constructs the complete expected desktop
defaults. This reader tests provenance across cases, isolation, and deltas.
A completed scan may include specific original failures. See rows.
"""

import json
import math
from copy import deepcopy
from pathlib import Path

ROUTES = ("library", "sync", "paste")
OK = ("plain", "legacy", "active", "implicit", "sibling")
DEFECT = {
    "active-schema": "downgrade_schema",
    "active-pv": "downgrade_pv",
    "broken": "redirect_broken",
    "missing": "redirect_missing",
    "empty": "orphan_root",
}
SAMPLES = (*OK, "root-schema", "root-pv", *DEFECT)
FIELDS = {
    "arm",
    "route",
    "kind",
    "source",
    "before",
    "writes",
    "after",
    "reopened",
    "origin",
    "loads",
    "verified",
    "rpc",
}
DATA = ("source", "before", "writes", "after", "reopened", "origin")


def require(ok, where):
    if not ok:
        raise ValueError(where)


def strict(pairs):
    out = dict(pairs)
    require(len(out) == len(pairs), "duplicate field")
    return out


def forbidden(_value):
    raise ValueError("nonfinite")


def canonical(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))


def plain(row):
    return {k: v for k, v in row.items() if k not in ("activeVariantId", "variants", "snapshots")}


def identity(data):
    if isinstance(data, dict):
        require(not {"source", "_spkRevision"}.intersection(data), "identity")
        for child in data.values():
            identity(child)
    elif isinstance(data, list):
        for child in data:
            identity(child)
    elif type(data) is float:
        require(math.isfinite(data), "nonfinite")


def setup(row, kind):
    src, doc = row["source"], row["before"]
    require(isinstance(src, dict) and isinstance(doc, dict), "empty")
    require(
        src == plain(src) and src.get("schemaVersion") == 3 and "processVersion" not in src, "source type"
    )
    require(src["adjustments"]["exposure"] == 0.75 and src["state"] == {"processed": {}}, "source")
    # Derive the target from the actual immutable source, never the saved result.
    root = deepcopy(src)
    root["adjustments"]["exposure"] = 0.125
    if kind != "legacy":
        root["processVersion"] = 99 if kind == "root-pv" else 2
    if kind == "root-schema":
        root["schemaVersion"] = 99
    require(canonical(plain(doc)) == canonical(root), "initial target")
    if kind in ("plain", "legacy", "root-schema", "root-pv"):
        require(doc == root, "flat document")
        return
    if kind == "empty":
        require(doc == {**root, "activeVariantId": "absent"}, "orphan")
        return
    current = kind != "implicit"
    if current:
        require(doc["activeVariantId"] == ("absent" if kind == "missing" else "second"), "selection")
    else:
        require("activeVariantId" not in doc, "selection")
    variants = doc["variants"]
    require(isinstance(variants, list) and len(variants) == (1 if kind == "missing" else 2), "variants")
    require(isinstance(doc["snapshots"], list) and len(doc["snapshots"]) == 1, "snapshots")
    for i, variant in enumerate(variants):
        item = ("first", "second")[i]
        require(variant["id"] == variant["name"] == item, "row")
        original = variant["recipe"]
        if i == 1 and kind == "broken":
            require(original is False, "opaque")
            continue
        expected = deepcopy(root)
        if i != int(current):
            expected["adjustments"]["exposure"] = -0.5
        if (i, kind) in ((1, "active-schema"), (0, "sibling")):
            expected.update(schemaVersion=99, futureOnly=True)
        if i == 1 and kind == "active-pv":
            expected.update(processVersion=99, futureOnly=True)
        require(canonical(original) == canonical(expected), "row recipe")
    snap = doc["snapshots"][0]
    require(snap["variantId"] == "first" and snap["name"] == snap["id"] == "snap", "attachment")
    photo = deepcopy(root)
    photo["adjustments"]["exposure"] = -0.75
    if kind == "sibling":
        photo.update(processVersion=99, futureOnly=True)
    require(canonical(snap["recipe"]) == canonical(photo), "snapshot")


def assess(row, arm, route, kind):
    require(isinstance(row, dict) and set(row) == FIELDS, "shape")
    require((row["arm"], row["route"], row["kind"]) == (arm, route, kind), "identity")
    require(row["verified"] is True and row["loads"] == ["A", "B"], "bridge")
    for name in DATA:
        identity(row[name])
    setup(row, kind)
    require(canonical(row["source"]) == canonical(row["origin"]), "source changed")
    before, after, events = row["before"], row["after"], row["writes"]
    require(isinstance(events, list) and len(events) <= 1, "write count")
    require(type(row["rpc"]) is int and row["rpc"] == 15 + len(events), "transactions")
    require(canonical(after) == canonical(row["reopened"]), "reopen")
    if not events:
        require(kind not in OK and canonical(before) == canonical(after), "dropped or unrecorded")
        return "blocked"
    require(canonical(events[0]) == canonical(after), "disk differs from command")
    require(kind in OK or (arm in ("M", "R") and route != "library" and kind in DEFECT), "invalid write")
    wanted = deepcopy(before)
    wanted["adjustments"]["exposure"] = 0.75
    wanted["state"] = {"stale": {}}
    if "variants" in before:
        index = 0 if kind in ("implicit", "broken", "missing") else 1
        wanted["activeVariantId"] = before["variants"][index]["id"]
        wanted["variants"][index]["recipe"] = plain(wanted)
    require(canonical(wanted) == canonical(after), "unexpected change")
    return DEFECT.get(kind, "ok_write")


def children(root):
    require(root.is_dir() and root.absolute() == root.resolve(strict=True), "directory")
    return {p.name for p in root.iterdir()}


def cross(folder):
    root = Path(folder)
    arms = children(root)
    require(arms in (set("MR"), set("MRWX")), "arms")
    result, originals, targets = {}, {}, {}
    filename = {f"{route}-{kind}.json" for route in ROUTES for kind in SAMPLES}
    for arm in "MRWX"[: len(arms)]:
        location = root / arm
        require(children(location) == filename, "inventory")
        for route in ROUTES:
            for kind in SAMPLES:
                file = location / f"{route}-{kind}.json"
                require(file.is_file() and file.absolute() == file.resolve(strict=True), "file")
                meta = file.stat()
                require(meta.st_nlink == 1 and 0 < meta.st_size <= 256 * 1024, "size or link")
                doc = json.loads(
                    file.read_text("utf-8"), object_pairs_hook=strict, parse_constant=forbidden
                )
                key = f"{arm}/{route}/{kind}"
                status = assess(doc, arm, route, kind)
                result[key] = status
                for cell in ("source", "before"):
                    name = (cell, kind if cell == "before" else "")
                    raw = canonical(doc[cell])
                    require(raw == targets.setdefault(name, raw), "different inputs")
                if arm in ("M", "R"):
                    originals[key] = canonical({k: v for k, v in doc.items() if k != "arm"})
                else:
                    previous = f"{'M' if arm == 'W' else 'R'}/{route}/{kind}"
                    if result[previous] in ("blocked", "ok_write"):
                        value = canonical({k: v for k, v in doc.items() if k != "arm"})
                        require(value == originals[previous], "control drift")
                    else:
                        require(status == "blocked", "failed intervention")
    return {"rows": result}
