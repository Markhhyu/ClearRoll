"""Second M-Q7 reader. Only the supplied Q4 module supplies fixture defaults."""

from copy import deepcopy
from decimal import Decimal

POSITIVE = ("plain", "legacy", "active", "implicit", "sibling")
ROOT_REJECT = ("root-schema", "root-pv")
ACTIVE_REJECT = ("active-schema", "active-pv", "broken", "missing", "empty")
Q4_CASES = POSITIVE + ROOT_REJECT + ACTIVE_REJECT
FIELD_CASES = ("extra", "newer", "older", "mask", "turn")
KINDS = (
    Q4_CASES
    + FIELD_CASES
    + (
        "activeOnly",
        "rootOnly",
        "noChange",
        "white",
        "pin",
        "shared",
        "conflict",
        "acquired",
    )
)
ENVELOPE = {"variants", "activeVariantId", "snapshots", "source", "_spkRevision"}
WHITE = {"whiteBalance": "Custom", "temperature": 6200, "tint": 8}
PIN = {"id": "org.example.look", "version": "1.0.0"}


def _inputs(q4, kind):
    source = q4.recipe(0.75, pv=2 if kind == "pin" else None)
    if kind in Q4_CASES:
        return source, q4.target(kind)
    target = q4.target("active")
    second = target["variants"][1]["recipe"]
    if kind == "extra":
        second["onlyHere"] = 8
    elif kind == "newer":
        del target["processVersion"]
    elif kind == "older":
        del second["processVersion"]
    elif kind == "mask":
        for layer in (target, second):
            layer["adjustments"]["local"] = [{"kind": "future-mask"}]
    elif kind == "turn":
        second["geometry"]["quarterTurns"] = 2
    elif kind == "white":
        source["decode"].update(WHITE)
        target["decode"]["lensCorrection"] = True
        target["adjustments"].update(temperature=3, tint=4, local=[{"kind": "future-root"}])
        second["adjustments"].update(temperature=11, tint=9, local=[{"kind": "future-active"}])
    elif kind == "pin":
        source["adjustments"]["lookLut"] = dict(PIN, strength=37)
        source["packs"] = {"lut": PIN.copy()}
    if kind in ("activeOnly", "noChange"):
        target["adjustments"]["exposure"] = 0.75
    if kind in ("rootOnly", "noChange"):
        second["adjustments"]["exposure"] = 0.75
    return source, target


def _edit_layer(layer, kind):
    """Apply only selected fields. Mark the layer stale only when it changed."""
    if kind == "white":
        layer["decode"].update(WHITE)
    else:
        adj = layer["adjustments"]
        if kind != "pin" and adj["exposure"] == 0.75:
            return False
        adj["exposure"] = 0.75
        if kind == "pin":
            adj["lookLut"] = dict(PIN, strength=37)
            layer["packs"] = {"lut": PIN.copy()}
    layer["state"] = {"stale": {}}
    return True


def _submission(before, original, kind):
    doc = deepcopy(before)
    root_changed = _edit_layer(doc, kind)
    if original:
        # The original checks only the root for a change, then serializes its
        # entire recipe into the chosen row. Unknown local masks do not decode.
        if not root_changed:
            return None
        if kind in ("mask", "white"):
            doc["adjustments"]["local"] = []
        if "variants" in doc:
            index = 0 if kind in ("implicit", "broken", "missing") else 1
            doc["activeVariantId"] = ("first", "second")[index]
            payload = {k: deepcopy(v) for k, v in doc.items() if k not in ENVELOPE}
            doc["variants"][index]["recipe"] = payload
        return doc

    active_changed = False
    if "variants" in doc:
        index = 0 if kind == "implicit" else 1
        active_changed = _edit_layer(doc["variants"][index]["recipe"], kind)
        if kind == "implicit":
            doc["activeVariantId"] = "first"
    return doc if root_changed or active_changed else None


def _expected(q4, arm, route, kind):
    source, before = _inputs(q4, kind)
    original = arm in ("M", "R")
    allowed = kind not in ROOT_REJECT and (original or kind not in ACTIVE_REJECT)
    # A competing save from the same baseline is overwritten only by M/W.
    # A second save from a refreshed baseline must block all four arms.
    conflict = kind == "conflict" or (kind == "shared" and arm in ("R", "X"))
    rpc = {"shared": 19, "conflict": 22}.get(kind)
    acquired = kind == "acquired"
    attempt = None if acquired or not allowed else _submission(before, original, kind)
    attempts = [] if attempt is None else [attempt]
    writes = [] if conflict else attempts
    after = attempt if writes else before
    if conflict:
        after = dict(before, competitor=7)

    if acquired:
        label = "acquired"
    elif not allowed:
        label = "skipped"
    elif conflict:
        label = "conflict"
    elif kind == "shared":
        label = "overwrite"
    elif kind == "noChange":
        label = "unchanged"
    elif original and kind in ACTIVE_REJECT:
        label = "unsafe"
    elif original and kind in FIELD_CASES:
        label = "loss"
    elif original and kind == "activeOnly":
        label = "miss"
    elif original and kind == "rootOnly":
        label = "stale"
    elif original and kind == "white":
        label = "white-loss"
    else:
        label = "kept"
    return label, {
        "arm": arm,
        "route": route,
        "kind": kind,
        "source": source,
        "before": before,
        "writes": writes,
        "after": after,
        "reopened": after,
        "origin": source,
        "loads": ["A", "B"],
        "verified": True,
        "rpc": rpc if rpc is not None else 15 + len(writes),
        "guard": [] if acquired else [allowed],
        "conflict": conflict,
        "acquired": acquired,
        "attempts": attempts,
    }


def _numbers(value):
    """Adapt ordinary json.loads floats to Q4's decimal-aware comparison."""
    if type(value) is dict:
        return {k: _numbers(v) for k, v in value.items()}
    if type(value) is list:
        return [_numbers(v) for v in value]
    if type(value) is float:
        return Decimal(str(value))
    return value


def inspect(rows, q4):
    """Validate 200 ordered, sanitized rows or raise a value-free ValueError."""
    if type(rows) is not list or len(rows) != 200:
        raise ValueError("row_count")
    result = {}
    for arm in ("M", "R", "W", "X"):
        for route in ("sync", "paste"):
            for kind in KINDS:
                key = f"{arm}/{route}/{kind}"
                row = rows[len(result)]
                if type(row) is not dict or type(row.get("rpc")) is not int:
                    raise ValueError(f"{key} record_or_rpc")
                label, expected = _expected(q4, arm, route, kind)
                try:
                    q4.compare(_numbers(row), expected, key)
                except q4.Invalid as exc:
                    raise ValueError(str(exc)) from None
                except (ArithmeticError, RecursionError, TypeError, ValueError):
                    raise ValueError(f"{key} invalid_record") from None
                result[key] = label
    return result
