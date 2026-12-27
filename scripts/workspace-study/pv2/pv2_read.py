"""M-Q6, integrity of a de-identified summary. No application invocation."""

from __future__ import annotations

import re

PROBES = [
    "OK",
    "VD",
    "PD",
    "ED",
    "VH",
    "PH",
    "EH",
    "XPD",
    "XED",
    "XPH",
    "XEH",
    "BVD",
    "BPD",
    "BED",
    "BVH",
    "BPH",
    "BEH",
    "CE",
    "LD",
    "SD",
    "SH",
]
ORDER = tuple(version + case for version in "MR" for case in PROBES)
METHOD = {"V": "render_view", "P": "render_proof", "E": "export_frame", "C": "export_cineon"}
FLAGS = {"D": "digital_intermediate", "H": "overscan_pair"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def identity(role):
    require(role in ORDER, "probe")
    case = role[1:]
    key = case[-1] if case not in ("OK", "CE") else "-"
    bypass = case[0] == "B"
    private = case[0] == "X"
    explicit = case[0] == "S"
    kind = "C" if case == "CE" else ("V" if case in ("OK", "LD") or explicit else case[-2])
    method = ("set_params+" if explicit else "") + METHOD[kind]
    reply = "refused"
    if bypass:
        reply = "early" if key == "H" else "ok"
    elif case in ("OK", "LD"):
        reply = "ok"
    return {
        "role": role,
        "method": method,
        "pv": 1 if case == "LD" else 2,
        "target": "file" if private else "session",
        "bypass": bypass,
        "flag": key,
        "reply": reply,
    }


def classify(row, role):
    spec = identity(role)
    require(type(row) is dict and set(row) == set(spec) | {"images", "states"}, "summary schema")
    for k, v in spec.items():
        require(type(row[k]) is type(v) and row[k] == v, "unexpected " + k)
    images = row["images"]
    require(type(images) is list and len(images) == 12, "output size")
    for x in images:
        require(x is None or (type(x) is str and re.fullmatch("[0-9a-f]{64}", x)), "image")
    v, p, e, b, q, t, probe, v2, e2, v3, p3, e3 = images
    require(len({v, p, b, q}) == 4 and None not in (v, p, b, q) and v == e and b == t, "baseline control")
    require((v, p, e) == (v3, p3, e3), "recovery")
    if role[1:] == "LD":
        require(probe is not None and probe not in images[:6], "PV1 comparison")
    else:
        required = {"OK": v, "BVD": b, "BPD": q, "BED": t}.get(role[1:])
        require(probe == required, "probe output")
    states = row["states"]
    require(type(states) is list and len(states) == 6 and all(type(x) is str for x in states), "readbacks")
    before, mid, after_view, after_file, restored, closed = states
    require(before == restored == closed == "-" and mid == after_view == after_file, "unexpected change")
    require(mid == "-" or mid == spec["flag"], "unrelated setting")
    require(v2 == e2 == (v if mid == "-" else None), "retry")
    if role[1:] in ("LD", "SD", "SH"):
        require(mid == spec["flag"], "control not applied")
        return "clean" if role[1:] == "LD" else "explicit"
    if mid == "-":
        return "clean"
    require(role[1:] in {"VD", "PD", "ED", "VH", "PH", "EH", "BVD"}, "unexpected retained control")
    return "residue"


def summary(rows):
    require(type(rows) is list and len(rows) == len(ORDER), "coverage")
    changes = {}
    references = {}
    for role, row in zip(ORDER, rows, strict=True):
        changes[role] = classify(row, role)
        base = row["images"][:6]
        require(base == references.setdefault(role[0], base), "unstable reference")
    return {"rows": changes}
