"""Recheck one local batch including private RGB anchors. No device or RAW access."""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys

import numpy as np

from cell import SIZE, Stop, check, compare, digest
from cross_cell import (PLAN, PRODUCT, QUIET, TRACKED, check_reference, describe, frame_path, load,
                        probe_rows, readings, signature, verify_probe)
from replay import number, samples, timed_out_series
from vram_trace import (alive, recovery_points, tail_agreement, telemetry, verify_accounts,
                        verify_lifetimes)

QUALITY = "quality_only_cpu_observed_v1"


def aligned(item, desc):
    return all(type(item[k]) is type(v) and item[k] == v for k, v in desc.items())


def preflight(out, manifest):
    expected = load(out.parent / "preflight.json")
    check(all(manifest[key] == expected[key] for key in ("files", "device", "luid")), "preflight")


def startup_breach(idle, entry=None):
    """Additional X4 screen only. All points from both windows and the actual first admission."""
    check(idle and (entry is None or len(entry) == 5), "startup_count")
    values = [number(r["vram_used_mib"]) for r in idle + (entry or [])]
    return max(values) - min(values) > 128


def window(rows, previous, capacity, tag, *, observe_cpu=False, entry=False):
    for index, r in enumerate(rows):
        now = number(r["ts_mono_s"])
        if not index:
            start = now - r["gap_s"]
            check(previous < start, "order")
            previous = start
        total = number(r["vram_total_mib"])
        capacity = capacity or total
        check(r["tag"] == tag and type(r["seq"]) is int and r["seq"] == index + 1
              and r["stage"] == "idle"
              and 0 < now - previous <= 1 and abs(now - previous - r["gap_s"]) < 1e-6
              and abs(now - start - r["elapsed_s"]) < 1e-6, "idle_sequence")
        if (not observe_cpu and r["breach_flags"] == ["cpu_load_breach"] and index == len(rows) - 1
                and r["complete"] is False and r["idle_cpu_limit_pct"] == 40
                and 40 <= number(r["cpu_load_pct"]) <= 100):
            # Identify the terminating point, without echoing the private batch tag.
            n = 1 if tag.endswith("_idle1") else 2
            raise Stop(f"idle_{n}_sample_{index + 1}_cpu_load_breach")
        check(r["breach_flags"] == [] and r["complete"] is (not entry and index == len(rows) - 1),
              "idle_sequence")
        check(r["campaign_kind"] == "quality_only" and r["timing_claims_allowed"] is False
              and r["idle_cpu_limit_pct"] == (None if observe_cpu else 40)
              and r["idle_load_limit_pct"] == 40 and r["temp_limit_c"] == 85
              and r["limit_pct"] == 78 and r["admitted"] is False
              and r["ceiling_mib"] is None and r["exit_code"] is None, "idle_policy")
        cpu = number(r["cpu_load_pct"])
        check(r["on_ac"] is True and 0 <= number(r["temp_c"]) < 85 and r["budget_mib"] == 3100
              and min(number(r["physical_mib"]), number(r["commit_mib"])) > 16384
              and 0 <= cpu <= 100 and (observe_cpu or cpu < 40)
              and 0 <= number(r["gpu_load_pct"]) < 40
              and total == capacity and number(r["vram_used_mib"]) > 0
              and r["vram_used_mib"] + 3100 + math.ceil(total * .05) < math.floor(total * .78),
              "idle_budget")
        previous = now
    if entry:
        check(len(rows) == 5, "startup_count")
    else:
        check(rows and rows[-1]["ts_mono_s"] - rows[0]["ts_mono_s"] >= 30, "idle_duration")
    return previous, capacity


