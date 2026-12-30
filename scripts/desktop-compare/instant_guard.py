"""P527. Paired native hosts, one generated Bayer A, no desktop or prefetch."""
import json
import sys
from pathlib import Path

from exact_host import Exact, START, POST, CROP, check
from motion_probe import cfg_from
from stream_host import FRAME, digest


class Guard(Exact):
    def launch(self, resources, env):
        # fixture.isolated has removed the parent process's experimental flags.
        if self.policy == "on":
            env["CLEARROLL_P527_PRINT"] = "1"
        return super().launch(resources, env)


def drag(h, frame, edit, reject):
    frame("origin")
    edit(0.)
    frame("zero", "both", different="origin")
    edit(-.25)
    frame("negative", "both", different="zero")
    edit(-.25 + 1/8192)
    frame("near", "both", different="negative")
    frame("post", "cached", post=-.375, different="near")
    frame("postReturn", "cached", same="near")
    edit(-.25)
    frame("negativeReturn", "both", same="negative")
    reject(dict(exposure_baseline_ev=.5, print_exposure=99.), "print_exposure")
    frame("afterReject", "cached", same="negative")
    edit(.25)
    reject(dict(exposure_baseline_ev=99.), "exposure_baseline_ev")
    frame("originReturn", "both", same="origin")
    h.verify(START)


def enlarger(h, frame, edit, reject):
    # 'both' needs a non-rest enlarger on the catalogued 50D / 2383 pair.
    # 'print' expects only the common constants. At rest there are no
    # minilab coefficients to compute, and a lens blur forces optical print.
    frame("origin")
    h.change(dict(y_filter_shift=.125))
    frame("filter", different="origin")
    edit(0.)
    frame("filterEV", "both")
    h.change(dict(m_filter_shift=-.125, print_exposure=1.5, preflash_exposure=.02))
    frame("enlarger", different="filterEV")
    edit(-.25)
    frame("enlargerEV", "both")
    h.change(dict(m_filter_shift=0., y_filter_shift=0., print_exposure=1., preflash_exposure=0.))
    frame("rest", different="enlargerEV")
    edit(.25)
    frame("restEV", "print")
    h.change(dict(print_exposure=START["print_exposure"]))
    frame("restored", same="origin")
    h.change(dict(enlarger_lens_blur=.75))
    frame("optical", different="origin")
    edit(-.25)
    frame("opticalEV", "print")
    h.change(dict(enlarger_lens_blur=0.))
    frame("tableAgain", different="opticalEV")
    edit(.25)
    frame("tableEV", "both", same="origin")
    h.verify(START)


def boundaries(h, frame, edit, reject):
    # No P527 hit anywhere in this process, even with the switch enabled.
    original = h.params.copy()
    frame("origin")
    edit(-.5)
    frame("fullFirst", tier="full")
    frame("fullPost", "cached", tier="full", post=-.25, different="fullFirst")
    frame("liveAfterFull")
    frame("livePost", "cached", post=-.25, different="liveAfterFull")
    h.change(dict(auto_exposure=True, auto_exposure_method="protect_highlights"))
    frame("auto")
    h.change(dict(exposure_baseline_ev=-.375))
    frame("autoIgnoresBaseline", same="auto")
    h.change(dict(auto_exposure=False, auto_exposure_method=original["auto_exposure_method"],
                  exposure_baseline_ev=.25))
    h.verify(original)
    frame("manual", same="origin")
    edit(-.375)
    h.change(dict(m_filter_shift=.125))
    frame("invalidatedBeforeDraw")
    h.change(dict(exposure_baseline_ev=.25, m_filter_shift=0.))
    frame("mixedDelta", same="origin")


def stochastic(h, frame, edit, reject):
    frame("random")
    edit(0.)
    frame("randomEV", "both", different="random")
    frame("randomPost", "cached", post=-.25, different="randomEV")
    frame("randomPostReturn", "cached", same="randomEV")
    edit(.25)
    frame("randomReturn", "both", same="random")
    # An extra draw during the EV edit could also shift this next frame.
    frame("randomFull", tier="full")


