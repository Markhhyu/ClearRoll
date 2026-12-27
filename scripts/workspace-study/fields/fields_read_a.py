"""Independent M-Q5 field preservation check. Run with FOLDER NEW.json.

Use the sibling Q4 reader to derive the synthetic inputs. Each allowed legacy
failure is a separate complete output document, never a set of ignored fields.
"""

import importlib.util
import json
import sys
from copy import deepcopy
from pathlib import Path


def _load_q4():
    path = Path(__file__).resolve().parent.parent / "ownership" / "ownership_read_a.py"
    spec = importlib.util.spec_from_file_location("_q4_ownership_reference", path)
    if spec is None or spec.loader is None:
        raise ImportError("missing Q4 reference reader")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


q4 = _load_q4()
FAILURES = {
    "extra": "lost_extra",
    "newer": "lost_pv2",
    "older": "promoted",
    "mask": "lost_masks",
    "turn": "lost_turn",
}
KINDS = ("same", *FAILURES)


def _active(doc):
    # Only called on the independently constructed Q4 active fixture.
    return doc["variants"][1]["recipe"]


def _before(kind):
    doc = q4.target("active")
    second = _active(doc)
    if kind == "extra":
        second["onlyHere"] = 8
    elif kind == "newer":
        del doc["processVersion"]
    elif kind == "older":
        del second["processVersion"]
    elif kind == "mask":
        for layer in (doc, second):
            layer["adjustments"]["local"] = [{"kind": "future-mask"}]
    elif kind == "turn":
        second["geometry"]["quarterTurns"] = 2
    return doc


def _edited(before):
    # Change the two intended values on each recipe independently. Copying
    # the root over the active recipe here would erase the differences under test.
    doc = deepcopy(before)
    for layer in (doc, _active(doc)):
        layer["adjustments"]["exposure"] = 0.75
        layer["state"] = {"stale": {}}
    return doc


def _isolated_failure(edited, kind):
    doc = deepcopy(edited)
    second = _active(doc)
    if kind == "extra":
        del second["onlyHere"]
    elif kind == "newer":
        del second["processVersion"]
    elif kind == "older":
        second["processVersion"] = 2
    elif kind == "mask":
        for layer in (doc, second):
            layer["adjustments"]["local"] = []
    elif kind == "turn":
        second["geometry"]["quarterTurns"] = 0
    else:
        raise q4.Invalid("unknown_failure")
    return doc


def _classify(row, arm, route, kind):
    q4.require(type(row) is dict and set(row) == q4.KEYS | {"permitted"}, "row_keys")
    q4.require((row["arm"], row["route"], row["kind"]) == (arm, route, kind), "identity")
    q4.require(row["verified"] is True and row["permitted"] is True, "bridge_or_permission")
    q4.require(row["loads"] == ["A", "B"], "load_order")
    q4.require(type(row["rpc"]) is int and row["rpc"] == 16, "rpc")
    writes = row["writes"]
    q4.require(type(writes) is list and len(writes) == 1, "single_write")
    source = q4.recipe(0.75, pv=None)
    before = _before(kind)
    q4.compare(row["source"], source, "source")
    q4.compare(row["origin"], source, "origin")
    q4.compare(row["before"], before, "before")

    expected = _edited(before)
    label = "kept"
    try:
        q4.compare(writes[0], expected, "write")
    except q4.Invalid:
        if route not in ("sync", "paste") or kind not in FAILURES:
            raise
        expected = _isolated_failure(expected, kind)
        q4.compare(writes[0], expected, "write")
        label = FAILURES[kind]
    # One chosen outcome must explain the request, disk and fresh load together.
    q4.compare(row["after"], expected, "after")
    q4.compare(row["reopened"], expected, "reopened")
    return label


def inspect(root):
    """Return all 36 classifications, or raise ValueError without raw input data."""
    root = Path(root)
    rows = {}
    position = "bundle"
    try:
        q4.require(q4.members(root) == {"M", "R"}, "arms")
        names = {f"{route}-{kind}.json" for route in q4.ROUTES for kind in KINDS}
        for arm in ("M", "R"):
            position = arm
            q4.require(q4.members(root / arm) == names, "members")
            for route in q4.ROUTES:
                for kind in KINDS:
                    position = f"{arm}/{route}/{kind}"
                    row = q4.read(root / arm / f"{route}-{kind}.json")
                    rows[position] = _classify(row, arm, route, kind)
        q4.require(len(rows) == 36, "row_count")
    except q4.Invalid as exc:
        raise ValueError(f"{position} {exc}") from None
    except (OSError, ValueError, ArithmeticError, RecursionError):
        raise ValueError(f"{position} invalid_or_unreadable_input") from None
    return {"rows": rows}


def main(args):
    if len(args) != 2:
        print("usage: fields_read_a.py FOLDER NEW.json", file=sys.stderr)
        return 2
    folder, dest = map(Path, args)
    if dest.suffix.lower() != ".json" or ":" in dest.name:
        print("expected a new JSON report", file=sys.stderr)
        return 2
    try:
        result = inspect(folder)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    try:
        with dest.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
    except OSError:
        print("cannot create new report", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
