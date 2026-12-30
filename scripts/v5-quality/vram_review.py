"""Offline R-05 process attribution. Absence is never a numeric zero."""
import argparse
from datetime import datetime
import json
from pathlib import Path
from statistics import median
import sys

from cell import Stop, check
from cross_cell import PRODUCT, describe, load, readings, signature
from cross_review import reject_drain, verify_lock, verify_process, window
from replay import number, samples
from vram_trial import ALLOC_MIB, DURATION, ORDER


def alive(row, key):
    item = row["accounts"][key]
    return item["known"] and item["before"] and item["after"]


def telemetry(rows):
    previous = rows[0]["ts_mono_s"] - rows[0]["gap_s"]
    for r in rows:
        a = r["accounts"]
        check(previous <= number(a["start"]) <= number(a["pdh"]) <= number(a["end"])
              <= r["ts_mono_s"] and number(a["adapter"]) > 0, "meter_window")
        previous = r["ts_mono_s"]
        for key in ("target", "worker"):
            role = a[key]
            check(all(type(role[k]) is bool for k in ("known", "before", "after"))
                  and (role["known"] or not (role["before"] or role["after"]))
                  and (role["dedicated"] is None) == (role["shared"] is None), "meter_instance")
            if role["dedicated"] is not None:
                check(role["known"] and min(number(role[k]) for k in ("dedicated", "shared")) >= 0,
                      "meter_value")


def band(rows, lo, hi):
    # Three complete, consecutive, live samples after stabilization.
    group = [r for r in rows if lo <= r["accounts"]["start"] and r["accounts"]["end"] <= hi][-3:]
    check(len(group) == 3 and group[-1]["seq"] - group[0]["seq"] == 2
          and all(alive(r, "worker") for r in group), "control_band")
    return [median(number(r["accounts"]["worker"]["dedicated"]) for r in group),
            median(r["accounts"]["adapter"] for r in group),
            median(r["vram_used_mib"] for r in group)]


def calibrate(rows, stamps, exited, peak):
    primed, before, held, release, freed, unbind = (number(stamps[k]) for k in
        ("primed", "before", "held", "releasing", "freed", "unbinding"))
    check(primed < before <= held < exited < exited + 5 < release <= freed < unbind,
          "control_order")
    pre, high, post = (band(rows, a, b) for a, b in
                       ((primed, before), (held, release), (freed, unbind)))
    check(abs(high[0] - pre[0] - ALLOC_MIB) <= 64 and abs(post[0] - pre[0]) <= 64,
          "calibration_response")
    # Bracket the entire five seconds including two boundary observations. The actual
    # safety check is for the whole group, after release. This is only a counterfactual.
    left = [i for i, r in enumerate(rows) if held <= r["accounts"]["start"]
            and r["accounts"]["end"] <= exited and alive(r, "target")]
    right = [i for i, r in enumerate(rows) if exited + 5 <= r["accounts"]["start"]
             and r["accounts"]["end"] <= release]
    check(left and right, "side_control")
    span = rows[left[-1]:right[0]+1]
    check(all(alive(r, "worker") and number(r["accounts"]["worker"]["dedicated"]) >= pre[0] + 192
              for r in span), "hold_coverage")
    floor = min(r["vram_used_mib"] for r in span) - peak
    return dict(before=pre, held=high, freed=post, span_points=len(span), floor_above_idle=floor,
                shadow_reject=floor > 128)


def drain(rows, scans):
    exits = [i for i, r in enumerate(rows) if r["exit_code"] is not None]
    check(len(exits) == 2 and exits[1] == exits[0] + 1, "exit_pair")
    first = rows[exits[0]]["ts_mono_s"]
    fresh = rows[exits[1]+1:]
    peak = max(r["vram_used_mib"] for r in rows[:5])
    # Pre-admission, one check per recovery candidate, one before final confirmation.
    check(len(fresh) >= 4 and len(scans) == len(fresh)
          and scans[0][0] < rows[0]["ts_mono_s"] and scans[0][1] is True, "job_checks")
    for i, (when, clear) in enumerate(scans[1:]):
        check(fresh[i]["ts_mono_s"] <= number(when) <= fresh[i+1]["ts_mono_s"]
              and type(clear) is bool, "job_time")
    check(all(s[1] for s in scans[-3:]) and all(r["vram_used_mib"] <= peak+128 for r in fresh[-4:])
          and all(not r["accounts"][k]["after"] for r in fresh for k in ("target", "worker"))
          and fresh[-1]["ts_mono_s"] - first < 5, "recovery")
    return dict(idle=peak, fresh=len(fresh), tail=[r["vram_used_mib"]-peak for r in fresh],
                final_s=fresh[-1]["ts_mono_s"]-first)


