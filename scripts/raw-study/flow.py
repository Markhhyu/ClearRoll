"""One-shot RAW flow measurements. No input discovery or report persistence."""

import hashlib
import json
import math
import os
import random
import re
import statistics
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter

STAGES = ("read_ms", "probe_ms", "open_ms", "unpack_ms", "convert_ms", "total_ms")
IDENTITY = ("width", "height", "pixels", "metadata")
ARMS = {"A": 3, "B": 2, "C": 2}


def require(ok):
    if not ok:
        raise ValueError("invalid RAW flow evidence")


def validate(row, arm, reference=None):
    require(type(row) is dict and set(row) == {"arm", "opens", *IDENTITY, *STAGES})
    require(type(arm) is str and arm in ARMS and row["arm"] == arm)
    require(type(row["opens"]) is int and row["opens"] == ARMS[arm])
    for key in ("width", "height"):
        require(type(row[key]) is int and 4 <= row[key] <= 65535)
    for key in ("pixels", "metadata"):
        require(type(row[key]) is str and re.fullmatch("[a-f0-9]{64}", row[key]))
    for key in STAGES:
        v = row[key]
        require(type(v) in (int, float) and 0 <= v <= 30000)
        require(v > 0 if key != "read_ms" or arm == "C" else v == 0)
    require(sum(row[k] for k in STAGES[:-1]) <= row["total_ms"] + 1e-8)
    if reference is not None:
        validate(reference, "A")
        require(all(row[key] == reference[key] for key in IDENTITY))


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def run(exe, arm, path, reference=None):
    """The caller supplies an isolated copy. Discard all diagnostics on error."""
    require(arm in ARMS)
    with tempfile.TemporaryDirectory() as temp:
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ}
        for k in ("CLEARROLL_TEST_DATA_DIR", "APPDATA", "LOCALAPPDATA",
                  "WEBVIEW2_USER_DATA_FOLDER", "TEMP", "TMP", "TMPDIR", "HOME"):
            env[k] = temp
        env.update(OMP_NUM_THREADS="4", SPEKTRALAB_RAW_THREADS="4")
        start = perf_counter()
        result = subprocess.run([Path(exe).resolve(), arm, Path(path).resolve()],
                                cwd=temp, env=env, capture_output=True, timeout=30)
        wall = (perf_counter() - start) * 1000
    require(result.returncode == 0 and not result.stderr and len(result.stdout.splitlines()) == 1)
    row = json.loads(result.stdout, object_pairs_hook=unique)
    validate(row, arm, reference)
    require(row["total_ms"] <= wall + 5)
    return row


def plan():
    # Each image is a block. Reverse both image order and arm order on pass two.
    for reverse in (False, True):
        for i in (reversed(range(8)) if reverse else range(8)):
            order = ("ABC", "BCA", "CAB")[i % 3]
            for arm in (order[::-1] if reverse else order):
                yield i, int(reverse), arm


def quantiles(values):
    ordered = sorted(values)
    return [statistics.median(ordered), ordered[math.ceil(.95 * len(ordered)) - 1]]


def collect(exe, copies, guard):
    """Caller owns the private scratch directory and resource gate. Fail closed."""
    require(len(copies) == 8)
    seen, hashes, records = {}, {}, []
    for i, turn, arm in plan():
        path = copies[i]
        require(path.is_file() and not path.is_symlink())
        # Warm the same copy for every arm, never charge this harness check to C.
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").digest()
        require(hashes.setdefault(i, digest) == digest)
        require(len(set(hashes.values())) == len(hashes))
        guard()
        row = run(exe, arm, path)
        identity = tuple(row[k] for k in IDENTITY)
        require(seen.setdefault(i, identity) == identity)
        require(len({v[2] for v in seen.values()}) == len(seen))
        records.append(((i, turn, arm), row))
    return summarize(records)


def summarize(records):
    """Keep all passes per image together. Diagnostics only, no decision threshold."""
    blocks = {}
    for (i, turn, arm), (key, row) in zip(plan(), records, strict=True):
        require(key == (i, turn, arm))
        validate(row, arm)
        blocks[i, turn, arm] = row
    require(len({blocks[i, 0, "A"]["pixels"] for i in range(8)}) == 8)
    for (i, _, arm), row in blocks.items():
        validate(row, arm, blocks[i, 0, "A"])
    metrics = {
        arm: {k: quantiles([r[k] for (_, _, a), r in blocks.items() if a == arm])
              for k in STAGES}
        for arm in ARMS
    }
    changes = {}
    for base, candidate in ("AB", "BC", "AC"):
        pairs = [[100 * (blocks[i, t, candidate]["total_ms"] /
                         blocks[i, t, base]["total_ms"] - 1) for t in range(2)]
                 for i in range(8)]
        rng = random.Random(6503)
        medians = sorted(statistics.median(v for pair in rng.choices(pairs, k=8) for v in pair)
                         for _ in range(10000))
        changes[base + candidate] = {
            "paired_percent": quantiles([v for pair in pairs for v in pair]),
            "p50_interval": [medians[249], medians[9749]],
            "pass_p50": [statistics.median(p[t] for p in pairs) for t in range(2)],
        }
    first = [(blocks[i, 0, arm]["total_ms"] - blocks[i, 1, arm]["total_ms"])
             for i, arm in enumerate("ABCABCAB")]
    return {"metrics": metrics, "changes": changes, "first_minus_last_ms": quantiles(first)}
