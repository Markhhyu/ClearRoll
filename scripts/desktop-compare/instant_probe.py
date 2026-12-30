"""Private reference comparison. Values only, no image is used as a display source."""
import json
import numpy as np

from exact_host import acceptable
from exact_nav import solve
from instant_host import (Photo, config, guarded, check, ident, tiff_id, START, END,
                          INPUT, SLOTS)


def grab(h, frame, dest, key):
    dest[key] = ident(h, frame)
    pixels = h.snapshot(frame["slot"])
    h.release(frame["slot"])
    return pixels


def window(h, actual, approx):
    def points(data):
        return np.frombuffer(data, np.uint8).reshape(1280, 1920, 4)[::2, ::2].tobytes()
    # Compare the displayed sampling phase with the same native histogram kernel.
    return h.errors(points(actual)*4, points(approx)*4)


def reference(cfg, directory, p):
    directory.mkdir()
    marks = {}
    with Photo(cfg, directory, "O") as h:
        h.acquire(p)
        grab(h, h.frame(), marks, "start")
        grab(h, h.frame("full"), marks, "full")
        marks["solve"] = solve(h)
        h.acquire(p)
        knots = {}
        for i in SLOTS:
            h.update(i/4, 2400, False)
            knots[i] = grab(h, h.frame(), marks, f"G{i}")
        check(marks["G1"] == marks["start"], "anchor")
        h.acquire(p)
        errors = []
        for i,ev in enumerate(INPUT):
            h.update(ev, 2400, False)
            real = grab(h, h.frame(), marks, f"H{i}")
            approx = grab(h, h.blend(knots, ev), marks, f"K{i}")
            error = h.errors(real, approx)
            errors.append(dict(i=i, passed=acceptable(error), **error,
                               displayed=window(h, real, approx)))
        h.verify(END)
        grab(h, h.frame("full"), marks, "end")
        h.acquire(p, END)
        check(grab(h, h.frame(), marks, "reopen") and marks["reopen"] == marks["H90"],
              "live identity")
        grab(h, h.frame("full"), marks, "fine")
        check(marks["fine"] == marks["end"], "fine identity")
        dest = directory/"reference.tif"
        h.save(dest, True)
        marks["export"] = tiff_id(dest)
        h.finish()
    print(p, "oracle OK", len(errors), "over", sum(not r["passed"] for r in errors),
          "worst", {k:round(max(r[k] for r in errors), 5) for k in ("mae","p99","peak","above4")},
          flush=True)
    return marks, errors


def main(path, out):
    cfg = config(path)
    del cfg["host"]
    out.mkdir()
    checks, quality = {}, {}
    for p in "ABC":
        checks[p], quality[p] = reference(cfg, out/p, p)
    check(len({checks[p]["start"]["whole"] for p in checks}) == 3, "source collision")
    check(config(path)["source"] == cfg["source"], "inputs")
    (out/"marks.json").write_text(json.dumps(checks))
    (out/"quality.json").write_text(json.dumps(quality))


if __name__ == "__main__":
    guarded(main)
