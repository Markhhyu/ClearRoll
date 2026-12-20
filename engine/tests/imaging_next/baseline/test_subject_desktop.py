"""Public counterexamples for the desktop collector. No model or private input."""

import numpy as np
import pytest
import subject_checks as g
from raw_checks import Reject, receipt


def reject(fn, *args):
    with pytest.raises(Reject):
        fn(*args)


def test_fresh_frame_and_cache():
    prev = dict(version=1, draws=2, count=3)
    after = dict(
        version=2, draws=3, count=4, full=True, presented=True, busy=False, mock=False, ready=True, errors=0
    )
    g.fresh(prev, after)
    for key, value in {
        **prev,
        "busy": True,
        "full": False,
        "presented": False,
        "mock": True,
        "errors": 1,
    }.items():
        reject(g.fresh, prev, {**after, key: value})
    for label, cold, hit in [
        ("B1", False, True),
        ("C2", False, False),
        ("O3", False, False),
        ("repeat", False, True),
        ("C0", True, False),
    ]:
        g.cache(label, cold, hit, 0)
        reject(g.cache, label, cold, not hit, 0)
    reject(g.cache, "repeat", False, True, 1)
    # The desktop does not forward the raster receipt. Exercise the host
    # contract separately, without attributing these fields to the UI.
    grid = dict(active=True, uploaded=False, width=40, height=30, bytes=4800, ms=0)
    receipt(True, grid, "brush", 1, (40, 30))
    for key, value in dict(uploaded=True, width=39, height=31, bytes=0, ms=1).items():
        reject(receipt, True, {**grid, key: value}, "brush", 1, (40, 30))


def test_model_and_mask():
    log = dict(segmenter=True, inference=1, direct=1, cpu=0, cache=0, fallback=False)
    assert g.model(log, True) == "DirectML"
    assert g.model(dict(log, direct=0, cpu=1), True) == "CPU"
    for key, val in dict(segmenter=False, fallback=True, cache=1, inference=0, direct=0, cpu=1).items():
        reject(g.model, dict(log, **{key: val}), True)
    yy, xx = np.indices((100, 120))
    ellipse = (((xx - 59.5) / 36) ** 2 + ((yy - 49.5) / 38) ** 2 < 1).astype(np.uint8) * 255
    for mask in (ellipse, ellipse * 0, np.full_like(ellipse, 255)):
        reject(g.mask_check, mask)
    assert g.mask_check(np.roll(ellipse, 15, axis=1))["asymmetric"] > 0.001


def test_layers_and_history():
    pen = dict(points=[[0.22, 0.28], [0.26, 0.30]], radius=0.08, feather=0.35)
    ordinary = dict(kind="brush", ev=1.5, feather=0.35, strokes=[pen])
    sub = dict(kind="subject", ev=-1, feather=0.35)
    assert g.layers("C0", [sub, ordinary], None) == pen
    g.layers("redo", [sub, dict(ordinary, ev=0.75)], pen)
    for change in (
        dict(enabled=False),
        dict(ev=0),
        dict(strokes=[]),
        dict(strokes=[dict(pen, erase=True)]),
    ):
        reject(g.layers, "C0", [sub, {**ordinary, **change}], pen)
    reject(g.layers, "back", [sub, dict(ordinary, ev=0.75)], pen)
    reject(g.layers, "clear", [sub], pen)
    reject(g.layers, "C0", [ordinary], pen)


@pytest.mark.parametrize("dtype", [np.uint8, np.uint16])
def test_position_signal_and_wrong_reference(dtype):
    y, x = np.indices((240, 360))
    field = g.distance((x + 0.5) / 360, (y + 0.5) / 240, 2 / 3)
    blank = np.zeros((240, 360, 3), dtype)
    brush = blank.copy()
    brush[field < 0.075] = np.iinfo(dtype).max // 2
    subject = blank.copy()
    subject[85:175, 150:250] = np.iinfo(dtype).max // 2
    history = {"B0": blank, "O0": brush, "S0": subject, "C0": subject + brush}
    g.surface(history, "C0", subject + brush, False)
    g.surface(history, "S0", subject, False)
    for wrong in (blank, subject, brush):
        reject(g.surface, history, "C0", wrong, False)
    for wrong in (blank, brush[:, ::-1], np.roll(brush, (-40, -120), (0, 1))):
        reject(g.signal, wrong, blank, True)
    reject(g.surface, history, "B1", blank, False)
    corrupt = brush.copy()
    corrupt[0, 0, 0] ^= 2
    for wrong in (blank, corrupt, brush[:, ::-1]):
        reject(g.surface, history, "O0", wrong, True)
    reject(g.surface, history, "clear", brush, False)
    reject(g.surface, history, "undo", subject, False)
    reject(g.surface, history, "C3", subject, False)
    mask = subject[:, :, 0]
    g.follow(mask, mask[:, ::-1], 1)
    g.follow(mask, np.roll(mask, (-40, -120), (0, 1)), 2)
    for index in (1, 2):
        reject(g.follow, mask, mask, index)


def test_refinement_and_receipt():
    from subject_desktop import receipt as audit

    original = np.zeros((100, 120), np.uint8)
    changed = original.copy()
    changed[23:33, 24:34] = 200
    g.refinement(original, changed, {})
    g.refinement(changed, original, {"erase": True})
    reject(g.refinement, original, changed, {"erase": True})
    reject(g.refinement, original, original, {})
    reject(g.refinement, changed, changed, {"erase": True})
    before = dict(version=1, draws=2, count=3, dropped=0)
    after = dict(
        version=2,
        draws=3,
        count=4,
        dropped=0,
        ready=True,
        errors=0,
        mock=False,
        busy=False,
        presented=True,
        full=True,
        tier="full",
        hit=True,
    )
    log = dict(fallback=False, inference=0, cache=0, cpu=0, direct=0, segmenter=False)
    meta = dict(params=True, geometry=True, events=[["full", "presented", True]], layers=[], maskWidth=0)
    row = dict(prev=before, after=after, end=after, meta=meta, before=log, observed=log, final=log)
    assert audit(row, "B1", False, None, False)[1]["hit"]
    reject(audit, row, "B0", False, None, False)
    reject(audit, dict(row, observed=dict(log, cpu=1, inference=1)), "B1", False, None, False)
    for key, value in dict(geometry=False, params=False, events=[["full", "stale", True]]).items():
        reject(audit, dict(row, meta={**meta, key: value}), "B1", False, None, False)
    reject(audit, dict(row, end=dict(after, version=3)), "B1", False, None, False)
    reject(
        audit,
        dict(row, after=dict(after, tier="live"), meta=dict(meta, events=[["live", "presented", True]])),
        "B1",
        False,
        None,
        False,
    )


def test_refinement_failure_does_not_pass_as_additive():
    assert len(g.steps(True)) == 25 and len(g.steps(False)) == 27
    assert "R0" not in g.steps(True) and "R0" in g.steps(False)
    assert len(g.COLD) == 9
    blank = np.zeros((240, 360, 3), np.uint16)
    modified = blank.copy()
    modified[65:75, 80:90] = 20000
    modified[140, 200, 0] = 467
    assert g.local_stats(modified, blank)["far"] == 467
    reject(g.surface, {"S0": blank, "B0": blank}, "R0", modified, False)
