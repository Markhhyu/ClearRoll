"""B2 synthetic camera controls. Never call the engine or infer a real camera response."""

import json
from pathlib import Path

import numpy as np


DECLARATION = Path(__file__).resolve().parents[5] / "docs/imaging-next/RAW01-C1.json"
TARGET, R2 = "sony_a7m4", "sony_a7r2"
CASES = (
    ("SONY", "ILCE-7M4", "target"),
    ("SONY", "ILCE-7M3", "not_target"),
    ("SONY", "ILCE-7RM2", R2),
    ("SONY", "FX3", "not_target"),
    ("SONY", "ILCE-7M40", "not_target"),
    ("SONY", "Unknown", "not_target"),
    ("", "", "not_target"),
)
ARMS = ("auto", "off", "absent")

# Deliberately noncommuting test matrices, all operations exact in float32.
BASE = ((1, .25, 0), (0, 1, 0), (0, 0, 1))
RESPONSES = {
    "": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    TARGET: ((1, 0, 0), (.5, 1, 0), (0, 0, 1)),
    R2: ((1, 0, 0), (0, 1, .5), (0, 0, 1)),
}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate declaration key")
    return obj


def _declaration(raw):
    # A changed declaration needs independent review, including any new aliases.
    if type(raw) is not bytes:
        raise ValueError("expected B2 declaration bytes")
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if doc != {
        "scope": "B2", "executed": False, "target": TARGET,
        "approved_aliases": [], "pending_aliases": ["A7 IV", "A7M4", "Sony Alpha 7 IV"],
        "auto": [dict(make=m, model=n, expect=e) for m, n, e in CASES],
        "bypass": {
            "apply_to": "all", "camera_ssf_profile": "off",
            "compare_with": "same input and recipe, adaptation absent",
            "require": ["no_response_applied", "pixels_identical", "raw_settings_identical"],
            "reject": ["changed_pixel", "changed_raw_setting", "response_applied_twice"],
        },
    } or doc["executed"] is not False:
        raise ValueError("unreviewed B2 camera declaration")
    return doc


def _sample(index, make, model, arm, selected):
    # Rebuild every array and nested setting so faults cannot mutate the reference.
    return {
        "source": "synthetic", "make": make, "model": model, "arm": arm,
        "input_id": f"linear-{index}",
        "input": np.array([[[index, 2, 3], [0, 3, 2]]], np.float32) / 16,
        "recipe": {"camera_ssf_profile": "auto" if arm == "auto" else "off",
                   "process_version": 2},
        "raw_settings": {"raw_mode": "compatible16", "half_size": False,
                         "white_balance": {"mode": "custom", "temperature_k": 5000, "tint": 0.0}},
        "node_present": arm != "absent",
        "selected": selected, "applications": int(bool(selected)),
        "ssf": np.array(RESPONSES[selected], np.float32),
    }


def synthetic_rows():
    """Return independent mutable examples for fault injection, never device evidence."""
    rows = []
    for index, (make, model, expect) in enumerate(CASES, 1):
        profile = {"target": TARGET, "not_target": "", R2: R2}[expect]
        for arm in ARMS:
            r = _sample(index, make, model, arm, profile if arm == "auto" else "")
            r["tc_b"] = np.array(BASE, np.float32) @ r["ssf"]
            r["pixels"] = r["input"] @ r["tc_b"].T
            rows.append(r)
    return rows


def _check(actual, expected, name):
    if type(actual) is not type(expected):
        raise ValueError(f"{name} type")
    if isinstance(expected, dict):
        if actual.keys() != expected.keys():
            raise ValueError(f"{name} fields")
        for key, value in expected.items():
            _check(actual[key], value, f"{name}.{key}")
    elif isinstance(expected, np.ndarray):
        if (actual.shape != expected.shape or actual.dtype != expected.dtype
                or actual.tobytes() != expected.tobytes()):
            raise ValueError(f"{name} array")
    elif actual != expected or (isinstance(expected, float) and actual.hex() != expected.hex()):
        raise ValueError(f"{name} value")


def evaluate(rows, *, declaration=None):
    """Check the 21 synthetic records by identity. Reject the first discrepancy."""
    doc = _declaration(DECLARATION.read_bytes() if declaration is None else declaration)
    remaining = {
        (case["make"], case["model"], arm): (index, case["expect"])
        for index, case in enumerate(doc["auto"], 1) for arm in ARMS
    }
    if type(rows) is not list or len(rows) != len(remaining):
        raise ValueError("expected seven camera triples")
    for row in rows:
        if type(row) is not dict or any(type(row.get(k)) is not str
                                        for k in ("make", "model", "arm", "selected")):
            raise ValueError("invalid camera record")
        key = row["make"], row["model"], row["arm"]
        if key not in remaining:
            raise ValueError("unknown or repeated camera arm")
        index, expect = remaining.pop(key)
        selected = row["selected"]
        if row["arm"] != "auto":
            valid = selected == ""
        elif expect == "not_target":
            valid = selected in RESPONSES and selected != doc["target"]
        else:
            valid = selected == (doc["target"] if expect == "target" else expect)
        if not valid:
            raise ValueError(f"camera {index} {row['arm']} selection")

        # Both bypass arms must match the same independent anchor, even on common drift.
        ref = _sample(index, *key, selected)
        base = np.array(BASE, np.float32)
        ref["tc_b"] = base @ ref["ssf"]
        ref["pixels"] = (ref["input"] @ ref["ssf"].T) @ base.T
        _check(row, ref, f"camera {index} {row['arm']}")
    return {"scope": doc["scope"], "source": "synthetic", "c1_executed": False,
            "auto": len(doc["auto"]), "bypass_pairs": len(doc["auto"]),
            "pending_aliases": doc["pending_aliases"]}
