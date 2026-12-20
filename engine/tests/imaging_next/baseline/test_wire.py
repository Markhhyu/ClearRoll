"""Deliberately corrupt synthetic receipts. No private fixture needed."""

from fractions import Fraction

import pytest
import wire_plan as plan
import wire_summary as summary
from raw_checks import Reject
from wire_capture import Targets


def fixture():
    rows = []
    for i, (m, b, arms) in enumerate(plan.schedule("main")):
        rows.append(
            {"mode": m, "batch": b, "sample": b % 4, "admission": [60, 10, 3000], "binary_match": True}
        )
        for label in ("B0", "S0"):
            subject = label == "S0"
            metrics = {
                "version": 2,
                "draws": 2,
                "renders": 2,
                "stale": 0,
                "hit": subject,
                "inference": 2 * subject,
                "cache": 0,
            }
            if subject:
                metrics.update(provider="CPU", mask={"area": 0.2, "asymmetric": 0.2})
                for j, n in enumerate([1680633, 11862421]):
                    metrics[str(j)] = {"pixels": n, "peak": 256, "nz": n // 5}
            rows.append({"setup": label, "metrics": metrics})
        for j, a in enumerate(arms):
            rows.append(
                {
                    "load": a,
                    "zones": [256, 64, 80, 900],
                    "size": [s[::-1] if b % 2 else s for s in [[648, 432], [1587, 1059]]],
                }
            )
            q = 100000 - 20000 * (m == "B" and a != "S1")
            proof = {"wire": [[1, 0, 160000, 160000] for _ in range(46)], "delta": [0] * 5}
            if m == "B":
                proof = {
                    "wire": [[1, 1, 160100, 160100]] + [[1, 2, 2300, 2300] for _ in range(45)],
                    "delta": [1, 45, 0, int(j > 0), 0],
                }
            rows.append(
                {
                    "arm": a,
                    "warm": [[q, q + 500000]] * 3,
                    "rows": [[q, q + 500000]] * 20,
                    "aux": None,
                    "boundary": [63, 22, 3900],
                    "receipts": [proof],
                    "roundtrip": [],
                    "stale": [0, 0, 0],
                }
            )
        rows.append({"done": b, "matched": 142 if i % 2 else 0})
    return rows + [{"inventory": True}, {"empty": True}]


def test_schedule_and_statistics():
    pairs = summary.parse(fixture(), "main")
    for image in range(4):
        combos = {
            (next(iter(p)), list(p["A"]).index("S1") < list(p["A"]).index("O128")) for p in pairs[image::4]
        }
        assert len(combos) == 4
    r = summary.metric(pairs, "O128", 0, "p95")
    assert r["ms_exact"] == r["pct_exact"] == ["-20"] * 5
    assert r["levels"] == [100, 80]
    assert summary.ref.quantile(list(range(1, 21)), True) == 19


@pytest.mark.parametrize(
    "failure",
    [
        "missing",
        "bytes",
        "reg",
        "stale",
        "balance",
        "omit",
        "extra",
        "binary",
        "pixel",
        "far",
        "drop",
        "field",
        "trace",
        "s0",
    ],
)
def test_corrupt(failure):
    rows = fixture()
    a = next(r for r in rows if r.get("arm") == "O128")
    b = next(r for r in reversed(rows) if r.get("arm") == "O128" and r["receipts"][0]["delta"][0])
    receipt = b["receipts"][0]
    if failure == "missing":
        receipt["delta"][1] -= 1
    if failure == "bytes":
        for r in receipt["wire"]:
            r[2:] = [160000, 160000]
    if failure == "reg":
        a["receipts"][0]["delta"][0] = 1
    if failure == "stale":
        b["stale"][2] = 1
    if failure == "balance":
        rows[0]["mode"] = "B"
    if failure == "omit":
        rows.pop(-2)
    if failure == "extra":
        rows.append({})
    if failure == "binary":
        rows[0]["binary_match"] = False
    if failure == "pixel":
        rows[-3]["matched"] -= 1
    if failure == "far":
        rows[3]["zones"][3] = 0
    if failure == "drop":
        b["rows"].pop()
    if failure == "field":
        rows[0]["path"] = "redact"
    if failure == "trace":
        receipt["wire"][20][3] -= 1
    if failure == "s0":
        rows[2]["metrics"]["stale"] = 1
    with pytest.raises(Reject):
        summary.parse(rows, "main")


def test_targets_and_stop():
    t = Targets()
    t.begin(True)
    key = (0, "O128", 0, 0)
    t.setdefault(key, b"original")
    t.begin(False)
    with pytest.raises(Reject):
        t.setdefault(key, b"mutation")
    with pytest.raises(Reject):
        summary.stops([], 1)
    with pytest.raises(Reject):
        summary.stops([[1, 0, 1, 0], [2, 0, 1, 1]], 2)


def test_threshold():
    def point(x):
        return {
            "ms_exact": [str(x)] * 5,
            "hot": [0, 0],
            "cool": [0, 0],
            "order_gap": False,
            "slow": [1, 1],
            "small": 0,
        }

    def result(x):
        return {"p50": point(x), "p95": point(x), "cold": point(1)}

    def verdict(x):
        return summary.verdict(
            {k: {"O128": result(x), "S1": result(1), "D128": result(-5)} for k in ("first", "full")}
        )

    assert verdict(-17)["material_gain"]
    assert not verdict(Fraction(-16667, 1000))["material_gain"]
    assert verdict(-10)["endpoints"] == ["below", "below"]
