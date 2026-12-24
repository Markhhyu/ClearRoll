"""Accept production desktop witnesses before using the original #372 parser and statistics."""

import json
import sys
from pathlib import Path

import thumb_summary as history
from raw_checks import check


def synthetic_setup(label, m):
    # The historical path checked full-size RAW setup separately. The synthetic
    # desktop has a fixed 864 x 720 display and a 622080-pixel cropped export.
    fields = "version draws renders stale inference cache"
    extra = {
        "B0": "",
        "S0": " provider 0 1",
        "R0": " provider 0 1",
        "reset": " provider",
    }
    check(label in extra, "setup")
    history.ref.public(m, fields + " hit" + extra[label])
    history.ref.nums([m[k] for k in fields.split()], 6)
    check(
        min(m["version"], m["draws"], m["renders"]) > 0 and m["stale"] < m["renders"],
        "startup",
    )
    if label in ("S0", "R0"):
        for index in ("0", "1"):
            v = m[index]
            history.ref.public(
                v,
                "peak nz pixels"
                + (" near_peak near_n far_n far d" if label == "R0" else ""),
            )
            values = [n for k, n in v.items() if k != "d"]
            history.ref.nums(values, len(values))
            check(
                v["pixels"] == 622080
                and 256 <= v["peak"] <= 65535
                and 0 < v["nz"] <= 622080,
                "pixels",
            )
            if label == "R0":
                check(
                    0 <= v["d"] <= 0.08
                    and v["near_n"] <= v["nz"]
                    and v["near_peak"] <= v["peak"],
                    "response",
                )


def parse(records, phase):
    rows = []
    width = None
    sample = None
    for item in records:
        row = item.copy()
        if "sample" in row:
            sample = row["sample"]
        if "setup" in row:
            label = row["setup"]
            metrics = row["metrics"]
            if phase == "synthetic":
                synthetic_setup(label, metrics)
            if label != "B0":
                check(metrics["stale"] == 0, "calibration presentation")
        if "arm" in row:
            marks = row.pop("desktop", None)
            check(
                type(marks) is list and len(marks) == len(row["receipts"]),
                "deployed lane",
            )
            check(type(sample) is int, "image")
            expected = [320, 267] if phase == "synthetic" else [320, 213]
            for receipt, mark in zip(row["receipts"], marks, strict=True):
                check(
                    receipt["jpeg"][1:3]
                    == (expected[::-1] if sample % 2 else expected),
                    "JPEG size",
                )
                check(type(mark) is list, "mark")
                # Three fields were recorded on the pre-rollback desktop.
                # New captures explicitly attest startup mode A in field 4.
                if width is None:
                    width = len(mark)
                check(width in (3, 4), "startup")
                history.ref.nums(mark, width)
                check(mark == [1] + [0] * (width - 1), "deployed drain")
        rows.append(row)
    return history.parse(rows, phase)


if __name__ == "__main__":
    path, phase, index, count = sys.argv[1:]
    history.pipe.stops(json.loads(Path(index).read_text(encoding="utf8")), int(count))
    blocks = parse(history.ref.read_records(Path(path)), phase)
    result = history.aggregate(blocks) if phase == "main" else {"pairs": len(blocks)}
    print(json.dumps(result, default=float, allow_nan=False))
