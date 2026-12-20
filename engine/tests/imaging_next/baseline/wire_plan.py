"""Frozen matrix and per-trace IPC gates shared with the offline replay."""

from overlap import RAMP, order
from overlap_summary import nums, public
from raw_checks import check

ARMS = ("S1", "D128", "O128")
RAMP_ARMS = ["S1"] + [f"{p}{n}" for n in RAMP[1:] for p in "DO"]


def schedule(phase):
    for block in range({"synthetic": 1, "pilot": 4, "main": 16}[phase]):
        arms = [a for a in order(block) if a in ARMS] if phase == "main" else RAMP_ARMS
        for mode in "BA" if (block % 2) ^ (block // 8) else "AB":
            yield mode, block, arms


def receipt(data, segment, n, replaced=False):
    """Each row counts POSTs, last kind (plain/register/hit), bytes sent and received."""
    public(data, "wire delta")
    rows = data["wire"]
    nums(data["delta"], 5)
    check(len(rows) == 2 * n, "request count")
    for row in rows:
        nums(row, 4)
        check(row[2] == row[3] > 0, "bytes")
    if segment == "miss":
        expected = [1, 2, 1, 0, 1]
        tags = [0, 1, 2, 2]
    elif segment == "B":
        expected = [1, 2 * n - 1, 0, int(replaced), 0]
        tags = [1] + [2] * (2 * n - 1)
    else:
        check(segment == "A", "segment")
        expected = [0] * 5
        tags = [0] * (2 * n)
    check(data["delta"] == expected, "receiver counters")
    for i, tag in enumerate(tags):
        check(rows[i][:2] == [1 + int(i == 0 and segment == "miss"), tag], "request type")


def reduction(a, b, diagnostic):
    x, y = a["wire"], b["wire"]
    check(len(x) == len(y) and min(r[2] for r in x) > 100_000 and y[0][2] >= 100_000, "inline")
    check(sum(r[2] for r in y[6:]) * 10 <= sum(r[2] for r in x[6:]), "wire reduction")
    if diagnostic:
        check(all(s[2] * 20 <= r[2] for r, s in zip(x[1:], y[1:], strict=True)), "wire audit")
