"""B2 negative controls for response selection and degradation. Never call the real matcher."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

PRIMARY = "sony_a7m4"
OTHER = "sony_a7r2"
NAMES = ("A7 IV", "A7M4", "Sony Alpha 7 IV")
ARMS = ("auto", "off", "absent")
FALLS = (
    "short_table",
    "bad_white",
    "fit_failed",
    "singular_fit",
    "det_low",
    "det_high",
    "det_nonfinite",
    "row_collapse",
)
HARD = ("bad_illuminant", "bad_space")
ACTIONS = {"monochrome": "skip", **dict.fromkeys(FALLS, "identity"), **dict.fromkeys(HARD, "abort")}
FILE = Path(__file__).with_name("reviewed.json")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def _unique(items):
    value = dict(items)
    require(len(value) == len(items), "duplicate declaration key")
    return value


def approval(data):
    doc = json.loads(data, object_pairs_hook=_unique)
    expected = {
        "schema": 1,
        "scope": "B2",
        "source": "synthetic",
        "executed": False,
        "authority": "研究负责人确认，仅核准合成研究判据。产品规则不变。",
        "approved_aliases": list(NAMES),
        "pending_aliases": [],
        "target": PRIMARY,
        "other": OTHER,
        "fallback": ACTIONS,
    }
    _equal(doc, expected, "declaration")
    return doc


def cases():
    # A choice is made before the black-and-white test in pipeline.cpp.
    accepted = [
        ("SONY", "ILCE-7M4", PRIMARY),
        ("Sony", "ILCE-7M4", PRIMARY),
        ("SONY", "ILCE-7RM2", OTHER),
        ("Sony", "ILCE-7RM2", OTHER),
        *(("Sony", name, PRIMARY) for name in NAMES),
    ]
    denied = [
        ("Sony", name, "")
        for name in (
            "ILCE-7M3",
            "FX3",
            "ILCE-7M40",
            "Unknown",
            "",
            "ILCE-7M4X",
            "ILCE-7M4 extra",
            "A7 IVa",
            "A7M40",
            "Alpha 7 IV other",
        )
    ]
    denied.extend([("", "", ""), ("Other", "ILCE-7M4", ""), ("Other", "A7M4", "")])
    yield from (("normal", *row) for row in accepted + denied)
    yield from ((fault, "Sony", "ILCE-7M4", PRIMARY) for fault in ACTIONS)


def markers(fault):
    # Fault tokens apply to the SSF calculation only, after the base TC-B exists.
    short = {
        "short_table": ("sensitivity_values", 242),
        "bad_white": ("film_white", 0.0),
        "fit_failed": ("fit_success", False),
        "singular_fit": ("eye_det", 0.0005),
        "det_low": ("candidate_det", 0.64),
        "det_high": ("candidate_det", 1.46),
        "det_nonfinite": ("candidate_det", "nan"),
        "row_collapse": ("row_sum", 0.0000005),
        "bad_illuminant": ("illuminant_ok", False),
        "bad_space": ("space_ok", False),
    }
    changes = {} if fault not in short else dict([short[fault]])
    return {
        "sensitivity_values": 243,
        "film_white": 1.0,
        "fit_success": True,
        "eye_det": 1.0,
        "film_det": 1.0,
        "candidate_det": 1.0,
        "row_sum": 1.0,
        "illuminant_ok": True,
        "space_ok": True,
        **changes,
    }


def step(values):
    """Model just the specified branch outcomes, without fitting or matching."""
    if values["sensitivity_values"] < 243:
        return "short_table"
    if not values["illuminant_ok"]:
        return "bad_illuminant"
    if not values["space_ok"]:
        return "bad_space"
    if not (values["film_white"] > 0):
        return "bad_white"
    if not values["fit_success"]:
        return "fit_failed"
    if abs(values["eye_det"]) < 1e-3 or abs(values["film_det"]) < 1e-3:
        return "singular_fit"
    z = values["candidate_det"]
    if z == "nan" or not math.isfinite(z):
        return "det_nonfinite"
    if z < 0.65:
        return "det_low"
    if z > 1.45:
        return "det_high"
    if abs(values["row_sum"]) < 1e-6:
        return "row_collapse"
    return "matched"


def _source():
    basis = np.eye(3, dtype="<f4")
    ramp = np.array([(x, 15 - x, (5 * x + 3) % 16) for x in range(16)], dtype="<f4") / 16
    return np.vstack([basis, ramp, [[0, 0, 0], [1, 1, 1], [0.25, 0.25, 0.25]]]).astype("<f4")


def _base(bw):
    if bw:
        return np.array([[1, 0, 0], [0.125, 1, 0], [0, 0.25, 1]], dtype="<f8")
    return np.array([[1, 0.25, 0], [0, 1, 0], [0, 0, 1]], dtype="<f8")


def _response(choice):
    if choice == PRIMARY:
        return np.array([[1, 0, 0], [0, 0.75, 0.25], [0, 0, 1]], dtype="<f8")
    if choice == OTHER:
        return np.array([[1, 0, 0], [0.125, 0.875, 0], [0, 0, 1]], dtype="<f8")
    require(choice == "", "response id")
    return np.eye(3, dtype="<f8")


def _input(index, arm, fault, make, model):
    return {
        "case": index,
        "arm": arm,
        "group": "linear01",
        "source": "synthetic",
        "trigger": markers(fault),
        "make": make,
        "model": model,
        "hint": (make + " " + model if make or model else ""),
        "control": fault,
        "branch_present": arm != "absent",
        "recipe": {
            "process_version": 2,
            "camera_ssf_profile": "auto" if arm == "auto" else "off",
            "stock": "bw-control" if fault == "monochrome" else "colour-control",
        },
        "raw": {"mode": "compatible16", "half_size": False, "restore": 1.0, "wb": [1.5, 1.0, 1.25, 1.0]},
        "rgb": _source(),
        "base": _base(fault == "monochrome"),
    }


def sample_rows():
    """One set of fixture answers. Faults affect only the simulated SSF call."""
    rows = []
    for i, (fault, make, model, known) in enumerate(cases(), 1):
        for arm in ARMS:
            row = _input(i, arm, fault, make, model)
            chosen = known if arm == "auto" else ""
            attempted = bool(chosen) and fault != "monochrome"
            if not attempted:
                reason = (
                    "absent"
                    if arm == "absent"
                    else "off"
                    if arm == "off"
                    else "monochrome"
                    if chosen
                    else "unmatched"
                )
            else:
                reason = step(row["trigger"])
            action = ACTIONS.get(reason, "apply") if attempted else "skip"
            row.update(
                selected=chosen,
                reason=reason,
                attempted=attempted,
                returned=None if not attempted else action != "abort",
                right_products=int(attempted and action != "abort"),
            )
            if action == "abort":
                row.update(response=None, effective=None, uploaded=None, colour=None)
            else:
                r = _response(chosen if action == "apply" else "")
                row["response"] = r if attempted else None
                row["effective"] = row["base"] @ r if attempted else row["base"].copy()
                row["uploaded"] = row["effective"].astype("<f4")
                row["colour"] = row["rgb"] @ row["uploaded"].T
            rows.append(row)
    return rows


def _equal(value, ref, key):
    require(type(value) is type(ref), key + " type")
    if isinstance(ref, np.ndarray):
        require(
            value.dtype == ref.dtype
            and value.shape == ref.shape
            and value.flags.c_contiguous
            and np.isfinite(value).all()
            and value.tobytes() == ref.tobytes(),
            key + " bytes",
        )
    elif isinstance(ref, dict):
        require(value.keys() == ref.keys(), key + " keys")
        for child in ref:
            _equal(value[child], ref[child], key + "." + child)
    elif isinstance(ref, list):
        require(len(value) == len(ref), key + " length")
        for a, b in zip(value, ref, strict=True):
            _equal(a, b, key)
    else:
        require(value == ref, key)


def check(rows, *, declaration=None):
    """Adjudicate table, operation count and output independently of fixture rows."""
    approval(FILE.read_bytes() if declaration is None else declaration)
    required = {(i, arm): data for i, data in enumerate(cases(), 1) for arm in ARMS}
    require(type(rows) is list and len(rows) == len(required), "row count")
    counts = {"applied": 0, "identity_products": 0, "skipped": 0, "aborted": 0}
    for row in rows:
        require(type(row) is dict and type(row.get("case")) is int and type(row.get("arm")) is str, "key")
        index, arm = row["case"], row["arm"]
        require((index, arm) in required, "foreign or repeated row")
        fault, make, model, target = required.pop((index, arm))
        expected = _input(index, arm, fault, make, model)
        choice = target if arm == "auto" else ""
        attempted = bool(choice) and fault != "monochrome"
        failed = attempted and fault in HARD
        degraded = attempted and fault in FALLS
        if arm != "auto":
            reason = arm
        elif not target:
            reason = "unmatched"
        else:
            reason = fault if fault != "normal" else "matched"
        expected.update(
            selected=choice,
            attempted=attempted,
            reason=reason,
            returned=not failed if attempted else None,
            right_products=int(attempted and not failed),
        )
        if failed:
            counts["aborted"] += 1
            expected.update(response=None, effective=None, uploaded=None, colour=None)
        else:
            active = attempted and not degraded
            counts["applied" if active else "identity_products" if degraded else "skipped"] += 1
            r = _response(choice if active else "")
            m = expected["base"]
            if active:
                require(
                    not np.array_equal(r @ m, m @ r) and np.array_equal(r.sum(axis=1), np.ones(3)),
                    "weak control",
                )
            # Evaluate the product by columns. Pixel identity comes from a separate two-step evaluation.
            columns = [m @ column for column in r.T]
            dense = np.ascontiguousarray(np.column_stack(columns))
            pixels = np.array([m @ (r @ p.astype("<f8")) for p in expected["rgb"]], dtype="<f4")
            expected.update(
                response=r if attempted else None,
                effective=dense,
                uploaded=dense.astype("<f4"),
                colour=pixels,
            )
        _equal(row, expected, f"case {index} {arm}")
    require(not required, "missing row")
    return dict(cases=len(rows) // 3, **counts, c1_executed=False)
