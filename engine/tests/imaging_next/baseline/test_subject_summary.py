"""Replay scalar observations only. CI never opens a photo or starts the app."""

import json
from pathlib import Path

import pytest
import subject_summary
from raw_checks import Reject


def recorded(name="subject_observations.jsonl"):
    path = Path(__file__).with_name(name)
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


@pytest.mark.parametrize("name", ["subject_observations.jsonl", "subject_paired.jsonl"])
def test_additive_observations(name):
    result = subject_summary.summarize(recorded(name))
    assert len(result) == 4 and all(row["steps"] == 34 for row in result)
    assert sum(row["tiff"]["exact"] for row in result) == 84
    assert sum(row["display"]["exact"] for row in result) == 84


def test_full_order():
    rows = recorded("subject_refined.jsonl")
    groups = subject_summary.summarize(rows, paired=False)
    assert len(groups) == 4 and all(group["steps"] == 36 for group in groups)
    assert all(group[k]["exact"] == 22 for group in groups for k in ("display", "tiff"))
    with pytest.raises(Reject, match="batch"):
        subject_summary.summarize(recorded(), paired=False)
    i = next(i for i, row in enumerate(rows) if row.get("step") == "R0")
    for missing in (i - 1, i, i + 1, i + 2):
        with pytest.raises(Reject):
            subject_summary.summarize(rows[:missing] + rows[missing + 1 :], paired=False)


def test_unchanged_controls():
    # Preserve anonymous sample order and compare the common observable values,
    # excluding timing-dependent counters. This cannot establish file identity.
    def controls(rows):
        return [
            (r["sample"], r["cold"], r["step"], r["display"], r["tiff"], r.get("mask"), r["strips"])
            for r in rows
            if "step" in r and r["step"] not in ("R0", "reset")
        ]

    original = controls(recorded())
    assert len(original) == 136
    assert controls(recorded("subject_refined.jsonl")) == original
    assert controls(recorded("subject_paired.jsonl")) == original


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
    rows = recorded("subject_refined.jsonl")
    i = next(i for i, row in enumerate(rows) if row.get("step") == "R0")
    rows[i - 1][key][field] = value
    with pytest.raises(Reject, match="diagnostic"):
        subject_summary.summarize(rows, paired=False)
    rows[i][key][field] = value
    with pytest.raises(Reject):
        subject_summary.summarize(rows, paired=False)


@pytest.mark.parametrize("key", ["display", "tiff"])
@pytest.mark.parametrize("field", ["maximum", "unequal"])
def test_reset_exact(key, field):
    rows = recorded("subject_refined.jsonl")
    next(row for row in rows if row.get("step") == "reset")[key][field] = 1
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


@pytest.mark.parametrize("name", subject_summary.steps(False))
def test_consistently_forged_cache(name):
    paired = name not in ("R0", "reset")
    rows = recorded() if paired else recorded("subject_refined.jsonl")
    for row in rows:
        if row.get("sample") != 1 or row["cold"]:
            continue
        if row.get("start") == name:
            row["receipt"]["hit"] = not row["receipt"]["hit"]
        if row.get("step") == name:
            row["hit"] = not row["hit"]
    with pytest.raises(Reject, match="transition cache|repeat miss"):
        subject_summary.summarize(rows, paired=paired)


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
