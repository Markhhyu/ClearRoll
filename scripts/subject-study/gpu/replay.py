"""Replay the four synthetic process receipts independently of the live runner."""

import json
import math
import sys
from pathlib import Path

import numpy as np
from diagnostics import COMMON, distinct, outcome, require, trace
from subject_frames import compare, frame, geometry, local_file, projection


def read(p):
    require(0 < local_file(p) < 2**21, "file length")
    return p.read_bytes()


def load(case, role, gpu):
    local_file(case, True)
    receipt = json.loads(read(case / "run.json"), object_pairs_hook=distinct)
    require(
        type(receipt) is dict
        and set(receipt) == {"stdout", "stderr", "role", "exit", "seconds"}
        and receipt["role"] == role,
        "wrong process receipt",
    )
    seconds = receipt["seconds"]
    require(type(seconds) in (int, float) and math.isfinite(seconds) and 0 < seconds < 60, "process time")
    out, err = read(case / "stdout"), read(case / "stderr")
    require(
        type(receipt["stdout"]) is type(receipt["stderr"]) is int
        and receipt["stdout"] == len(out)
        and receipt["stderr"] == len(err),
        "stream length",
    )
    local_file(case / "rgb", True)
    if role[0] == "U":
        require(not list((case / "rgb").iterdir()), "unregistered output")
    return out, {"printed": outcome(role[1], receipt["exit"], out, gpu), "trace": trace(role[1], err)}


def near_difference(first, second):
    diffs = {}
    for w, h in COMMON:
        near, _ = geometry(w, h)
        for key in ("painted", "erased"):
            path = f"{w}x{h}-{key}.f32"
            a, b = (frame(root / path, w, h) for root in (first, second))
            delta = np.abs(a[near] - b[near])
            diffs[path] = {"peak": float(delta.max()), "changed": int(np.count_nonzero(delta.max(axis=-1)))}
    return diffs


def audit(root, gpu):
    require(not str(root).startswith(("//", "\\\\")) and ".." not in root.parts, "local batch only")
    for p in (*reversed(root.absolute().parents), root):
        local_file(p, True)
    metrics = {}
    for arm in ("M", "R"):
        for kind in ("U", "O"):
            role = kind + arm
            local_file(root / role, True)
            raw, metrics[role] = load(root / role / "cases", role, gpu)
            if kind == "U":
                original = raw
            else:
                require(raw == original, "observer drift")
    pair = root / "OM/cases/rgb", root / "OR/cases/rgb"
    results = compare(*pair)
    for arm in results:
        projection(results[arm], metrics["U" + arm]["printed"])
    return {"cases": metrics, "rgb": results, "near_cross_version": near_difference(*pair)}


if __name__ == "__main__":
    path, device = sys.argv[1:]
    print(json.dumps(audit(Path(path), device), sort_keys=True, allow_nan=False))
