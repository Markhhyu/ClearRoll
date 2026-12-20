"""Frozen matched quartets. Diagnostic pairs use the original ramp."""

import random

from overlap_summary import nums, public
from raw_checks import check
from wire_plan import ARMS, RAMP_ARMS


def matrix():
    rng = random.Random(12403)
    images = []
    for image in range(4):
        cells = []
        for n in range(3):
            cycle = ARMS[n:] + ARMS[:n]
            if image % 2:
                cycle = cycle[::-1]
            cells.extend([("ABBA", cycle), ("BAAB", cycle[::-1])])
        rng.shuffle(cells)
        images.append(cells)
    return [images[i % 4][i // 4] for i in range(24)]


def schedule(phase):
    if phase == "main":
        for block, (sequence, arms) in enumerate(matrix()):
            for mode in sequence:
                yield mode, block, arms
    else:
        for block in range({"synthetic": 1, "pilot": 4}[phase]):
            for mode in "AB" if block % 2 == 0 else "BA":
                yield mode, block, RAMP_ARMS


def receipt(data, segment, n, diagnostic):
    public(data, "pipe")
    rows = data["pipe"]
    check(len(rows) == 2 * n, "count")
    expected = [0] * (2 * n) if segment == "A" else [1] + [2] * (2 * n - 1)
    check(segment in ("A", "B", "miss"), "mode")
    for tag, row in zip(expected, rows, strict=True):
        nums(row, 5)
        count, kind, size, encoded, audit = row
        check(count == 1 and kind == tag and audit == int(diagnostic), "write")
        check(
            0 < size <= 8 + (64 << 20)
            and (0 < encoded < size and encoded <= 1 << 20 if tag else encoded == 0),
            "frame",
        )


def roundtrip(data):
    check(len({r[3] for r in data["pipe"]}) == 1, "roundtrip size")
    for row in data["pipe"]:
        check(row[3] > 100000 and 10 * row[3] >= 9 * row[2], "roundtrip coverage")


def compare(a, b, arm):
    x, y = a["pipe"], b["pipe"]
    for left, right in zip(x, y, strict=True):
        # Request IDs, session and workspace strings may vary between independent processes.
        check(abs(left[2] - right[2]) <= 128, "volume")
        if arm in ("O128", "D128"):
            check(right[3] > 100000 and 10 * right[3] >= 9 * right[2], "coverage")
    check(len({r[3] for r in y}) == 1, "stroke size")
