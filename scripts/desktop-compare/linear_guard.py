"""J641 synthetic native PV2 guard. Run beside instant_guard.py with syn.json and a fresh directory."""
import json
import re
import sys
from pathlib import Path

from instant_guard import Guard, START, POST, CROP, FRAME, check, digest, cfg_from, drag, boundaries


class Linear(Guard):
    def launch(self, resources, env):
        for key in list(env):
            if key.startswith(("SPK_", "SPEKTRAFILM_", "CLEARROLL_J641_", "CLEARROLL_P527_")):
                env.pop(key)
        if self.fast:
            env["CLEARROLL_P527_PRINT"] = "1"
        if self.policy in ("EV", "both"):
            env.update(CLEARROLL_J641_EV="1", CLEARROLL_J641_EV_COUNT="1")
        if self.policy in ("GPU", "both"):
            env.update(CLEARROLL_J641_GPU="1", CLEARROLL_J641_GPU_TRACE="1")
        return super().launch(resources, env)


def changes(h, frame, edit, reject):
    frame("origin")
    edit(0.)
    frame("zero", "both", different="origin")
    edit(1.)
    frame("plusOne", "both", different="zero")
    edit(-1.)
    frame("minusOne", "both", different="plusOne")
    edit(.375)
    frame("fraction", "both", different="minusOne")
    edit(.375)
    frame("repeat", "both", same="fraction")
    h.change(dict(film_stock="kodak_vision3_250d"))
    frame("otherFilm", different="fraction")
    edit(.25)
    frame("otherFilmEV", "both", different="otherFilm")
    h.change(dict(film_stock=START["film_stock"]))
    h.verify(START)
    frame("filmReturn", same="origin")
    h.change(dict(enlarger_lens_blur=.75))
    frame("optical", different="origin")
    edit(-.25)
    frame("opticalEV", "print", different="optical")
    h.change(dict(enlarger_lens_blur=0.))
    frame("table", different="opticalEV")
    edit(.25)
    frame("tableEV", "both", same="origin")
    for photo, tag in (("B", "other"), ("A", "back"), ("A", "reopen")):
        info = h.acquire(photo, START)
        check(not info["hit"] and not info["reuse"], "unexpected warm open")
        frame(tag, **({"different": "origin"} if photo == "B" else {"same": "origin"}))
        edit(.375)
        frame(tag+"EV", "both", different=tag, same=None if photo == "B" else "fraction")


