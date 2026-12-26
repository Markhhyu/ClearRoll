#!/usr/bin/env python3
"""Static synthetic tests and counterexamples for verify25.py (05..11)."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import unittest

import verify25

_HERE = verify25._HERE
_spec = importlib.util.spec_from_file_location(
    "_iir24_tests_for_verify25", str(_HERE / "iir24" / "test_iir24.py"))
if _spec is None or _spec.loader is None:
    raise RuntimeError("cannot load iir24/test_iir24.py")
_ti = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ti)
iir24 = _ti.iir24

W, H = 37, 341
TILE_X, TILE_Y = 12, 85
N_WORDS = 3 * W * H


def _locked_record(free=4500, spread=0, final=None, low=None,
                   disk=7 * (1 << 30), smi_ns=12_100_000_000,
                   nvml_ns=12_200_000_000):
    if final is None:
        final = {"smi": free, "nvml": free, "smiNs": smi_ns,
                 "nvmlNs": nvml_ns}
    if low is None:
        low = min(free, min(final["smi"], final["nvml"]))
    regular = []
    for index, stamp in enumerate((1000.0, 6000.0, 11000.0, 12000.0)):
        level = free + (spread if index == 1 else 0)
        regular.append([stamp, level, 5, 50, True, True, True, 10.0])
    interim = []
    for index in range(40):
        pair = 1 + index // 20
        seq = 1 + index % 20
        base = 1000 if pair == 1 else 6000
        stamp_ms = base + 250 * seq
        interim.append([pair, seq, stamp_ms * 10 ** 6, free, None])
    sensors = [[index + 1, 2000 + index, 50000 + index, disk]
               for index in range(4)]
    return {
        "regular": regular,
        "interim": interim,
        "sensors": sensors,
        "final_instantaneous": final,
        "pre": low,
        "low": low,
        "complete": True,
    }


def _proof(mode, index=0, arm="18", tile_x=TILE_X, tile_y=TILE_Y,
           chunk_rows=None):
    width, height = verify25.TIERS[index]
    n = 3 * width * height
    changed = verify25.expected_difference(index, arm, mode)
    if changed is None:
        changed = 0 if mode == "exact" else 1000
    x_seams = (width - 1) // tile_x
    y_seams = (height - 1) // tile_y
    x_tail = width - x_seams * tile_x
    y_tail = height - y_seams * tile_y
    x_tail_words = x_tail * (n // width)
    y_tail_words = y_tail * (n // height)

    def tail_value(words, target):
        if mode == "exact":
            return 0
        lower = max(0, words + changed - n)
        upper = min(changed, words)
        return min(lower, upper)

    def sides(count, axis):
        if mode == "exact":
            return [{"seam": step * (i + 1), "before": 0, "after": 0}
                    for i in range(count) for step in (
                        [tile_x] if axis == "x" else [tile_y])]
        target = mode == "reset-" + axis
        step = tile_x if axis == "x" else tile_y
        return [{"seam": step * (i + 1),
                 "before": 1 if target else 0,
                 "after": 1 if target else 0}
                for i in range(count)]

    xs = sides(x_seams, "x")
    ys = sides(y_seams, "y")
    if mode == "exact":
        x_min = y_min = 0
    else:
        x_min = min(s["before"] + s["after"] for s in xs)
        y_min = min(s["before"] + s["after"] for s in ys)
    bounds = []
    if chunk_rows is not None:
        for boundary in range(chunk_rows, height, chunk_rows):
            if mode == "exact":
                bounds.append({"boundary": boundary, "before": 0,
                               "after": 0})
            else:
                bounds.append({"boundary": boundary, "before": 1,
                               "after": 0})
    return {
        "words": n,
        "different": changed,
        "x": {"seams": x_seams, "tail": x_tail, "tailWords": x_tail_words,
              "tailChanged": tail_value(x_tail_words, mode == "reset-x"),
              "minChangedSides": x_min},
        "y": {"seams": y_seams, "tail": y_tail, "tailWords": y_tail_words,
              "tailChanged": tail_value(y_tail_words, mode == "reset-y"),
              "minChangedSides": y_min},
        "x_sides": xs,
        "y_sides": ys,
        "chunk_bounds": bounds,
    }


def _baseline_stats(arm, mode, width=W, height=H):
    expected = verify25.baseline_expect(arm, width, height)
    req = expected["req"]
    allocs = []
    total = 0
    local = 0
    for index, value in enumerate(req):
        total += value
        local += value
        allocs.append({
            "purpose": "p%d" % index,
            "requested_bytes": value,
            "allocation_bytes": value,
            "memory_type_index": 0,
            "heap_index": 0,
            "device_local": True,
            "active_bytes_after": total,
            "peak_bytes_after": total,
            "active_local_after": local,
            "peak_local_after": local,
        })
    if arm == "18":
        submit_wait = 1.0
        pure_wait = 0.4
        map_ms = unmap_ms = 0.1
        pack_ms = unpack_ms = 0.3
        host_components = 0.8
        total_cost = 1.8
        stream_wall = 1.8
        map_calls = 2
        unmap_calls = 2
        pack_calls = 1
        unpack_calls = 1
    else:
        submit_wait = 1.0
        pure_wait = 0.4
        map_ms = unmap_ms = 0.1
        pack_ms = unpack_ms = 0.3
        host_components = 0.8
        total_cost = 1.8
        stream_wall = 2.5
        map_calls = 1
        unmap_calls = 1
        pack_calls = expected["host_unpack_calls"]
        unpack_calls = expected["host_unpack_calls"]
    breakdown = {
        "version": arm,
        "submissions": expected["submissions"],
        "fence_waits": expected["fence_waits"],
        "submit_to_wait_ms": submit_wait,
        "pure_wait_ms": pure_wait,
        "host_map_ms": map_ms,
        "host_unmap_ms": unmap_ms,
        "host_pack_ms": pack_ms,
        "host_unpack_ms": unpack_ms,
        "host_map_calls": map_calls,
        "host_unmap_calls": unmap_calls,
        "host_pack_calls": pack_calls,
        "host_pack_bytes": expected["upload_bytes"],
        "host_unpack_calls": expected["host_unpack_calls"],
        "host_unpack_bytes": expected["host_unpack_bytes"],
        "host_components_ms": host_components,
        "write_transfer_bytes": expected["upload_bytes"],
        "read_transfer_bytes": expected["readback_bytes"],
        "total_transfer_bytes": expected["total_transfer_bytes"],
        "total_cost_ms": total_cost,
        "stream_wall_ms": stream_wall,
        "stream_wall_available": arm == "20",
        "device_peak_bytes": total,
        "device_local_peak_bytes": local,
        "external_full_frame_bytes": expected[
            "external_full_frame_bytes"] or 0,
        "external_full_frame_measured": arm == "20",
        "total_device_plus_external_peak_bytes": (
            total + (expected["external_full_frame_bytes"] or 0)),
        "budget_bytes": expected["cap_bytes"],
    }
    stats = {
        "result": "ok",
        "mode": mode,
        "width": width,
        "height": height,
        "strip_rows": 85,
        "flags": 15,
        "active_mask": 7,
        "fused_fma": True,
        "output_count": 3 * width * height,
        "output_bytes": 12 * width * height,
        "tile_x": expected["tile_x"],
        "tile_y": expected["tile_y"],
        "x_tiles": expected["x_tiles"],
        "y_tiles": expected["y_tiles"],
        "x_tail": expected["x_tail"],
        "y_tail": expected["y_tail"],
        "x_seams": expected["x_seams"],
        "y_seams": expected["y_seams"],
        "upload_bytes": expected["upload_bytes"],
        "readback_bytes": expected["readback_bytes"],
        "total_transfer_bytes": expected["total_transfer_bytes"],
        "commands": expected["commands"],
        "barriers": expected["barriers"],
        "submissions": expected["submissions"],
        "device_memory_peak_bytes": total,
        "device_local_peak_bytes": local,
        "allocation_count": len(allocs),
        "allocs": allocs,
        "dir21_breakdown": breakdown,
        "timing": {"elapsed_ms": submit_wait},
    }
    if arm == "20":
        stats.update({
            "fence_waits": expected["fence_waits"],
            "copies": expected["copies"],
            "map_calls": map_calls,
            "unmap_calls": unmap_calls,
            "host_pack_calls": pack_calls,
            "host_pack_bytes": expected["upload_bytes"],
            "host_unpack_calls": expected["host_unpack_calls"],
            "host_unpack_bytes": expected["host_unpack_bytes"],
            "external_full_frame_bytes": expected[
                "external_full_frame_bytes"],
            "total_device_plus_external_peak_bytes": (
                total + expected["external_full_frame_bytes"]),
            "budget_bytes": verify25.BUDGET_BYTES,
        })
        stats["timing"].update({
            "fence_wait_ms_total": pure_wait,
            "stream_wall_ms": stream_wall,
            "map_ms_total": map_ms,
            "unmap_ms_total": unmap_ms,
            "host_pack_ms_total": pack_ms,
            "host_unpack_ms_total": unpack_ms,
        })
    return stats


def _binding(arm, mode, width=W, height=H, tile_x=TILE_X,
             tile_y=TILE_Y, chunk_rows=None):
    family = verify25.REFERENCE_FAMILY[arm]
    reference_file = "%d/%s/%s.bin" % (width, family, mode)
    expected_file = "%d/expected.bin" % width
    expected_sha = hashlib.sha256(
        ("expected-%d-%d" % (width, height)).encode()).hexdigest()
    if mode == "exact":
        reference_sha = expected_sha
    else:
        reference_sha = hashlib.sha256(
            ("reference-%s-%d-%d-%s" % (
                family, width, height, mode)).encode()).hexdigest()
    return {
        "arm": arm, "mode": mode, "width": width, "height": height,
        "family": family,
        "reference_file": reference_file,
        "reference_sha256": reference_sha,
        "expected_file": expected_file,
        "expected_sha256": expected_sha,
        "words": 3 * width * height,
        "tile_x": tile_x, "tile_y": tile_y, "chunk_rows": chunk_rows,
        "lock_manifest": {
            reference_file: reference_sha,
            expected_file: expected_sha,
        },
    }


def _entry(arm, mode, phase, order, direction, repeat_count,
           process_ms=7650.0, wall_ms=100.0, first=120.0, gap=90.0,
           tail=80.0, index=0, width=W, height=H):
    launch_checks = _locked_record()
    elapsed = process_ms / 1000.0
    wait_return_ms = process_ms - 0.5
    samples = 60
    last_time_ms = wait_return_ms - tail
    sample_times_ms = [
        first + (last_time_ms - first) * i / (samples - 1)
        for i in range(samples)]
    gap = max(b - a for a, b in zip(sample_times_ms, sample_times_ms[1:]))
    sample = {
        "preflightFree": 4500,
        "free": 3500,
        "samples": samples,
        "peak": 100.0,
        "gapMs": gap,
        "elapsedSec": elapsed,
        "extCpuBusyPct": 5.0,
        "shared": 20.0,
        "working": 100.0,
        "acPower": True,
        "adapters": 1,
    }
    guard = {
        "ready_after_ms": 6000.0,
        "drained_after_ms": 1450.0,
        "total_ms": 7450.0,
        "measured_in_host": False,
        "owner": "coordinator_external_measurement",
    }
    warnings = {"first": first > 250, "gap": gap > 250,
                "tail": tail > 250,
                "count": int(first > 250) + int(gap > 250) +
                int(tail > 250)}
    g_start_ms = process_ms - 1450.0 - 1.0 - wall_ms
    start_to_wait_ms = g_start_ms + wall_ms
    sampler_stop_ms = process_ms - 0.95
    handoff_verify_ms = process_ms - 0.92
    x_send_ms = process_ms - 0.9
    proc_wait_return_ms = wait_return_ms
    summary_clock_ms = process_ms - 0.2
    window_cutoff_ms = [g_start_ms, sampler_stop_ms]
    windows = []
    for cutoff in window_cutoff_ms:
        win = [t for t in sample_times_ms
               if cutoff - 1000 <= t <= cutoff]
        windows.append([len(win), win[-1] - win[0]])
    row = {
        "first": first,
        "first_late": first > 250,
        "gapMs": gap,
        "gap_late": gap > 250,
        "tailMs": tail,
        "tail_late": tail > 250,
        "pre_first_missing": {
            "no-instance": 0,
            "no-positive-local": 0,
            "events": [],
        },
        "post_first_missing": {
            "no-instance": 0,
            "no-positive-local": 0,
            "events": [],
        },
        "sample": sample,
        "coverage": [60, 100],
        "windows": windows,
        "sample_times_ms": sample_times_ms,
        "window_cutoff_ms": window_cutoff_ms,
        "wallMs": wall_ms,
        "g_start_ms": g_start_ms,
        "start_to_wait_ms": start_to_wait_ms,
        "start_to_wait_scope": verify25.START_TO_WAIT_SCOPE,
        "sampler_stop_ms": sampler_stop_ms,
        "handoff_verify_ms": handoff_verify_ms,
        "x_send_ms": x_send_ms,
        "proc_wait_return_ms": proc_wait_return_ms,
        "summary_clock_ms": summary_clock_ms,
        "ownerFailure": None,
        "postExit": 4500,
        "ready_wait_ms": 6000.0,
        "drained_wait_ms": 1450.0,
        "guard_windows_ms": guard,
        "process_ms": process_ms,
        "warnings": warnings,
        "checks": launch_checks["regular"],
        "instant": launch_checks["final_instantaneous"],
    }
    if arm in ("host", "device"):
        stats = _ti._synthetic_stats(width, height, mode, arm, repeat_count)
        # synthetic repeat1 stream_wall=17, repeat3=47; drain=1; wall 100 ok
        chunk_rows = verify25.iir24.tile_plan(width, height, 85, "auto")[
            "chunk_rows"]
    else:
        stats = _baseline_stats(arm, mode, width, height)
        chunk_rows = None
    proof = _proof(mode, index, arm, stats["tile_x"], stats["tile_y"],
                   chunk_rows=chunk_rows)
    binding = _binding(arm, mode, width, height, stats["tile_x"],
                       stats["tile_y"], chunk_rows)
    return {
        "arm": arm,
        "mode": mode,
        "phase": phase,
        "order": order,
        "direction": direction,
        "repeat_count": repeat_count,
        "launch_checks": launch_checks,
        "instant": launch_checks["final_instantaneous"],
        "row": row,
        "sample": sample,
        "stats": stats,
        "proof": proof,
        "reference_binding": binding,
        "postExit": 4500,
    }


def _scan_rows(count, stamp_step, free=5000, busy=0):
    rows = []
    for index in range(count):
        if index < busy:
            rows.append([index * stamp_step, 3000, 50, 50, True, True,
                         True, 60.0, True])
        else:
            rows.append([index * stamp_step, free, 5, 50, True, True,
                         True, 10.0, True])
    return rows


def _record(index=0):
    plan = verify25.batch_plan(index)
    width, height = plan["width"], plan["height"]
    entries = []
    for row in plan["schedule"]:
        process = 7650.0
        if row["phase"] == "normal":
            process = 7600.0 if row["arm"] in ("host", "device") else 8100.0
        entries.append(_entry(
            row["arm"], row["mode"], row["phase"], row["order"],
            row["direction"], row["repeat_count"],
            process_ms=process, index=index, width=width, height=height))
    launches = []
    instant = []
    for idx, entry in enumerate(entries):
        point = entry["instant"]
        launches.append({
            "index": idx,
            "arm": entry["arm"],
            "mode": entry["mode"],
            "phase": entry["phase"],
            "order": entry["order"],
            "direction": entry["direction"],
            "repeat_count": entry["repeat_count"],
            "launch_checks": entry["launch_checks"],
            "instant": point,
            "complete": True,
            "error": None,
        })
        instant.append(point)
    results = [
        {
            "arm": e["arm"], "mode": e["mode"], "phase": e["phase"],
            "order": e["order"], "direction": e["direction"],
            "repeat_count": e["repeat_count"],
            "child": {
                "first_late": e["row"]["first_late"],
                "gap_late": e["row"]["gap_late"],
                "tail_late": e["row"]["tail_late"],
                "warnings_count": e["row"]["warnings"]["count"],
            },
            "timing": verify25.timing_components(
                e, e["stats"], e["arm"]),
        }
        for e in entries
    ]
    warnings = verify25._compute_warnings(results)
    aa_drift = verify25._compute_aa_drift(results, plan)
    normal = {(r["arm"], r["direction"]): r for r in results
              if r["phase"] == "normal"}
    all_arms = []
    for direction in ("forward", "reverse"):
        for arm in plan["arms"]:
            item = normal[(arm, direction)]
            all_arms.append({
                "arm": arm, "direction": direction,
                "order": item["order"],
                "process_ms": item["timing"]["process_whole_ms"],
            })
    pairs = []
    for direction in ("forward", "reverse"):
        v20 = normal[("20", direction)]
        for arm in plan["v24_arms"]:
            v24 = normal[(arm, direction)]
            p20 = v20["timing"]["process_whole_ms"]
            p24 = v24["timing"]["process_whole_ms"]
            reduction = 1.0 - p24 / p20
            pairs.append({
                "direction": direction, "v24_arm": arm,
                "v20_order": v20["order"], "v24_order": v24["order"],
                "v20_process_ms": p20, "v24_process_ms": p24,
                "full_process_reduction": reduction,
                "meets_5pct": reduction >= 0.05,
            })
    return {
        "schema": "iir25-tier-record-v1",
        "label": "g%da" % index,
        "index": index,
        "width": width,
        "height": height,
        "arms": plan["arms"],
        "pin": "pin-fixture",
        "build_lock": "lock-fixture",
        "repeat_plan": {"count": 3, "v24_only": True,
                        "frozen_before_device": True,
                        "normal_repeat_count": 1,
                        "repeat_sequence": plan["repeat_sequence"]},
        "approved": (
            {"index": 0, "previous": None} if index == 0 else
            {"index": index, "previous": "g%da" % (index - 1)}),
        "previous_check": (
            {"required": False, "label": None, "exit": None,
             "passed": None, "index": None, "pin": None,
             "build_lock": None} if index == 0 else
            {"required": True, "label": "g%da" % (index - 1),
             "exit": 0, "passed": True, "index": index - 1,
             "pin": "pin-fixture", "build_lock": "lock-fixture"}),
        "controls_approved": True,
        "entries": entries,
        "launches": launches,
        "instant": instant,
        "hosts": len(entries),
        "passed": True,
        "valid": len(entries),
        "promotion": False,
        "elapsed": 100.0,
        "clean": True,
        "scan": {
            "quiet": _scan_rows(24, 1_100_000_000),
            "dense": _scan_rows(12, 1_100_000_000),
            "handoff": [
                [0, 5000, 5, 50, True, True, True, 10.0, True],
                [5_500_000_000, 5000, 5, 50, True, True, True, 10.0, True],
                [11_000_000_000, 5000, 5, 50, True, True, True, 10.0, True],
                [16_500_000_000, 5000, 5, 50, True, True, True, 10.0, True],
                [22_000_000_000, 5000, 5, 50, True, True, True, 10.0, True],
            ],
        },
        "warnings": warnings,
        "aa_drift": aa_drift,
        "original_screening_5pct": {
            "policy": "per-pair full-process reduction >= 5% reported "
                      "separately",
            "reported_separately": True,
            "threshold": 0.05,
            "candidate_claimed": False,
            "aa15_release_claimed": False,
            "all_arms": all_arms,
            "pairs": pairs,
        },
        "failure": None,
    }


class PrestartAndScanTests(unittest.TestCase):
    def test_new_instant_never_reuses_previous_arm(self):
        trace = [{"smi": 1, "nvml": 1, "smiNs": 1, "nvmlNs": 1}]
        self.assertIsNone(verify25.new_instant(trace, 1))
        trace.append({"smi": 2, "nvml": 2, "smiNs": 2, "nvmlNs": 2})
        self.assertEqual(verify25.new_instant(trace, 1)["smi"], 2)
        self.assertIsNone(verify25.new_instant([], 0))

    def test_valid_prestart_and_low_not_overwritten(self):
        locked = _locked_record()
        core = {key: locked[key]
                for key in ("regular", "interim", "sensors")}
        out = verify25.validate_locked_prestart(
            core, locked["final_instantaneous"], locked["low"])
        self.assertEqual(out["instantaneous_min"], 4500)
        self.assertEqual(out["low"], 4500)
        with self.assertRaises(ValueError):
            verify25.validate_locked_prestart(
                core, locked["final_instantaneous"], 4501)

    def test_prestart_counterexamples(self):
        locked = _locked_record()
        for name, fn in [
            ("missing interim", lambda d: d["interim"].pop()),
            ("missing regular", lambda d: d["regular"].pop()),
            ("missing sensor", lambda d: d["sensors"].pop()),
            ("interim fault", lambda d: d["interim"][0].__setitem__(4, "x")),
            ("regular cadence",
             lambda d: d["regular"][1].__setitem__(0, 12000.0)),
            ("regular cpu",
             lambda d: d["regular"][0].__setitem__(7, 40.0)),
            ("sensor disk 6GiB",
             lambda d: d["sensors"][0].__setitem__(3, 6 * (1 << 30))),
            ("sensor clock zero",
             lambda d: d["sensors"][0].__setitem__(1, 0)),
            ("instant before fourth point",
             lambda d: d["final_instantaneous"].update(
                 {"smiNs": 11_900_000_000,
                  "nvmlNs": 11_950_000_000})),
            ("instant before interim",
             lambda d: d["final_instantaneous"].update(
                 {"smiNs": 10_900_000_000,
                  "nvmlNs": 10_950_000_000})),
            ("instant nvml before smi",
             lambda d: d["final_instantaneous"].update(
                 {"smiNs": 12_300_000_000,
                  "nvmlNs": 12_200_000_000})),
            ("instant missing smi",
             lambda d: d["final_instantaneous"].pop("smi")),
            ("interim spread",
             lambda d: d["interim"][0].__setitem__(3, 4800)),
            ("instant spread",
             lambda d: d["final_instantaneous"].update(
                 {"smi": 4800, "nvml": 4800})),
        ]:
            with self.subTest(name=name):
                trial = copy.deepcopy(locked)
                fn(trial)
                with self.assertRaises(ValueError):
                    core = {key: trial[key]
                            for key in ("regular", "interim", "sensors")}
                    verify25.validate_locked_prestart(
                        core, trial["final_instantaneous"],
                        trial.get("low"))

    def test_scan_busy_prefix_allowed_but_full_busy_and_order_rejected(self):
        rows = _scan_rows(29, 1_100_000_000, busy=5)
        out = verify25.validate_scan(rows, "quiet", 4608)
        self.assertTrue(out["passed"])
        all_busy = _scan_rows(100, 1_100_000_000, busy=100)
        with self.assertRaises(ValueError):
            verify25.validate_scan(all_busy, "quiet", 4608)
        all_busy = _scan_rows(165, 1_100_000_000, busy=165)
        out = verify25.validate_scan(all_busy, "quiet", 4608)
        self.assertFalse(out["passed"])
        with self.assertRaises(ValueError):
            verify25.validate_prescreen(
                {"quiet": all_busy,
                 "dense": _scan_rows(12, 1_100_000_000),
                 "handoff": _record()["scan"]["handoff"]})
        swapped = _scan_rows(24, 1_100_000_000)
        swapped[2][0], swapped[3][0] = swapped[3][0], swapped[2][0]
        with self.assertRaises(ValueError):
            verify25.validate_scan(swapped, "quiet", 4608)
        extra = _scan_rows(24, 1_100_000_000)
        extra.append(extra[-1])
        with self.assertRaises(ValueError):
            verify25.validate_scan(extra, "quiet", 4608)

    def test_scan_failed_prefix_nonterminal(self):
        rows = _scan_rows(5, 1_100_000_000)
        out = verify25.validate_scan(rows, "quiet", 4608,
                                     require_terminal=False)
        self.assertFalse(out["passed"])
        self.assertFalse(out["terminal"])


class ChildAndTimingTests(unittest.TestCase):
    def setUp(self):
        self.entry = _entry("host", "exact", "normal", 12, "forward", 1)

    def test_valid_child_and_warning(self):
        out = verify25.validate_child_sample(
            self.entry["row"], self.entry["launch_checks"],
            self.entry["sample"])
        self.assertEqual(out["guard_windows_ms"]["ready_after_ms"], 6000.0)
        self.assertEqual(out["guard_windows_ms"]["drained_after_ms"], 1450.0)
        self.assertEqual(out["start_to_wait_scope"],
                         verify25.START_TO_WAIT_SCOPE)
        self.assertIn("DRAINED", out["start_to_wait_scope"])
        self.assertLess(out["start_to_wait_ms"], out["sampler_stop_ms"])
        self.assertLess(out["sampler_stop_ms"], out["handoff_verify_ms"])
        self.assertLess(out["handoff_verify_ms"], out["x_send_ms"])
        self.assertLess(out["x_send_ms"], out["proc_wait_return_ms"])
        self.assertLess(out["proc_wait_return_ms"],
                        out["summary_clock_ms"])
        self.assertFalse(out["first_late"])
        late = _entry("host", "exact", "normal", 12, "forward", 1,
                      first=300.0)
        out = verify25.validate_child_sample(
            late["row"], late["launch_checks"], late["sample"])
        self.assertTrue(out["first_late"])
        self.assertEqual(out["warnings_count"], 1)
        pre = copy.deepcopy(self.entry)
        pre["row"]["pre_first_missing"] = {
            "no-instance": 2, "no-positive-local": 1,
            "events": [[10.0, "no-instance"],
                       [80.0, "no-instance"],
                       [110.0, "no-positive-local"]]}
        pre["row"]["coverage"] = [63, 100]
        out = verify25.validate_child_sample(
            pre["row"], pre["launch_checks"], pre["sample"])
        self.assertEqual(out["ticks"], 63)
        self.assertEqual(out["pre_first_missing"]["events"], 3)

    def test_child_counterexamples(self):
        for name, mutate in [
            ("missing first", lambda e: e["row"].pop("first")),
            ("late first", lambda e: e["row"].__setitem__("first", 1001.0)),
            ("late gap", lambda e: e["sample"].__setitem__("gapMs", 1001.0)),
            ("late tail", lambda e: e["row"].__setitem__("tailMs", 1001.0)),
            ("warning mismatch",
             lambda e: e["row"].__setitem__("first_late", True)),
            ("missing tail", lambda e: e["row"].pop("tailMs")),
            ("pre-first count",
             lambda e: e["row"]["pre_first_missing"].__setitem__(
                 "no-instance", 1)),
            ("pre-first event",
             lambda e: e["row"]["pre_first_missing"][
                 "events"].append([200.0, "no-instance"])),
            ("pre-first after first",
             lambda e: (
                 e["row"]["pre_first_missing"].update(
                     {"no-instance": 1,
                      "events": [[500.0, "no-instance"]]}))),
            ("pre-first equal first",
             lambda e: (
                 e["row"]["pre_first_missing"].update(
                     {"no-instance": 1,
                      "events": [[120.0, "no-instance"]]}))),
            ("pre-first out of order",
             lambda e: (
                 e["row"]["pre_first_missing"].update(
                     {"no-instance": 2,
                      "events": [[80.0, "no-instance"],
                                 [10.0, "no-instance"]]}))),
            ("post-first missing",
             lambda e: e["row"]["post_first_missing"].update(
                 {"no-instance": 1,
                  "events": [[150.0, "no-instance"]]})),
            ("post-first count",
             lambda e: e["row"]["post_first_missing"].__setitem__(
                 "no-positive-local", 1)),
            ("ticks not samples plus pre",
             lambda e: e["row"].__setitem__("coverage", [61, 100])),
            ("missing post-first field",
             lambda e: e["row"].pop("post_first_missing")),
            ("missing g start",
             lambda e: e["row"].pop("g_start_ms")),
            ("missing start to wait",
             lambda e: e["row"].pop("start_to_wait_ms")),
            ("missing sampler stop",
             lambda e: e["row"].pop("sampler_stop_ms")),
            ("missing handoff verify",
             lambda e: e["row"].pop("handoff_verify_ms")),
            ("missing summary clock",
             lambda e: e["row"].pop("summary_clock_ms")),
            ("missing start to wait scope",
             lambda e: e["row"].pop("start_to_wait_scope")),
            ("wrong start to wait scope",
             lambda e: e["row"].update(
                 {"start_to_wait_scope": "G-to-DRAINED"})),
            ("missing x send",
             lambda e: e["row"].pop("x_send_ms")),
            ("missing proc wait return",
             lambda e: e["row"].pop("proc_wait_return_ms")),
            ("x send before drained wait",
             lambda e: e["row"].__setitem__("x_send_ms", 6199.0)),
            ("sampler stop before drained wait",
             lambda e: e["row"].__setitem__("sampler_stop_ms", 7598.5)),
            ("handoff verify before sampler stop",
             lambda e: e["row"].__setitem__("handoff_verify_ms", 7599.0)),
            ("x send before handoff verify",
             lambda e: e["row"].__setitem__("x_send_ms", 7599.0)),
            ("handoff verify tiny reverse",
             lambda e: e["row"].__setitem__("handoff_verify_ms", 7599.0495)),
            ("x send tiny reverse",
             lambda e: e["row"].__setitem__("x_send_ms", 7599.0795)),
            ("proc wait return tiny reverse",
             lambda e: e["row"].__setitem__("proc_wait_return_ms", 7599.0995)),
            ("summary clock tiny reverse",
             lambda e: e["row"].__setitem__("summary_clock_ms", 7599.4995)),
            ("gap not recomputable",
             lambda e: (
                 e["row"].__setitem__("gapMs", e["row"]["gapMs"] + 0.5),
                 e["sample"].__setitem__("gapMs", e["sample"]["gapMs"] + 0.5))),
            ("tail not wait point",
             lambda e: e["row"].__setitem__(
                 "tailMs", e["row"]["tailMs"] + 0.5)),
            ("sample time order",
             lambda e: e["row"]["sample_times_ms"].__setitem__(
                 slice(0, 2), list(reversed(e["row"]["sample_times_ms"][:2])))),
            ("window cutoff order",
             lambda e: e["row"]["window_cutoff_ms"].reverse()),
            ("ready cutoff before ready wait",
             lambda e: e["row"]["window_cutoff_ms"].__setitem__(0, 5999.5)),
            ("ready cutoff after g start",
             lambda e: e["row"]["window_cutoff_ms"].__setitem__(
                 0, e["row"]["g_start_ms"] + 0.5)),
            ("drained cutoff before drained wait",
             lambda e: e["row"]["window_cutoff_ms"].__setitem__(
                 1, e["row"]["start_to_wait_ms"] +
                 e["row"]["drained_wait_ms"] - 0.5)),
            ("drained cutoff after sampler stop",
             lambda e: e["row"]["window_cutoff_ms"].__setitem__(
                 1, e["row"]["sampler_stop_ms"] + 0.5)),
            ("last sample after sampler stop",
             lambda e: e["row"]["sample_times_ms"].__setitem__(
                 -1, e["row"]["sampler_stop_ms"] + 0.5)),
            ("window record mismatch",
             lambda e: e["row"]["windows"][0].__setitem__(0, 99)),
            ("proc wait return before x send",
             lambda e: e["row"].__setitem__("proc_wait_return_ms", 7600.0)),
            ("summary before proc wait return",
             lambda e: e["row"].__setitem__("summary_clock_ms", 7600.0)),
            ("exit interval post-first missing",
             lambda e: e["row"]["post_first_missing"].update(
                 {"no-instance": 1,
                  "events": [[7649.95, "no-instance"]]})),
            ("missing owner failure",
             lambda e: e["row"].pop("ownerFailure")),
            ("owner failure on passed child",
             lambda e: e["row"].__setitem__(
                 "ownerFailure", "after-alive")),
            ("wall clock mismatch",
             lambda e: e["row"].__setitem__("start_to_wait_ms", 6150.5)),
            ("wall clock tiny mismatch",
             lambda e: e["row"].__setitem__(
                 "start_to_wait_ms",
                 e["row"]["start_to_wait_ms"] + 0.0005)),
            ("summary before drained",
             lambda e: e["row"].__setitem__("summary_clock_ms", 7000.0)),
            ("process not 1ms basis",
             lambda e: (
                 e["row"].__setitem__("process_ms", 7650.4),
                 e["sample"].__setitem__("elapsedSec", 7.6504))),
            ("process summary mismatch",
             lambda e: e["row"].__setitem__("summary_clock_ms", 7648.0)),
            ("complete false",
             lambda e: e["launch_checks"].__setitem__("complete", False)),
            ("pre mismatch",
             lambda e: e["launch_checks"].__setitem__("pre", 4501)),
            ("low mismatch",
             lambda e: e["launch_checks"].__setitem__("low", 4501)),
            ("ready wait short",
             lambda e: e["row"].__setitem__("ready_wait_ms", 5000.0)),
            ("drained wait short",
             lambda e: e["row"].__setitem__("drained_wait_ms", 1000.0)),
            ("guard window mismatch",
             lambda e: e["row"]["guard_windows_ms"].update(
                 {"total_ms": 7000.0})),
            ("process short",
             lambda e: e["row"].__setitem__("process_ms", 7000.0)),
            ("missing sample gap",
             lambda e: e["sample"].pop("gapMs")),
            ("instant row mismatch",
             lambda e: e["row"].__setitem__("instant", {"smi": 1})),
        ]:
            with self.subTest(name=name):
                entry = copy.deepcopy(self.entry)
                mutate(entry)
                with self.assertRaises(ValueError):
                    verify25.validate_child_sample(
                        entry["row"], entry["launch_checks"],
                        entry["sample"])

    def test_baseline_drain_and_recompute_blank(self):
        entry = _entry("20", "exact", "normal", 12, "forward", 1)
        timing = verify25.timing_components(
            entry, entry["stats"], "20")
        self.assertIsNone(timing["drain_ms"])
        self.assertIsNone(timing["recompute_ms"])
        self.assertIsNone(timing["phase_a_wall_ms"])
        self.assertIsNone(timing["phase_b_wall_ms"])
        self.assertIsNotNone(timing["single_pass_wall_ms"])
        self.assertTrue(timing["stream_wall_available"])
        v18 = _entry("18", "exact", "normal", 12, "forward", 1)
        timing18 = verify25.timing_components(
            v18, v18["stats"], "18")
        self.assertIsNone(timing18["single_pass_wall_ms"])
        self.assertFalse(timing18["stream_wall_available"])
        self.assertIsNotNone(timing18["single_pass_wall_subtotal_ms"])


class BaselineAndV24StatsTests(unittest.TestCase):
    def test_reference_binding_positive_and_counterexamples(self):
        width, height = W, H
        n = 12 * width * height
        expected = bytes(n)
        reset = bytes([1]) * n
        expected_sha = hashlib.sha256(expected).hexdigest()
        reset_sha = hashlib.sha256(reset).hexdigest()
        lock = {
            "%d/fixed/exact.bin" % width: expected_sha,
            "%d/fixed/reset-x.bin" % width: reset_sha,
            "%d/expected.bin" % width: expected_sha,
        }
        exact = verify25.reference_binding(
            width, height, "18", "exact", expected, expected, lock,
            12, 85, None)
        verify25.validate_reference_binding(
            exact, width, height, "18", "exact", 12, 85, None,
            _proof("exact", 0, "18"))
        reset_b = verify25.reference_binding(
            width, height, "18", "reset-x", reset, expected, lock,
            12, 85, None)
        verify25.validate_reference_binding(
            reset_b, width, height, "18", "reset-x", 12, 85, None,
            _proof("reset-x", 0, "18"))
        lock_host = {
            "%d/dynamic/exact.bin" % width: expected_sha,
            "%d/expected.bin" % width: expected_sha,
        }
        host = verify25.reference_binding(
            width, height, "host", "exact", expected, expected,
            lock_host, 12, 85, 341)
        verify25.validate_reference_binding(
            host, width, height, "host", "exact", 12, 85, 341,
            _proof("exact", 0, "host", 12, 85, 341))
        trusted = {
            "%d/dynamic/exact.bin" % width: expected_sha,
            "%d/expected.bin" % width: expected_sha,
        }
        verify25.validate_reference_binding(
            host, width, height, "host", "exact", 12, 85, 341,
            _proof("exact", 0, "host", 12, 85, 341),
            trusted_files=trusted)
        verify25.reference_binding(
            width, height, "host", "exact", expected, expected,
            lock_host, 12, 85, 341, trusted_files=trusted)
        fake_sha = hashlib.sha256(b"fake").hexdigest()
        both = copy.deepcopy(host)
        both["reference_sha256"] = fake_sha
        both["expected_sha256"] = fake_sha
        both["lock_manifest"] = {
            "%d/dynamic/exact.bin" % width: fake_sha,
            "%d/expected.bin" % width: fake_sha,
        }
        verify25.validate_reference_binding(
            both, width, height, "host", "exact", 12, 85, 341,
            _proof("exact", 0, "host", 12, 85, 341))
        with self.assertRaises(ValueError):
            verify25.validate_reference_binding(
                both, width, height, "host", "exact", 12, 85, 341,
                _proof("exact", 0, "host", 12, 85, 341),
                trusted_files=trusted)
        for name, fn in [
            ("exact reference differs",
             lambda: verify25.reference_binding(
                 width, height, "18", "exact", reset, expected, lock,
                 12, 85, None)),
            ("reset reference equals",
             lambda: verify25.reference_binding(
                 width, height, "18", "reset-x", expected, expected,
                 lock, 12, 85, None)),
            ("lock digest mismatch",
             lambda: verify25.reference_binding(
                 width, height, "18", "exact", expected, expected,
                 dict(lock, **{"%d/expected.bin" % width: reset_sha}),
                 12, 85, None)),
            ("missing lock entry",
             lambda: verify25.reference_binding(
                 width, height, "18", "exact", expected, expected,
                 {"%d/expected.bin" % width: expected_sha},
                 12, 85, None)),
            ("host chunk missing",
             lambda: verify25.reference_binding(
                 width, height, "host", "exact", expected, expected,
                 lock_host, 12, 85, None)),
            ("baseline chunk set",
             lambda: verify25.reference_binding(
                 width, height, "18", "exact", expected, expected, lock,
                 12, 85, 341)),
        ]:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    fn()
        for name, mutate in [
            ("family", lambda b: b.update({"family": "fixed"})),
            ("reference file",
             lambda b: b.update(
                 {"reference_file": "%d/fixed/exact.bin" % width})),
            ("lock manifest",
             lambda b: b["lock_manifest"].update(
                 {"%d/expected.bin" % width: reset_sha})),
            ("digest equality",
             lambda b: b.update({"reference_sha256": reset_sha})),
            ("tile", lambda b: b.update({"tile_x": 13})),
            ("chunk rows", lambda b: b.update({"chunk_rows": 340})),
        ]:
            with self.subTest(name="validate " + name):
                trial = copy.deepcopy(host)
                mutate(trial)
                with self.assertRaises(ValueError):
                    verify25.validate_reference_binding(
                        trial, width, height, "host", "exact", 12, 85,
                        341, _proof("exact", 0, "host", 12, 85, 341))

    def test_timing_components_real_baseline_fields_and_v24(self):
        for arm in ("18", "20"):
            entry = _entry(arm, "exact", "normal", 12, "forward", 1)
            timing = verify25.timing_components(
                entry, entry["stats"], arm)
            self.assertEqual(
                timing["single_pass_wall_subtotal_ms"],
                entry["stats"]["dir21_breakdown"]["total_cost_ms"])
        v24 = _entry("host", "exact", "normal", 12, "forward", 1)
        timing = verify25.timing_components(
            v24, v24["stats"], "host")
        self.assertIsNone(timing["single_pass_wall_subtotal_ms"])
        self.assertIsNotNone(timing["phase_a_wall_ms"])
        self.assertNotIn("total_cost_ms", v24["stats"]["timing_breakdown"])

    def test_v18_cap_256mib_separate_from_v20_v24_4mib(self):
        for width, height in ((1024, 1024), (1021, 1031)):
            stats = _baseline_stats("18", "exact", width, height)
            out = verify25.validate_baseline_stats(
                stats, width, height, "18", "exact")
            self.assertGreater(out["peak_bytes"], verify25.BUDGET_BYTES)
            self.assertLessEqual(out["peak_bytes"], verify25.V18_CAP)
            v20 = _baseline_stats("20", "exact", width, height)
            out20 = verify25.validate_baseline_stats(
                v20, width, height, "20", "exact")
            self.assertLessEqual(out20["peak_bytes"],
                                 verify25.BUDGET_BYTES)
        over = _baseline_stats("20", "exact", 1024, 1024)
        over["allocs"][0]["allocation_bytes"] += verify25.BUDGET_BYTES
        with self.assertRaises(ValueError):
            verify25.validate_baseline_stats(over, 1024, 1024, "20",
                                             "exact")

    def test_baseline_counterexamples(self):
        base = _baseline_stats("20", "exact")
        for name, fn in [
            ("requested list",
             lambda s: s["allocs"][0].update({"requested_bytes": 1})),
            ("allocation below requested",
             lambda s: s["allocs"][0].update({"allocation_bytes": 1})),
            ("missing timing key",
             lambda s: s["dir21_breakdown"].pop("host_pack_ms")),
            ("negative timing",
             lambda s: s["dir21_breakdown"].update(
                 {"host_pack_ms": -1.0})),
            ("schedule count",
             lambda s: s.update({"submissions": 1})),
            ("tile size",
             lambda s: s.update({"tile_x": 1})),
            ("upload bytes",
             lambda s: s.update({"upload_bytes": 1})),
            ("external bytes",
             lambda s: s.update({"external_full_frame_bytes": 1})),
        ]:
            with self.subTest(name=name):
                stats = copy.deepcopy(base)
                fn(stats)
                with self.assertRaises(ValueError):
                    verify25.validate_baseline_stats(
                        stats, W, H, "20", "exact")
        v18 = _baseline_stats("18", "exact")
        v18["timing"]["stream_wall_ms"] = (
            v18["dir21_breakdown"]["stream_wall_ms"])
        with self.assertRaises(ValueError):
            verify25.validate_baseline_stats(
                v18, W, H, "18", "exact")

    def test_v24_fixed_three_repeats_and_drift(self):
        single = _ti._synthetic_stats(W, H, "exact", "host", 1)
        out1 = verify25.validate_v24_stats(
            single, W, H, "host", "exact", 1)
        self.assertEqual(out1["repeat_count"], 1)
        self.assertEqual(out1["repeat_restore_array_bytes"], 0)
        self.assertEqual(out1["repeat_reference_array_bytes"], 0)
        self.assertEqual(out1["aa_drift_ms"], 0.0)
        stats = _ti._synthetic_stats(W, H, "exact", "host", 3)
        out = verify25.validate_v24_stats(stats, W, H, "host", "exact", 3)
        self.assertEqual(out["repeat_count"], 3)
        self.assertEqual(len(out["repeat_walls_ms"]), 3)
        self.assertEqual(out["aa_drift_ms"], 0.0)
        self.assertTrue(out["phase_a_b_include_transfer_and_wait"])
        with self.assertRaises(ValueError):
            verify25.validate_v24_stats(stats, W, H, "host", "exact", 1)
        drift = copy.deepcopy(stats)
        drift["repeat_verification"]["repeats"][2]["repeat_wall_ms"] += 2.0
        drift["repeat_verification"]["repeats"][2]["phase_b_ms"] += 2.0
        # iir24 validator enforces phase_a+phase_b == span; adjust both.
        drift["timing_breakdown"]["phase_b_wall_ms"] += 2.0
        drift["timing"]["stream_wall_ms"] += 2.0
        drift["timing_breakdown"]["stream_wall_ms"] += 2.0
        drift["timing_breakdown"]["stream_plus_drain_ms"] += 2.0
        drift["full_process"]["stream_wall_ms"] += 2.0
        drift["full_process"]["stream_plus_drain_ms"] += 2.0
        out = verify25.validate_v24_stats(drift, W, H, "host", "exact", 3)
        self.assertEqual(out["aa_drift_ms"], 2.0)
        self.assertTrue(out["aa_drift_warning"])

    def test_v24_counterexamples(self):
        base = _ti._synthetic_stats(W, H, "exact", "device", 3)
        for name, fn in [
            ("requested list",
             lambda s: s["allocs"][0].update({"requested_bytes": 1})),
            ("cumulative over 4mib",
             lambda s: s["allocs"][0].update(
                 {"allocation_bytes": 5 * verify25.MIB})),
            ("external arrays",
             lambda s: s.update({"external_arrays_bytes": 1})),
            ("phase scope flag",
             lambda s: s["repeat_verification"].update(
                 {"phase_a_b_include_transfer_and_wait": False})),
            ("phase scope note",
             lambda s: s["repeat_verification"].update(
                 {"phase_a_b_scope_note": "bad"})),
            ("timing breakdown key",
             lambda s: s["timing_breakdown"].pop("phase_a_wall_ms")),
            ("repeat determinism",
             lambda s: s["repeat_verification"].update(
                 {"repeat_identical": False})),
            ("repeat arrays",
             lambda s: s["repeat_verification"].update(
                 {"restore_array_bytes": 0})),
            ("repeat entry nested timing",
             lambda s: s["repeat_verification"]["repeats"][0].update(
                 {"elapsed_ms": 100.0})),
            ("single repeat restore",
             lambda s: s["repeat_verification"].update(
                 {"restore_ms_total": 0.5})),
        ]:
            with self.subTest(name=name):
                stats = copy.deepcopy(base)
                fn(stats)
                with self.assertRaises(ValueError):
                    verify25.validate_v24_stats(
                        stats, W, H, "device", "exact", 3)
        single = _ti._synthetic_stats(W, H, "exact", "device", 1)
        single["repeat_verification"]["restore_ms_total"] = 0.5
        with self.assertRaises(ValueError):
            verify25.validate_v24_stats(
                single, W, H, "device", "exact", 1)


class ProofTests(unittest.TestCase):
    def test_expected_differences_match_independent_cpu_reference(self):
        table = {
            (0, "18"): (37851, 31533),
            (0, "20"): (37851, 31533),
            (1, "18"): (786432, 689312),
            (1, "20"): (614387, 613140),
            (2, "18"): (3145723, 2819514),
            (2, "20"): (3113387, 3111926),
            (3, "20"): (12582401, 12582080),
            (4, "18"): (3157951, 2833057),
            (4, "20"): (3131228, 3129613),
        }
        for (index, arm), (rx, ry) in table.items():
            self.assertEqual(
                verify25.expected_difference(index, arm, "exact"), 0)
            self.assertEqual(
                verify25.expected_difference(index, arm, "reset-x"), rx)
            self.assertEqual(
                verify25.expected_difference(index, arm, "reset-y"), ry)
        for arm in ("host", "device"):
            self.assertEqual(
                verify25.expected_difference(2, arm, "reset-x"),
                3113387)
            self.assertEqual(
                verify25.expected_difference(4, arm, "reset-y"),
                3129613)
        with self.assertRaises(ValueError):
            verify25.expected_difference(3, "18", "reset-x")

    def test_extended_proof_small_geometry(self):
        width, height, tx, ty = 5, 7, 2, 3
        n = 3 * width * height
        import struct

        def array(change=(), value=1):
            return struct.pack(
                "<" + "I" * n,
                *[value if i in change else 0 for i in range(n)])

        zero = array()
        # changed words across x seams 2,4 both sides and y seams 3,6
        change = sorted(
            row * 3 * width + col * 3
            for row in (2, 3, 5, 6)
            for col in (1, 2, 3, 4))
        actual = array(change)
        proof = verify25.extended_proof(actual, actual, zero, width,
                                        height, "reset-x", tx, ty, 3)
        out = verify25.validate_proof(proof, width, height, "reset-x", tx,
                                      ty, 3)
        self.assertTrue(out["seam_tail_ok"])
        self.assertEqual(out["chunk_bounds"], 2)
        exact = verify25.extended_proof(zero, zero, zero, width, height,
                                        "exact", tx, ty, 3)
        verify25.validate_proof(exact, width, height, "exact", tx, ty, 3)

    def test_proof_counterexamples(self):
        proof = _proof("reset-x", 0, "18")
        for name, fn in [
            ("exact differs",
             lambda p: p.update({"different": 1})),
            ("reset zero",
             lambda p: p.update({"different": 0})),
            ("seam side zero",
             lambda p: p["x_sides"][0].update(
                 {"before": 0, "after": 0})),
            ("seam side min",
             lambda p: p["x"].update({"minChangedSides": 3})),
            ("tail below lower bound",
             lambda p: p["x"].update({"tailChanged": 0})),
            ("chunk bounds missing",
             lambda p: p.pop("chunk_bounds")),
            ("chunk negative",
             lambda p: p["chunk_bounds"].append(
                 {"boundary": 341, "before": -1, "after": 0})),
            ("geometry",
             lambda p: p["x"].update({"seams": 2})),
        ]:
            with self.subTest(name=name):
                trial = copy.deepcopy(proof)
                fn(trial)
                with self.assertRaises(ValueError):
                    verify25.validate_proof(
                        trial, W, H, "reset-x", TILE_X, TILE_Y, None,
                        37851)
        # One target-axis seam side may be zero if the two sides sum > 0.
        one = copy.deepcopy(proof)
        one["x_sides"][0].update({"before": 0, "after": 1})
        one["x"]["minChangedSides"] = 1
        verify25.validate_proof(one, W, H, "reset-x", TILE_X, TILE_Y,
                                None, 37851)
        # Reset chunk boundaries are bitwise reported but not required > 0.
        p512 = _proof("reset-x", 1, "host", 105, 105, 153)
        verify25.validate_proof(p512, 512, 512, "reset-x", 105, 105, 153,
                                614387)
        self.assertEqual(p512["chunk_bounds"][0]["after"], 0)
        bad = copy.deepcopy(p512)
        bad["chunk_bounds"][0]["before"] = -1
        with self.assertRaises(ValueError):
            verify25.validate_proof(bad, 512, 512, "reset-x", 105, 105,
                                    153, 614387)
        p_exact = _proof("exact", 1, "host", 105, 105, 153)
        verify25.validate_proof(p_exact, 512, 512, "exact", 105, 105,
                                153, 0)
        bad = copy.deepcopy(p_exact)
        bad["chunk_bounds"][0]["before"] = 1
        with self.assertRaises(ValueError):
            verify25.validate_proof(bad, 512, 512, "exact", 105, 105,
                                    153, 0)


class BatchRecordTests(unittest.TestCase):
    def test_all_five_tier_records_positive(self):
        for index in range(5):
            with self.subTest(index=index):
                out = verify25.validate_batch_record(_record(index))
                self.assertTrue(out["passed"])
                self.assertEqual(
                    out["valid_entries"],
                    verify25.batch_plan(index)["expected_entries"])
                self.assertTrue(out["same_process_repeats"])
                self.assertTrue(out["seam_tail_disconnected"])
                self.assertTrue(out["budget_ok"])

    def test_previous_qualification_same_pin_and_build_lock(self):
        tier1 = _record(1)
        out = verify25.validate_batch_record(tier1)
        self.assertTrue(out["passed"])
        self.assertEqual(out["valid_entries"], 24)
        for key in ("pin", "build_lock"):
            bad = copy.deepcopy(tier1)
            bad["previous_check"][key] = "other"
            with self.assertRaises(ValueError):
                verify25.validate_batch_record(bad)
        tier3 = _record(3)
        out3 = verify25.validate_batch_record(tier3)
        self.assertTrue(out3["passed"])
        self.assertEqual(out3["valid_entries"], 12)
        self.assertEqual(out3["aa_drift"]["host"]["block_orders"], [10, 11])

    def test_valid_record(self):
        out = verify25.validate_batch_record(_record())
        self.assertTrue(out["passed"])
        self.assertEqual(out["valid_entries"], 24)
        self.assertTrue(out["fp32_verbatim"])
        self.assertTrue(out["seam_tail_disconnected"])
        self.assertTrue(out["same_process_repeats"])
        self.assertTrue(out["budget_ok"])
        self.assertFalse(out["original_screening_5pct"]["candidate_claimed"])
        self.assertFalse(out["original_screening_5pct"][
            "aa15_release_claimed"])
        self.assertEqual(len(out["original_screening_5pct"]["pairs"]), 4)
        self.assertEqual(out["warnings"]["total_warning_events"], 0)
        self.assertEqual(out["aa_drift"]["host"]["aa_drift_ms"], 0.0)
        self.assertEqual(len(out["aa_drift"]["host"]["blocks"]), 2)

    def test_failed_batch_zero_valid_and_first_error(self):
        record = _record()
        record["passed"] = False
        record["valid"] = 0
        record["entries"] = []
        record["hosts"] = 1
        record["failure"] = {
            "reason": "late-first-sample", "message": "late",
            "type": "ValueError", "stage": "launch", "entry_index": 1,
            "hosts": 1, "secondary": [], "unknown_start": False,
            "clean": True, "partial": {
                "stage": "child",
                "pre_first_missing": {
                    "no-instance": 2, "no-positive-local": 1,
                    "events": [[10.0, "no-instance"],
                               [120.0, "no-instance"],
                               [240.0, "no-positive-local"]]},
                "post_first_missing": {
                    "no-instance": 0, "no-positive-local": 0,
                    "events": []},
                "first": 1200.0, "gapMs": None, "tailMs": None,
                "ready_wait_ms": 6001.0, "drained_wait_ms": None,
                "wallMs": None, "process_ms": None,
                "g_start_ms": None, "start_to_wait_ms": None,
                "sampler_stop_ms": None, "handoff_verify_ms": None,
                "x_send_ms": None, "proc_wait_return_ms": None,
                "summary_clock_ms": None,
                "ownerFailure": None,
            }}
        record["launches"] = record["launches"][:1]
        record["instant"] = record["instant"][:1]
        record["scan"] = {
            "quiet": _scan_rows(165, 1_100_000_000, busy=165)}
        out = verify25.validate_batch_record(record)
        self.assertFalse(out["passed"])
        self.assertEqual(out["valid_entries"], 0)
        self.assertIsNone(out["fp32_verbatim"])
        self.assertIsNone(out["seam_tail_disconnected"])
        self.assertIsNone(out["same_process_repeats"])
        self.assertIsNone(out["budget_ok"])
        self.assertIsNone(out["missing_measurements"])
        self.assertEqual(
            out["failure_partial"]["pre_first_missing"]["events"], 3)
        self.assertTrue(out["scan"]["available"])
        self.assertTrue(out["scan"]["quiet"]["terminal"])
        self.assertFalse(out["scan"]["quiet"]["passed"])
        self.assertFalse(out["original_screening_5pct"]["candidate_claimed"])
        # Missing failure details rejected.
        bad = copy.deepcopy(record)
        bad["failure"] = None
        with self.assertRaises(ValueError):
            verify25.validate_batch_record(bad)
        bad = copy.deepcopy(record)
        bad["failure"]["clean"] = False
        with self.assertRaises(ValueError):
            verify25.validate_batch_record(bad)
        bad = copy.deepcopy(record)
        bad["failure"].pop("unknown_start")
        with self.assertRaises(ValueError):
            verify25.validate_batch_record(bad)
        # A guard.stable rejection before instant has launch instant None,
        # never the previous arm's point.
        record = _record()
        record["passed"] = False
        record["valid"] = 0
        record["entries"] = []
        record["hosts"] = 0
        record["launches"] = [{
            "index": 0, "arm": "18", "mode": "exact",
            "phase": "qualification", "order": 0, "direction": None,
            "repeat_count": 1, "launch_checks": {
                "regular": [], "interim": [], "sensors": [],
                "final_instantaneous": None, "pre": None, "low": None,
                "complete": False},
            "instant": None, "complete": False, "error": "stop"}]
        record["instant"] = [None]
        record["failure"] = {
            "reason": "stop", "message": "stop", "type": "RuntimeError",
            "stage": "stable", "entry_index": 1, "hosts": 0,
            "secondary": ["original-secondary"], "unknown_start": False,
            "clean": True, "partial": None}
        record["scan"] = None
        out = verify25.validate_batch_record(record)
        self.assertFalse(out["passed"])
        self.assertEqual(out["launch"]["incomplete_launches"], 1)
        self.assertEqual(
            out["failure"]["secondary"], ["original-secondary"])

    def test_failed_scan_prefixes_and_empty_rejection(self):
        def failed_record(scan):
            record = _record()
            record["passed"] = False
            record["valid"] = 0
            record["entries"] = []
            record["hosts"] = 1
            record["launches"] = record["launches"][:1]
            record["instant"] = record["instant"][:1]
            record["failure"] = {
                "reason": "stop", "message": "stop",
                "type": "RuntimeError", "stage": "prescreen",
                "entry_index": 1, "hosts": 1, "secondary": [],
                "unknown_start": False, "clean": True, "partial": None}
            record["scan"] = scan
            return record

        quiet_prefix = {"quiet": _scan_rows(165, 1_100_000_000, busy=165)}
        out = verify25.validate_batch_record(
            failed_record(copy.deepcopy(quiet_prefix)))
        self.assertTrue(out["scan"]["available"])
        dense_prefix = {
            "quiet": _scan_rows(24, 1_100_000_000),
            "dense": _scan_rows(165, 1_100_000_000, busy=165)}
        out = verify25.validate_batch_record(
            failed_record(copy.deepcopy(dense_prefix)))
        self.assertTrue(out["scan"]["quiet"]["passed"])
        self.assertTrue(out["scan"]["dense"]["terminal"])
        self.assertFalse(out["scan"]["dense"]["passed"])
        full = _record()["scan"]
        out = verify25.validate_batch_record(
            failed_record(copy.deepcopy(full)))
        self.assertTrue(out["scan"]["quiet"]["passed"])
        self.assertTrue(out["scan"]["dense"]["passed"])
        self.assertTrue(out["scan"]["handoff"]["passed"])
        malformed = _scan_rows(3, 1_100_000_000)
        malformed[0][0], malformed[1][0] = malformed[1][0], malformed[0][0]
        for name, scan in [
            ("empty dict", {}),
            ("empty lists", {"quiet": [], "dense": [], "handoff": []}),
            ("empty quiet present",
             {"quiet": [], "dense": _scan_rows(165, 1_100_000_000,
                                               busy=165)}),
            ("dense only",
             {"dense": _scan_rows(165, 1_100_000_000, busy=165)}),
            ("handoff without dense",
             {"quiet": _scan_rows(24, 1_100_000_000),
              "handoff": _scan_rows(5, 5_500_000_000)}),
            ("malformed quiet",
             {"quiet": malformed}),
        ]:
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    verify25.validate_batch_record(
                        failed_record(copy.deepcopy(scan)))

    def test_record_counterexamples(self):
        base = _record()
        for name, fn in [
            ("missing entry", lambda r: r["entries"].pop()),
            ("missing warnings", lambda r: r.pop("warnings")),
            ("missing aa drift", lambda r: r.pop("aa_drift")),
            ("instant misalign",
             lambda r: r["instant"].__setitem__(0, {"smi": 1})),
            ("launch instant misalign",
             lambda r: r["launches"][0].update({"instant": {"smi": 1}})),
            ("guard complete false",
             lambda r: r["entries"][0]["launch_checks"].update(
                 {"complete": False})),
            ("pre mismatch",
             lambda r: r["entries"][0]["launch_checks"].update(
                 {"pre": 4501})),
            ("order swap",
             lambda r: r["entries"].__setitem__(
                 slice(0, 2), [r["entries"][1], r["entries"][0]])),
            ("direction wrong",
             lambda r: r["entries"][12].__setitem__("direction", "reverse")),
            ("screening missing pair",
             lambda r: r["original_screening_5pct"]["pairs"].pop()),
            ("all arms missing",
             lambda r: r["original_screening_5pct"]["all_arms"].pop()),
            ("screening duplicate",
             lambda r: r["original_screening_5pct"]["pairs"].append(
                 copy.deepcopy(
                     r["original_screening_5pct"]["pairs"][0]))),
            ("screening direction",
             lambda r: r["original_screening_5pct"]["pairs"][0].update(
                 {"direction": "reverse"})),
            ("screening order",
             lambda r: r["original_screening_5pct"]["pairs"][0].update(
                 {"v20_order": 999})),
            ("screening reduction",
             lambda r: r["original_screening_5pct"]["pairs"][0].update(
                 {"full_process_reduction": 0.5})),
            ("screening not separate",
             lambda r: r["original_screening_5pct"].update(
                 {"reported_separately": False})),
            ("aa15 claimed",
             lambda r: r["original_screening_5pct"].update(
                 {"aa15_release_claimed": True})),
            ("candidate claimed",
             lambda r: r["original_screening_5pct"].update(
                 {"candidate_claimed": True})),
            ("warnings mismatch",
             lambda r: r["warnings"].update({"total_warning_events": 1})),
            ("aa drift mismatch",
             lambda r: r["aa_drift"]["host"].update(
                 {"aa_drift_ms": 5.0})),
            ("v24 repeat count",
             lambda r: r["entries"][20]["stats"]["repeat_verification"].update(
                 {"repeat_count": 1})),
            ("missing reference binding",
             lambda r: r["entries"][0].pop("reference_binding")),
            ("reference binding family",
             lambda r: r["entries"][0]["reference_binding"].update(
                 {"family": "dynamic"})),
            ("reference binding lock",
             lambda r: r["entries"][0]["reference_binding"][
                 "lock_manifest"].update({"37/expected.bin": "0" * 64})),
            ("reference binding tile",
             lambda r: r["entries"][0]["reference_binding"].update(
                 {"tile_x": 13})),
            ("repeat block repeat count",
             lambda r: r["entries"][20].update({"repeat_count": 1})),
            ("normal repeat count",
             lambda r: r["entries"][12].update({"repeat_count": 3})),
            ("pin mismatch",
             lambda r: r["previous_check"].update({"pin": "x"})),
            ("missing build lock",
             lambda r: r.pop("build_lock")),
            ("repeat plan normal count",
             lambda r: r["repeat_plan"].update(
                 {"normal_repeat_count": 3})),
            ("repeat plan sequence",
             lambda r: r["repeat_plan"].update(
                 {"repeat_sequence": ["host", "device", "host", "device"]})),
            ("launch repeat count",
             lambda r: r["launches"][20].update({"repeat_count": 1})),
            ("clean false",
             lambda r: r.__setitem__("clean", False)),
            ("deadline",
             lambda r: r.__setitem__("elapsed", 901.0)),
            ("promotion",
             lambda r: r.__setitem__("promotion", True)),
            ("controls not approved",
             lambda r: r.__setitem__("controls_approved", False)),
            ("approved previous",
             lambda r: r["approved"].update({"previous": "g0a"})),
            ("tier1 previous check",
             lambda r: r.update({
                 "index": 1, "label": "g1a", "width": 512, "height": 512,
                 "arms": ["18", "20", "host", "device"],
                 "approved": {"index": 1, "previous": None}})),
        ]:
            with self.subTest(name=name):
                trial = copy.deepcopy(base)
                fn(trial)
                with self.assertRaises(ValueError):
                    verify25.validate_batch_record(trial)

    def test_schedule_order_balance_and_plan(self):
        for index in range(5):
            plan = verify25.batch_plan(index)
            schedule = plan["schedule"]
            non_repeat = [r for r in schedule if r["phase"] != "repeat"]
            self.assertEqual(
                len({(r["arm"], r["mode"], r["phase"], r["direction"])
                     for r in non_repeat}), len(non_repeat))
            for row in non_repeat:
                self.assertEqual(row["repeat_count"], 1)
            repeat = [r for r in schedule if r["phase"] == "repeat"]
            expected_sequence = (
                ["host", "host"] if index == 3
                else ["host", "device", "device", "host"])
            self.assertEqual([r["arm"] for r in repeat], expected_sequence)
            self.assertEqual(plan["repeat_sequence"], expected_sequence)
            for row in repeat:
                self.assertEqual(row["repeat_count"], 3)
                self.assertEqual(row["mode"], "exact")
                self.assertIsNone(row["direction"])
            normal = [r for r in schedule if r["phase"] == "normal"]
            arms = plan["arms"]
            self.assertEqual(
                [r["arm"] for r in normal],
                arms + list(reversed(arms)))
            self.assertEqual(
                [r["direction"] for r in normal],
                ["forward"] * len(arms) + ["reverse"] * len(arms))
            self.assertEqual(
                [r["order"] for r in schedule],
                list(range(len(schedule))))
        self.assertEqual(
            verify25.batch_plan(3)["arms"], ["20", "host"])
        self.assertEqual(verify25.batch_plan(3)["v24_arms"], ["host"])
        self.assertEqual(
            verify25.batch_plan(0)["expected_entries"], 24)
        self.assertEqual(
            verify25.batch_plan(3)["expected_entries"], 12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
