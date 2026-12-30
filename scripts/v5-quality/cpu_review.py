"""Offline review of a whole synthetic CPU campaign. No host, gate acquisition or RAW read."""
import argparse
from bisect import bisect_left
from datetime import datetime
import json
import math
from pathlib import Path
import sys

import numpy as np

from cell import SIZE, Stop, check, compare, digest
from cpu_pulse import ORDER, exposure, idle_summary, intervals
from cross_cell import PRODUCT, load, readings, signature
from guarded import BUDGET_MIB
from replay import number


def trace(rows, tag, capacity, previous, idle_only=False):
    peak = 0
    exited = []
    for j, r in enumerate(rows):
        idle = idle_only or j < 5
        now = number(r["ts_mono_s"])
        if not j:
            zero = now - number(r["gap_s"])
            check(zero >= previous + (0 if idle_only else 3), "order")
            previous = zero
        check(type(r["seq"]) is int and r["seq"] == j+1 and r["tag"] == tag
              and r["breach_flags"] == [] and r["complete"] is (j == len(rows)-1)
              and r["campaign_kind"] == "quality_only" and r["timing_claims_allowed"] is False
              and r["idle_cpu_limit_pct"] is None and r["idle_load_limit_pct"] == 40
              and r["limit_pct"] == 78 and r["temp_limit_c"] == 85, "monitor")
        check(0 < now-previous <= 1 and abs(now-previous-r["gap_s"]) < 1e-6
              and abs(now-zero-r["elapsed_s"]) < 1e-6
              and previous <= r["sensor_start"] < r["sensor_end"] <= now, "point_time")
        check(r["on_ac"] is True and 0 <= number(r["temp_c"]) < 85
              and 0 <= number(r["cpu_load_pct"]) <= 100 and 0 <= number(r["gpu_load_pct"]) <= 100
              and min(number(r["physical_mib"]), number(r["commit_mib"])) > (16384 if idle else 6144),
              "safety")
        used = number(r["vram_used_mib"])
        check(r["vram_total_mib"] == capacity and 0 < used < capacity*.78
              and (r["stage"] == "idle") is idle and r["admitted"] is (not idle), "capacity")
        if idle:
            peak = max(peak, used)
            check(r["gpu_load_pct"] < 40 and r["budget_mib"] == BUDGET_MIB
                  and peak + BUDGET_MIB + math.ceil(.05*capacity) < math.floor(.78*capacity)
                  and r["ceiling_mib"] is None and r["exit_code"] is None, "idle_limits")
        else:
            ceiling = peak + (128 if j == len(rows)-1 else BUDGET_MIB)
            check(r["budget_mib"] == 0 and used <= ceiling == r["ceiling_mib"], "ceiling")
            if r["exit_code"] is not None:
                check(type(r["exit_code"]) is int and r["exit_code"] == 0, "exit")
                exited.append(j)
            if exited:
                check(r["stage"] == "drain", "drain")
        previous = now
    if idle_only:
        check(rows and previous-rows[0]["ts_mono_s"] >= 30, "duration")
    else:
        check(len(exited) == 2 and exited[1] == exited[0]+1 and len(rows) >= exited[0]+5
              and rows[exited[0]]["ts_mono_s"] - rows[4]["ts_mono_s"] < 119
              and previous-rows[exited[0]]["ts_mono_s"] < 5
              and all(r["vram_used_mib"] <= peak + 128 for r in rows[-3:]), "exit_or_drain")
    return previous


def arm_data(index, r, adm, rows, manifest):
    arm = ORDER[index]
    sent, received = map(number, r["request"])
    check(r["manifest"] == signature(manifest) and type(r["index"]) is int
          and (r["index"], r["arm"]) == (index, arm)
          and r["device"] == manifest["device"].split(",")[0] and r["math"]
          and type(r["pid"]) is int and r["pid"] > 0, "identity")
    exit_time = next(row["ts_mono_s"] for row in rows if row["exit_code"] == 0)
    check(rows[4]["ts_mono_s"] <= r["started"] < sent < received < r["ended"] <= exit_time
          and r["ended"] - r["started"] < 88, "host_lifetime")
    check(bool(adm["work"]) == (arm == "B") and bool(r["work"]) == (arm == "C"), "wrong_arm")
    # Require a real, measured overlap. A missing dose is not a negative control.
    entry = [rows[0]["sensor_start"], rows[4]["sensor_end"]]
    stats = dict(arm=arm, admission=max(row["cpu_load_pct"] for row in rows[:5]))
    for name, doc, target in (("entry", adm, entry), ("view", r, [sent, received])):
        check(doc["meter"][0][0] <= target[0] and doc["meter"][-1][0] >= target[1] - .02,
              "meter_window")
        samples = list(intervals(doc["meter"]))
        if doc["work"]:
            pulse = exposure(doc["work"], doc["meter"], target)
            check(pulse == doc["exposure"], "dose")
            stats["pulse"] = pulse
        stats[name + "_peak"] = max((100*b/t for a, z, b, t in samples if target[0] <= a
                                     and z <= target[1]), default=None)
    crossing = next((row for row in rows[:5] if row["cpu_load_pct"] >= 40), None)
    stats["first_crossing"] = crossing["seq"] if crossing else None
    if arm == "B":
        first, last = min(x[0] for x in adm["work"]), max(x[1] for x in adm["work"])
        stats["old_gate_hit"] = (crossing is not None and first < crossing["sensor_end"]
                                 and last > crossing["sensor_start"])
    return stats


