"""Offline review of the synthetic R-05 background intervention, never a resume token."""
from datetime import datetime
import json
from pathlib import Path
import sys

from cell import check, digest
from cpu_review import verify_frames
from cross_cell import PRODUCT, load, readings, signature
from cross_review import verify_lock, window
from recovery_study import margin
from replay import number, samples
from vram_trace import drain, telemetry, verify_accounts

ORDER = ["baseline", "background", "restore"]
HOLD, TOL = 160, 16


def describe(m, i):
    return dict(tag=m["batch"] + "_" + str(i), manifest=signature(m), index=i)


def owners(rows, m):
    result = []
    for row in rows:
        a = row["accounts"]
        value = number(row["owner_mib"])
        check(0 < value <= row["vram_total_mib"] and row["owner_binding"] ==
              signature([m["owner"], m["luid"], a["pdh"], value]), "guard_identity")
        result.append(value)
    return result


def arm(lab, m, i, previous, total, state):
    folder = lab / "batch" / str(i)
    rows = readings(folder / "samples.jsonl")
    last, _ = samples(rows, previous, total, observe_cpu=True)
    desc = describe(m, i)
    r = load(folder / "result.json")
    worker, target = (load(folder / (k + ".json")) for k in ("worker", "target"))
    scans = load(folder / "scans.json")
    exit_time = next(row["ts_mono_s"] for row in rows if row["exit_code"] is not None)
    check(rows[0]["ts_mono_s"] - rows[0]["gap_s"] >= previous + 3
          and all(row["tag"] == desc["tag"] for row in rows)
          and rows[4]["ts_mono_s"] <= number(r["started"]) < number(r["ended"])
          <= exit_time < rows[4]["ts_mono_s"] + 119
          and r["ended"] - r["started"] < 88, "timing")
    check(r["index"] == i and r["manifest"] == signature(m) and r["arm"] == ORDER[i]
          and r["work"] == [] and r["device"] == m["device"].split(",")[0]
          and all(r[k] and state.setdefault(k, r[k]) == r[k] for k in ("math", "params")),
          "host")
    verify_accounts(rows, scans, desc, m["luid"], worker, target,
                    dict(r, seconds=r["ended"] - r["started"]))
    for p in (worker, target):
        key = p["pid"], p["birth"]
        check(p["pid"] != m["owner"]["pid"] and key not in state.setdefault("seen", set()),
              "cold")
        state["seen"].add(key)
    profile = lab / "resources/io/sRGB.icc"
    check(digest(profile) == m["files"]["assets/io/sRGB.icc"], "profile")
    verify_frames(folder, i, r["frames"], state.setdefault("anchors", {}), profile.read_bytes())
    local = owners(rows, m)
    summary = drain(rows, scans)
    summary.update(entry=[x["vram_used_mib"] for x in rows[:5]],
                   slack=margin(total, summary["idle"]), peak=max(x["vram_used_mib"] for x in rows),
                   owner=[min(local), max(local)], points=len(rows))
    return last, summary


def exposure(a, held):
    reference = a["owner"][0]
    check(max(a["owner"]) - reference <= TOL and
          all(abs(x-reference-HOLD) <= TOL and x-reference > 128 for x in held), "intervention")
    return reference


def intervention(arms, bridge, local):
    """Called only after trace and lifetime checks. Keep exposure and card response distinct."""
    a, b, c = arms
    held = b["owner"] + local
    reference = exposure(a, held)
    check(len(local) == len(bridge) and len(b["entry"]) == len(c["entry"]) == 5
          and all(abs(x-reference) <= TOL for x in c["owner"]), "intervention")
    limit = a["idle"] + 128
    head = bridge[0]["accounts"]["end"]
    k = next(i for i, x in enumerate(bridge) if x["accounts"]["start"] >= head + 5)
    values = [x["vram_used_mib"] for x in bridge]
    prefix = min(values[:k+1]) > limit
    entry = min(b["entry"]) > limit
    return dict(limit=limit, above=sum(x > limit for x in values), samples=len(values),
                first_5s=[k+1, min(values[:k+1]), max(values[:k+1])],
                bridge_range=[min(values), max(values)], b_all_above=entry,
                hit=prefix and entry, owner_delta=[min(held)-reference, max(held)-reference],
                card_restored=max(c["entry"]) <= limit)


def review(lab):
    out = lab / "batch"
    m, done = load(out / "manifest.json"), load(out / "complete.json")
    check(m["product"] == PRODUCT and m["order"] == ORDER and m["amount"] == HOLD
          and m["files"] == load(lab / "baseline.json")
          and done["manifest"] == signature(m) and done["clear"] is True
          and all(type(x) is int and x > 0 for x in
                  (m["luid"], m["owner"]["pid"], m["owner"]["birth"])), "manifest")
    events = readings(lab / "measure.log")
    verify_lock(events, m, done["end"])
    duration = (datetime.fromisoformat(events[1]["time"]) -
                datetime.fromisoformat(events[0]["started"])).total_seconds()
    check(duration <= 360 and done["end"] - m["start"] < 330, "time_limit")
    previous, total = m["start"], None
    state, arms = {}, []
    for i, name in enumerate(("idle1", "idle2", "held")):
        if i:
            stamp = number(done["primed" if i == 1 else "held"])
            check(previous < stamp, "alloc_order")
            previous = stamp + 2
        path = out / ("idle1.jsonl" if not i else name + "/samples.jsonl")
        rows = readings(path)
        previous, total = window(rows, previous, total, m["batch"]+"_"+name, observe_cpu=True)
        if not i:
            continue
        telemetry(rows)
        local = owners(rows, m)
        if i == 2:
            bridge = rows
        previous, stats = arm(lab, m, i-1, previous, total, state)
        arms.append(stats)
    check(previous < number(done["releasing"]) < number(done["freed"]), "release_order")
    last, stats = arm(lab, m, 2, done["freed"], total, state)
    arms.append(stats)
    check(last < done["end"], "end")
    return dict(arms=arms, contrast=intervention(arms, bridge, local), duration=duration,
                capacity=total)


if __name__ == "__main__":
    print(json.dumps(review(Path(sys.argv[1])), allow_nan=False))
