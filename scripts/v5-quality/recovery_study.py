"""Offline R-05 separation study. No gate, host launch or next-run decision."""
import argparse
import json
import math
from pathlib import Path
import sys

from cell import Stop, check
import cross_review as cross
from cross_cell import PRODUCT, TRACKED, decode, describe, load, readings
from guarded import BUDGET_MIB
from replay import number
import vram_review
from vram_trace import alive


def margin(total, used):
    """Hypothetical single-reading slack in MiB. Zero fails the existing strict inequality."""
    check(0 <= number(used) <= number(total) and total > 0, "capacity")
    return math.floor(.78 * total) - math.ceil(.05 * total) - BUDGET_MIB - used


def comparison(total, baseline, post):
    """Two independent distances for a constant synthetic plateau."""
    check(margin(total, baseline) > 0, "invalid_baseline")
    return dict(relative_slack=baseline + 128 - post, hypothetical_slack=margin(total, post))


def summarize(rows, capacity):
    """Only after the original replay. Never turn a stop marker into a measurement."""
    if "vram_used_mib" not in rows[-1]:
        check(rows[-1]["breach_flags"] == ["residual", "drain_time"], "terminal")
        rows = rows[:-1]
    check(all(r["vram_total_mib"] == capacity for r in rows), "capacity_changed")
    exits = [i for i, r in enumerate(rows) if r["exit_code"] is not None]
    check(len(exits) == 2 and exits[1] == exits[0]+1 and exits[0] >= 5
          and all(type(rows[i]["exit_code"]) is int and rows[i]["exit_code"] == 0
                  for i in exits), "exits")
    t0 = rows[exits[0]]["ts_mono_s"]
    fresh = rows[exits[1]+1:]
    valid = [r for r in fresh if r["ts_mono_s"] - t0 < 5]
    check(valid and all(r["stage"] == "drain" and r["ts_mono_s"] > t0 for r in fresh),
          "missing_window")
    used = [r["vram_used_mib"] for r in valid]
    baseline = max(r["vram_used_mib"] for r in rows[:5])
    run_peak = max(r["vram_used_mib"] for r in rows[5:exits[0]])
    return dict(entry=baseline, entry_slack=margin(capacity, baseline),
                active_peak=run_peak, active_slack=baseline+BUDGET_MIB-run_peak,
                fresh=len(valid), late=len(fresh)-len(valid), minimum=min(used), maximum=max(used),
                relative_slack_range=[baseline+128-max(used), baseline+128-min(used)],
                hypothetical_slack_range=[margin(capacity, max(used)), margin(capacity, min(used))])


def stopped(out, manifest, index, capacity):
    # Reuse the original checks and keep the three historical rejection modes distinct.
    policy = (None, cross.QUALITY, TRACKED)[index]
    expected = ("idle_1_sample_6_cpu_load_breach", "process_1_drain_timeout ",
                "process_1_drain_late ")[index]
    check(manifest.get("admission") == policy and not (out / "complete.json").exists(), "policy")
    try:
        cross.review(out)
    except Stop as exc:
        check(str(exc).startswith(expected), "different_stop")
    else:
        raise Stop("unexpected_completion")
    desc = describe(manifest, 0)
    folder = out / desc["tag"]
    check({f for f in out.iterdir() if f.is_dir()} == ({folder} if index else set()), "process_set")
    if not index:
        # X1 wrote progress and gate events to one file. Match the entire transcript.
        lines = (out.parent / "gate.log").read_text(encoding="ascii").splitlines()
        check(len(lines) == 4 and lines[1:3] == ["idle 1", "STOP cpu_load_breach"], "first_log")
        lock = [decode(lines[0]), decode(lines[3])]
        check(lock[0]["event"] == "acquired" and lock[0]["kind"] == "measure"
              and lock[0]["run"] == lock[1]["run"] == manifest["run"]
              and lock[1]["event"] == "released" and lock[1]["exit"] == 2, "first_lock")
        return dict(stop="cpu", target="not_started", next_entry=None)
    rows = readings(folder / "samples.jsonl")
    if index == 1:
        # The older timeout replay diagnoses the telemetry before checking the host.
        host = cross.verify_process(out, manifest, 0, {}, set())
        first_exit = next(r for r in rows if r.get("exit_code") is not None)
        check(rows[4]["ts_mono_s"] <= host["started"]
              and host["started"] + host["seconds"] <= first_exit["ts_mono_s"], "host_time")
        cross.verify_lock(readings(out.parent / "measure.log"), manifest,
                          rows[-1]["ts_mono_s"], expected_exit=2)
    result = summarize(rows, capacity)
    check(result["relative_slack_range"][1] < 0, "mixed_window")
    result.update(stop="relative_timeout", target="closed", next_entry=None,
                  job_scans=None, tail_instances=None)
    if index == 2:
        # reject_late already validated the target/worker bindings and every Job scan.
        result.update(job_scans=len(load(folder / "scans.json"))-1,
                      tail_instances=sum(r["accounts"]["target"]["dedicated"] is not None
                                         for r in rows[-result["fresh"]-result["late"]:]))
    return result


