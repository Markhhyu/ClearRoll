"""Accept production desktop witnesses before using the original #372 parser and statistics."""

import json
import sys
from pathlib import Path

import thumb_summary as history
from raw_checks import check


def parse(records, phase):
    rows = []
    for item in records:
        row = item.copy()
        if "arm" in row:
            marks = row.pop("desktop", None)
            check(
                type(marks) is list and len(marks) == len(row["receipts"]),
                "deployed lane",
            )
            for mark in marks:
                history.ref.nums(mark, 3)
                check(mark == [1, 0, 0], "deployed drain")
        rows.append(row)
    return history.parse(rows, phase)


if __name__ == "__main__":
    path, phase, index, count = sys.argv[1:]
    history.pipe.stops(json.loads(Path(index).read_text(encoding="utf8")), int(count))
    blocks = parse(history.ref.read_records(Path(path)), phase)
    result = history.aggregate(blocks) if phase == "main" else {"pairs": len(blocks)}
    print(json.dumps(result, default=float, allow_nan=False))
