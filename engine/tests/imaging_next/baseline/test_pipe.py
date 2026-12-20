"""Adversarial offline replay without a device."""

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
    assert metric["later"] == [0, 0]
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
    for phase, n in [("synthetic", 1), ("pilot", 4), ("main", 24)]:
        file = root / f"pipe_{phase}.jsonl"
        if file.exists():
            assert len(summary.parse(summary.ref.read_records(file), phase)) == n