def verify_process(out, manifest, i, frozen, pids):
    d = describe(manifest, i)
    folder = out / d["tag"]
    result = load(folder / "result.json")
    pid = result["pid"]
    lifetime = pid, number(result["started"])
    check(type(pid) is int and pid > 0 and lifetime not in pids and lifetime[1] > 0
          and result["closed"] is True and 0 < number(result["seconds"]) < 88
          and result["device"] == manifest["device"].split(",")[0] and result["math"]
          and frozen.setdefault("math", result["math"]) == result["math"]
          and aligned(result, d), "process")
    pids.add(lifetime)
    for seq, (frame, p) in enumerate(zip(result["frames"], probe_rows(folder, i, 2), strict=True), 1):
        check(signature(frame) == signature(load(folder / f"{seq}.json"))
              and aligned(frame, dict(**d, pid=pid, seq=seq, generation=2 * i + seq))
              and signature(frame["probe"]) == signature(p), "frame")
        check(frozen.setdefault("recipe", frame["recipe"]) == frame["recipe"], "cold_recipe")
        cached = frame["cached"]
        check(type(cached) is bool and (not cached or seq == 2), "cold_cache")
        verify_probe(p, d, seq, cached, frozen)
        file = frame_path(out, manifest, i, seq)
        check(file.stat().st_size == SIZE[0] * SIZE[1] * 6
              and digest(file) == frame["pixels"], "pixel_identity")
        rgb = np.fromfile(file, "<u2").reshape(SIZE[1], SIZE[0], 3)
        check(np.ptp(rgb) > 0, "constant")
        check_reference(out, manifest, i, seq, rgb, frozen)
    if i >= 2:
        path = out / "linear.bin"
        pin = digest(path)
        check(path.stat().st_size == SIZE[0] * SIZE[1] * 12
              and frozen.setdefault("linear", pin) == pin, "linear_reference")
        if i == 2:
            check(np.isfinite(np.fromfile(path, "<f4")).all(), "nonfinite")
    return result


def pair(out, manifest, i):
    def read(index):
        return np.fromfile(frame_path(out, manifest, index, 1), "<u2").reshape(SIZE[1], SIZE[0], 3)
    return compare(read(i - 1), read(i))


def reject_drain(rows, desc):
    """Explain a timed-out drain only after samples() rejected its terminal marker."""
    last = rows[-1]
    check(last["stage"] == "drain" and last["complete"] is False
          and last["seq"] == len(rows) and "vram_used_mib" not in last
          and all(r["tag"] == desc["tag"] for r in rows), "drain_marker")
    exits = [i for i, r in enumerate(rows[:-1]) if r["exit_code"] is not None]
    check(len(exits) == 2 and exits[1] == exits[0] + 1, "drain_exit")
    fresh = rows[exits[1] + 1:-1]
    base = max(r["vram_used_mib"] for r in rows[:5])
    limit = base + 128
    start = rows[exits[0]]["ts_mono_s"]
    elapsed = number(last["ts_mono_s"]) - start
    check(fresh and elapsed >= 5 and 0 < number(last["gap_s"]) <= 1
          and abs(last["ts_mono_s"] - fresh[-1]["ts_mono_s"] - last["gap_s"]) < 1e-6,
          "drain_clock")
    minimum = min(r["vram_used_mib"] for r in fresh)
    # A single low sample cannot certify recovery. Avoid attributing other stops to VRAM.
    check(minimum > limit, "drain_unconfirmed")
    raise Stop(f"process_{desc['index'] + 1}_drain_timeout idle_peak_mib={base:g} "
               f"limit_mib={limit:g} fresh={len(fresh)} min_excess_mib={minimum-limit:g} "
               f"last_s={fresh[-1]['ts_mono_s'] - start:.6f} stop_s={elapsed:.6f}")


def monitor(folder, previous, capacity, desc, *, observe_cpu=False, luid=None):
    rows = readings(folder / "samples.jsonl")
    try:
        now, total = samples(rows, previous, capacity, observe_cpu=observe_cpu)
    except ValueError as exc:
        if (observe_cpu and str(exc) == "monitor_stop"
                and rows[-1]["breach_flags"] == ["residual", "drain_time"]
                and all(r["breach_flags"] == [] for r in rows[:-1])):
            reject_drain(rows, desc)
        raise
    if observe_cpu:
        check(all(r["vram_used_mib"] <= rows[-1]["ceiling_mib"] for r in rows[-4:])
              and rows[-4]["exit_code"] is None, "drain_confirmation")
    exit_point = next(r for r in rows if r["exit_code"] is not None)
    host = load(folder / "result.json")
    if luid is not None:
        verify_accounts(rows, load(folder / "scans.json"), desc, luid,
                        load(folder / "worker.json"), load(folder / "target.json"), host)
    else:
        check(all("binding" not in r and "accounts" not in r for r in rows), "admission")
    check(rows[4]["ts_mono_s"] <= number(host["started"])
          and host["started"] + number(host["seconds"]) <= exit_point["ts_mono_s"], "host_window")
    check(rows[0]["ts_mono_s"] - rows[0]["gap_s"] - previous >= 3
          and all(r["tag"] == desc["tag"] for r in rows)
          and exit_point["ts_mono_s"] - rows[4]["ts_mono_s"] < 119
          and now - exit_point["ts_mono_s"] < 5, "budget")
    return now, total


