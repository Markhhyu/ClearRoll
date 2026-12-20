"""Synthetic receipts and mutations. None of these fixtures qualify as a GPU run."""

import json
from pathlib import Path

import pytest
import subject_gpu as gpu
from raw_checks import Reject
from subject_checks import layers
from subject_summary import observations, summarize


def route(label):
    values = gpu.exposure_for(label)
    surface = {"hit": True, "vulkan": True, "wire": True, "bound": True, "cpu": [None] * 4}
    if values:
        surface.update(mask=0.1, grade=1.2, cpu=[0] * 4)
    return {"exposure": values, "neutral": True, "display": surface, "tiff": surface.copy()}


def recorded(name):
    data = Path(__file__).with_name(f"subject_{name}.jsonl")
    return [json.loads(line) for line in data.read_text(encoding="utf8").splitlines()]


def stable(group):
    return [
        (r["sample"], r["cold"], r["step"], r["strips"], r.get("mask"), r["display"], r["tiff"])
        for r in group
    ]


def test_recorded_stops():
    # Neither run may be reported as a successful refinement batch.
    runs = []
    for name in ("gpu_stop", "gpu_repeat"):
        rows = recorded(name)
        ((prefix, diag),) = observations(rows, paired=False, local=True, stopped=True)
        with pytest.raises(Reject):
            summarize(rows, paired=False, local=True)
        assert len(prefix) == 10
        assert diag["refinement"] == {"peak": 255, "n": 6868}
        for key, expected in (("display", (3488, 67585, 90, 72454)), ("tiff", (3761, 477172, 107, 501025))):
            assert tuple(diag[key][k] for k in ("near_peak", "near_n", "far", "far_n")) == expected
        runs.append((stable(prefix), diag))
    assert runs[0] == runs[1]
    optical = next(r for r in recorded("refined") if r.get("step") == "R0")
    assert optical["mask"] == diag["mask"] and optical["refinement"] == diag["refinement"]
    assert optical["display"]["far"] == optical["tiff"]["far"] == 0


def test_recorded_paired_controls():
    rows = recorded("gpu_paired")
    summary = summarize(rows, paired=True, local=True)
    assert len(summary) == 4 and all(g["steps"] == 34 for g in summary)
    assert all(g[k]["exact"] == 21 for g in summary for k in ("display", "tiff"))
    targets = [r for r in rows if "step" in r]
    assert stable(targets[:10]) == stable([r for r in recorded("gpu_stop") if "step" in r])
    # Compare only route-independent scalars across recipes. No file identifiers.
    optical = [r for r in recorded("paired") if "step" in r]
    assert len(targets) == len(optical) == 136
    assert sum("mask" in r for r in targets) == 44
    for a, b in zip(targets, optical):
        for field in ("sample", "step", "cold", "strips", "mask"):
            assert a.get(field) == b.get(field)


def test_fixed_gpu_batches():
    full = recorded("gpu_fixed")
    control = recorded("gpu_control")
    for rows, paired in ((full, False), (control, True)):
        results = summarize(rows, paired=paired, local=True)
        assert rows[-1] == {"completed": [2, 2], "blind": 0}
        assert sum(group["steps"] for group in results) == (136 if paired else 144)
        for key in ("display", "tiff"):
            assert sum(group[key]["exact"] for group in results) == (84 if paired else 88)
        with pytest.raises(Reject):
            summarize(rows[:-1], paired=paired, local=True)
        with pytest.raises(Reject):
            summarize(rows, paired=not paired, local=True)
    # Exact comparisons are within each run. Only anonymous scalar records
    # are available across batches, not pixel buffers or file identities.
    common = [r for r in full if r.get("step") and r["step"] not in ("R0", "reset")]
    assert stable(common) == stable([r for r in control if "step" in r])
    assert stable(common) == stable([r for r in recorded("gpu_paired") if "step" in r])
    diagnostics = [r for r in full if "refinement" in r and "step" not in r]
    assert len(diagnostics) == 4
    for diagnostic in diagnostics:
        gpu.zones(diagnostic, failed=False)
    for key in ("display", "tiff"):
        for field, value in (("near_peak", 255), ("near_n", 63), ("far", 1), ("d", 0.081)):
            bad = recorded("gpu_fixed")
            next(r for r in bad if "refinement" in r and "step" not in r)[key][field] = value
            with pytest.raises(Reject):
                summarize(bad, paired=False, local=True)


def test_no_gpu_replacement_after_blind_sample():
    rows = recorded("gpu_fixed")
    index = next(i for i, r in enumerate(rows) if r.get("step") == "S0")
    rows[index] = {"blind": 1, "peak": 0, "nz": 0, "pixels": 1000}
    with pytest.raises(Reject, match="blind fixed sample"):
        summarize(rows, paired=False, local=True)


def synthetic(paired):
    # Start with published optical measurements to exercise the SAME pixel
    # gates. Only the fabricated routing metadata is different.
    rows = recorded("paired" if paired else "refined")
    rows[0]["route"] = "local-pv2"
    for i, row in enumerate(rows):
        if "start" in row:
            name = row["start"]
            receipt = row["receipt"]
            receipt["gpu"] = route(name)
            receipt["hit"] = not row["cold"] and name != "B0"
            receipt["gpu"]["display"]["hit"] = receipt["hit"]
        elif "step" in row:
            row["hit"] = receipt["hit"]
            if row["step"] == "R0":
                rows[i - 1]["mask"] = row["mask"]
                for key in ("display", "tiff"):
                    stats = rows[i - 1][key]
                    stats.update(near_peak=stats["peak"], near_n=stats["nz"], far_n=0)
    return rows