def coverage(trials):
    """Endpoint equality alone cannot certify that the exposure contrast worked."""
    check("".join(t["arm"] for t in trials) == ORDER, "sequence")
    controls = [t for t in trials if t["arm"] == "A"]
    entry_clean = all(t["admission"] < 40 for t in controls)
    view_clean = all(t["view_peak"] is not None and t["view_peak"] < 40 for t in controls)
    admission = entry_clean and all(t["old_gate_hit"] and t["pulse"]["hit"]
                                    for t in trials if t["arm"] == "B")
    request = entry_clean and view_clean and all(t["admission"] < 40 and t["pulse"]["hit"]
                                                for t in trials if t["arm"] == "C")
    return {"entry_contrast": admission, "request_contrast": request}


def idle_stats(rows, meter):
    # Supplementary post-run analysis. Only use intervals inside this window.
    start, end = rows[0]["sensor_start"], rows[-1]["sensor_end"]
    check(0 <= start - meter[0][0] <= 1 and -.02 <= meter[-1][0] - end <= 1, "idle_coverage")
    list(intervals(meter))
    points = [(t, idle, total) for t, idle, total in meter if start <= t <= end]
    times = [r[0] for r in points]
    rolling = []
    for a, idle, ticks in points:
        j = bisect_left(times, a + 1)
        if j < len(points):
            _, other, total = points[j]
            rolling.append(100 * (1 - (other-idle)/(total-ticks)))
    result = idle_summary(rows, points)
    result.update(rolling_count=len(rolling), rolling_peak=max(rolling),
                  first_crossing=next((r["seq"] for r in rows if r["cpu_load_pct"] >= 40), None))
    return result


def lock_duration(gate, elapsed):
    locked = (datetime.fromisoformat(gate[1]["time"]) -
              datetime.fromisoformat(gate[0]["started"])).total_seconds()
    check(0 < locked < 600 and 0 < elapsed <= locked + .05, "release_time")
    return locked


def verify_frames(folder, i, frames, anchors, profile):
    check(len(frames) == 2, "repetitions")
    for seq, frame in enumerate(frames, 1):
        check(type(frame["generation"]) is int and frame["generation"] == 2*i + seq
              and signature(frame["cache"]) == signature([seq == 2, True, True]), "generation")
        check((folder / f"{seq}.icc").read_bytes() == profile, "profile")
        for name, pin in zip(("view", "proof", "file"), frame["pins"], strict=True):
            file = folder / f"{seq}-{name}.bin"
            check(digest(file) == pin, "pixel_receipt")
            arr = np.fromfile(file, "u1" if name == "proof" else "<u2").reshape(SIZE[1], SIZE[0], 3)
            check(np.ptp(arr) > 0 and np.array_equal(anchors.setdefault(name, arr), arr), "pixel_" + name)
    check(compare(anchors["proof"], anchors["file"])["changed"] == 0, "proof")


def review(lab):
    out = lab / "batch"
    m, end = load(out / "manifest.json"), load(out / "end.json")
    check(m["files"] == load(lab / "baseline.json") and m["product"] == PRODUCT
          and m["order"] == ORDER and end["manifest"] == signature(m) and end["clear"] is True,
          "batch")
    path = lab / "resources/io/sRGB.icc"
    check(digest(path) == m["files"]["assets/io/sRGB.icc"], "reference_profile")
    previous = m["start"] + 3
    anchors, summary, all_rows = {}, {"idle": [], "trials": []}, []
    for tag in ("idle1", "idle2"):
        rows = readings(out / (tag + ".jsonl"))
        previous = trace(rows, tag, m["capacity"], previous, True)
        meter = load(out / (tag + ".json"))
        summary["idle"].append(idle_stats(rows, meter))
        all_rows.extend(rows)
    for i in range(len(ORDER)):
        folder = out / str(i)
        rows = readings(folder / "samples.jsonl")
        previous = trace(rows, str(i), m["capacity"], previous)
        all_rows.extend(rows)
        r = load(folder / "result.json")
        info = arm_data(i, r, load(folder / "admission.json"), rows, m)
        summary["trials"].append(info)
        if not i:
            first = r
        check(all(first[k] == r[k] for k in ("params", "math", "device")), "settings")
        verify_frames(folder, i, r["frames"], anchors, path.read_bytes())
    check(previous < end["end"] < m["start"] + 600, "elapsed")
    gate = readings(lab / "measure.log")
    check(len(gate) == 2 and gate[0]["event"] == "acquired" and gate[0]["kind"] == "measure"
          and gate[-1]["event"] == "released" and gate[-1]["exit"] == 0
          and gate[0]["run"] == gate[-1]["run"] == m["run"], "gate")
    locked = lock_duration(gate, end["end"] - m["start"])
    summary.update(coverage(summary["trials"]))
    summary.update(locked=locked, points=len(all_rows), peak_temp=max(r["temp_c"] for r in all_rows),
                   peak_vram=max(r["vram_used_mib"] for r in all_rows),
                   max_gap=max(r["gap_s"] for r in all_rows),
                   view_file=compare(anchors["view"], anchors["file"]))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    try:
        report = review(parser.parse_args().lab)
        print(json.dumps(report, indent=2))
        if not (report["entry_contrast"] and report["request_contrast"]):
            sys.exit(3)
    except Exception as exc:
        print("rejected", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