def run(cfg, folder, scenario, arm, reference):
    folder.mkdir()
    host = Linear(cfg, folder, arm)
    host.fast = arm != "O"
    ev, gpu = arm in ("EV", "both"), arm in ("GPU", "both")
    rows, expected, refused = {}, [], []
    with host as h:
        h.acquire("A", START)

        def edit(value):
            h.update(value, 2400, False)
            if host.fast:
                expected.append("A610 live EV")

        def reject(delta, key):
            before = h.params.copy()
            reply, data = h.host.call("set_params", dict(session=h.session, delta=delta))
            check(reply["ok"] is False and not data and reply["error"]["code"] == "bad_request"
                  and key in reply["error"]["message"], ("unexpected refusal", key))
            h.verify(before)
            refused.append(key)

        def frame(tag, mode="fresh", *, tier="live", post=POST, same=None, different=None):
            check(tag not in rows, tag)
            f = h.view(post, CROP, tier)
            try:
                data = h.snapshot(f["slot"])
            finally:
                h.release(f["slot"])
            check(len(data) == FRAME and f["cached"] == (mode == "cached"), (tag, "print_cached"))
            if arm == "O":
                reference[tag] = data
            if data != reference[tag]:
                import numpy as np
                delta = np.abs(np.frombuffer(data, np.uint8).astype(np.int16)
                               - np.frombuffer(reference[tag], np.uint8))
                failure = dict(arm=arm, case=scenario.__name__, tag=tag,
                               changed_bytes=int(np.count_nonzero(delta)), peak=int(delta.max()))
                (folder/"mismatch.json").write_text(json.dumps(failure))
                raise ValueError(failure)
            if same:
                check(data == reference[same], (tag, "failed return", same))
            if different:
                check(data != reference[different], (tag, "ineffective edit", different))
            live = tier == "live" and mode != "cached" and not h.params["auto_exposure"]
            # In boundaries, fullFirst consumed P527 but left the live EV table intact.
            reuse = mode in ("print", "both") or tag == "liveAfterFull"
            marks = []
            # Changing only enlarger settings retains the negative but drops
            # the lookup buffer. The next EV draw must rebuild it.
            if ev and live and tag not in ("optical", "table"):
                if reuse and tag not in ("opticalEV", "tableEV"):
                    marks.extend(["pixels", "J641 ev hit"])
                else:
                    marks.append("J641 ev seed")
            if host.fast and mode in ("print", "both"):
                marks.append("P527 print constants")
                if mode == "both":
                    marks.append("P527 minilab constants")
            if gpu and live and not h.params["enlarger_lens_blur"]:
                marks.extend(["minilab", "scan", "J641 gpu hit"])
            expected.extend(marks)
            rows[tag] = dict(photo=h.photo, tier=tier, film=h.params["film_stock"],
                             ev=h.params["exposure_baseline_ev"], post=post, cached=f["cached"],
                             sha256=digest(data), expected=marks)

        scenario(h, frame, edit, reject)
        h.finish()

    check(list(rows) == list(reference), "frame coverage")
    seen, counts, variants = [], [], []
    for line in h.host.stderr:
        if line.startswith(("J641 ", "A610 live EV", "P527 print constants", "P527 minilab constants")):
            if line.startswith("J641 ev pixels "):
                hit, total = map(int, line.split()[-1].split("/"))
                check(0 <= hit <= total == 2400*1600, ("unexpected EV count", hit, total))
                counts.append(hit)
                seen.append("pixels")
            elif line.startswith("J641 gpu dispatch "):
                match = re.fullmatch(r"J641 gpu dispatch (spk_(minilab|spectral_epilogue)_j641\w*) pixels=(\d+)", line)
                check(match and int(match[3]) == 2400*1600, ("dispatch", line))
                variants.append(match[1])
                seen.append("scan" if match[2] == "spectral_epilogue" else "minilab")
            else:
                seen.append(line)
    result = dict(frames=len(rows), ev_seeds=seen.count("J641 ev seed"), ev_hits=len(counts),
                  gpu_hits=seen.count("J641 gpu hit"), variants=sorted(set(variants)), rejected=refused,
                  pixel_hits=dict(zip((k for k,v in rows.items() if "pixels" in v["expected"]), counts)))
    (folder/"trace.json").write_text(json.dumps(dict(result, views=rows, seen=seen, expected=expected), indent=2))
    check(seen == expected, (scenario.__name__, arm, "marker sequence", seen, expected))
    if ev:
        check(sum(counts) > 0, "no interpolation reuse")
        if scenario == changes:
            check(result["pixel_hits"]["repeat"] == 2400*1600, "identical EV reuse")
    return result


def main(cfg, out):
    check(cfg.get("host"), "missing native host under test")
    results = {}
    for scenario in (drag, changes, boundaries):
        reference = {}
        name = scenario.__name__
        results[name] = {}
        for arm in ("O", "P", "EV", "GPU", "both"):
            result = run(cfg, out/(name+"-"+arm), scenario, arm, reference)
            results[name][arm] = result
            print(name, arm, result, flush=True)
    total = sum(case["O"]["frames"] for case in results.values())
    report = dict(frames_per_arm=total, paired_frames=total*4, compared_bytes=total*4*FRAME,
                  mismatches=0, cases=results)
    (out/"guard.json").write_text(json.dumps(report, indent=2))
    print("PASS exact paired frames", total*4, flush=True)


if __name__ == "__main__":
    output = Path(sys.argv[2]).resolve()
    output.mkdir()
    main(cfg_from(Path(sys.argv[1])), output)
