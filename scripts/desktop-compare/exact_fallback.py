"""Force a stale grid, including the release, in a real session and window."""
import ctypes
import json
from pathlib import Path
import sys

from exact_drag import send
from exact_host import Exact, Grid, START, POST, CROP, check
from motion_probe import cfg_from
from stream_canvas import Canvas


def run(config, out, oracle):
    cfg = cfg_from(config)
    ref = json.loads(oracle.read_text())
    out.mkdir()
    tests = []
    for arm in "TQR":
        directory = out/arm
        directory.mkdir()
        with Exact(cfg, directory, "K") as h, Canvas(cfg, arm, directory, h) as c:
            h.acquire("A", START)
            grid = Grid(h, ref["n"], ref)
            check(grid.request(h, -1.01) is None and grid.request(h, 1.01) is None, "bounds")
            h.acquire("A", START)
            c.show(h.view(POST, CROP), "start")
            data = send(h, c, ref, grid, False)
            frames = data["frames"]
            check(not h.blends and all(f["key"].startswith("H") for f in frames)
                  and sum(f["i"] == 90 for f in frames) == 1 and c.seq == len(frames)+2
                  and all(x["expected"] == ref[k]["whole"] for k,x in c.checks.items()),
                  "invalid grid or duplicate correction")
            h.finish()
            tests.append([arm, len(frames), h.blends])
    (out/"fallback.json").write_text(json.dumps(tests))
    print("PASS stale grid, native frames, blends", tests)


if __name__ == "__main__":
    ctypes.windll.winmm.timeBeginPeriod(1)
    try:
        run(*(Path(s).resolve() for s in sys.argv[1:]))
    finally:
        ctypes.windll.winmm.timeEndPeriod(1)
