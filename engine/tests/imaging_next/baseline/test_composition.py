"""CPU-only counterexamples for the composition checker, independent of host availability."""

import composition as c
import composition_cache
import numpy as np
import pytest


def example():
    blank = np.zeros((144, 192, 3), dtype="<u2")
    brush = blank.copy()
    brush[37:47, 31:61, 0] = 200
    brush[42, 64, 0] = 10  # a clipped sliver survives the 64 px shift
    frames = {}
    rows = []
    for arm, label, states in c.schedule():
        for i, state in enumerate(states):
            if arm == "blank":
                frame = blank
            elif arm == "mirror":
                frame = brush[:, ::-1]
            else:
                frame = brush
            frames[arm, label, i] = frame.copy(), arm
            rows.append(
                {
                    "arm": arm,
                    "run": label,
                    "state": state,
                    "index": i,
                    "print_cached": i != 0,
                    "optical": {"uploaded": arm != "blank" and i == 0, "ms": 0},
                }
            )
    return frames, rows


def test_equivalent_targets_and_controls():
    frames, rows = example()
    # Different T1 framing can change the picture. Only compare within the same target.
    for label, index in (("warm", 2), ("cold1", 0)):
        for arm in ("blank", "brush"):
            frames[arm, label, index][0][:, :, 1] += 17
    report = c.evaluate(frames, rows)
    assert report["consistent"] and report["all_hits"]
    checks = report["controls"]["rejected"]
    assert len(checks) == 5 and all(not result["equal"] for result in checks.values())
    assert checks["two_codes"]["max"] == 2 and checks["two_codes"]["count"] == 1


@pytest.mark.parametrize("mutation", ["geometry", "grid", "one_code"])
def test_reject_old_output(mutation):
    frames, rows = example()
    key = "brush", "warm", 2
    data, grid = frames[key]
    if mutation == "geometry":
        frames[key] = data[:, ::-1], grid
    elif mutation == "grid":
        frames[key] = data, "wrong"
    else:
        data[0, 0, 0] = 1
    report = c.evaluate(frames, rows)
    assert not report["consistent"]
    assert [p["comparison"]["equal"] for p in report["pairs"]] == [True, False, True, True]


def test_invalidation_is_not_a_hit():
    frames, rows = example()
    rows[3]["print_cached"] = False
    result = c.evaluate(frames, rows)
    assert result["consistent"] and not result["all_hits"]
    assert not result["pairs"][2]["triggered"]


@pytest.mark.parametrize("fault", ["stale", "disabled", "blank", "upload", "restore", "pixels", "missing"])
def test_selective_refresh(fault):
    frames, rows = example()
    for row in rows:
        if row["arm"] == "brush" and row["index"] > 1:
            row["print_cached"] = False
    composition_cache.check_surface(c.evaluate(frames, rows))
    if fault == "pixels":
        frames["brush", "warm", 2][0][0, 0, 0] ^= 1
    elif fault == "upload":
        rows[2]["optical"]["uploaded"] = True
    elif fault == "missing":
        rows.pop(4)
    else:
        index = {"stale": 2, "disabled": 1, "blank": 11, "restore": 4}[fault]
        rows[index]["print_cached"] = not rows[index]["print_cached"]
    with pytest.raises(ValueError):
        composition_cache.check_surface(c.evaluate(frames, rows))


@pytest.mark.parametrize("fault", ["blank", "repeat", "far", "mirror", "cold_restore"])
def test_inadequate_controls_stop_comparison(fault):
    frames, rows = example()
    if fault == "blank":
        frames["blank", "warm", 2][0][0, 0, 0] = 1
    elif fault == "repeat":
        frames["brush", "warm", 0][0][0, 0, 0] = 1
    elif fault == "far":
        for i in (0, 3):
            frames["brush", f"cold{i}", 0][0][0, 0, 0] = 1
    elif fault == "mirror":
        frames["mirror", "cold0", 0] = frames["brush", "cold0", 0]
    else:
        frames["brush", "cold3", 0][0][0, 0, 0] = 1
    with pytest.raises(ValueError):
        c.evaluate(frames, rows)


def test_cpu_grid_matches_coverage():
    mask = np.zeros((240, 320), dtype="u1")
    mask[60:80, 65:85] = 255
    grid = mask.astype("<f4") / 170
    assert c.grid_check(grid, mask, "brush")["gpu_readback"] is None
    for wrong in [grid[:, ::-1], grid * 0, -grid, grid.T, np.roll(grid, 1, axis=1)]:
        with pytest.raises(ValueError):
            c.grid_check(wrong, mask, "brush")


def test_frozen_geometry():
    requests = [c.request("preview", "brush", i) for i in range(4)]
    assert requests[0]["geometry"] == requests[3]["geometry"]
    assert requests[1]["geometry"]["flipH"] and not requests[2]["geometry"]["flipH"]
    assert {tuple(q["geometry"]["crop"][k] for k in ("width", "height")) for q in requests} == {(0.6, 0.6)}
    assert all(q["source_geometry"] == {} and q["process_version"] == 2 for q in requests)
    assert len({str(q["adjustments"]) for q in requests}) == 1
    assert c.request("proof", "brush", 0)["tier"] == c.request("tiff16", "brush", 0)["tier"] == "full"


def test_rgb_statistics_ignore_constant_alpha():
    # One changed channel in six RGB samples falls above P95 in both layouts.
    a = np.zeros((1, 2, 4), dtype="<u2")
    a[:, :, 3] = 65535
    b = a.copy()
    b[0, 1, 0] = 600
    assert c.difference(a, b) == c.difference(a[:, :, :3], b[:, :, :3])


def test_nonidentity_source_rejected_even_if_shared():
    c.check_params({**c.PARAMS, **c.IDENTITY})
    for field in c.IDENTITY:
        forged = {**c.PARAMS, **c.IDENTITY, field: 0.5}
        with pytest.raises(ValueError, match="parameter delta"):
            c.check_params(forged)


@pytest.mark.parametrize("claim", [{"uploaded": True}, {"ms": 1.0}])
def test_reject_contradictory_cache_receipts(claim):
    frames, rows = example()
    rows[2]["optical"].update(claim)
    with pytest.raises(ValueError, match="contradictory"):
        c.evaluate(frames, rows)
