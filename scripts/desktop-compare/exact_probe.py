"""Independent installed-host references, calibration, and separate AE guard."""
import json
import sys
from pathlib import Path

from exact_host import Exact, START, END, POST, CROP, Grid, INPUT, check, acceptable
from motion_probe import cfg_from, ident, view_id, export_id, recipe


def grab(h, f, ref, key):
    ref[key] = ident(h, f)
    result = h.snapshot(f["slot"])
    h.release(f["slot"])
    return result


def worst(errors):
    return {k:max(e[k] for e in errors) for k in errors[0]}


def calibrate(h, ref):
    for n in (4, 8, 16):
        grid = Grid(h, n)
        # Independent midpoints cover dark and bright ends and cross zero.
        errors = []
        for i in range(-n, n):
            ev = (i+.5)/n
            h.update(ev, 2400, True)
            target = grab(h, h.view(POST, CROP), {}, "ref")
            errors.append(h.errors(target, grab(h, grid.request(h, ev), {}, "k")))
        ref["calibration"][n] = worst(errors)
        print("calibration", n, worst(errors), flush=True)
        h.update(.25, 2400, True)
        if acceptable(worst(errors)):
            break
    ref["n"] = n
    for i in range(-n, n+1):
        f = grid.request(h, i/n)
        check(grab(h, f, ref, f"anchor{i}") == grid.knots[i+n], "endpoint")
    check(grid.request(h, 1.01) is None and grid.request(h, .5, -.5) is None
          and grid.request(h, .5, crop={}) is None, "stale view")
    h.change({"print_exposure": .9})
    check(grid.request(h, .5) is None, "stale material")
    h.acquire("A", START)
    check(grid.request(h, .5) is None, "stale session")
    grid = Grid(h, n, ref)
    quality = []
    for i, ev in enumerate(INPUT):
        h.update(ev, 2400, True)
        target = grab(h, h.view(POST, CROP), ref, f"H{i}")
        approx = grab(h, grid.request(h, ev), ref, f"K{i}")
        quality.append(h.errors(target, approx))
    h.verify(END)
    ref["Afull"] = view_id(h, POST, CROP, "full")
    ref["quality"] = quality
    print("holdout", worst(quality), flush=True)


def oracle(cfg, out):
    cfg = cfg.copy()
    del cfg["host"]
    ref = dict(calibration={})
    with Exact(cfg, out, "oracle") as h:
        h.acquire("A", START)
        ref["start"] = view_id(h, POST, CROP)
        calibrate(h, ref)
        h.acquire("A", END)
        check(ref["H90"] == view_id(h, POST, CROP), "terminal cold mismatch")
        check(ref["Afull"] == view_id(h, POST, CROP, "full"), "cold full")
        ref["export"] = export_id(h, out, True)
        h.acquire("A", dict(START, preview_long_edge=1200))
        low = []
        for i, ev in enumerate(INPUT[:-1]):
            h.update(ev, 1200, True)
            low.append(grab(h, h.view(POST, CROP, small=True), ref, f"L{i}"))
        h.acquire("A", START)
        errors = []
        for i, ev in enumerate(INPUT[:-1]):
            h.update(ev, 2400, True)
            errors.append(h.errors(low[i], grab(h, h.view(POST, CROP), {}, "ref")))
        ref["low"] = errors
        print("half scale", worst(errors), flush=True)
        h.finish()
    (out/"drag.json").write_text(json.dumps(ref))


if __name__ == "__main__":
    folder = Path(sys.argv[2]).resolve()
    folder.mkdir()
    oracle(cfg_from(Path(sys.argv[1])), folder)
