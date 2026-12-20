"""Synthetic clocks and anonymous scalars only. No driver, model or original required."""

from collections import Counter

import attribution as m
import attribution_lean as lean
import attribution_probe as probe
import attribution_summary as summary
import overlap as plan
import pytest
from raw_checks import Reject


def fixture(action=1):
    def tier(i, base):
        t = 2 * action + i
        js = [
            base + x for x in (100, 200, 300, 400, 500, 600, 700, 800, 5700, 5800, 5900, 6000, 6100, 6200)
        ]
        rust = [t, 23456, 200, 400, 100, 3500, 700, 400, 4800]
        host = list(range(0, 1200, 100)) + [2900, 3100]
        link = [t, action, i + 1, t, 1000, 1200, 200, 300, 1, 1, 100]
        return [t, js, rust, host, link]

    return [
        12000,
        420000,
        500,
        600,
        action,
        action,
        [100, 200, 300, 400, 500, 600],
        [7000, 8000, 409000],
        tier(0, 600),
        tier(1, 409000),
        [416000, 419000, 425000, [], 1],
    ]


def test_accounting():
    row = fixture()
    first, full = m.decompose(row, 1)
    assert sum(first.values()) == 12000 and sum(full.values()) == 420000
    assert first["liveCanvas"] == 5200 and "liveCanvas" not in full
    assert full["delay"] == 400000 and full["timerExcess"] == 1000
    assert m.diagnostics(row)["overlap"] == 4000
    assert first["live.host.otherViewRecord"] == 200
    assert first["live.host.renderGap"] == 100
    assert first["live.pipeGap"] == 400
    assert first["live.bridgeGap"] == 200
    assert first["live.encodeDrop"] == 400
    row[0] = 7500
    row[2] = 800
    assert m.diagnostics(row)["overlap"] == 0 and full == m.decompose(row, 1)[1]


@pytest.mark.parametrize(
    ("where", "value"),
    [
        ((0,), None),
        ((1,), 15000000),
        ((2,), 0),
        ((2,), 400000),
        ((3,), 2051),
        ((4,), 2),
        ((5,), 3),
        ((6,), [1, 2]),
        ((6, 2), 9000),
        ((7, 2), 406999),
        ((8, 0), 999),
        ((9, 1, 0), 400000),
        ((8, 2, 8), 5300),
        ((8, 2, 3), 999),
        ((8, 3, 4), 50),
        ((9, 3, 13), 4000),
        ((9, 4, 0), 1),
        ((9, 4, 1), 2),
        ((9, 4, 2), 1),
        ((9, 4, 3), 88),
        ((9, 4, 4), 1400),
        ((9, 4, 6), 1200),
        ((9, 4, 8), 0),
        ((9, 4, 9), 0),
        ((9, 4, 10), 200),
        ((10, 1), 1),
        ((10, 1), "private"),
    ],
)
def test_reject(where, value):
    row = fixture()
    item = row
    for index in where[:-1]:
        item = item[index]
    item[where[-1]] = value
    with pytest.raises(Reject):
        m.decompose(row, 1)


def test_order():
    matrix = list(m.schedule())
    assert len(matrix) == 32
    for image in range(4):
        pairs = [
            (mode, plan.order(b).index("S1") < plan.order(b).index("O128"))
            for mode, b in matrix[::2]
            if b % 4 == image
        ]
        assert len(set(pairs)) == 4
        assert Counter(x[0] for x in pairs) == {"plain": 2, "ticks": 2}


def test_probe_sources():
    assert "at_tick(probe_id_" in probe.gpu()
    assert "a[22]=gpu_local" in probe.host()
    assert "OpenFileMappingA" in probe.rpc()
    assert "at_header" in probe.rust_host() and "_cmd" in probe.rust_lib()
    for s in ("", "a a"):
        with pytest.raises(ValueError, match="anchor drift"):
            probe.edit(s, [("a", "b")])


def test_unknown_field():
    with pytest.raises(Reject):
        summary.parse(
            [{"mode": "plain", "batch": 0, "sample": 0, "admission": [55, 3, 4000], "unknown": 1}]
        )


def test_cold_setup_needs_a_presentation():
    row = {
        "setup": "B0",
        "metrics": {
            "version": 1,
            "draws": 1,
            "renders": 2,
            "stale": 1,
            "hit": False,
            "inference": 0,
            "cache": 0,
        },
    }
    summary.setup(row, "B0")
    row["metrics"]["stale"] = 2
    with pytest.raises(Reject):
        summary.setup(row, "B0")


def test_signed_residual():
    r = fixture()
    r[8][2][8] = 5250
    assert m.decompose(r, 1)[0]["live.bridgeGap"] == -250
    r[8][2][8] += 1
    with pytest.raises(Reject):
        m.decompose(r, 1)


