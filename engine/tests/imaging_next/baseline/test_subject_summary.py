"""Replay scalar observations only. CI never opens a photo or starts the app."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
import subject_summary
from raw_checks import Reject


def recorded():
    path = Path(__file__).with_name("subject_observations.jsonl")
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def test_additive_observations():
    result = subject_summary.summarize(recorded())
    assert len(result) == 4 and all(row["steps"] == 34 for row in result)
    assert sum(row["tiff"]["exact"] for row in result) == 84
    assert sum(row["display"]["exact"] for row in result) == 84


def synthetic_full():
    """Exercise the verifier before collection. These invented steps are never evidence."""
    rows = recorded()
    rows[0]["scope"] = "including refinement"
    result = []
    for row in rows:
        result.append(row)
        if row.get("step") != "S0":
            continue
        start = result[-2]
        stroke = {"peak": 256, "nz": 64, "pixels": 1024, "far": 0, "d": 0.08}
        diagnostic = {"refinement": {"n": 64, "peak": 4}, "display": stroke, "tiff": stroke.copy()}
        exact = {"maximum": 0, "unequal": 0}
        reset = dict(row, step="reset", display=exact, tiff=exact.copy())
        del reset["mask"]
        result.extend(
            [
                dict(start, start="R0"),
                diagnostic,
                dict(row, step="R0", **deepcopy(diagnostic)),
                dict(start, start="reset"),
                reset,
            ]
        )
    return result


def test_full_order():
    rows = synthetic_full()
    groups = subject_summary.summarize(rows, paired=False)
    assert len(groups) == 4 and all(group["steps"] == 36 for group in groups)
    assert all(group[k]["exact"] == 22 for group in groups for k in ("display", "tiff"))
    with pytest.raises(Reject, match="batch"):
        subject_summary.summarize(recorded(), paired=False)
    i = next(i for i, row in enumerate(rows) if row.get("step") == "R0")
    for missing in (i - 1, i, i + 1, i + 2):
        with pytest.raises(Reject):
            subject_summary.summarize(rows[:missing] + rows[missing + 1 :], paired=False)


@pytest.mark.parametrize(
    "key,field,value",
    [
        ("refinement", "peak", 3),
        ("refinement", "n", 63),
        ("tiff", "far", 1),
        ("display", "far", 1),
        ("tiff", "nz", 63),
        ("display", "d", 0.080001),
        ("tiff", "failure", "stroke location"),
    ],
)
def test_refinement_tampering(key, field, value):
    rows = synthetic_full()
    i = next(i for i, row in enumerate(rows) if row.get("step") == "R0")
    rows[i - 1][key][field] = value
    with pytest.raises(Reject, match="diagnostic"):
        subject_summary.summarize(rows, paired=False)
    rows[i][key][field] = value
    with pytest.raises(Reject):
        subject_summary.summarize(rows, paired=False)


@pytest.mark.parametrize("key", ["display", "tiff"])
def test_reset_exact(key):
    rows = synthetic_full()
    next(row for row in rows if row.get("step") == "reset")[key]["unequal"] = 1
    with pytest.raises(Reject, match="exact"):
        subject_summary.summarize(rows, paired=False)


@pytest.mark.parametrize(
    ("step", "cold", "keys", "value"),
    [
        ("S0", False, "receipt.log.fallback", True),
        ("S0", False, "receipt.log.segmenter", False),
        ("S1", False, "display.aligned", 0.849999),
        ("S2", False, "tiff.stationary", 1),
        ("C0", True, "receipt.log.cache", 1),
        ("C1", True, "tiff.unequal", 1),
        ("C2", False, "receipt.hit", True),
        ("B1", False, "receipt.hit", False),
        ("O0", False, "display.far", 1),
        ("O1", False, "display.d", 0.080001),
        ("C0", False, "tiff.pen.nz", 63),
        ("C0", False, "display.subject.peak", 255),
        ("C0", False, "mask.area", 0),
        ("repeat", False, "receipt.log.inference", 99),
        ("undo", False, "receipt.presented", False),
        ("redo", False, "receipt.fresh", False),
        ("clear", False, "display.maximum", 1),
        ("S3", False, "receipt.readback", 2),
    ],
)
def test_corrupt_observation(step, cold, keys, value):
    rows = recorded()
    field = "start" if keys.startswith("receipt.") else "step"
    target = next(row for row in rows if row.get(field) == step and row["cold"] is cold)
    *parents, key = keys.split(".")
    for parent in parents:
        target = target[parent]
    target[key] = value
    with pytest.raises(Reject):
        subject_summary.summarize(rows)


def test_incomplete():
    rows = recorded()
    for invalid in (rows[:-1], rows[:3] + rows[5:], rows + rows[-1:]):
        with pytest.raises(Reject):
            subject_summary.summarize(invalid)


@pytest.mark.parametrize("name", subject_summary.steps(True))
def test_consistently_forged_cache(name):
    rows = recorded()
    for row in rows:
        if row.get("sample") != 1 or row["cold"]:
            continue
        if row.get("start") == name:
            row["receipt"]["hit"] = not row["receipt"]["hit"]
        if row.get("step") == name:
            row["hit"] = not row["hit"]
    with pytest.raises(Reject, match="transition cache|repeat miss"):
        subject_summary.summarize(rows)


@pytest.mark.parametrize(
    "name,cold",
    [("B0", False), ("O0", False), ("empty", False), ("clear", False), ("B2", True), ("O1", True)],
)
def test_consistently_forged_inference(name, cold):
    rows = recorded()
    for row in rows:
        if row.get("sample") != 1 or row["cold"] != cold:
            continue
        if row.get("start") == name:
            log = row["receipt"]["log"]
            log["inference"] += 1
            log["cpu"] += 1
        if row.get("step") == name:
            row["inference"] += 1
    with pytest.raises(Reject, match="unexpected subject activity|clear inference"):
        subject_summary.summarize(rows)
