"""Re-read local synthetic captures. Checks numerical evidence only."""

import json
import math
import struct
import sys
from pathlib import Path

import canvas
import readback
from snapshot import ARMS, digest, require


def delta(a, b, width, height):
    require(0 < len(a) == len(b) == width * height * 12, "payload")
    pixels = changed = 0
    peak = None
    maximum = 0.0
    for i, (left, right) in enumerate(
        zip(struct.iter_unpack("<3f", a), struct.iter_unpack("<3f", b), strict=True)
    ):
        require(all(math.isfinite(x) for x in left + right), "non-finite")
        pixels += left != right
        for k, (x, y) in enumerate(zip(left, right, strict=True)):
            changed += x != y
            if abs(x - y) > maximum:
                maximum = abs(x - y)
                peak = [i % width, i // width, k, x - y]
    return {"pixels": pixels, "channels": changed, "max_abs": maximum, "peak": peak}


def area(positive, blank):
    require(len(positive) == len(blank) == 96 * 64 * 8, "payload")
    seen = [
        (i % 96, i // 96) for i in range(96 * 64) if positive[i * 8 : i * 8 + 6] != blank[i * 8 : i * 8 + 6]
    ]
    require(seen, "invisible brush")
    xs, ys = zip(*seen, strict=True)
    return [len(xs), min(xs), max(xs), min(ys), max(ys)]


def summarize(root):
    def stdout(key):
        return (root / key / "env01/stdout").read_bytes()

    def capture(key):
        return root / key / "cases/01"

    caches = {}
    drawings = {}
    boxes = {}
    for arm in ("M", "C"):
        caches[arm] = readback.original(arm, stdout(arm + "orig"))
        path = capture(arm + "pix")
        drawings[arm] = readback.check_images(arm, path, stdout(arm + "pix"))
        boxes[arm] = {
            name: area((path / (name + ".u16")).read_bytes(), (path / "blank_flip.u16").read_bytes())
            for name in ("warm", "cold")
        }
    readback.paired(drawings["M"], drawings["C"])
    pictures = {}
    fixture = None
    rows = {}
    for arm in ARMS:
        path = capture(arm + "host")
        receipt = json.loads((path / "canvas.json").read_bytes())
        require(receipt == json.loads(stdout(arm + "host")) and receipt["arm"] == arm, "receipt")
        require(receipt["gpu"] == drawings["M"]["device"], "device")
        if not fixture:
            fixture = receipt["fixture"]
        require(fixture == receipt["fixture"] == digest((path / "gate.png").read_bytes()), "source drift")
        rows[arm] = receipt["frames"]
        canvas.check_frames(rows[arm], arm, receipt["status"])
        for j, row in enumerate(rows[arm]):
            require(
                row["source"] == row["pixels"] == [334, 309] and row["expected"] == [320, 296], "geometry"
            )
            data = (path / f"p{j}.f32").read_bytes()
            require(row["size"] == len(data) == 334 * 309 * 12 and digest(data) == row["hash"], "print")
            pictures[arm + str(j)] = data
    require(rows["M"] == rows["C"] and rows["G"][:2] == rows["CG"][:2], "unexpected side effect")
    contrasts = {}
    for left, right in [("G0", "M0"), ("CG0", "C0"), ("G2", "CG2"), ("G2", "CG4")]:
        item = delta(pictures[left], pictures[right], 334, 309)
        require(item["pixels"] > 0, "invisible error")
        contrasts[left + "-" + right] = item
    return {
        "calls": caches,
        "footprints": boxes,
        "flip": {k: d["diff"] for k, d in drawings.items()},
        "linear": contrasts,
    }


if __name__ == "__main__":
    print(json.dumps(summarize(Path(sys.argv[1])), allow_nan=False, sort_keys=True, indent=2))
