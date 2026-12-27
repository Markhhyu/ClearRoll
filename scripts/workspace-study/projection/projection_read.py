"""Reconcile Q7 write receipts and protect terminal and live record boundaries."""

import importlib.util
from copy import deepcopy
from pathlib import Path


def prior(name):
    path = Path(__file__).resolve().parents[1] / "ownership" / (name + ".py")
    spec = importlib.util.spec_from_file_location("_q7_" + name, path)
    if not spec or not spec.loader:
        raise ImportError("Q4 input")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


base = prior("ownership_read")
need = base.require
pack = base.canonical
KEYS = base.FIELDS | {"guard", "conflict", "acquired", "attempts"}
CHANGED = ("extra", "newer", "older", "mask", "turn")
ADDED = ("activeOnly", "rootOnly", "noChange", "white", "pin", "shared", "conflict", "acquired")
CASES = (*base.SAMPLES, *CHANGED, *ADDED)
ORDER = tuple((a, r, k) for a in "MRWX" for r in ("sync", "paste") for k in CASES)
WB = {"whiteBalance": "Custom", "temperature": 6200, "tint": 8}
PIN = {"id": "org.example.look", "version": "1.0.0"}


def second(doc):
    return doc["variants"][1]["recipe"]


def inputs(row, kind):
    """Undo each registered mutation and bind both documents to the Q4 controls."""
    src, root = deepcopy((row["source"], row["before"]))
    if kind in base.SAMPLES:
        base.setup(row, kind)
        return src
    sibling = second(root)
    if kind == "extra":
        need(sibling.pop("onlyHere") == 8, "extra")
    if kind in ("newer", "older"):
        obj = root if kind == "newer" else sibling
        need("processVersion" not in obj, "implicit version")
        obj["processVersion"] = 2
    if kind == "mask":
        for obj in (root, sibling):
            a = obj["adjustments"]
            need(a["local"] == [{"kind": "future-mask"}], "unknown")
            a["local"] = []
    if kind == "turn":
        need(sibling["geometry"]["quarterTurns"] == 2, "turn")
        sibling["geometry"]["quarterTurns"] = 0
    if kind in ("activeOnly", "rootOnly", "noChange"):
        for side, layer in zip(("rootOnly", "activeOnly"), (root, sibling), strict=True):
            a = layer["adjustments"]
            need(a["exposure"] == (0.125 if side == kind else 0.75), "unilateral")
            a["exposure"] = 0.125
    if kind == "white":
        need(all(src["decode"][k] == v for k, v in WB.items()), "white")
        src["decode"].update(whiteBalance="As Shot", temperature=5500, tint=0)
        need(root["decode"]["lensCorrection"] is True, "lens")
        root["decode"]["lensCorrection"] = False
        for layer, temp, tint, mask in [(root, 3, 4, "future-root"), (sibling, 11, 9, "future-active")]:
            st = layer["adjustments"]
            need([st["temperature"], st["tint"], st["local"]] == [temp, tint, [{"kind": mask}]], "foreign")
            st.update(temperature=0, tint=0, local=[])
    if kind == "pin":
        need(src.pop("processVersion") == 2 and src.pop("packs") == {"lut": PIN}, "pin")
        need(src["adjustments"].pop("lookLut") == dict(PIN, strength=37), "look")
    base.setup({"source": src, "before": root}, "active")
    return src


def desired(before, kind):
    doc = deepcopy(before)
    if kind in set(base.DEFECT) | {"root-schema", "root-pv", "acquired"}:
        return doc
    edit = [doc]
    if "variants" in doc:
        live = 0 if kind == "implicit" else 1
        doc["activeVariantId"] = doc["variants"][live]["id"]
        edit.append(doc["variants"][live]["recipe"])
    for t in edit:
        if kind == "white":
            t["decode"].update(WB)
        elif t["adjustments"]["exposure"] == 0.75:
            continue
        else:
            t["adjustments"]["exposure"] = 0.75
            if kind == "pin":
                t["adjustments"]["lookLut"] = dict(PIN, strength=37)
                t["packs"] = {"lut": PIN}
        t["state"] = {"stale": {}}
    return doc


def observed(before, kind, old):
    doc = desired(before, kind)
    if not old:
        return doc
    if kind == "activeOnly":
        return before
    if kind in base.DEFECT:
        doc["adjustments"]["exposure"] = 0.75
        doc["state"] = {"stale": {}}
        if kind in ("broken", "missing"):
            doc["activeVariantId"] = "first"
        if kind != "empty":
            doc["variants"][int(doc["activeVariantId"] == "second")]["recipe"] = base.plain(doc)
    if kind in CHANGED or kind in ("rootOnly", "white"):
        if kind in ("mask", "white"):
            doc["adjustments"]["local"] = []
        doc["variants"][1]["recipe"] = base.plain(doc)
    return doc


def analyze(data, arm, route, kind):
    need(
        type(data) is dict
        and set(data) == KEYS
        and (data["arm"], data["route"], data["kind"]) == (arm, route, kind),
        "fields",
    )
    need(data["verified"] is True and data["loads"] == ["A", "B"], "calls")
    for k in (*base.DATA, "attempts"):
        base.identity(data[k])
    need(pack(data["origin"]) == pack(data["source"]), "original")
    inputs(data, kind)
    old = arm in ("M", "R")
    entered = kind != "acquired"
    valid = kind not in ("root-schema", "root-pv") and (old or kind not in base.DEFECT)
    need(pack(data["guard"]) == pack([valid] if entered else []), "guard")
    before = data["before"]
    outgoing = observed(before, kind, old)
    edits = [] if pack(before) == pack(outgoing) else [outgoing]
    refused = kind == "conflict" or (kind == "shared" and arm in "RX")
    need(data["acquired"] is (not entered) and data["conflict"] is refused, "status")
    need(
        pack(data["attempts"]) == pack(edits) and pack(data["writes"]) == pack([] if refused else edits),
        "dispatch",
    )
    final = dict(before, competitor=7) if refused else outgoing
    need(pack(data["after"]) == pack(final) == pack(data["reopened"]), "persisted")
    interactions = {"shared": 19, "conflict": 22}.get(kind, 15 + len(edits))
    need(type(data["rpc"]) is int and data["rpc"] == interactions, "rpc")
    if kind == "shared":
        return "conflict" if refused else "overwrite"
    if not entered or refused:
        return kind
    if not valid:
        return "skipped"
    if pack(desired(before, kind)) != pack(final):
        need(old, "regression")
        if kind in base.DEFECT:
            return "unsafe"
        if kind in CHANGED:
            return "loss"
        return {"activeOnly": "miss", "rootOnly": "stale", "white": "white-loss"}[kind]
    return "kept" if edits else "unchanged"


def reconcile(rows):
    need(type(rows) is list and len(rows) == len(ORDER), "size")
    answers = {}
    for item, (a, r, k) in zip(rows, ORDER, strict=True):
        key = f"{a}/{r}/{k}"
        answers[key] = analyze(item, a, r, k)
        if a == "M" and r == "sync" and k == "plain":
            original = pack(item["source"])
        need(pack(inputs(item, k)) == original, "source drift")
        if a == "M" and r == "sync":
            continue
        reference = rows[CASES.index(k)]
        for field in ("before", "source"):
            need(pack(item[field]) == pack(reference[field]), "input drift")
    return answers
