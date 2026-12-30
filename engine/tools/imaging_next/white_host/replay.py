"""Verify the archived #421 RGB16 results. No extraction, host, network or user images."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import zipfile
from array import array
from pathlib import Path

LENGTH = 14_470_783
ZIP_SHA = "774cdaeec01c169332acb10b3a566e138bf9dc02e6d9a1edbacb048666fe9602"
HISTORIES = ("A", "B", "AA", "BB", "ABA", "BAB", "WAOA", "WBOB", "WAOB", "WBOA")
SWITCHES = {("ABA", 1), ("BAB", 1), ("WAOB", 0), ("WBOA", 0)}
PORTS = ("live", "view", "tiff")


def require(valid, reason):
    if not valid:
        raise ValueError(reason)


def bound_zip(path):
    require(not str(path).startswith(("//", "\\\\")) and ".." not in path.parts, "local archive only")
    path = path.absolute()
    for item in (*reversed(path.parents), path):
        require(not item.is_symlink() and not item.is_junction(), "linked archive path")
    require(path.is_file() and path.stat().st_size == LENGTH, "unexpected size")
    with path.open("rb") as stream:
        data = stream.read(LENGTH + 1)
    require(hashlib.sha256(data).hexdigest() == ZIP_SHA, "unknown archive")
    return zipfile.ZipFile(io.BytesIO(data))


def delta(frame, reference):
    require(len(frame) == len(reference) == 128 * 96 * 6, "RGB16 length")
    if frame == reference:
        return 0, 0, 0
    a, b = array("H", frame), array("H", reference)
    if sys.byteorder == "big":
        a.byteswap()
        b.byteswap()
    diffs = [abs(x - y) for x, y in zip(a, b, strict=True)]
    return (
        sum(v != 0 for v in diffs),
        sum(any(diffs[k : k + 3]) for k in range(0, len(diffs), 3)),
        max(diffs),
    )


def check(frame, target, previous, expected):
    metrics = delta(frame, target)
    require(bool(metrics[0]) == expected, "unexpected drift or missing reproduction")
    if expected:
        require(frame != previous and previous is not None, "stale frame")
    return metrics


def replay(archive):
    names = [e.filename for e in archive.infolist() if not e.is_dir()]
    inventory = json.loads(archive.read("sha256.json"))
    require(len(names) == 221 and set(names) == set(inventory) | {"sha256.json"}, "inventory")
    for name, sha in inventory.items():
        require(hashlib.sha256(archive.read(name)).hexdigest() == sha, "member changed")
    target = {(k, port): archive.read(f"base/{k}/0.{port}") for k in "AB" for port in PORTS}
    for port in PORTS:
        require(target["A", port] != target["B", port], "indistinguishable cold controls")
    rows = []
    observations = []
    for arm in ("base", "effective"):
        for history in HISTORIES:
            warm = history.startswith("W")
            opens = history[-1] if warm else history
            for i, letter in enumerate(opens):
                prior = history[1] if warm else (opens[i - 1] if i else None)
                for port in PORTS:
                    frame = archive.read(f"{arm}/{history}/{i}.{port}")
                    expected = arm == "base" and (history, i) in SWITCHES
                    ref = target[letter, port]
                    metrics = check(frame, ref, target.get((prior, port)), expected)
                    observations.append(metrics[0] != 0)
                    if expected:
                        rows.append((history, i, port, *metrics))
    require(len(observations) == 96 and sum(observations) == 12, "incomplete replay")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    with bound_zip(args.archive) as archive:
        rows = replay(archive)
    print("history index outlet changed_components changed_pixels peak")
    for row in rows:
        print(*row)
    print("96 RGB16 outputs verified. Different from cold: base 12/48, effective 0/48.")


if __name__ == "__main__":
    main()