def verify_lock(events, manifest, end, *, expected_exit=0):
    check(len(events) == 2, "lock_count")
    first, last = events
    check(first["event"] == "acquired" and first["kind"] == "measure"
          and first["run"] == last["run"] == manifest["run"]
          and first["started"] == manifest["acquired_utc"]
          and type(first["pid"]) is int and first["pid"] == manifest["gate_pid"]
          and last["event"] == "released" and type(last["exit"]) is int
          and last["exit"] == expected_exit,
          "lock_identity")
    held = (datetime.fromisoformat(last["time"]) -
            datetime.fromisoformat(first["started"])).total_seconds()
    check(0 < end - manifest["start"] <= held + .05 and 0 < held <= 1800, "lock_duration")


def reject_late(out, manifest, i, rows, previous, capacity, frozen, pids):
    """A real GPU reading arrived too late. Never promote it to a successful drain."""
    d = describe(manifest, i)
    folder = out / d["tag"]
    peak, exited = timed_out_series(rows, previous, capacity)
    check(not (out / "complete.json").exists() and
          all(not (out / describe(manifest, j)["tag"]).exists() for j in range(i+1, len(PLAN))),
          "after_stop")
    verify_lock(readings(out.parent / "measure.log"), manifest, rows[-1]["ts_mono_s"],
                expected_exit=2)
    host = verify_process(out, manifest, i, frozen, pids)
    scans = load(folder / "scans.json")
    first, fresh, _ = recovery_points(rows, scans)
    check(all(r["tag"] == d["tag"] for r in rows)
          and rows[0]["ts_mono_s"] - rows[0]["gap_s"] >= previous + 3
          and rows[4]["ts_mono_s"] <= host["started"]
          and host["started"] + host["seconds"] <= first == rows[exited]["ts_mono_s"]
          and first - rows[4]["ts_mono_s"] < 119, "timeout_window")
    verify_lifetimes(rows, d, manifest["luid"], load(folder / "worker.json"),
                     load(folder / "target.json"), host)
    limit = peak + 128
    timely = fresh[:-1]
    late = fresh[-1]
    check(all(clear for _, clear in scans)
          and all(not r["accounts"][k]["after"] for k in ("target", "worker") for r in fresh)
          and timely[-1]["ts_mono_s"] - first < 5 <= late["accounts"]["start"] - first
          and all(r["vram_used_mib"] > limit for r in timely)
          and late["vram_used_mib"] <= limit, "late_return_unconfirmed")
    host_peak = max(r["accounts"]["target"]["dedicated"] for r in rows
                    if alive(r, "target") and r["accounts"]["target"]["dedicated"] is not None)
    tail = sum(r["accounts"]["target"]["dedicated"] is not None for r in fresh)
    excess = min(r["vram_used_mib"] for r in timely) - limit
    slots, matches, drops = tail_agreement(rows)
    raise Stop(f"process_{i+1}_drain_late limit_mib={limit:g} in_time={len(timely)} "
               f"min_excess_mib={excess:g} late_mib={late['vram_used_mib']:g} "
               f"late_s={late['ts_mono_s']-first:.6f} host_peak_mib={host_peak:.3f} "
               f"tail_instances={tail} adapter_drops_mib={drops[0]:.6f},{drops[1]:.6f} "
               f"matching_slots={matches}/{slots}")