def test_revision_boundaries():
    row = fixture()
    row[10][3] = [[41, 0, 0, 550], [42, 5000, 6000, 7000], [43, 8200, 8500, 0]]
    m.decompose(row, 1)
    assert m.diagnostics(row)["carry"] == 1
    assert m.diagnostics(row)["sidecar"] == 1300
    row[10][3][2][0] = 42
    with pytest.raises(Reject):
        m.decompose(row, 1)


def test_aux_limit_and_quantization():
    row = fixture()
    row[3] = 2050
    row[9][4][4] = 0
    m.decompose(row, 1)
    row[10][4] = 3
    with pytest.raises(Reject):
        m.decompose(row, 1)


def test_anchor_uses_same_actions():
    series = [fixture(i + 1) for i in range(20)]
    for i, row in enumerate(series):
        row[0] += i * 10
        row[6][0] = (100 - i) if i != 18 else 199
    vector = summary.anchors(series, 0, True)
    assert sum(vector.values()) == 12180 and vector["mutate"] == 199
    assert sum(summary.anchors(series, 0, False).values()) == 12095


def test_truncated_signed_and_rollback():
    with pytest.raises(Reject, match="truncated"):
        summary.parse([])
    assert not summary.heating(list(range(-40, -20)))
    assert summary.heating(list(range(20, 40)))
    assert summary.rollback([[1, 0, 0, 0], [2, 0, 1, 1], [3, 1, 1, 0]])
    assert not summary.rollback([[1, 0, 1, 0], [2, 0, 0, 0], [3, 0, 1, 0]])
    with pytest.raises(Reject):
        summary.rollback([[2, 0, 0, 0]])


def light_fixture():
    z = fixture()
    z[2:4] = [None, None]
    z[5] = 5
    for i in range(2):
        tag, js = z[8 + i][:2]
        z[8 + i] = [tag, js, [3100, 400, 100, 700, 600, 400], 5, i + 1]
    z[10] = [4, 600, 690, 3, 680, 650, 670, 409290, 409230, 416000, 417000, 1]
    return z


def test_light_slots():
    r = light_fixture()
    a, b = lean.decompose(r, 1)
    assert sum(a.values()) == r[0] and sum(b.values()) == r[1]
    assert a["inFlight"] == 90 and a["live.hostRest"] == 1000
    assert b["full.commandRoundTrip"] == 1900
    assert lean.diagnostics(r)["printLast"] == 1
    assert not any(k in b for k in ["liveCanvas", "full.host.parse", "liveGpu"])
    r[10][:7] = [0, 0, 610, 0, 0, 0, 0]
    assert lean.decompose(r, 1)[0]["inFlight"] == 0
    assert list(lean.schedule()) == [("lean" if mode == "ticks" else mode, b) for mode, b in m.schedule()]
    with pytest.raises(Reject, match="truncated"):
        summary.parse([], False, lean)


@pytest.mark.parametrize(
    ("where", "value"),
    [
        ((4,), 2),
        ((5,), 7),
        ((8, 0), 5),
        ((8, 3), 3),
        ((9, 4), 1),
        ((9, 2, 0), 6000),
        ((9, 2, 1), 4000),
        ((9, 2, 2), 900),
        ((9, 1, 3), 0),
        ((7, 2), 10000),
        ((10, 0), 3),
        ((10, 3), 2),
        ((10, 4), 700),
        ((10, 6), 640),
        ((10, 7), 0),
        ((10, 8), "private"),
        ((10, 9), 100),
        ((10, 11), 3),
        ((10, 10), 0),
        ((9,), []),
    ],
)
def test_light_reject(where, value):
    r = light_fixture()
    leaf = r
    for k in where[:-1]:
        leaf = leaf[k]
    leaf[where[-1]] = value
    with pytest.raises(Reject):
        lean.decompose(r, 1)


def test_repeat_rollback():
    prior = ["first P50 level_ci D128"]
    result = {
        "hard_failures": ["full P50 perturb S1"],
        "passed": False,
        "fallback_action": "diagnostic_only",
    }
    with pytest.raises(Reject):
        lean.apply_streak(result, ["first P95 tail_warn S1"])
    assert lean.apply_streak(result, prior)["fallback_action"] == "ROLLBACK_REQUIRED"
    result.update(hard_failures=["first residual S1"], fallback_action="diagnostic_only")
    assert lean.apply_streak(result, prior)["fallback_action"] == "diagnostic_only"
    result.update(hard_failures=["first P95 flip O128-D128"])
    assert lean.apply_streak(result, prior)["perturbation_streak"] == 2
