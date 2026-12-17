"""Synthetic-only interleaved, one-process-per-arm comparison. No file input."""

import argparse
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

from flow import quantiles, require, unique
from rawspeed.probe import validate

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine/tests"))
from host_smoke import write_dng_without_preview

STAGES = ("read_ms", "table_ms", "parse_ms", "unpack_ms", "adapt_ms", "total_ms", "wall_ms")
ARMS = ("libraw", "rawspeed")


def measure(binary, arm, path, digest):
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, OMP_NUM_THREADS="4", RAWPROBE_THREADS="4", TEMP=tmp,
                   TMP=tmp, TMPDIR=tmp, HOME=tmp, APPDATA=tmp, LOCALAPPDATA=tmp,
                   CLEARROLL_TEST_DATA_DIR=tmp, WEBVIEW2_USER_DATA_FOLDER=tmp)
        env.pop("RAWPROBE_CAMERAS_XML", None)
        start = perf_counter()
        result = subprocess.run([binary, arm, path], env=env, cwd=tmp,
                                timeout=30, capture_output=True)
        wall = 1000 * (perf_counter() - start)
    require(result.returncode == 0 and not result.stderr and len(result.stdout.splitlines()) == 1)
    row = json.loads(result.stdout, object_pairs_hook=unique)
    validate(row, arm)
    require(f"bayer_sha256={digest}" in row["metadata"].split())
    if arm == "compare":
        c = row["compare"]
        require(row["adopt"] and c["pixels_equal"] and c["metadata_match"]
                and c["pixels_compared"] == row["pixels"] and c["max_abs_diff"] == 0
                and c["rawspeed_sha256"] == digest == c["libraw_sha256"])
        return
    side = row[arm]
    require(row["status"] == "ok" and side["ok"] and row[ARMS[1 - ARMS.index(arm)]]["skipped"])
    require(0 < side["unpack_ms"] <= side["total_ms"] <= wall + 5)
    return dict(side, wall_ms=wall)


def study(binary):
    records = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.dng"
        for i in range(8):
            # Same raster size, distinct deterministic sensor codes.
            w, h = 1200, 192
            write_dng_without_preview(path, w, h, sample=lambda x, y: 8000 + x * 32 + y * 16 + i)
            data = path.read_bytes()
            digest = hashlib.sha256(data[-w * h * 2:]).hexdigest()
            measure(binary, "compare", path, digest)
            group = []
            for order in (ARMS, ARMS[::-1]) if i % 2 == 0 else (ARMS[::-1], ARMS):
                pair = {}
                for arm in order:
                    require(path.read_bytes() == data)
                    pair[arm] = measure(binary, arm, path, digest)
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
        metrics[stage] = {"paired_percent": quantiles([x for g in changes for x in g]),
                          "p50_interval": [samples[249], samples[9749]]}
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    print(json.dumps(study(parser.parse_args().binary.resolve(strict=True)), indent=2))
