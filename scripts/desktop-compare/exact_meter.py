"""Compare independent full opens and validate real auto-exposure handoff."""
import json
import sys
from pathlib import Path

from exact_host import Exact, START, CROP, POST, check
from exact_nav import solve, acquire_half, upgrade
from exact_probe import grab
from motion_probe import cfg_from, view_id, recipe


def auto(h):
    h.acquire("A", START)
    results = [view_id(h, POST, CROP)]
    for method in ("balanced", "center", "protect_highlights", "protect_shadows"):
        h.change(dict(auto_exposure=True, auto_exposure_method=method))
        results.append([view_id(h, POST, CROP), solve(h)])
        h.change(dict(auto_exposure=False))
        check(results[0] == view_id(h, POST, CROP), "return to manual")
    return results


def main(cfg, out):
    ref = {}
    installed = cfg.copy()
    del installed["host"]
    with Exact(installed, out, "oracle") as h:
        ref["auto"] = auto(h)
        for photo in "BC":
            look, ev, crop = recipe(photo)
            acquire_half(h, photo)
            low = grab(h, h.view(ev, crop), ref, photo+"half")
            h.acquire(photo, look)
            live = grab(h, h.view(ev, crop), ref, photo+"live")
            ref[photo+"error"] = h.errors(low, live)
            ref[photo+"full"] = view_id(h, ev, crop, "full")
            ref[photo+"solve"] = solve(h)
            print(photo, ref[photo+"error"], flush=True)
        h.finish()
    for policy in "DB":
        folder = out/policy
        folder.mkdir()
        with Exact(cfg, folder, policy) as h:
            check(ref["auto"] == auto(h), "AE discrepancy")
            for photo in "CB":
                look, ev, crop = recipe(photo)
                if policy == "B":
                    acquire_half(h, photo)
                    check(ref[photo+"half"] == view_id(h, ev, crop), "half preview")
                    upgrade(h, photo)
                else:
                    h.acquire(photo, look)
                for tier in ("live", "full"):
                    check(ref[photo+tier] == view_id(h, ev, crop, tier), photo+tier)
                check(ref[photo+"solve"] == solve(h), "meter mismatch")
            h.finish()
    (out/"nav.json").write_text(json.dumps(ref))
    print("PASS auto and manual, full and upgraded")


if __name__ == "__main__":
    folder = Path(sys.argv[2]).resolve()
    folder.mkdir()
    main(cfg_from(Path(sys.argv[1])), folder)