def held_control(folder, rows, capacity, baseline, stats):
    """Look only while the blank has exited and the real allocator is still holding."""
    trial = load(folder / "trial.json")
    end, release = trial["ended"], trial["control"]["releasing"]
    held = [r for r in rows if end < r["accounts"]["start"]
            and r["accounts"]["end"] <= release]
    check(held and held[-1]["accounts"]["start"] >= end+5
          and all(alive(r, "worker") and not alive(r, "target") for r in held)
          and stats["control"]["shadow_reject"], "hold")
    readings_mib = [r["vram_used_mib"] for r in held]
    return dict(target="blank_exited", allocator="alive", points=len(held),
                low=min(readings_mib), high=max(readings_mib),
                **comparison(capacity, baseline, max(readings_mib)))


def controls(lab, capacity):
    original = vram_review.review(lab)
    check(original["matched"], "unmatched")
    result, prior = {}, None
    for i, (label, expected) in enumerate(zip(("C", "A1", "B1", "B2", "A2"),
                                              original["trials"], strict=True)):
        root = lab / "batch" / str(i)
        folder = root / describe(load(root / "manifest.json"), 0)["tag"]
        rows = readings(folder / "samples.jsonl")
        stats = summarize(rows, capacity)
        check(stats["entry"] == expected["idle"] and stats["fresh"] == expected["fresh"]
              and stats["late"] == 0, "control_window")
        if not i:
            result["C_while_held"] = held_control(folder, rows, capacity, stats["entry"], expected)
        stats.update(next_entry=None, target="host_closed" if label.startswith("B") else "blank_exited",
                     job_scans=len(load(folder / "scans.json"))-1,
                     tail_instances=expected["tail_visible"] if label.startswith("B") else None)
        if prior is not None:
            # Only a verified subsequent arm in this same complete batch supplies these five points.
            prior["next_entry"] = dict(arm=label, samples=5, slack=stats["entry_slack"])
        result[label] = prior = stats
    return result


def study(x1, x2, x3, control):
    roots = (x1, x2, x3, control)
    manifests = [load(lab / "batch" / "manifest.json") for lab in roots]
    last = manifests[2]
    check(len({m["batch"] for m in manifests}) == 4 and
          all(m["product"] == PRODUCT and m["device"] == last["device"]
              and m["files"]["source"] == last["files"]["source"] for m in manifests)
          and manifests[3]["luid"] == last["luid"], "scope")
    capacity = readings(x3 / "batch" / (last["batch"]+"_idle1.jsonl"))[0]["vram_total_mib"]
    history = {f"X{i+1}": stopped(lab / "batch", manifests[i], i, capacity)
               for i, lab in enumerate(roots[:3])}
    return dict(capacity=capacity, incremental_budget=BUDGET_MIB, history=history,
                controls=controls(control, capacity))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("x1", "x2", "x3", "control"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(study(**vars(args)), indent=2, allow_nan=False))
    except Exception as exc:
        print("incomplete", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