def reject_startup(out, manifest, idle, previous, capacity, rows=None):
    """Verify a stopped prefix. A marker at the admission ceiling is not a sixth sample."""
    d = describe(manifest, 0)
    folder = out / d["tag"]
    entry = rows is not None
    check(not (out / "complete.json").exists() and not (out / "linear.bin").exists()
          and all(not (out / describe(manifest, i)["tag"]).exists()
                  for i in range(int(entry), len(PLAN))), "after_stop")
    points = idle.copy()
    if entry:
        check({p.name for p in folder.iterdir()} ==
              {"samples.jsonl", "scans.json", "expected.json", "stage", "worker.log"}
              and (folder / "worker.log").stat().st_size == 0
              and (folder / "stage").read_text(encoding="ascii") == "startup"
              and load(folder / "expected.json") == {}, "startup_worker")
        marker = rows[-1]
        first = rows[:5]
        last, _ = window(first, previous, capacity, d["tag"], observe_cpu=True, entry=True)
        telemetry(first)
        scans = load(folder / "scans.json")
        check(len(scans) == 1 and scans[0][1] is True and previous + 3 <= number(scans[0][0])
              <= first[0]["ts_mono_s"] - first[0]["gap_s"], "startup_job")
        check(all(r["binding"] == signature([d, manifest["luid"], None, None])
                  and not any(r["accounts"][key]["known"] for key in ("target", "worker"))
                  for r in first), "startup_binding")
        previous = number(marker["ts_mono_s"])
        check(len(rows) == 6 and marker["seq"] == 6 and marker["tag"] == d["tag"]
              and marker["stage"] == "idle" and marker["breach_flags"] == ["startup_span"]
              and marker["complete"] is False and "vram_used_mib" not in marker
              and 0 < previous - last <= 1 and abs(previous - last - marker["gap_s"]) < 1e-6,
              "startup_marker")
        points.extend(first)
    verify_lock(readings(out.parent / "measure.log"), manifest, previous, expected_exit=2)
    values = [r["vram_used_mib"] for r in points]
    phase = "entry" if entry else "idle"
    raise Stop(f"{phase}_span points={len(values)} min_mib={min(values):g} "
               f"max_mib={max(values):g} span_mib={max(values)-min(values):g}")


def review(out):
    manifest = load(out / "manifest.json")
    check(manifest["product"] == PRODUCT, "product")
    # The original campaign had no policy key. Never infer policy from CPU values.
    observe_cpu = "admission" in manifest
    check(not observe_cpu or manifest["admission"] in (QUALITY, TRACKED, QUIET), "admission")
    quiet = manifest.get("admission") == QUIET
    tracked = quiet or manifest.get("admission") == TRACKED
    if quiet:
        preflight(out, manifest)
    luid = manifest.get("luid")
    check((tracked and type(luid) is int and luid > 0) or
          (not tracked and "luid" not in manifest), "device_binding")
    start = previous = manifest["start"]
    capacity = None
    idle = []
    for n in (1, 2):
        tag = f"{manifest['batch']}_idle{n}"
        rows = readings(out / (tag + ".jsonl"))
        previous, capacity = window(rows, previous, capacity, tag, observe_cpu=observe_cpu)
        idle.extend(rows)
    if quiet and startup_breach(idle):
        reject_startup(out, manifest, idle, previous, capacity)
    frozen, pids, pairs = {}, set(), []
    for i in range(len(PLAN)):
        d = describe(manifest, i)
        folder = out / d["tag"]
        check(load(folder / "expected.json") == frozen, "prior")
        if tracked:
            rows = readings(folder / "samples.jsonl")
            if quiet and i == 0 and startup_breach(idle, rows[:5]):
                reject_startup(out, manifest, idle, previous, capacity, rows)
            if rows[-1]["breach_flags"] == ["drain_time"]:
                reject_late(out, manifest, i, rows, previous, capacity, frozen, pids)
        previous, capacity = monitor(folder, previous, capacity, d, observe_cpu=observe_cpu, luid=luid)
        verify_process(out, manifest, i, frozen, pids)
        if i % 2:
            pairs.append(pair(out, manifest, i))
            if i == 1 and pairs[0]["changed"] == 0:
                check(not (out / "linear.bin").exists()
                      and all(not (out / describe(manifest, n)["tag"]).exists() for n in range(2, 12)),
                      "extra_process")
                break
    final = load(out / "complete.json")
    check(previous < final["end"] < start + 1800 and final["manifest"] == signature(manifest)
          and final["pairs"] == pairs and final["processes"] == 2 * len(pairs), "final")
    if observe_cpu:
        verify_lock(readings(out.parent / "measure.log"), manifest, final["end"])
    return pairs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    try:
        print(json.dumps(review(parser.parse_args().batch)))
    except Exception as exc:
        print("rejected", str(exc) if isinstance(exc, Stop) else type(exc).__name__)
        sys.exit(2)