@pytest.mark.parametrize("paired", [False, True])
def test_protocol(paired):
    rows = synthetic(paired)
    summary = summarize(rows, paired=paired, local=True)
    assert len(summary) == 4
    assert all(r["steps"] == 36 - 2 * paired for r in summary)
    with pytest.raises(Reject):
        summarize(rows, paired=not paired, local=True)
    with pytest.raises(Reject):
        summarize(rows, paired=paired)


@pytest.mark.parametrize("surface", ["display", "tiff"])
@pytest.mark.parametrize(
    "key,value",
    [
        ("vulkan", False),
        ("wire", False),
        ("bound", False),
        ("grade", 0),
        ("grade", float("nan")),
        ("grade", None),
        ("mask", -1),
        ("cpu", [0, 0, 0, 0.01]),
        ("cpu", [0, 0, 0]),
        ("cpu", None),
        ("cpu", [False] * 4),
        ("hit", False),
    ],
)
def test_each_surface(surface, key, value):
    r = route("R0")
    r[surface][key] = value
    with pytest.raises(Reject):
        gpu.path("R0", r)


@pytest.mark.parametrize(
    "label,wrong", [("B0", "O0"), ("O0", "B0"), ("R0", "B0"), ("S0", "O1"), ("edit", "C0"), ("C0", "S0")]
)
def test_arms(label, wrong):
    with pytest.raises(Reject):
        gpu.path(label, route(wrong))


@pytest.mark.parametrize(
    "patch",
    [
        {"exposure": 0},
        {"ev": -1},
        {"opacity": 0},
        {"contrast": 1},
        {"enabled": False},
        {"components": [1]},
        {"clarity": 0.1},
        {"lumaLow": 0},
        {"feather": 0.25},
    ],
)
def test_defaults(patch):
    layer = {"kind": "subject", "feather": 0.35, "exposure": -1}
    assert gpu.neutral([layer])
    layers("S0", [layer], None, gpu=True)
    layer.update(patch)
    with pytest.raises(Reject):
        evidence = route("S0")
        evidence["neutral"] = gpu.neutral([layer])
        gpu.path("S0", evidence)
        layers("S0", [layer], None, gpu=True)


@pytest.mark.parametrize(
    "name,cold,hit,extra",
    [
        ("B0", False, True, 0),
        ("O1", False, False, 0),
        ("C1", False, True, 0),
        ("R0", False, True, 1),
        ("reset", False, True, 1),
        ("repeat", False, True, 1),
        ("C0", True, True, 1),
        ("C0", True, False, 0),
        ("O1", True, False, 1),
    ],
)
def test_cache(name, cold, hit, extra):
    with pytest.raises(Reject):
        gpu.cache(name, cold, hit, extra)


@pytest.mark.parametrize("surface", ["display", "tiff"])
def test_r0_strict_zero(surface):
    rows = synthetic(False)
    i = next(i for i, row in enumerate(rows) if row.get("step") == "R0")
    rows[i][surface]["far"] = 1
    rows[i - 1][surface]["far"] = 1
    with pytest.raises(Reject, match="stroke"):
        summarize(rows, paired=False, local=True)


@pytest.mark.parametrize("failure", ["display", "tiff", "both"])
def test_stop(failure):
    rows = synthetic(False)
    i = next(i for i, r in enumerate(rows) if r.get("step") == "R0")
    rows = rows[:i]
    diagnostic = rows[-1]
    for key in ("display", "tiff"):
        if failure in (key, "both"):
            r = diagnostic[key]
            r.update(failure="stroke location", far=1, far_n=1, near_n=r["nz"] - 1)
    first = diagnostic["tiff" if failure == "tiff" else "display"]
    rows.append({"stop": "stroke location", **{k: v for k, v in first.items() if k != "failure"}})
    assert len(list(observations(rows, paired=False, local=True, stopped=True))) == 1
    with pytest.raises(Reject):
        summarize(rows, paired=False, local=True)
    for wrong in (rows[:-1], rows + [{}], rows[:-1] + [{"stop": "stroke location"}]):
        with pytest.raises(Reject):
            list(observations(wrong, paired=False, local=True, stopped=True))
    first["near_n"] = 0
    with pytest.raises(Reject, match="stroke zones"):
        list(observations(rows, paired=False, local=True, stopped=True))


def test_near_and_weak():
    import numpy as np
    from subject_checks import local_stats

    blank = np.zeros((400, 400, 3), dtype=np.uint16)
    ring = blank.copy()
    ring[77:80, 89:103] = 300
    ring[154:157, 89:103] = 300
    for image in (blank, ring):
        stats = local_stats(image, blank, zones=True)
        assert stats["failure"] == "missing near signal"
        assert stats["near_n"] == stats["near_peak"] == stats["far_n"] == stats["far"] == 0
    with pytest.raises(Reject):
        layers("S0", [{"kind": "subject", "feather": 0.35}], None, gpu=True)
