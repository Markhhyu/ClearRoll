"""Synthetic-only interleaved, one-process-per-arm comparison. No file input."""

import argparse
import hashlib
import json
import os
import random
import statistics
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

from flow import quantiles, require, unique
from rawspeed.probe import validate

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine/tests"))
from host_smoke import write_dng_without_preview

STAGES = ("read_ms", "scan_ms", "table_ms", "parse_ms", "unpack_ms", "adapt_ms", "total_ms", "wall_ms")
ARMS = ("libraw", "rawspeed")


def measure(binary, cameras, arm, path, digest, size):
    with tempfile.TemporaryDirectory() as tmp:
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update(OMP_NUM_THREADS="4", RAWPROBE_THREADS="4", TEMP=tmp,
                   TMP=tmp, TMPDIR=tmp, HOME=tmp, APPDATA=tmp, LOCALAPPDATA=tmp,
                   CLEARROLL_TEST_DATA_DIR=tmp, WEBVIEW2_USER_DATA_FOLDER=tmp)
        start = perf_counter()
        result = subprocess.run([binary, arm, path, "--cameras", cameras], env=env, cwd=tmp,
                                timeout=30, capture_output=True)
        wall = 1000 * (perf_counter() - start)
    require(result.returncode == 0 and not result.stderr and len(result.stdout.splitlines()) == 1)
    row = json.loads(result.stdout, object_pairs_hook=unique)
    validate(row, arm)
    require((row["width"], row["height"]) == size)
    require(f"bayer_sha256={digest}" in row["metadata"].split())
    if arm == "compare":
        c = row["compare"]
        require(row["adopt"] and c["pixels_equal"] and c["metadata_match"]
                and c["pixels_compared"] == row["pixels"] and c["max_abs_diff"] == 0
                and c["rawspeed_sha256"] == digest == c["libraw_sha256"])
        return
    side = row[arm]
    other = "libraw" if arm == "rawspeed" else "rawspeed"
    require(row["status"] == "ok" and side["ok"] and row[other]["skipped"])
    require(0 < side["unpack_ms"] <= side["total_ms"] <= wall + 5)
    return dict(side, wall_ms=wall)


def fixture(path, w, h, i):
    # Repeat a 24-row strip to bound Python's object count for the 12 MP case.
    require(h % 24 == 0)
    write_dng_without_preview(path, w, 24, sample=lambda x, y: 8000 + x * 12 + y * 16 + i)
    source = path.read_bytes()
    header = bytearray(source[:-w * 48])
    pixels = source[-w * 48:] * (h // 24)
    fields = {257: h, 278: h, 279: len(pixels)}
    for j in range(struct.unpack_from("<H", header, 8)[0]):
        offset = 10 + 12 * j
        tag, kind, count, value = struct.unpack_from("<HHII", header, offset)
        if tag in fields:
            require((kind, count) == (4, 1))
            struct.pack_into("<I", header, offset + 8, fields.pop(tag))
        elif tag == 50720:
            require((kind, count) == (4, 2))
            struct.pack_into("<II", header, value, w, h)
    require(not fields)
    path.write_bytes(header + pixels)
    return hashlib.sha256(pixels).hexdigest()


def study(binary, cameras, size):
    records = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.dng"
        for i in range(8):
            # Same raster size, distinct deterministic sensor codes.
            digest = fixture(path, *size, i)
            data = path.read_bytes()
            measure(binary, cameras, "compare", path, digest, size)
            group = []
            for order in (ARMS, ARMS[::-1]) if i % 2 == 0 else (ARMS[::-1], ARMS):
                pair = {}
                for arm in order:
                    require(path.read_bytes() == data)
                    pair[arm] = measure(binary, cameras, arm, path, digest, size)
                group.append(pair)
            records.append(group)

    metrics = {arm: {k: quantiles([pair[arm][k] for group in records for pair in group])
                     for k in STAGES} for arm in ARMS}
    for stage in ("unpack_ms", "total_ms", "wall_ms"):
        rng = random.Random(6503)
        changes = [[100 * (p["rawspeed"][stage] / p["libraw"][stage] - 1) for p in group]
                   for group in records]
        samples = sorted(statistics.median(x for g in rng.choices(changes, k=8) for x in g)
                         for _ in range(10000))
        by_first = {a: statistics.median(x for group, values in zip(records, changes)
                                         for pair, x in zip(group, values) if next(iter(pair)) == a)
                    for a in ARMS}
        metrics[stage] = {"paired_percent": quantiles([x for g in changes for x in g]),
                          "p50_by_first": by_first,
                          "p50_interval": [samples[249], samples[9749]]}
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cameras", type=Path, required=True)
    args = parser.parse_args()
    table = args.cameras.resolve(strict=True)
    require(hashlib.sha256(table.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            == "74525f9e3b3b49ab466553111f79e9cb5b73038f69446b87572e8c4af65d2489")
    print(json.dumps({f"{w}x{h}": study(args.binary.resolve(strict=True), table, (w, h))
                      for w, h in [(1200, 192), (4000, 3000)]}, indent=2))
