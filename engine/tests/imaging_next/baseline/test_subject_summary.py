"""Replay scalar observations only. CI never opens a photo or starts the app."""

import json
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