def run(cfg, folder, scenario, fast, policy, reference):
    folder.mkdir()
    rows, refused = {}, []
    edits = 0
    enabled = policy == "on" and fast
    host = Guard(cfg, folder, policy)
    host.fast = fast
    with host as h:
        look = START if scenario != stochastic else dict(
            START, grain_active=True, grain_seed=0, glare_active=True,
            glare_model="legacy", glare_amount=1.)
        h.acquire("A", look)

        def edit(ev):
            nonlocal edits
            h.update(ev, 2400, False)
            edits += 1

        def reject(delta, key):
            before = h.params.copy()
            reply, data = h.host.call("set_params", dict(session=h.session, delta=delta))
            check(reply["ok"] is False and not data and reply["error"]["code"] == "bad_request"
                  and key in reply["error"]["message"], ("unexpected refusal", key))
            h.verify(before)
            refused.append(key)

        def frame(tag, mode="fresh", *, tier="live", post=POST, same=None, different=None):
            check(tag not in rows and mode in ("fresh", "cached", "print", "both"), tag)
            f = h.view(post, CROP, tier)
            try:
                data = h.snapshot(f["slot"])
            finally:
                h.release(f["slot"])
            check(len(data) == FRAME and f["cached"] == (mode == "cached"), (tag, "print_cached"))
            if policy == "off":
                reference[tag] = data
            check(data == reference[tag], (scenario.__name__, tag, "RGBA8 mismatch"))
            if same:
                check(data == reference[same], (tag, "failed return", same))
            if different:
                check(data != reference[different], (tag, "ineffective edit", different))
            rows[tag] = dict(tier=tier, ev=h.params["exposure_baseline_ev"], post=post,
                             cached=f["cached"], sha256=digest(data),
                             expect_print=enabled and mode in ("print", "both"),
                             expect_minilab=enabled and mode == "both")

        scenario(h, frame, edit, reject)
        h.finish()

    check(rows.keys() == reference.keys(), "frame coverage")
    # Count after shutdown, not against an asynchronously drained stderr tail
    # mid-frame. Each scenario and arm has its own host process.
    tokens = dict(a610="A610 live EV", print="P527 print constants", minilab="P527 minilab constants")
    markers = {k: sum(v in line for line in h.host.stderr) for k, v in tokens.items()}
    expected = dict(a610=edits if fast else 0,
                    print=sum(r["expect_print"] for r in rows.values()),
                    minilab=sum(r["expect_minilab"] for r in rows.values()))
    result = dict(frames=len(rows), cached=sum(r["cached"] for r in rows.values()),
                  markers=markers, expected=expected, rejected=refused)
    (folder/"trace.json").write_text(json.dumps(dict(result, views=rows), indent=2))
    check(markers == expected, (scenario.__name__, policy, markers, expected))
    return result


def main(cfg, out):
    check(cfg.get("host"), "missing native host under test")
    results = {}
    for case, fast in ((drag, True), (enlarger, True), (boundaries, True),
                       (stochastic, True), (drag, False)):
        name = case.__name__ if fast else "withoutA610"
        reference = {}  # One scenario of complete frames, in RAM only.
        results[name] = {p: run(cfg, out/(name+"-"+p), case, fast, p, reference)
                         for p in ("off", "on")}
        print(name, results[name]["on"], flush=True)
    total = sum(r["on"]["frames"] for r in results.values())
    report = dict(paired_frames=total, compared_bytes=total*FRAME, mismatches=0, cases=results)
    (out/"guard.json").write_text(json.dumps(report, indent=2))
    print("PASS exact paired frames", total)


if __name__ == "__main__":
    output = Path(sys.argv[2]).resolve()
    output.mkdir()
    main(cfg_from(Path(sys.argv[1])), output)
