"""Frozen paired-block plan and strict anonymous thumbnail witnesses."""

from overlap_summary import nums, public
from pipe_plan import matrix, schedule
from raw_checks import check
from wire_plan import ARMS

__all__ = ["ARMS", "matrix", "schedule"]
thumb = True


def receipt(data, segment, n, diagnostic):
    public(data, "mode slow_inject jpeg excess drain wall thumb")
    b = segment in ("B", "miss")  # Second B segment occupies the former loss-control slot.
    check(segment in ("A", "B", "miss") and data["slow_inject"] is False, "control")
    check(type(data["mode"]) is int and data["mode"] == int(b), "mode")
    nums(data["jpeg"], 6)
    size, w, h, peak, different, decoded = data["jpeg"]
    check(size > 0 and max(w, h) == 320 and min(w, h) and peak == different == 0 and decoded == 1, "jpeg")
    nums(data["thumb"], 17)
    (
        q,
        started,
        ok,
        dropped,
        stale,
        revoked,
        errors,
        high,
        pending,
        final,
        delta,
        merged,
        overlap,
        wait,
        cost,
        worst,
        detached,
    ) = data["thumb"]
    check(q == n == ok + dropped and 1 <= ok == delta <= started <= n and n - started == merged, "counts")
    check(stale == revoked <= started - ok and errors == 0 and high == final == 1, "completion")
    check(pending <= int(b) and (b or not merged) and detached == n * int(b), "lane")
    check(overlap < n and (b or not overlap) and worst <= cost and wait <= data["wall"], "work")
    limit = 2000000 if diagnostic else 15000000
    check(type(data["drain"]) is int and 0 <= data["drain"] < limit, "drain")
    check(type(data["wall"]) is int and data["drain"] < data["wall"] < 300000000, "elapsed")
    xs = data["excess"]
    check(
        type(xs) is list and len(xs) == n and all(type(x) is int and -2000 <= x < limit - 400000 for x in xs),
        "timer",
    )


def compare(a, b, arm):
    check(a["jpeg"][1:] == b["jpeg"][1:], "dimensions")


def roundtrip(data):
    check(data["mode"] == 1, "return B")


def bind(row):
    start = 0
    samples = row["warm"] + row["rows"] + row["roundtrip"]
    for part in row["receipts"]:
        for ex in part["excess"]:
            check(samples[start][1] >= ex + 400000, "full schedule")
            start += 1
        check(
            part["wall"] + 50
            >= sum(x[1] for x in samples[start - len(part["excess"]) : start]) + part["drain"],
            "wall",
        )
        compare(row["receipts"][0], part, row["arm"])
    check(start == len(samples), "bind")
