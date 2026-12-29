"""K916 held-out recipe stress test. Installed host, independent NumPy blend.

Only fresh synthetic DNGs are opened. No timing claims or grid selection.
"""
import json
from pathlib import Path
import sys

import numpy as np

from motion_host import CROP, POST, START, Motion, check
from stream_source import create, fingerprint

# One non-knot in each quarter-stop interval. Include both ends, near-midpoints
# and values either side of zero close to the first 1/256 weight transition.
EVS = (-.99, -.6253, -.3749, -.0006, .0006, .3749, .6253, .99)
LIMITS = dict(mae=.5, peak=8, p99=2, above4=.001)


def render(h, ev):
    h.update(ev, 2400, False)
    slot = h.view(POST, CROP)["slot"]
    try:
        rgba = np.frombuffer(h.snapshot(slot), np.uint8).reshape(1280, 1920, 4)
        check(np.all(rgba[:, :, 3] == 255), "nonopaque reference")
        return rgba[:, :, :3].copy()
    finally:
        h.release(slot)


def measure(left, right, w, target):
    # Work in sRGB code space. Maximum intermediate is 255 * 256 + 128.
    approx = (left.astype(np.uint16) * (256 - w) + right.astype(np.uint16) * w + 128) // 256
    error = np.abs(approx.astype(np.int16) - target.astype(np.int16))
    peak = error.max(axis=2)
    rank = (99 * peak.size + 99) // 100
    values = dict(mae=float(error.mean()), peak=int(peak.max()),
                  p99=int(np.partition(peak.ravel(), rank - 1)[rank - 1]),
                  above4=float(np.mean(peak > 4)))
    failed = [key for key, limit in LIMITS.items() if values[key] > limit]
    return dict(**values, passed=not failed, failed=failed)


def summary(rows):
    return dict(frames=len(rows), passed=sum(r["passed"] for r in rows),
                worst={key: max(r[key] for r in rows) for key in LIMITS})


def run(config, folder):
    cfg = json.loads(config.read_text(encoding="utf-8-sig"))
    folder.mkdir()
    source = folder / "input"
    create(source)
    expected = json.loads((source / "source.json").read_text())
    # Ignore externally selected photos, experimental executable and mix DLL.
    cfg = {key: cfg[key] for key in ("install", "atomic", "expand")}
    cfg["source"] = str(source)
    rows, recipes = [], []
    with Motion(cfg, folder, fast=False) as h:
        for photo in "ABC":
            for exposure in (START["print_exposure"], .9):
                look = dict(START, print_exposure=exposure)
                h.acquire(photo, look)
                grid = [render(h, i / 4) for i in range(-4, 5)]
                # Reopen before computing exact targets at the requested EV.
                h.acquire(photo, look)
                for i, ev in enumerate(EVS):
                    w = round((ev - (i - 4) / 4) * 1024)
                    check(0 < w < 256, "not an interior sample")
                    errors = measure(grid[i], grid[i + 1], w, render(h, ev))
                    rows.append(dict(photo=photo, print_exposure=exposure, ev=ev,
                                     left_ev=(i - 4) / 4, weight=w, **errors))
                del grid
                item = dict(photo=photo, print_exposure=exposure, **summary(rows[-len(EVS):]))
                recipes.append(item)
                print(item, flush=True)
        h.finish()
    check(fingerprint(source) == expected and len(rows) == 48, "input or coverage")
    result = dict(study="held-out recipe stress", step_ev=.25, limits=LIMITS,
                  summary=summary(rows), recipes=recipes, rows=rows)
    # A quality miss is evidence. Preserve all counterexamples in the report.
    (folder / "quality.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    print(result["summary"], flush=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]).resolve())
