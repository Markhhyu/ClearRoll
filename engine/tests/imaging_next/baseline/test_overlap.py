"""CPU-only negative controls. No Tauri, device or user data."""

import itertools

import numpy as np
import overlap as p
import overlap_probe as probe
import overlap_summary as stats
import pytest
from raw_checks import Reject


def test_layout():
    d, o = p.template("D128"), p.template("O128")
    assert len(d) == len(o) == 128
    for a, b in zip(d, o):
        assert a["feather"] == b["feather"] == 1 and a["radius"] == b["radius"] == 0.022
        assert len(a["points"]) == len(b["points"]) == 64
        np.testing.assert_allclose(
            np.diff(a["points"], axis=0), np.diff(b["points"], axis=0), atol=1e-12
        )
        assert b == o[0]
    for a, b in itertools.combinations(d, 2):
        x, y = a["points"][0]
        u, v = b["points"][0]
        assert abs(x - u) > 0.05 or abs(y - v) > 0.044 * 1.51
    for image in range(4):
        for cycle in (0, 8):
            assert p.order(cycle + image) == p.order(cycle + image + 4)[::-1]


def test_signal():
    zero = np.zeros((720, 1080, 3), np.uint16)
    image = zero.copy()
    image[206:214, 255:263, 0] = 256
    assert p.zones(image, zero, "O128")[:2] == [256, 64]
    image[0, -1, 0] = 1
    with pytest.raises(Reject, match="far"):
        p.zones(image, zero, "O128")
    with pytest.raises(Reject, match="near"):
        p.zones(zero, zero, "D128")


def test_query():
    shader = probe.overlay()
    assert shader.index("probe_, 0);") < shader.index(probe.DISPATCH) < shader.index("probe_, 1);")
    assert "vkGetQueryPoolResults" in shader
    assert p.tick(f"120 36 1 {2**36 - 3000} 1000 4318 1", 120, 400000)[0] == 4
    for bad in (
        "120 0 1 0 1000",
        "120 64 nan 0 1000",
        "120 64 1 1 1",
        "119 64 1 0 1000",
        "120 64 1 0 400000000",
    ):
        with pytest.raises(Reject):
            p.tick(bad + " 4318 1", 120, 400000)


@pytest.mark.parametrize(
    "field,value",
    [
        ("bound", False),
        ("hit", False),
        ("wire", False),
        ("cpu", [0, 0, 1, 0]),
        ("vulkan", False),
        ("grade", 0),
    ],
)
def test_events(field, value):
    path = {
        "vulkan": True,
        "wire": True,
        "bound": True,
        "hit": True,
        "cpu": [0] * 4,
        "mask": 0,
        "grade": 0.1,
    }
    a = {"us": 15000, "tier": "live", "format": "rgba8", "status": "presented", "path": path}
    b = {"us": 435000, "tier": "full", "format": "rgba16", "status": "presented", "path": path.copy()}
    prev, after = {"count": 3, "dropped": 0}, {"count": 5, "dropped": 0}
    assert p.event_pair([a, b], prev, after) == 0
    with pytest.raises(Reject):
        p.event_pair([a, a], prev, after)
    b["path"][field] = value
    with pytest.raises(Reject):
        p.event_pair([a, b], prev, after)


def test_tail_and_equality():
    assert stats.quantile([1] * 18 + [5, 999], True) == 5
    assert stats.quantile([1] * 10 + [2] * 10, False) == 1.5

    def pairs(delta):
        row = {"A": [30000] * 20, "B": [30000 + delta] * 20}
        return [row, dict(reversed(row.items()))] * 4

    for d, decision in [(16666, "below"), (16667, "uncertain"), (16668, "material")]:
        assert stats.contrast(pairs(d), "A", "B", False, 1000)["decision"] == decision
    rows = pairs(20000)
    rows[1::2] = pairs(-1000)[1::2]
    result = stats.contrast(rows, "A", "B", False, 1000)
    assert result["reversal"] and result["decision"] == "uncertain"
    assert stats.drift(list(range(1, 21)))
    with pytest.raises(Reject):
        stats.quantile([1] * 19, True)


def test_binding_with_thumbnail(tmp_path):
    from overlap_capture import ticks

    logs = tmp_path / "LOCALAPPDATA"
    logs.mkdir()
    data = [
        "2 150 64 1 10 4010 4318 10272",
        "0 90 64 1 10 9010 4318 10272",
        "3 200 64 1 10 6010 4318 10272",
    ]
    events = [{"trace": "view-2", "w": 10, "h": 15}, {"trace": "view-3", "w": 10, "h": 20}]

    def run(lines):
        (logs / "ticks").write_text("\n".join(lines))
        return ticks(tmp_path, {"aux": 0}, events, 400000)

    assert run(data) == [4, 6]
    for broken in (
        data[:-1],
        data + data,
        data + [data[0].replace("2 150", "7 150")],
        [data[0].replace("150", "151"), *data[1:]],
    ):
        with pytest.raises(Reject):
            run(broken)


def test_no_pooled_or_incomplete_release():
    with pytest.raises(Reject):
        stats.parse([{"mode": "plain", "batch": 1, "sample": 1, "admission": [50, 5, 2000]}])
    with pytest.raises(Reject):
        stats.parse(
            [{"mode": "plain", "batch": 0, "sample": 0, "admission": [50, 5, 2000], "debug": "text"}]
        )
    with pytest.raises(Reject):
        stats.quantile([True] * p.REPS, False)


def test_public_replay():
    import json
    from pathlib import Path

    lines = Path(__file__).with_name("overlap.jsonl").read_text().splitlines()
    rows = [json.loads(line, object_pairs_hook=stats.unique_keys) for line in lines]
    parsed = stats.parse(rows)
    assert [len(x) for x in parsed.values()] == [16, 8]
    assert stats.contrast(parsed_first(parsed), "S1", "O128", False, 1000)["decision"] == "material"
    assert stats.contrast(parsed_first(parsed), "D128", "O128", False, 1000)["decision"] == "uncertain"
    for bad in (rows[:-1], rows + [rows[-1]], rows[16:]):
        with pytest.raises(Reject):
            stats.parse(bad)
    rows[4]["rows"][0][0] = None
    with pytest.raises(Reject):
        stats.parse(rows)


def parsed_first(parsed):
    return [{arm: [v[0] for v in series] for arm, series in batch.items()} for batch in parsed["plain"]]


def test_sensitivity_and_stops():
    from pathlib import Path

    root = Path(__file__).parent
    pilot = stats.read_records(root / "overlap_pilot.jsonl")
    stops = stats.read_records(root / "overlap_stops.jsonl")
    stats.previous(pilot, stops)
    with pytest.raises(Reject):
        stats.previous(pilot, stops[3:])
    pilot[3]["metrics"]["0"]["far"] = 1
    with pytest.raises(Reject):
        stats.previous(pilot, stops)
    ab = {"a": [30000] * 20, "b": [50000] * 20}
    ba = {"b": [90000] * 20, "a": [30000] * 20}
    out = stats.contrast([ab, ba] * 4, "a", "b", False, 1000)
    assert out["ms_exact"][0] == "40" and out["order_gap"] and not out["reversal"]
    assert out["decision"] == "material" and out["sensitivity"] == "uncertain"
    for values in ([85, 0, 1024], [55, 40, 1024], [55, 10, 7000]):
        with pytest.raises(Reject):
            stats.resource(values, True)
    assert "probe_pixels_ = probe_id_ = 0" in probe.overlay()
