"""K916 host-only regression probes. No presenter, prediction or prefetch."""
import json
import sys
from math import isfinite
from pathlib import Path
from statistics import median
from time import perf_counter

from exact_host import Exact, START, CROP, POST, check
from motion_probe import cfg_from
from stream_host import digest


def run(cfg, folder, policy):
    folder.mkdir()
    frames, scenes, solves = {}, {}, {}
    if policy == "oracle":
        cfg = cfg.copy()
        del cfg["host"]

    with Exact(cfg, folder, policy) as h:
        def view(name, post=POST, tier="live", *, hit=False, eligible=False, auto=False):
            # hit describes the unmodified host. These cases modify either
            # post only or the entire shoot, never just the printed plane.
            start = perf_counter()
            f = h.view(post, CROP, tier)
            wall = (perf_counter() - start) * 1000
            try:
                pixels = digest(h.snapshot(f["slot"]))
            finally:
                h.release(f["slot"])
            transient = policy == "X" and eligible
            frames[name] = dict(tier=tier, post=post, sha256=pixels,
                                cached=f["cached"], expect_cached=hit and not transient,
                                expect_transient=transient, wall_ms=wall,
                                expect_lazy=policy == "D" and not hit and not auto,
                                engine_ms=f["engine"])
            return pixels

        def solve(name):
            r = h.call("solve", session=h.session, target="exposure")
            methods = r["exposure_ev_by_method"]
            chosen = h.params["auto_exposure_method"]
            ev = r["solved_params"]["exposure_compensation_ev"]
            # Legacy center_weighted has its own EV, outside the public four.
            check(set(methods) == {"balanced", "center", "protect_highlights", "protect_shadows"}
                  and all(isfinite(v) for v in methods.values())
                  and isfinite(ev) and (chosen == "center_weighted" or ev == methods[chosen]),
                  ("solve", name))
            solves[name] = r

        def scene(name):
            r = h.call("scene_latitude", session=h.session)
            s = r["scene"]
            check(s["samples"] > 0 and isfinite(s["p50"]) and s["histogram"]["fractions"],
                  ("scene", name))
            scenes[name] = r
            return s["p50"]

        # Regrade the same live print. Record only render_view round trips
        # (including SHM receipt), outside the digest and release operations.
        h.acquire("A", START)
        original = h.params.copy()
        base = view("manual", eligible=True)
        for i, post in enumerate((-.25, 0., .125, -.125, POST)):
            graded = view(f"post{i}", post, hit=True, eligible=True)
            check((graded == base) == (post == POST), ("post round trip", i))

        # The auto handoff precedes any explicit meter call on this session.
        h.change(dict(auto_exposure=True, auto_exposure_method="protect_highlights"))
        check(view("auto", auto=True) != base, "auto had no effect")
        view("autoPost", -.25, hit=True, auto=True)
        solve("auto")
        h.change(dict(auto_exposure=False, auto_exposure_method=original["auto_exposure_method"]))
        h.verify(original)
        check(view("manualAgain", eligible=True) == base, "AE return")
        view("full", tier="full")
        view("fullPost", -.25, "full", hit=True)

        # Separate cold session for the scene query, then move the EV while
        # retaining the metering source. The scene key must follow the edit.
        h.acquire("A", START)
        check(view("beforeScene", eligible=True) == base, "fresh manual")
        first = scene("manual")
        h.update(-.5, 2400, True)
        check(view("dark", eligible=True) != base, "manual EV unchanged")
        check(scene("dark") < first, "stale scene EV")
        h.update(START["exposure_baseline_ev"], 2400, True)
        h.verify(original)
        check(view("restored", eligible=True) == base, "EV return")
        scene("restored")
        check(scenes["restored"] == scenes["manual"], "scene response changed")

        # Random grain and stochastic glare must retain their original draws.
        # A positive grain seed alone admits transient rendering. Exercising
        # full after live also checks the subsequent draw against the oracle.
        for name, delta, eligible in (
            ("random", dict(grain_active=True, grain_seed=0), False),
            ("seeded", dict(grain_active=True, grain_seed=12345), True),
            ("glare", dict(glare_active=True, glare_model="legacy", glare_amount=1.), False),
        ):
            look = dict(START, **delta)
            h.acquire("A", look)
            raw = view(name, eligible=eligible)
            check(raw != base, ("inactive probe", name))
            check(view(name+"Post", -.25, hit=True, eligible=eligible) != raw, name)
            check(view(name+"Return", hit=True, eligible=eligible) == raw, ("draw changed", name))
            if name == "seeded":
                solve("manual")  # No auto or scene call in this session.
            view(name+"Full", tier="full")
            h.verify(look)
        h.finish()

    # Read after shutdown, once the host has finished writing diagnostics.
    markers = dict(lazy=sum("K916 lazy meter" in line for line in h.host.stderr),
                   transient=sum("K916 transient" in line for line in h.host.stderr))
    trace = dict(frames=frames, scenes=scenes, solves=solves, markers=markers)
    (folder/"trace.json").write_text(json.dumps(trace, indent=2, allow_nan=False))
    return trace


def compare(policy, trace, ref):
    frames = trace["frames"]
    check(frames.keys() == ref["frames"].keys(), (policy, "frame coverage"))
    for name, f in frames.items():
        check(f["cached"] == f["expect_cached"], (policy, name, "print_cached", f["cached"]))
        check(f["sha256"] == ref["frames"][name]["sha256"], (policy, name, "pixels"))
    for method in ("scenes", "solves"):
        check(trace[method] == ref[method], (policy, method))
    for k, actual in trace["markers"].items():
        expected = sum(f["expect_"+k] for f in frames.values())
        check(actual == expected, (policy, k, actual, expected))
    posts = [f for name, f in frames.items() if name.startswith("post")]
    return dict(frames=len(frames), markers=trace["markers"],
                cached=[k for k, f in frames.items() if f["cached"]],
                post_only=dict(n=len(posts), hits=sum(f["cached"] for f in posts),
                               wall_ms_median=median(f["wall_ms"] for f in posts),
                               engine_ms_median=median(f["engine_ms"] for f in posts)),
                scene_p50={k: r["scene"]["p50"] for k, r in trace["scenes"].items()},
                solve_ev={k: r["solved_params"]["exposure_compensation_ev"]
                          for k, r in trace["solves"].items()})


def main(cfg, out):
    summary = {}
    for policy in ("oracle", "H", "D", "X"):
        trace = run(cfg, out/policy, policy)
        if policy == "oracle":
            ref = trace
        summary[policy] = compare(policy, trace, ref)
        print(policy, summary[policy]["post_only"], flush=True)
    report = dict(reference="installed", pixels_and_responses_equal=True, results=summary)
    (out/"regress.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print("PASS live, post, full, auto, scene, solve and stochastic boundaries")


if __name__ == "__main__":
    output = Path(sys.argv[2]).resolve()
    output.mkdir()
    main(cfg_from(Path(sys.argv[1])), output)