def verify(out, top, i, previous, total):
    m = load(out / "manifest.json")
    check(m == dict(batch=top["batch"] + str(i), identity=signature(top), index=i, arm=ORDER[i],
                    device=top["device"], luid=top["luid"], run=top["run"], product=PRODUCT), "trial")
    here = out / describe(m, 0)["tag"]
    r = load(here / "trial.json")
    target, worker = load(here / "target.json"), load(here / "worker.json")
    check(r["identity"] == signature(m) and r["target"] == target and worker["pid"] == r["worker"]
          and all(type(z[k]) is int and z[k] > 0 for z in (worker, target) for k in ("pid", "birth"))
          and target["pid"] != worker["pid"], "process_keys")
    rows = readings(here / "samples.jsonl")
    try:
        last, _ = samples(rows, previous, total, observe_cpu=True)
    except ValueError as exc:
        if (str(exc) == "monitor_stop" and all(not row["breach_flags"] for row in rows[:-1])
                and rows[-1]["breach_flags"] == ["residual", "drain_time"]):
            telemetry(rows[:-1])
            reject_drain(rows, dict(index=i, tag=here.name))
        raise
    telemetry(rows)
    stats = drain(rows, load(here / "scans.json"))
    exit_row = next(row for row in rows if row["exit_code"] is not None)
    check(all(row["tag"] == describe(m, 0)["tag"] for row in rows)
          and rows[0]["ts_mono_s"] - rows[0]["gap_s"] >= previous+3
          and rows[4]["ts_mono_s"] <= r["started"] <= target["ready"] < r["ended"]
          <= exit_row["ts_mono_s"] < rows[4]["ts_mono_s"]+119, "clock")
    live = [row for row in rows if alive(row, "target")]
    check(len(live) >= 2 and all(target["ready"] <= row["accounts"]["start"]
          and row["accounts"]["end"] <= r["ended"] for row in live), "lifetime")
    visible = [row for row in live if row["accounts"]["target"]["dedicated"] is not None]
    after = [row for row in rows if row["accounts"]["start"] > r["ended"]]
    check(after and all(row["accounts"]["target"]["known"] and
          not row["accounts"]["target"]["after"] for row in after), "target_exit")
    absent = next((row for row in after if row["accounts"]["target"]["dedicated"] is None), None)
    stats.update(arm=m["arm"], duration=r["ended"]-target["ready"], live=len(live),
                 worker_lag=exit_row["ts_mono_s"]-r["ended"], visible=len(visible),
                 peak=max(row["vram_used_mib"] for row in rows), gap=max(row["gap_s"] for row in rows),
                 pdh_gap=max(row["accounts"]["end"]-row["accounts"]["pdh"] for row in rows),
                 dedicated=max((row["accounts"]["target"]["dedicated"] for row in visible), default=None),
                 shared=max((row["accounts"]["target"]["shared"] for row in visible), default=None),
                 first_absent_s=absent["accounts"]["end"]-r["ended"] if visible and absent else None,
                 tail_visible=sum(row["accounts"]["target"]["dedicated"] is not None for row in after))
    if m["arm"] == "B":
        data = verify_process(out, m, 0, {}, set())
        check(data["pid"] == target["pid"] and data["math"] == top["math"]
              and data["started"] + data["seconds"] == r["ended"]
              and r["control"] is None and [f["cached"] for f in data["frames"]] == [False, True]
              and all(f["pixels"] == top["anchor"] and f["recipe"] == top["recipe"]
                      for f in data["frames"]), "preview")
        hot = [row["seq"] for row in visible if row["accounts"]["target"]["dedicated"] > 0]
        check(any(b-a == 1 for a, b in zip(hot, hot[1:])), "host_invisible")
    else:
        check(not visible and not any(here.glob("*.rgb")) and not (here / "result.json").exists(),
              "unexpected_blank")
        if m["arm"] == "C":
            stats["control"] = calibrate(rows, r["control"], r["ended"], stats["idle"])
        else:
            check(r["control"] is None, "blank")
    return last, stats


def review(lab):
    out = lab / "batch"
    top = load(out / "manifest.json")
    check(top["order"] == ORDER and top["product"] == PRODUCT, "protocol")
    previous, total = top["start"], None
    for i in (1, 2):
        tag = f"{top['batch']}_idle{i}"
        previous, total = window(readings(out / (tag+".jsonl")), previous, total, tag, observe_cpu=True)
    results = []
    for i in range(len(ORDER)):
        previous, stats = verify(out / str(i), top, i, previous, total)
        results.append(stats)
    end = load(out / "end.json")
    check(previous < end["end"] < top["start"]+560 and end["identity"] == signature(top)
          and signature(results) == signature(end["results"]), "completion")
    gate = readings(lab / "measure.log")
    verify_lock(gate, top, end["end"])
    locked = (datetime.fromisoformat(gate[1]["time"])-datetime.fromisoformat(gate[0]["started"])).total_seconds()
    check(locked <= 575, "lock_limit")
    timings = [r["duration"] for r in results[1:]]
    return dict(locked=locked, trials=results,
                matched=min(timings) >= DURATION and max(timings)-min(timings) <= .5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    try:
        print(json.dumps(review(parser.parse_args().lab), indent=2))
    except Exception as exc:
        print("rejected", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
