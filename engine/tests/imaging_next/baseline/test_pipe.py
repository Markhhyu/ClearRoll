"""Adversarial offline replay without a device."""

import json
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pipe_plan as plan
import pipe_summary as summary
import pytest
import test_wire
from raw_checks import Reject


def fixture():
    old = test_wire.fixture()
    rows = []
    for pos, (mode, b, arms) in enumerate(plan.schedule("main")):
        base = old[:10]
        rows.append(
            {**base[0], "mode": mode, "batch": b, "sample": b % 4, "attempt": 17, "position": pos % 4}
        )
        rows.extend(base[1:3])
        for arm in arms:
            q = 100000 - 20000 * (mode == "B" and arm != "S1")
            sizes = [[648, 432], [1587, 1059]]
            rows.append({**base[3], "load": arm, "size": [s[::-1] if b % 2 else s for s in sizes]})
            receipt = [
                [1, 0, 160000, 0, 0] if mode == "A" else [1, 1 + int(i > 0), 160000, 155000, 0]
                for i in range(46)
            ]
            rows.append(
                {
                    **base[4],
                    "arm": arm,
                    "warm": [[q, q + 500000]] * 3,
                    "rows": [[q, q + 500000]] * 20,
                    "receipts": [{"pipe": receipt}],
                }
            )
        rows.append({"done": b, "matched": 142 if pos % 4 else 0})
    return rows + old[-2:]


def test_matrix():
    for i in range(4):
        cells = plan.matrix()[i::4]
        assert len({a for _, a in cells}) == 6
        for seq in ("ABBA", "BAAB"):
            for j in range(3):
                assert Counter(a[j] for s, a in cells if s == seq) == Counter(plan.ARMS)
    blocks = summary.parse(fixture(), "main")
    metric = summary.metric(blocks, "O128", 0, "p50")
    assert metric["ms_exact"] == ["-20"] * 5
    assert metric["pct_exact"] == ["-20"] * 5
    assert metric["later"] == {"ABBA": [0, 0], "BAAB": [0, 0]}
    assert summary.stats(list(map(Fraction, range(24))))[0] == Fraction(23, 2)


@pytest.mark.parametrize(
    "index,key,value",
    [
        (10, "position", 2),
        (40, "attempt", 19),
        (0, "mode", "Q"),
        (0, "binary_match", False),
        (3, "zones", [1, 64, 80, 900]),
        (4, "stale", [0, 1, 0]),
        (4, "aux", 0),
        (4, "path", 1),
        (19, "matched", 141),
        (4, "arm", "Q"),
        (4, "receipts", []),
    ],
)
def test_reject(index, key, value):
    rows = fixture()
    rows[index][key] = value
    with pytest.raises(Reject):
        summary.parse(rows, "main")


def test_stops_and_counts():
    with pytest.raises(Reject):
        summary.stops([[1, 0, 1, 1], [2, 0, 1, 0]], 2)
    rows = fixture()
    for item in rows:
        if "arm" in item:
            item["receipts"][0]["pipe"][0][0] = 2
            break
    with pytest.raises(Reject):
        summary.parse(rows, "main")


def test_records():
    root = Path(__file__).parent
    summary.stops(json.loads((root / "pipe_stops.json").read_text(encoding="utf8")), 0)
    for phase, n in [("synthetic", 1), ("pilot", 4), ("main", 24)]:
        file = root / f"pipe_{phase}.jsonl"
        blocks = summary.parse(summary.ref.read_records(file), phase)
        assert len(blocks) == n
        if phase == "main":
            result = summary.aggregate(blocks)
            assert result["decision"]["endpoints"] == ["uncertain", "uncertain"]
            assert not result["decision"]["material_gain"]
            assert result["volume"]["O128B"] == [2208, 351889056, 48, 2160, 340763760]
            for t, expected in (("first", "251/40"), ("full", "-287/80")):
                row = result["timing"][t]["O128"]["p50"]
                assert row["ms_exact"][0] == expected
                assert row["reversal"] and row["order_gap"]


def test_coverage():
    for size in (1, 100000, 130000):
        proof = {"pipe": [[1, 1, 160000, size, 1]]}
        with pytest.raises(Reject):
            plan.roundtrip(proof)
        with pytest.raises(Reject):
            plan.compare(proof, proof, "O128")


def test_decision(monkeypatch):
    blocks = summary.parse(fixture(), "main")
    # One computation, then inject exact boundaries independently of the estimator.
    timing = summary.aggregate(blocks)["timing"]
    monkeypatch.setattr(summary, "metric", lambda _, a, i, k: timing[("first", "full")[i]][a][k])

    def decision():
        return summary.aggregate(blocks)["decision"]

    assert decision()["material_gain"]
    first = timing["first"]
    o = first["O128"]["p50"]
    o["images_exact"][0] = "0"
    assert decision()["endpoints"] == ["uncertain", "material_gain"]
    o["images_exact"][0] = "-20"
    o["ms_exact"][2] = "-16667/1000"
    assert not decision()["material_gain"]
    first["S1"]["p50"]["ms_exact"][2] = "51/10"
    first["D128"]["p50"]["ms_exact"][4] = "0"
    first["D128"]["cold"]["ms_exact"][0] = "16"
    first["O128"]["p95"]["ms_exact"][1] = "16"
    assert set(decision()["issues"]) == {
        "first/S1/simple",
        "first/D128/direction",
        "first/D128/cold",
        "first/O128/tail",
    }
