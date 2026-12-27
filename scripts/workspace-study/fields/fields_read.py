"""Delta reader for the original clients; no launch or user documents."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path


def load_base():
    path = Path(__file__).resolve().parents[1] / "ownership" / "ownership_read.py"
    spec = importlib.util.spec_from_file_location("_q4_record", path)
    if spec is None or spec.loader is None:
        raise ImportError("missing base reader")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load_base()
ensure = base.require
eq = base.canonical
CASES = {
    "same": "kept",
    "extra": "lost_extra",
    "newer": "lost_pv2",
    "older": "promoted",
    "turn": "lost_turn",
    "mask": "lost_masks",
}


def active(doc):
    return doc["variants"][1]["recipe"]


def controlled(pristine, kind):
    modified = deepcopy(pristine)
    current = active(modified)
    if kind == "extra":
        current["onlyHere"] = 8
    if kind == "newer":
        del modified["processVersion"]
    if kind == "older":
        del current["processVersion"]
    if kind == "turn":
        current["geometry"]["quarterTurns"] = 2
    if kind == "mask":
        for item in (modified, current):
            item["adjustments"]["local"] = [{"kind": "future-mask"}]
    return modified


def assess(row, arm, route, kind, origin, baseline):
    ensure(isinstance(row, dict) and set(row) == base.FIELDS | {"permitted"}, "fields")
    ensure((row["arm"], row["route"], row["kind"]) == (arm, route, kind), "identity")
    ensure(row["verified"] is True and row["permitted"] is True, "refused or unverified")
    ensure(type(row["rpc"]) is int and row["rpc"] == 16 and row["loads"] == ["A", "B"], "driver")
    for key in base.DATA:
        base.identity(row[key])
    ensure(eq(origin) == eq(row["source"]) == eq(row["origin"]), "source")
    doc = row["before"]
    ensure(eq(doc) == eq(controlled(baseline, kind)), "independent condition")
    out = row["after"]
    ensure(eq(out) == eq(row["reopened"]) and eq(row["writes"]) == eq([out]), "save")
    # Undo only the two intended changes. Compare against the actual input.
    stripped = deepcopy(out)
    for item in (stripped, active(stripped)):
        ensure(item["adjustments"]["exposure"] == 0.75 and item["state"] == {"stale": {}}, "edit")
        item["adjustments"]["exposure"] = 0.125
        item["state"] = {"processed": {}}
    if eq(stripped) == eq(doc):
        return "kept"
    ensure(route != "library" and kind != "same", "control")
    # Only the known old top-level replacement is recordable here.
    predicted = deepcopy(doc)
    if kind == "mask":
        predicted["adjustments"]["local"] = []
    predicted["variants"][1]["recipe"] = base.plain(predicted)
    ensure(eq(stripped) == eq(predicted), "unrelated change")
    return CASES[kind]


def cross(folder):
    root = Path(folder)
    ensure(base.children(root) == {"M", "R"}, "original arms only")
    out = {}
    origin = baseline = None
    for arm in "MR":
        where = root / arm
        ensure(
            base.children(where) == {f"{route}-{kind}.json" for kind in CASES for route in base.ROUTES},
            "cases",
        )
        for route in base.ROUTES:
            for kind in CASES:
                file = where / f"{route}-{kind}.json"
                ensure(
                    file.is_file()
                    and file.absolute() == file.resolve(strict=True)
                    and file.stat().st_nlink == 1
                    and 0 < file.stat().st_size < 256 * 1024,
                    "entry",
                )
                row = json.loads(
                    file.read_text("utf8"), object_pairs_hook=base.strict, parse_constant=base.forbidden
                )
                if baseline is None:
                    ensure(kind == "same", "anchor")
                    base.setup(row, "active")
                    origin, baseline = row["source"], row["before"]
                out[f"{arm}/{route}/{kind}"] = assess(row, arm, route, kind, origin, baseline)
    return {"rows": out}
