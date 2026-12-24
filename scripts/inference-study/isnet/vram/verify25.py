#!/usr/bin/env python3
"""DIR-26 verification helpers for the V24 new whole batch.

Pure Python, synthetic/static only: this module never starts a process,
compiles anything, loads a Vulkan device, writes files or uses the network.
It validates anonymous batch records produced by the coordinator gate:
- complete pre-start 4 regular + 40 interchecks + 4 sensors + DIR-26 dual
  final instantaneous readings/timestamps, 256 MiB spread and low check;
- pre-screen replay (busy prefix allowed, full-busy and out-of-order
  rejected) and child first/gap/tail samples, pre-first missing instances and
  measured 6 s + 1.45 s guard windows + whole-process time;
- V18 256 MiB cap separate from V20/V24 cumulative actual <= 4 MiB;
- V24 fixed 3 same-process repeats with per-repeat components and AA drift;
- balanced forward/reverse order, A/A and the separately reported original
  5% full-process screening for every arm and direction;
- FP32 bitwise proof with both sides of every seam, chunk-boundary both-side
  bands and tail bands, disconnected target-seam changes, and separate
  repeat verification arrays;
- failed batches have zero valid entries and preserve the first error and
  cleanup state; missing fields are rejected rather than defaulted to zero.
"""
from __future__ import annotations

import importlib.util
import hashlib
import json
import math
import os
from pathlib import Path
import sys

_HERE = Path(__file__).resolve().parent


def _vram_dir():
    env = os.environ.get("IIR24_VRAM_DIR")
    if env:
        path = Path(env)
        if (path / "iir11.py").is_file():
            return path
    if (_HERE / "iir11.py").is_file():
        return _HERE
    cwd = Path.cwd() / "scripts/inference-study/isnet/vram"
    if (cwd / "iir11.py").is_file():
        return cwd
    raise RuntimeError("IIR24_VRAM_DIR not set and cwd has no vram tree")


def _load_iir24():
    path = _HERE / "iir24" / "iir24.py"
    if not path.is_file():
        raise RuntimeError("missing delivered iir24 module")
    os.environ.setdefault("IIR24_VRAM_DIR", str(_vram_dir()))
    spec = importlib.util.spec_from_file_location(
        "_iir25_verify_target", str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load iir24.py from %s" % path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


iir24 = _load_iir24()

MIB = 1 << 20
GIB = 1 << 30
FLOOR_PROCESS = 4096
FLOOR_SCREEN = 4608
JITTER_LOCKED = 256
BUDGET_BYTES = 4 * MIB
REQUESTED_LIMIT = BUDGET_BYTES - 256 * 1024
V18_CAP = 256 * MIB
DISK_MIN_BYTES = 6 * GIB
REPEAT_FIXED = 3
EXPECTED_CHUNKS = {
    (37, 341): 1, (512, 512): 4, (1024, 1024): 23,
    (2048, 2048): 59, (1021, 1031): 22,
}
TIERS = ((37, 341), (512, 512), (1024, 1024), (2048, 2048), (1021, 1031))
MODES = ("exact", "reset-x", "reset-y")
BREAKDOWN_KEYS = {
    "version", "submissions", "fence_waits", "submit_to_wait_ms",
    "pure_wait_ms", "host_map_ms", "host_unmap_ms", "host_pack_ms",
    "host_unpack_ms", "host_map_calls", "host_unmap_calls",
    "host_pack_calls", "host_pack_bytes", "host_unpack_calls",
    "host_unpack_bytes", "host_components_ms", "write_transfer_bytes",
    "read_transfer_bytes", "total_transfer_bytes", "total_cost_ms",
    "stream_wall_ms", "stream_wall_available", "device_peak_bytes",
    "device_local_peak_bytes", "external_full_frame_bytes",
    "external_full_frame_measured", "total_device_plus_external_peak_bytes",
    "budget_bytes",
}
BREAKDOWN_MS = (
    "submit_to_wait_ms", "pure_wait_ms", "host_map_ms", "host_unmap_ms",
    "host_pack_ms", "host_unpack_ms", "host_components_ms",
    "total_cost_ms", "stream_wall_ms",
)
BREAKDOWN_INTS = (
    "submissions", "fence_waits", "host_map_calls", "host_unmap_calls",
    "host_pack_calls", "host_pack_bytes", "host_unpack_calls",
    "host_unpack_bytes", "write_transfer_bytes", "read_transfer_bytes",
    "total_transfer_bytes", "device_peak_bytes", "device_local_peak_bytes",
    "external_full_frame_bytes", "total_device_plus_external_peak_bytes",
    "budget_bytes",
)
GUARD_READY_MIN_MS = 6000.0
GUARD_READY_MAX_MS = 8000.0
GUARD_DRAIN_MIN_MS = 1450.0
GUARD_DRAIN_MAX_MS = 3000.0
DRIFT_WARN_FRACTION = 0.05
START_TO_WAIT_SCOPE = (
    "start_to_wait_ms is process start to the DIR10_DRAINED read "
    "(DRAINED timestamp, not X send or process exit)")
REFERENCE_FAMILY = {
    "18": "fixed", "20": "dynamic", "host": "dynamic", "device": "dynamic",
}
REFERENCE_BINDING_KEYS = {
    "arm", "mode", "width", "height", "family", "reference_file",
    "reference_sha256", "expected_file", "expected_sha256", "words",
    "tile_x", "tile_y", "chunk_rows", "lock_manifest",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def new_instant(instant_trace, before_count):
    """Return only a point appended by this arm, never a previous arm's point."""
    if type(instant_trace) is list and len(instant_trace) > before_count:
        return instant_trace[-1]
    return None


def _sha256_hex(value, name):
    check(type(value) is str and len(value) == 64 and
          all(ch in "0123456789abcdef" for ch in value),
          "invalid sha256: " + name)
    return value


def reference_binding(width, height, arm, mode, reference_bytes,
                      expected_bytes, lock_files, tile_x, tile_y,
                      chunk_rows, trusted_files=None):
    """Bind one FP32 proof to the locked independent CPU reference bytes."""
    check((width, height) in TIERS and mode in MODES, "reference geometry")
    check(arm in REFERENCE_FAMILY, "reference arm")
    check(type(reference_bytes) is bytes and type(expected_bytes) is bytes,
          "reference bytes")
    n = 12 * width * height
    check(len(reference_bytes) == n and len(expected_bytes) == n,
          "reference size")
    check(type(lock_files) is dict, "reference lock manifest")
    family = REFERENCE_FAMILY[arm]
    reference_file = "%d/%s/%s.bin" % (width, family, mode)
    expected_file = "%d/expected.bin" % width
    reference_sha256 = hashlib.sha256(reference_bytes).hexdigest()
    expected_sha256 = hashlib.sha256(expected_bytes).hexdigest()
    check(reference_file in lock_files and expected_file in lock_files,
          "reference missing from lock manifest")
    _sha256_hex(lock_files[reference_file], "lock reference")
    _sha256_hex(lock_files[expected_file], "lock expected")
    check(reference_sha256 == lock_files[reference_file],
          "reference bytes do not match lock manifest")
    check(expected_sha256 == lock_files[expected_file],
          "expected bytes do not match lock manifest")
    if trusted_files is not None:
        check(type(trusted_files) is dict, "trusted CPU files")
        check(reference_file in trusted_files and
              expected_file in trusted_files,
              "trusted CPU reference missing")
        check(_sha256_hex(trusted_files[reference_file], "trusted reference")
              == reference_sha256 and
              _sha256_hex(trusted_files[expected_file], "trusted expected")
              == expected_sha256,
              "reference bytes do not match trusted CPU binding")
    if mode == "exact":
        check(reference_bytes == expected_bytes,
              "exact reference must equal expected baseline")
    else:
        check(reference_bytes != expected_bytes,
              "reset reference must differ from exact baseline")
    if arm in ("host", "device"):
        plan = iir24.tile_plan(width, height, 85, arm)
        check(chunk_rows == plan["chunk_rows"],
              "V24 reference chunk_rows mismatch")
    else:
        check(chunk_rows is None, "baseline reference chunk_rows must be null")
    check(type(tile_x) is int and type(tile_y) is int and
          tile_x > 0 and tile_y > 0, "reference tile")
    return {
        "arm": arm, "mode": mode, "width": width, "height": height,
        "family": family,
        "reference_file": reference_file,
        "reference_sha256": reference_sha256,
        "expected_file": expected_file,
        "expected_sha256": expected_sha256,
        "words": 3 * width * height,
        "tile_x": tile_x, "tile_y": tile_y, "chunk_rows": chunk_rows,
        "lock_manifest": {
            reference_file: lock_files[reference_file],
            expected_file: lock_files[expected_file],
        },
    }


def validate_reference_binding(binding, width, height, arm, mode, tile_x,
                               tile_y, chunk_rows, proof,
                               trusted_files=None):
    check(type(binding) is dict, "missing reference binding")
    _keys(binding, REFERENCE_BINDING_KEYS, "reference binding")
    check(binding["arm"] == arm and binding["mode"] == mode and
          binding["width"] == width and binding["height"] == height,
          "reference binding geometry/arm/mode")
    family = REFERENCE_FAMILY[arm]
    check(binding["family"] == family, "reference family mismatch")
    reference_file = "%d/%s/%s.bin" % (width, family, mode)
    expected_file = "%d/expected.bin" % width
    check(binding["reference_file"] == reference_file and
          binding["expected_file"] == expected_file,
          "reference path mismatch")
    ref_sha = _sha256_hex(binding["reference_sha256"], "reference_sha256")
    exp_sha = _sha256_hex(binding["expected_sha256"], "expected_sha256")
    manifest = _keys(binding["lock_manifest"],
                     {reference_file, expected_file},
                     "reference lock manifest")
    check(manifest[reference_file] == ref_sha and
          manifest[expected_file] == exp_sha,
          "reference binding lock manifest mismatch")
    if trusted_files is not None:
        check(type(trusted_files) is dict, "trusted CPU files")
        check(reference_file in trusted_files and
              expected_file in trusted_files,
              "trusted CPU reference missing")
        check(_sha256_hex(trusted_files[reference_file],
                          "trusted reference") == ref_sha and
              _sha256_hex(trusted_files[expected_file],
                          "trusted expected") == exp_sha,
              "reference binding does not match trusted CPU binding")
    if mode == "exact":
        check(ref_sha == exp_sha,
              "exact reference digest differs from expected baseline")
    else:
        check(ref_sha != exp_sha,
              "reset reference digest equals exact baseline")
    check(binding["words"] == 3 * width * height == proof["words"],
          "reference binding words mismatch")
    check(binding["tile_x"] == tile_x and binding["tile_y"] == tile_y,
          "reference binding tile mismatch")
    if arm in ("host", "device"):
        plan = iir24.tile_plan(width, height, 85, arm)
        check(chunk_rows == plan["chunk_rows"] == binding["chunk_rows"],
              "reference binding chunk_rows mismatch")
    else:
        check(chunk_rows is None and binding["chunk_rows"] is None,
              "baseline reference binding chunk_rows must be null")
    return {
        "family": family,
        "reference_file": reference_file,
        "reference_sha256": ref_sha,
        "expected_file": expected_file,
        "expected_sha256": exp_sha,
        "words": binding["words"],
        "tile": [tile_x, tile_y],
        "chunk_rows": chunk_rows,
        "locked": True,
    }


def _is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _is_int(value):
    return type(value) is int


def _number(value, name, minimum=None, maximum=None, positive=False):
    if not _is_number(value):
        raise ValueError("missing/invalid measurement: %s" % name)
    if positive and value <= 0:
        raise ValueError("invalid measurement: %s" % name)
    if minimum is not None and value < minimum:
        raise ValueError("invalid measurement: %s" % name)
    if maximum is not None and value > maximum:
        raise ValueError("invalid measurement: %s" % name)
    return value


def _integer(value, name, minimum=None, maximum=None):
    if not _is_int(value):
        raise ValueError("missing/invalid measurement: %s" % name)
    if minimum is not None and value < minimum:
        raise ValueError("invalid measurement: %s" % name)
    if maximum is not None and value > maximum:
        raise ValueError("invalid measurement: %s" % name)
    return value


def _bool(value, name):
    if type(value) is not bool:
        raise ValueError("missing/invalid boolean: %s" % name)
    return value


def _keys(obj, keys, name):
    if type(obj) is not dict or set(obj) != set(keys):
        raise ValueError("missing/mismatched fields: %s" % name)
    return obj


def _close(a, b, scale=1.0, tol=1e-5):
    return abs(a - b) <= tol * max(1.0, abs(scale), abs(a), abs(b))


# ---------------------------------------------------------------------------
# Pre-start 4+40 + dual instantaneous and sensors
# ---------------------------------------------------------------------------

def validate_locked_prestart(locked, final_instantaneous, low,
                             floor=FLOOR_PROCESS, jitter=JITTER_LOCKED):
    """Validate the complete pre-launch record.

`final_instantaneous` retains both DIR-26 readings and timestamps:
    {"smi", "nvml", "smiNs", "nvmlNs"}.  All regular, all 40 interim and the
    min(smi, nvml) instantaneous values stay within the 256 MiB spread; the
    instant must be at or after the 4th regular point; sensors require
    disk > 6 GiB; `low` must equal min(last regular free, instant).
    """
    _keys(locked, {"regular", "interim", "sensors"}, "pre-start record")
    regular = locked["regular"]
    interim = locked["interim"]
    sensors = locked["sensors"]
    check(type(regular) is list and len(regular) == 4,
          "missing pre-start 4 regular points")
    check(type(interim) is list and len(interim) == 40,
          "missing pre-start 40 interchecks")
    check(type(sensors) is list and len(sensors) == 4,
          "missing pre-start 4 sensor entries")
    _keys(final_instantaneous,
          {"smi", "nvml", "smiNs", "nvmlNs"}, "final instantaneous")
    smi = _integer(final_instantaneous["smi"], "instant.smi", floor, 8192)
    nvml = _integer(final_instantaneous["nvml"], "instant.nvml", floor, 8192)
    smi_ns = _integer(final_instantaneous["smiNs"], "instant.smiNs", 0,
                      900 * 10 ** 9)
    nvml_ns = _integer(final_instantaneous["nvmlNs"], "instant.nvmlNs",
                       0, 900 * 10 ** 9)
    check(smi_ns <= nvml_ns, "final instantaneous clock order")
    previous = 0.0
    levels = []
    for index, row in enumerate(regular):
        check(type(row) is list and len(row) == 8,
              "missing/invalid regular pre-start point %d" % index)
        stamp, free, gpu, temp, ac, disk, clear, cpu = row
        _number(stamp, "regular stamp", 0, 900000)
        cadence_low = (0, 5000, 5000, 1)[index]
        check(cadence_low <= stamp - previous <= 7000,
              "regular pre-start cadence %d" % index)
        previous = stamp
        _integer(free, "regular free", floor, 8192)
        _integer(gpu, "regular gpu", 0, 100)
        _number(temp, "regular temp", 1, 84)
        check(gpu < 30, "regular gpu busy")
        check(ac is True and disk is True and clear is True,
              "regular status flags")
        check(_is_number(cpu) and 0 <= cpu < 40, "regular external cpu")
        levels.append(free)
    instant = min(smi, nvml)
    check((regular[-1][0] - 0.5) * 10 ** 6 <= smi_ns,
          "final instantaneous before 4th point")
    last_stamp = 0
    for index, entry in enumerate(interim):
        check(type(entry) is list and len(entry) == 5,
              "missing interim intercheck %d" % index)
        pair, seq, stamp, free, fault = entry
        _integer(pair, "interim pair", 1, 2)
        _integer(seq, "interim seq", 1, 20)
        check(pair == 1 + index // 20 and seq == 1 + index % 20,
              "interim intercheck order %d" % index)
        _integer(stamp, "interim stamp", 0, 900 * 10 ** 9)
        low_bound = max(last_stamp + 1,
                        regular[pair - 1][0] * 10 ** 6 - 500000)
        high_bound = regular[pair][0] * 10 ** 6 + 500000
        check(low_bound <= stamp <= high_bound,
              "interim intercheck timing %d" % index)
        last_stamp = stamp
        _integer(free, "interim free", floor, 8192)
        check(fault is None, "interim intercheck fault %d" % index)
        levels.append(free)
    check(interim[-1][2] < smi_ns,
          "final instantaneous before last intercheck")
    for index, entry in enumerate(sensors):
        check(type(entry) is list and len(entry) == 4,
              "missing sensor entry %d" % index)
        seq, clock, power, disk_free = entry
        check(seq == index + 1, "sensor sequence %d" % index)
        for value in (clock, power):
            if value is not None:
                _integer(value, "sensor clock/power", 1, 2 ** 32)
        _integer(disk_free, "sensor disk free", 1, 2 ** 63)
        check(disk_free > DISK_MIN_BYTES, "sensor disk <= 6 GiB")
    levels.append(instant)
    spread = max(levels) - min(levels)
    check(spread <= jitter, "pre-start 4+40+instantaneous spread")
    _integer(low, "pre-start low")
    check(low == min(regular[-1][1], instant), "pre-start low mismatch")
    return {
        "regular_points": 4,
        "interim_checks": 40,
        "sensor_entries": 4,
        "final_instantaneous": dict(final_instantaneous),
        "instantaneous_min": instant,
        "low": low,
        "spread_mib": spread,
        "min_free": min(levels),
        "disk_free_min": min(entry[3] for entry in sensors),
    }


# ---------------------------------------------------------------------------
# Pre-screen replay (faithful earliest-window semantics)
# ---------------------------------------------------------------------------

def _scan_point(row):
    check(type(row) is list and len(row) == 9, "invalid scan point")
    stamp, free, gpu, temp, ac, disk, clear, cpu, locked = row
    _integer(stamp, "scan stamp", 0, 900 * 10 ** 9)
    _integer(free, "scan free", 1536, 8192)
    _integer(gpu, "scan gpu", 0, 100)
    _number(temp, "scan temp", 1, 84)
    check(ac is disk is clear is locked is True, "scan status flags")
    check(_is_number(cpu) and 0 <= cpu <= 100, "scan cpu")
    return stamp, free, gpu, temp, cpu


def validate_scan(rows, kind, limit, require_terminal=True):
    """Replay the earliest quiet/dense/handoff window without resampling.

    Busy prefixes are allowed because only the trailing window must qualify;
    an all-busy window, out-of-order timestamps, cadence errors or rows after
    the terminal point are rejected.  `require_terminal=False` is only for
    failed-prefix records and still rejects malformed/out-of-order rows.
    """
    check(kind in ("quiet", "dense", "handoff"), "scan kind")
    _integer(limit, "scan limit", 1)
    check(type(rows) is list, "missing scan rows")
    if not rows:
        if require_terminal:
            raise ValueError("incomplete scan")
        return {"passed": False, "rows": 0, "terminal": False}
    dense = kind == "dense"
    short = kind in ("quiet", "dense")
    previous = 0
    collected = []
    terminal = False
    passed = False
    for index, row in enumerate(rows):
        stamp, free, gpu, temp, cpu = _scan_point(row)
        delta = stamp - previous
        lower = ((1 if short else 5) * 10 ** 9) if index else 0
        upper = (2 if short else 7) * 10 ** 9
        check(lower <= delta <= upper, "scan cadence")
        previous = stamp

        def ok(point):
            return (point[1] >= (4096 if dense else limit) and
                    point[2] < (15 if short else 30) and
                    point[7] < (30 if short else 40))

        if short:
            window = rows[max(0, index - (11 if dense else 23)):index + 1]
            levels = [point[1] for point in window]
            passed = (len(window) == (12 if dense else 24) and
                      all(ok(point) for point in window) and
                      max(levels) - min(levels) <= (256 if dense else 128)
                      and stamp <= 180 * 10 ** 9)
            if passed or stamp >= 180 * 10 ** 9:
                terminal = index + 1 == len(rows)
                if require_terminal:
                    check(terminal, "scan post-terminal rows")
                return {"passed": bool(passed), "rows": len(rows),
                        "terminal": terminal}
        else:
            if not collected:
                passed = (index >= 2 and
                          all(ok(point) for point in rows[index - 2:index + 1]))
                if passed:
                    collected = [list(point)
                                 for point in rows[index - 2:index + 1]]
                    passed = False
            else:
                collected.append(row)
                passed = len(collected) == 5
            if collected:
                levels = [point[1] for point in collected]
                check(ok(row) and
                      max(point[7] for point in collected) < 30 and
                      max(levels) - min(levels) <= 256, "handoff")
            if passed or (not collected and stamp >= 180 * 10 ** 9):
                terminal = index + 1 == len(rows)
                if require_terminal:
                    check(terminal, "scan post-terminal rows")
                return {"passed": bool(passed), "rows": len(rows),
                        "terminal": terminal}
    if require_terminal:
        raise ValueError("incomplete scan")
    return {"passed": False, "rows": len(rows), "terminal": False}


def validate_prescreen(scan, require_terminal=True):
    _keys(scan, {"quiet", "dense", "handoff"}, "scan")
    result = {
        "quiet": validate_scan(scan["quiet"], "quiet", FLOOR_SCREEN,
                               require_terminal),
        "dense": validate_scan(scan["dense"], "dense", 4096,
                               require_terminal),
        "handoff": validate_scan(scan["handoff"], "handoff", FLOOR_SCREEN,
                                 require_terminal),
    }
    if require_terminal:
        for key in ("quiet", "dense", "handoff"):
            check(result[key]["passed"] is True, "pre-screen not eligible")
    return result


def _validate_scan(scan, *args, **kwargs):
    """Compatibility wrapper for the reworked pre-screen validator."""
    if isinstance(scan, dict) and {"quiet", "dense", "handoff"} <= set(scan):
        return validate_prescreen(
            scan, kwargs.pop("require_terminal", True))
    if len(args) >= 2:
        return validate_scan(scan, args[0], args[1],
                             kwargs.pop("require_terminal", True))
    if len(args) == 1 and args[0] in ("quiet", "dense", "handoff"):
        return validate_scan(scan, args[0], FLOOR_SCREEN,
                             kwargs.pop("require_terminal", True))
    raise ValueError("invalid scan call")


def validate_failed_prescreen(scan):
    """Validate a failed batch pre-screen record.

    A real quiet or dense terminal prefix (or a complete eligible scan when
    the failure happened after pre-screen) is allowed.  Empty dicts/lists are
    rejected: empty entries must not stand in for a successful phase.
    """
    if scan is None:
        return {"available": False, "quiet": None, "dense": None,
                "handoff": None}
    check(type(scan) is dict, "failed scan must be a dict or null")
    check(set(scan) <= {"quiet", "dense", "handoff"}, "failed scan keys")
    if not scan:
        raise ValueError("empty failed scan cannot stand for success")
    for key, rows in scan.items():
        check(type(rows) is list and len(rows) > 0,
              "empty failed scan entry: " + key)
    quiet = scan.get("quiet")
    dense = scan.get("dense")
    handoff = scan.get("handoff")
    quiet_info = dense_info = handoff_info = None
    if quiet is not None:
        quiet_info = validate_scan(quiet, "quiet", FLOOR_SCREEN,
                                   require_terminal=False)
    if dense is not None:
        check(quiet_info is not None and quiet_info["passed"] is True,
              "dense prefix without eligible quiet")
        dense_info = validate_scan(dense, "dense", 4096,
                                   require_terminal=False)
    if handoff is not None:
        check(quiet_info is not None and quiet_info["passed"] is True and
              dense_info is not None and dense_info["passed"] is True,
              "handoff prefix without eligible quiet/dense")
        handoff_info = validate_scan(handoff, "handoff", FLOOR_SCREEN,
                                     require_terminal=False)
    return {"available": True, "quiet": quiet_info, "dense": dense_info,
            "handoff": handoff_info}


# ---------------------------------------------------------------------------
# Child process sample, first/gap/tail warnings and measured guard windows
# ---------------------------------------------------------------------------

def validate_child_sample(row, launch_checks, sample, floor=FLOOR_PROCESS):
    check(type(row) is dict, "missing process row")
    check(type(sample) is dict, "missing process sample")
    _keys(launch_checks, {
        "regular", "interim", "sensors", "final_instantaneous", "pre", "low",
        "complete"}, "launch checks")
    check(launch_checks["complete"] is True, "incomplete pre-start record")
    pre = _integer(launch_checks["pre"], "pre-start pre")
    low = _integer(launch_checks["low"], "pre-start low")
    check(pre == low, "pre-start pre/low mismatch")
    locked = validate_locked_prestart(
        {key: launch_checks[key]
         for key in ("regular", "interim", "sensors")},
        launch_checks["final_instantaneous"], low, floor=floor)
    instant = min(launch_checks["final_instantaneous"]["smi"],
                  launch_checks["final_instantaneous"]["nvml"])
    required_row = {
        "first", "first_late", "gapMs", "gap_late", "tailMs", "tail_late",
        "pre_first_missing", "post_first_missing", "sample", "coverage",
        "windows", "wallMs", "postExit", "ready_wait_ms",
        "drained_wait_ms", "guard_windows_ms", "process_ms", "warnings",
        "g_start_ms", "start_to_wait_ms", "start_to_wait_scope",
        "sampler_stop_ms", "handoff_verify_ms",
        "x_send_ms", "proc_wait_return_ms", "summary_clock_ms",
        "sample_times_ms", "window_cutoff_ms", "ownerFailure",
    }
    check(required_row <= set(row), "missing process row fields")
    check(row["ownerFailure"] is None, "owner failure on passed child")
    check(_is_number(row["first"]), "missing-first-sample")
    first = _number(row["first"], "first", positive=True)
    if first > 1000:
        raise ValueError("late-first-sample")
    _bool(row["first_late"], "first_late")
    check(row["first_late"] is (first > 250), "first warning mismatch")
    required_sample = {
        "preflightFree", "free", "samples", "peak", "gapMs", "elapsedSec",
        "extCpuBusyPct", "shared", "working", "acPower", "adapters",
    }
    missing = required_sample - set(sample)
    check(not missing, "missing-measurement: %s" % sorted(missing))
    for key in required_sample:
        check(sample[key] is not None, "missing-measurement: %s" % key)
    preflight = _integer(sample["preflightFree"], "preflightFree", floor,
                         8192)
    check(preflight == low, "pre-start final instantaneous mismatch")
    free = _integer(sample["free"], "free", 1536, 8192)
    samples = _integer(sample["samples"], "samples", 30)
    _number(sample["peak"], "peak", 0, 6144, positive=True)
    _number(sample["working"], "working", 0, 6144, positive=True)
    _number(sample["shared"], "shared", 0, 2048)
    gap = _number(sample["gapMs"], "gapMs", positive=True)
    if gap > 1000:
        raise ValueError("missing-measurement: gapMs late")
    _bool(row["gap_late"], "gap_late")
    check(row["gapMs"] == sample["gapMs"], "gapMs row mismatch")
    check(row["gap_late"] is (gap > 250), "gap warning mismatch")
    elapsed = _number(sample["elapsedSec"], "elapsedSec", positive=True,
                      maximum=100)
    cpu = _number(sample["extCpuBusyPct"], "extCpuBusyPct", 0)
    check(cpu < 40, "external cpu")
    check(sample["acPower"] is True and sample["adapters"] == 1,
          "power/adapter")
    coverage = row["coverage"]
    check(type(coverage) is list and len(coverage) == 2 and
          all(_is_int(value) for value in coverage), "missing coverage")
    ticks, owner = coverage
    check(ticks + 2 <= owner <= 2 * ticks + 1, "coverage")
    windows = row["windows"]
    check(type(windows) is list and len(windows) == 2,
          "missing ready/drained windows")
    for count, span in windows:
        _integer(count, "window points", 5)
        _number(span, "window span", 550, 1000)
    tail = _number(row["tailMs"], "tailMs", positive=True)
    if tail > 1000:
        raise ValueError("late-tail-sample")
    _bool(row["tail_late"], "tail_late")
    check(row["tail_late"] is (tail > 250), "tail warning mismatch")
    pre_first = _keys(row["pre_first_missing"],
                      {"no-instance", "no-positive-local", "events"},
                      "pre-first missing")
    counts = {
        "no-instance": _integer(pre_first["no-instance"],
                                "no-instance", 0),
        "no-positive-local": _integer(pre_first["no-positive-local"],
                                      "no-positive-local", 0),
    }
    events = pre_first["events"]
    check(type(events) is list, "missing pre-first events")
    observed = {"no-instance": 0, "no-positive-local": 0}
    previous_when = -1.0
    for event in events:
        check(type(event) is list and len(event) == 2,
              "invalid pre-first event")
        when, reason = event
        check(reason in observed, "invalid pre-first reason")
        _number(when, "pre-first event time", 0)
        check(when > previous_when, "pre-first event order")
        check(when < first, "pre-first event after first sample")
        previous_when = when
        observed[reason] += 1
    check(counts == observed, "pre-first missing count mismatch")
    check(ticks == samples + counts["no-instance"] +
          counts["no-positive-local"],
          "ticks != samples + pre-first missing")
    post_first = _keys(row["post_first_missing"],
                       {"no-instance", "no-positive-local", "events"},
                       "post-first missing")
    post_counts = {
        "no-instance": _integer(post_first["no-instance"],
                                "post no-instance", 0),
        "no-positive-local": _integer(post_first["no-positive-local"],
                                      "post no-positive-local", 0),
    }
    post_events = post_first["events"]
    check(type(post_events) is list, "missing post-first events")
    post_observed = {"no-instance": 0, "no-positive-local": 0}
    for event in post_events:
        check(type(event) is list and len(event) == 2,
              "invalid post-first event")
        when, reason = event
        check(reason in post_observed, "invalid post-first reason")
        _number(when, "post-first event time", 0)
        post_observed[reason] += 1
    check(post_counts == post_observed, "post-first missing count mismatch")
    check(post_counts["no-instance"] == 0 and
          post_counts["no-positive-local"] == 0 and not post_events,
          "post-first missing measurement")
    warnings = _keys(row["warnings"],
                     {"first", "gap", "tail", "count"}, "warnings")
    for key, value in (("first", first > 250), ("gap", gap > 250),
                       ("tail", tail > 250)):
        _bool(warnings[key], "warning." + key)
        check(warnings[key] is value, "warning mismatch: " + key)
    expected_count = int(first > 250) + int(gap > 250) + int(tail > 250)
    check(warnings["count"] == expected_count, "warning count mismatch")
    ready = _number(row["ready_wait_ms"], "ready_wait_ms",
                    GUARD_READY_MIN_MS, GUARD_READY_MAX_MS)
    drained = _number(row["drained_wait_ms"], "drained_wait_ms",
                      GUARD_DRAIN_MIN_MS, GUARD_DRAIN_MAX_MS)
    guard = _keys(row["guard_windows_ms"],
                  {"ready_after_ms", "drained_after_ms", "total_ms",
                   "measured_in_host", "owner"}, "guard windows")
    check(guard["ready_after_ms"] == ready and
          guard["drained_after_ms"] == drained and
          guard["total_ms"] == ready + drained and
          guard["measured_in_host"] is False and
          guard["owner"] == "coordinator_external_measurement",
          "guard window record mismatch")
    wall = _number(row["wallMs"], "wallMs", positive=True)
    process_ms = _number(row["process_ms"], "process_ms", positive=True,
                         maximum=100001)
    g_start = _number(row["g_start_ms"], "g_start_ms", positive=True)
    start_wait = _number(row["start_to_wait_ms"], "start_to_wait_ms",
                         positive=True)
    check(row["start_to_wait_scope"] == START_TO_WAIT_SCOPE,
          "start_to_wait_ms scope label")
    sampler_stop = _number(row["sampler_stop_ms"], "sampler_stop_ms",
                           positive=True)
    handoff_verify = _number(row["handoff_verify_ms"],
                             "handoff_verify_ms", positive=True)
    x_send = _number(row["x_send_ms"], "x_send_ms", positive=True)
    wait_return = _number(row["proc_wait_return_ms"],
                          "proc_wait_return_ms", positive=True,
                          maximum=100001)
    summary_clock = _number(row["summary_clock_ms"], "summary_clock_ms",
                            positive=True, maximum=100001)
    check(start_wait > g_start, "start_to_wait clock order")
    check(abs((start_wait - g_start) - wall) <= 1e-6,
          "G-to-DRAINED wall clock mismatch")
    check(start_wait >= ready + wall,
          "start-to-wait before ready+wall")
    check(sampler_stop >= start_wait + drained,
          "sampler stop before DRAINED wait")
    check(handoff_verify >= sampler_stop,
          "ownership handoff verify before sampler stop")
    check(x_send >= handoff_verify,
          "X send before ownership handoff verify")
    check(wait_return >= x_send,
          "proc.wait return before X send")
    check(summary_clock >= wait_return,
          "summary clock before proc.wait return")
    times = row["sample_times_ms"]
    check(type(times) is list and len(times) == samples,
          "per-point relative sample times")
    previous = None
    for when in times:
        _number(when, "sample relative time", 0)
        if previous is not None:
            check(when > previous, "sample relative time order")
        previous = when
    check(abs(times[0] - first) <= 1e-9,
          "first relative time mismatch")
    recomputed_gap = max(
        b - a for a, b in zip(times, times[1:]))
    check(abs(recomputed_gap - gap) <= 1e-6,
          "gapMs not recomputable from sample times")
    if recomputed_gap > 1000:
        raise ValueError("missing-measurement: gapMs late")
    check(abs(tail - (wait_return - times[-1])) <= 1e-6,
          "tailMs must use the proc.wait return point")
    if tail > 1000:
        raise ValueError("late-tail-sample")
    cutoffs = row["window_cutoff_ms"]
    check(type(cutoffs) is list and len(cutoffs) == 2,
          "window cutoffs")
    _number(cutoffs[0], "ready window cutoff", 0)
    _number(cutoffs[1], "drained window cutoff", 0)
    check(cutoffs[1] > cutoffs[0], "window cutoff order")
    check(ready <= cutoffs[0] <= g_start,
          "ready window cutoff outside ready/g_start")
    check(start_wait + drained <= cutoffs[1] <= sampler_stop,
          "drained window cutoff outside drained/sampler stop")
    check(times[-1] <= sampler_stop,
          "last sample after sampler stop")
    for i, cutoff in enumerate(cutoffs):
        win = [t for t in times if cutoff - 1000 <= t <= cutoff]
        span = win[-1] - win[0] if len(win) >= 2 else 0.0
        check(len(win) >= 5 and 550 <= span <= 1000,
              "window recomputation")
        check(windows[i][0] == len(win) and
              abs(windows[i][1] - span) <= 1e-6,
              "window record mismatch")
    check(abs(process_ms - 1000.0 * elapsed) <= 0.01,
          "process whole mismatch")
    check(abs(process_ms - round(process_ms)) <= 1e-6,
          "original full-process 1ms basis")
    check(abs(process_ms - summary_clock) <= 1.0,
          "process/summary monotonic clock mismatch")
    check(ready + drained + wall <= process_ms + 1.0,
          "process bounds")
    post = _integer(row["postExit"], "postExit", 1536, 8192)
    if "checks" in row:
        check(row["checks"] == launch_checks["regular"],
              "launch checks registration mismatch")
    if "instant" in row:
        check(row["instant"] == launch_checks["final_instantaneous"],
              "entry instant mismatch")
    return {
        "first_ms": float(first),
        "first_late": first > 250,
        "gap_ms": float(gap),
        "gap_late": gap > 250,
        "tail_ms": float(tail),
        "tail_late": tail > 250,
        "warnings_count": expected_count,
        "pre_first_missing": {
            "no-instance": counts["no-instance"],
            "no-positive-local": counts["no-positive-local"],
            "events": len(events),
        },
        "post_first_missing": {
            "no-instance": post_counts["no-instance"],
            "no-positive-local": post_counts["no-positive-local"],
            "events": len(post_events),
        },
        "samples": samples,
        "ticks": ticks,
        "ownerFailure": row["ownerFailure"],
        "owner_checks": owner,
        "preflight_free": preflight,
        "final_instantaneous": dict(
            launch_checks["final_instantaneous"]),
        "instantaneous_min": instant,
        "free_min": free,
        "peak_mib": float(sample["peak"]),
        "shared_mib": float(sample["shared"]),
        "working_mib": float(sample["working"]),
        "ready_wait_ms": ready,
        "drained_wait_ms": drained,
        "guard_windows_ms": dict(guard),
        "wall_ms": float(wall),
        "g_start_ms": float(g_start),
        "start_to_wait_ms": float(start_wait),
        "start_to_wait_scope": row["start_to_wait_scope"],
        "sampler_stop_ms": float(sampler_stop),
        "handoff_verify_ms": float(handoff_verify),
        "x_send_ms": float(x_send),
        "proc_wait_return_ms": float(wait_return),
        "summary_clock_ms": float(summary_clock),
        "process_ms": process_ms,
        "post_exit": post,
        "prestart": locked,
    }


# ---------------------------------------------------------------------------
# Baseline expectations and validation (V18 256 MiB, V20 cumulative 4 MiB)
# ---------------------------------------------------------------------------

def _align(value):
    return ((value + 15) // 16) * 16


def baseline_expect(arm, width, height):
    check(arm in ("18", "20"), "baseline arm")
    check((width, height) in TIERS, "geometry")
    check(not (arm == "18" and (width, height) == (2048, 2048)),
          "V18 2048x2048 excluded by 256 MiB cap")
    p = 12 * width * height
    side = max(width, height) * 72
    tx, ty = 12, 85
    if arm == "20" and width != 37:
        def streaming(t):
            tile = 12 * max(t * height, t * width)
            return 96 + 2 * tile + side + 96 + 4 * _align(tile)
        tx = ty = max(
            i for i in range(1, min(width, height))
            if streaming(i) <= 4 * MIB - (256 << 10))
    nx = (width + tx - 1) // tx
    ny = (height + ty - 1) // ty
    commands = 2 * (nx + ny)
    if arm == "18":
        req = [96, p, p, p, side, 96 + 2 * _align(p), _align(p)]
        upload, readback = 2 * p + 96, p
        submissions = 1
        barriers = commands + 3
        copies = 4
        unpack_calls = 1
        external = None
        cap = V18_CAP
        requested_limit = V18_CAP
    else:
        tile = 12 * max(tx * height, ty * width)
        req = [96, tile, tile, side, 96 + 2 * _align(tile),
               2 * _align(tile)]
        upload, readback = 5 * p + 96, 4 * p
        submissions = commands - 2 * (nx // 2) - ny // 2
        barriers = 4 * commands
        copies = 2 * commands + ny + 1
        unpack_calls = commands
        external = 3 * p
        cap = BUDGET_BYTES
        requested_limit = REQUESTED_LIMIT
    x_seams = list(range(tx, width, tx))
    y_seams = list(range(ty, height, ty))
    return {
        "arm": arm,
        "tile_x": tx, "tile_y": ty,
        "x_tiles": nx, "y_tiles": ny,
        "x_tail": width - (nx - 1) * tx,
        "y_tail": height - (ny - 1) * ty,
        "x_seams": x_seams, "y_seams": y_seams,
        "req": req,
        "request_total": sum(req),
        "commands": commands,
        "submissions": submissions,
        "fence_waits": submissions,
        "barriers": barriers,
        "copies": copies,
        "upload_bytes": upload,
        "readback_bytes": readback,
        "total_transfer_bytes": upload + readback,
        "host_unpack_calls": unpack_calls,
        "host_unpack_bytes": readback,
        "external_full_frame_bytes": external,
        "cap_bytes": cap,
        "requested_limit_bytes": requested_limit,
        "serialization_bytes": p,
    }


def validate_baseline_stats(stats, width, height, arm, mode):
    check(arm in ("18", "20"), "baseline arm")
    check(type(stats) is dict, "missing baseline stats")
    required_top = {
        "result", "mode", "width", "height", "strip_rows", "flags",
        "active_mask", "fused_fma", "output_count", "output_bytes",
        "tile_x", "tile_y", "x_tiles", "y_tiles", "x_tail", "y_tail",
        "x_seams", "y_seams", "upload_bytes", "readback_bytes",
        "total_transfer_bytes", "commands", "barriers", "submissions",
        "device_memory_peak_bytes", "device_local_peak_bytes",
        "allocation_count", "allocs", "dir21_breakdown", "timing",
    }
    if arm == "20":
        required_top |= {
            "fence_waits", "copies", "map_calls", "unmap_calls",
            "host_pack_calls", "host_pack_bytes", "host_unpack_calls",
            "host_unpack_bytes", "external_full_frame_bytes",
            "total_device_plus_external_peak_bytes", "budget_bytes",
        }
    missing_top = required_top - set(stats)
    check(not missing_top, "missing baseline fields: %s" % sorted(
        missing_top))
    expected = baseline_expect(arm, width, height)
    check(stats.get("result") == "ok" and stats.get("mode") == mode,
          "baseline mode/result")
    check((stats.get("width"), stats.get("height"),
           stats.get("strip_rows")) == (width, height, 85),
          "baseline geometry")
    check(stats.get("flags") == 15 and stats.get("active_mask") == 7 and
          stats.get("fused_fma") is True, "baseline flags")
    check(stats.get("output_count") == 3 * width * height and
          stats.get("output_bytes") == 12 * width * height,
          "baseline output shape")
    for key in ("tile_x", "tile_y", "x_tiles", "y_tiles", "x_tail",
                "y_tail"):
        check(stats.get(key) == expected[key], "baseline " + key)
    check(stats.get("x_seams") == expected["x_seams"] and
          stats.get("y_seams") == expected["y_seams"], "baseline seams")
    check(stats.get("upload_bytes") == expected["upload_bytes"] and
          stats.get("readback_bytes") == expected["readback_bytes"] and
          stats.get("total_transfer_bytes") ==
          expected["total_transfer_bytes"], "baseline transfer")
    check(stats.get("commands") == expected["commands"] and
          stats.get("barriers") == expected["barriers"] and
          stats.get("submissions") == expected["submissions"],
          "baseline schedule counts")
    allocs = stats.get("allocs")
    check(type(allocs) is list and len(allocs) > 0 and
          stats.get("allocation_count") == len(allocs),
          "baseline allocations")
    actual_values = []
    requested_values = []
    local_sum = 0
    total = 0
    for alloc in allocs:
        _keys(alloc, {
            "purpose", "requested_bytes", "allocation_bytes",
            "memory_type_index", "heap_index", "device_local",
            "active_bytes_after", "peak_bytes_after",
            "active_local_after", "peak_local_after"}, "baseline alloc")
        requested = _integer(alloc["requested_bytes"],
                             "allocation requested", 1)
        actual = _integer(alloc["allocation_bytes"],
                          "allocation actual", requested)
        _bool(alloc["device_local"], "allocation device_local")
        total += actual
        requested_values.append(requested)
        actual_values.append(actual)
        if alloc["device_local"] is True:
            local_sum += actual
        check(alloc["active_bytes_after"] == total and
              alloc["peak_bytes_after"] == total and
              alloc["active_local_after"] == local_sum and
              alloc["peak_local_after"] == local_sum,
              "baseline allocation cumulative")
    check(sorted(requested_values) == sorted(expected["req"]),
          "baseline requested list")
    check(expected["request_total"] <= expected["requested_limit_bytes"],
          "baseline requested over limit")
    check(total == stats.get("device_memory_peak_bytes") and
          local_sum == stats.get("device_local_peak_bytes"),
          "baseline allocation peaks")
    check(total <= expected["cap_bytes"],
          "baseline cumulative actual cap")
    breakdown = stats.get("dir21_breakdown")
    _keys(breakdown, BREAKDOWN_KEYS, "baseline breakdown")
    check(breakdown["version"] == arm, "baseline breakdown version")
    if arm == "20":
        check(total <= BUDGET_BYTES, "V20 cumulative actual over 4 MiB")
        check(stats.get("budget_bytes") == BUDGET_BYTES,
              "V20 budget field")
        check(stats.get("external_full_frame_bytes") ==
              expected["external_full_frame_bytes"], "V20 external arrays")
        check(stats.get("total_device_plus_external_peak_bytes") ==
              total + expected["external_full_frame_bytes"],
              "V20 device+external peak")
        check(breakdown["budget_bytes"] == BUDGET_BYTES,
              "V20 breakdown budget")
        check(stats.get("fence_waits") == expected["fence_waits"],
              "V20 fence waits")
        check(stats.get("copies") == expected["copies"],
              "V20 copies")
        check(breakdown["host_unpack_calls"] ==
              expected["host_unpack_calls"] and
              breakdown["host_unpack_bytes"] ==
              expected["host_unpack_bytes"],
              "V20 unpack counts")
    else:
        check(breakdown["budget_bytes"] == V18_CAP,
              "V18 breakdown budget")
        check(breakdown["external_full_frame_bytes"] == 0,
              "V18 external arrays")
        check(breakdown["total_device_plus_external_peak_bytes"] == total,
              "V18 device+external peak")
        if "external_full_frame_bytes" in stats:
            check(stats["external_full_frame_bytes"] == 0,
                  "V18 top-level external arrays")
        if "total_device_plus_external_peak_bytes" in stats:
            check(stats["total_device_plus_external_peak_bytes"] == total,
                  "V18 top-level device+external peak")
    for key in BREAKDOWN_INTS:
        _integer(breakdown[key], "breakdown." + key, 0)
    for key in BREAKDOWN_MS:
        _number(breakdown[key], "breakdown." + key, 0)
    for key in ("stream_wall_available", "external_full_frame_measured"):
        _bool(breakdown[key], "breakdown." + key)
    for key in ("submissions", "fence_waits", "host_map_calls",
                "host_unmap_calls", "host_pack_calls", "host_unpack_calls"):
        check(breakdown[key] >= 1, "breakdown %s positive" % key)
    for key in ("submit_to_wait_ms", "total_cost_ms", "stream_wall_ms"):
        check(breakdown[key] > 0, "breakdown %s positive" % key)
    host_components = (breakdown["host_map_ms"] +
                       breakdown["host_unmap_ms"] +
                       breakdown["host_pack_ms"] +
                       breakdown["host_unpack_ms"])
    check(abs(breakdown["host_components_ms"] - host_components) <= 1e-6,
          "baseline host components sum")
    total_cost = breakdown["submit_to_wait_ms"] + \
        breakdown["host_components_ms"]
    check(abs(breakdown["total_cost_ms"] - total_cost) <= 1e-6,
          "baseline total cost decomposition")
    check(breakdown["pure_wait_ms"] <= breakdown["submit_to_wait_ms"],
          "baseline pure wait")
    check(breakdown["submit_to_wait_ms"] <=
          breakdown["stream_wall_ms"] + 1e-6, "baseline submit/wall")
    check(breakdown["total_cost_ms"] <=
          breakdown["stream_wall_ms"] + 1e-6, "baseline total/wall")
    check(breakdown["total_transfer_bytes"] ==
          breakdown["write_transfer_bytes"] +
          breakdown["read_transfer_bytes"], "baseline transfer sum")
    check(breakdown["write_transfer_bytes"] ==
          stats["upload_bytes"] and
          breakdown["read_transfer_bytes"] == stats["readback_bytes"] and
          breakdown["total_transfer_bytes"] ==
          stats["total_transfer_bytes"], "baseline breakdown transfer")
    check(breakdown["device_peak_bytes"] ==
          stats["device_memory_peak_bytes"] and
          breakdown["device_local_peak_bytes"] ==
          stats["device_local_peak_bytes"], "baseline breakdown peaks")
    timing = stats.get("timing")
    check(type(timing) is dict, "missing baseline timing")
    elapsed = _number(timing.get("elapsed_ms"), "baseline timing.elapsed_ms",
                      positive=True)
    check(breakdown["submit_to_wait_ms"] == elapsed,
          "baseline submit_to_wait vs timing")
    if arm == "18":
        check("stream_wall_ms" not in timing,
              "V18 timing must not report stream wall")
        check(breakdown["stream_wall_available"] is False,
              "V18 stream_wall_available")
        check(breakdown["external_full_frame_measured"] is False,
              "V18 external measured")
        check(abs(breakdown["stream_wall_ms"] -
                  breakdown["total_cost_ms"]) <= 1e-6,
              "V18 stream wall")
        check(breakdown["submissions"] == stats["submissions"] and
              breakdown["fence_waits"] == stats["submissions"],
              "V18 submissions")
        check(breakdown["host_map_calls"] == 2 and
              breakdown["host_unmap_calls"] == 2 and
              breakdown["host_pack_calls"] == 1 and
              breakdown["host_unpack_calls"] == 1, "V18 host calls")
        check(breakdown["host_pack_bytes"] == stats["upload_bytes"] and
              breakdown["host_unpack_bytes"] == stats["readback_bytes"],
              "V18 host bytes")
    else:
        check(breakdown["stream_wall_available"] is True,
              "V20 stream_wall_available")
        check(breakdown["external_full_frame_measured"] is True,
              "V20 external measured")
        check(breakdown["submissions"] == stats["submissions"] and
              breakdown["fence_waits"] == stats["fence_waits"],
              "V20 submissions")
        check(breakdown["pure_wait_ms"] ==
              timing.get("fence_wait_ms_total"), "V20 pure wait timing")
        check(breakdown["stream_wall_ms"] ==
              timing.get("stream_wall_ms"), "V20 stream wall timing")
        check(breakdown["external_full_frame_bytes"] ==
              stats["external_full_frame_bytes"], "V20 external bytes")
        check(breakdown["total_device_plus_external_peak_bytes"] ==
              stats["total_device_plus_external_peak_bytes"],
              "V20 total peak")
        for bkey, skey in (
                ("host_map_calls", "map_calls"),
                ("host_unmap_calls", "unmap_calls"),
                ("host_pack_calls", "host_pack_calls"),
                ("host_pack_bytes", "host_pack_bytes"),
                ("host_unpack_calls", "host_unpack_calls"),
                ("host_unpack_bytes", "host_unpack_bytes")):
            check(breakdown[bkey] == stats[skey],
                  "V20 %s mismatch" % bkey)
        for bkey, tkey in (
                ("host_map_ms", "map_ms_total"),
                ("host_unmap_ms", "unmap_ms_total"),
                ("host_pack_ms", "host_pack_ms_total"),
                ("host_unpack_ms", "host_unpack_ms_total")):
            _number(timing.get(tkey), "V20 timing." + tkey, 0)
            check(breakdown[bkey] == timing[tkey],
                  "V20 %s mismatch" % bkey)
    return {
        "arm": arm,
        "mode": mode,
        "peak_bytes": total,
        "requested_bytes": sum(requested_values),
        "requested_list": sorted(requested_values),
        "cap_bytes": expected["cap_bytes"],
        "budget_ok": True,
        "upload_bytes": expected["upload_bytes"],
        "readback_bytes": expected["readback_bytes"],
        "submissions": expected["submissions"],
        "commands": expected["commands"],
        "barriers": expected["barriers"],
        "copies": expected["copies"],
        "host_unpack_calls": expected["host_unpack_calls"],
        "external_full_frame_bytes": expected[
            "external_full_frame_bytes"],
        "drain_ms": None,
        "breakdown": dict(breakdown),
    }


# ---------------------------------------------------------------------------
# V24 stats validation (fixed 3 repeats, cumulative actual <= 4 MiB)
# ---------------------------------------------------------------------------

def validate_v24_stats(stats, width, height, arm, mode,
                       repeat_count=REPEAT_FIXED):
    check(arm in ("device", "host"), "V24 arm")
    check(repeat_count in (1, REPEAT_FIXED),
          "V24 repeat count must be 1 or 3")
    check(type(stats) is dict, "missing V24 stats")
    out = iir24.validate_measured_stats(stats, width, height, 85)
    plan = out["model"]["plan"]
    check(stats.get("mode") == mode and stats.get("variant") == arm and
          stats.get("checkpoint_store") == arm, "V24 mode/variant/store")
    check((stats.get("width"), stats.get("height"),
           stats.get("strip_rows")) == (width, height, 85),
          "V24 geometry")
    check(stats.get("flags") == 15 and stats.get("active_mask") == 7 and
          stats.get("fused_fma") is True, "V24 wire flags")
    check(stats.get("output_bytes") == 12 * width * height,
          "V24 output bytes")
    expected_chunks = EXPECTED_CHUNKS[(width, height)]
    check(plan["chunk_count"] == expected_chunks, "tier chunk count")
    if (width, height) == (2048, 2048):
        check(arm == "host" and plan["chunk_count"] == 59,
              "2048x2048 requires V24 host checkpoint")
    tile = iir24.tile_plan(width, height, 85, "auto")
    check((stats.get("tile_x"), stats.get("tile_y")) ==
          (tile["tile_x"], tile["tile_y"]), "V24 tile plan")
    check((stats.get("dynamic_tiling", {}).get("chunk_rows"),
           stats.get("dynamic_tiling", {}).get("chunk_count")) ==
          (plan["chunk_rows"], plan["chunk_count"]), "V24 chunk plan")
    req_list = sorted(entry["requested_bytes"] for entry in plan["entries"])
    allocs = stats.get("allocs")
    requested = []
    actual = []
    local = 0
    total = 0
    for alloc in allocs:
        _keys(alloc, {
            "purpose", "requested_bytes", "allocation_bytes",
            "memory_type_index", "heap_index", "device_local",
            "active_bytes_after", "peak_bytes_after",
            "active_local_after", "peak_local_after"}, "V24 alloc")
        req = _integer(alloc["requested_bytes"], "V24 requested", 1)
        act = _integer(alloc["allocation_bytes"], "V24 actual", req)
        total += act
        requested.append(req)
        actual.append(act)
        if alloc["device_local"] is True:
            local += act
        check(alloc["active_bytes_after"] == total and
              alloc["peak_bytes_after"] == total and
              alloc["active_local_after"] == local and
              alloc["peak_local_after"] == local,
              "V24 allocation cumulative")
        check(act <= BUDGET_BYTES, "single actual allocation over 4 MiB")
    check(sorted(requested) == req_list, "V24 requested list")
    check(sum(requested) == stats["requested_bytes_total"] <=
          REQUESTED_LIMIT, "V24 requested limit")
    check(total == stats["device_memory_peak_bytes"] <= BUDGET_BYTES,
          "cumulative actual allocation exceeds 4 MiB")
    check(local == stats["device_local_peak_bytes"],
          "V24 device local peak")
    check(stats["external_arrays_bytes"] == plan["external_arrays_bytes"],
          "V24 external arrays")
    check(stats["write_final_output_serialization_bytes"] ==
          plan["n_bytes"], "V24 serialization bytes")
    repeat = stats["repeat_verification"]
    check(repeat["repeat_count"] == repeat_count and
          len(repeat["repeats"]) == repeat_count, "V24 repeat count")
    check(repeat["repeat_identical"] is True and
          repeat["repeat_mismatch_words_total"] == 0,
          "V24 repeat determinism")
    expected_arrays = plan["n_bytes"] if repeat_count > 1 else 0
    check(repeat["input_restored_each_repeat"] is (repeat_count > 1) and
          repeat["restore_array_bytes"] == expected_arrays and
          repeat["reference_array_bytes"] == expected_arrays,
          "V24 repeat verification arrays")
    if repeat_count == 1:
        check(repeat["restore_ms_total"] == 0 and
              repeat["compare_ms_total"] == 0,
              "single-repeat restore/compare must be zero")
    else:
        check(repeat["restore_ms_total"] >= 0 and
              repeat["compare_ms_total"] >= 0,
              "repeat restore/compare nonnegative")
    check(repeat["phase_a_b_include_transfer_and_wait"] is True,
          "V24 phase scope flag")
    breakdown = stats["timing_breakdown"]
    check(_close(breakdown["phase_a_wall_ms"],
                 sum(rec["phase_a_ms"] for rec in repeat["repeats"]),
                 tol=1e-9) and
          _close(breakdown["phase_b_wall_ms"],
                 sum(rec["phase_b_ms"] for rec in repeat["repeats"]),
                 tol=1e-9),
          "V24 phase wall totals")
    walls = []
    for index, rec in enumerate(repeat["repeats"]):
        check(rec["index"] == index and
              rec["identical_to_first"] is True and
              rec["mismatch_words"] == 0, "V24 repeat entry identity")
        for key, expected in (
                ("upload_bytes", plan["upload_bytes"]),
                ("readback_bytes", plan["readback_bytes"]),
                ("submissions", plan["submissions"]),
                ("fence_waits", plan["fence_waits"]),
                ("host_unpack_calls", plan["host_unpack_calls"]),
                ("host_unpack_bytes", plan["host_unpack_bytes"]),
                ("copies", plan["copies"]),
                ("barriers", plan["barriers"]),
                ("commands", plan["commands"])):
            check(rec[key] == expected, "V24 repeat %s mismatch" % key)
        span = _number(rec["repeat_wall_ms"], "repeat_wall_ms", positive=True)
        _number(rec["phase_a_ms"], "repeat.phase_a_ms", 0)
        _number(rec["phase_b_ms"], "repeat.phase_b_ms", 0)
        _number(rec["pack_ms"], "repeat.pack_ms", 0)
        _number(rec["unpack_ms"], "repeat.unpack_ms", 0)
        _number(rec["elapsed_ms"], "repeat.elapsed_ms", 0, positive=True)
        _number(rec["fence_wait_ms"], "repeat.fence_wait_ms", 0)
        restore_ms = _number(rec["restore_ms"], "repeat.restore_ms", 0)
        if repeat_count == 1:
            check(restore_ms == 0, "single-repeat restore_ms must be zero")
        check(0 <= rec["fence_wait_ms"] <= rec["elapsed_ms"],
              "V24 repeat fence/elapsed")
        check(rec["elapsed_ms"] + rec["pack_ms"] + rec["unpack_ms"] <=
              span + 1e-5, "V24 repeat nested timing")
        check(abs(rec["phase_a_ms"] + rec["phase_b_ms"] - span) <= 1e-5,
              "V24 repeat phase/wall")
        walls.append(span)
    timing = stats["timing"]
    for rec_key, outer in (
            ("fence_wait_ms", "fence_wait_ms_total"),
            ("elapsed_ms", "elapsed_ms"),
            ("pack_ms", "host_pack_ms_total"),
            ("unpack_ms", "host_unpack_ms_total")):
        check(abs(sum(rec[rec_key] for rec in repeat["repeats"]) -
                  timing[outer]) <= 1e-5, "V24 repeat timing subtotal")
    check(sum(walls) + repeat["compare_ms_total"] +
          repeat["restore_ms_total"] + timing["map_ms_total"] +
          timing["unmap_ms_total"] <= timing["stream_wall_ms"] + 1e-5,
          "V24 stream wall decomposition")
    check(repeat["compare_ms_total"] + repeat["restore_ms_total"] <=
          timing["stream_wall_ms"] + 1e-5,
          "V24 restore/compare within stream")
    check(stats["drain"]["drain_ms"] >= 0 and
          timing["stream_wall_ms"] > 0, "V24 drain timing")
    drift = max(walls) - min(walls) if repeat_count > 1 else 0.0
    median_wall = sorted(walls)[len(walls) // 2]
    drift_fraction = drift / median_wall if median_wall > 0 else None
    return {
        "plan": plan,
        "peak_bytes": total,
        "requested_bytes": sum(requested),
        "requested_list": sorted(requested),
        "cap_bytes": BUDGET_BYTES,
        "chunk_count": plan["chunk_count"],
        "chunk_rows": plan["chunk_rows"],
        "checkpoint_store": plan["checkpoint_store"],
        "budget_ok": True,
        "repeat_count": repeat_count,
        "repeat_identical": True,
        "repeat_mismatch_words_total": 0,
        "repeat_walls_ms": walls,
        "aa_drift_ms": drift,
        "aa_drift_fraction": drift_fraction,
        "aa_drift_warning": (repeat_count > 1 and
                             drift_fraction is not None and
                             drift_fraction > DRIFT_WARN_FRACTION),
        "phase_a_wall_ms": breakdown["phase_a_wall_ms"],
        "phase_b_wall_ms": breakdown["phase_b_wall_ms"],
        "phase_a_b_include_transfer_and_wait": True,
        "external_arrays_bytes": stats["external_arrays_bytes"],
        "repeat_restore_array_bytes": repeat["restore_array_bytes"],
        "repeat_reference_array_bytes": repeat["reference_array_bytes"],
        "drain_ms": stats["drain"]["drain_ms"],
    }


# ---------------------------------------------------------------------------
# Extended FP32 proof: verbatim, both seam sides, chunk-boundary bands, tails
# ---------------------------------------------------------------------------

def expected_difference(index, arm, mode):
    check(mode in MODES, "mode")
    fixed = arm == "18"
    counts = {
        (0, True): (37851, 31533),
        (0, False): (37851, 31533),
        (1, True): (786432, 689312),
        (1, False): (614387, 613140),
        (2, True): (3145723, 2819514),
        (2, False): (3113387, 3111926),
        (3, False): (12582401, 12582080),
        (4, True): (3157951, 2833057),
        (4, False): (3131228, 3129613),
    }
    if (index, fixed) not in counts:
        raise ValueError("tier/arm has no independent CPU reference count")
    reset_x, reset_y = counts[(index, fixed)]
    return {"exact": 0, "reset-x": reset_x, "reset-y": reset_y}[mode]


def extended_proof(expected, actual, baseline, width, height, mode, tile_x,
                   tile_y, chunk_rows=None):
    check(sys.byteorder == "little" and mode in MODES, "wire")
    check(all(type(v) is int and v > 0 for v in (width, height, tile_x,
                                                 tile_y)) and
          tile_x < width and tile_y < height, "tile")
    n = 3 * width * height
    check(all(type(v) is bytes and len(v) == n * 4
              for v in (expected, actual, baseline)), "shape")
    check(expected == actual and (actual == baseline) == (mode == "exact"),
          "word equality")
    x_counts = [0] * width
    y_counts = [0] * height
    words = memoryview(actual).cast("I")
    if mode == "exact":
        check(all((u & 0x7f800000) != 0x7f800000 for u in words),
              "nonfinite")
    else:
        exact = memoryview(baseline).cast("I")
        for i, (a, b) in enumerate(zip(words, exact)):
            if (a & 0x7f800000) == 0x7f800000 or (
                    b & 0x7f800000) == 0x7f800000:
                raise ValueError("nonfinite")
            if a != b:
                row, col = divmod(i // 3, width)
                x_counts[col] += 1
                y_counts[row] += 1

    def axis(counts, tile, critical):
        seams = list(range(tile, len(counts), tile))
        changed = [counts[k - 1] + counts[k] for k in seams]
        if critical:
            check(min(changed) > 0, "ineffective reset seam")
        tail = len(counts) - seams[-1]
        sides = [{"seam": k, "before": counts[k - 1], "after": counts[k]}
                 for k in seams]
        return {
            "seams": len(seams),
            "tail": tail,
            "tailWords": tail * n // len(counts),
            "tailChanged": sum(counts[-tail:]),
            "minChangedSides": min(changed),
            "sides": sides,
        }

    x_axis = axis(x_counts, tile_x, mode == "reset-x")
    y_axis = axis(y_counts, tile_y, mode == "reset-y")
    chunk_bounds = []
    if chunk_rows is not None:
        _integer(chunk_rows, "chunk_rows", 1, height)
        for boundary in range(chunk_rows, height, chunk_rows):
            chunk_bounds.append({
                "boundary": boundary,
                "before": y_counts[boundary - 1],
                "after": y_counts[boundary],
            })
    return {
        "words": n,
        "different": sum(x_counts),
        "x": {key: x_axis[key] for key in (
            "seams", "tail", "tailWords", "tailChanged",
            "minChangedSides")},
        "y": {key: y_axis[key] for key in (
            "seams", "tail", "tailWords", "tailChanged",
            "minChangedSides")},
        "x_sides": x_axis["sides"],
        "y_sides": y_axis["sides"],
        "chunk_bounds": chunk_bounds,
    }


def extend_proof(base, actual, baseline, width, height, mode, tile_x,
                 tile_y, chunk_rows=None):
    """Cross-check words.verify() output and add side/chunk-boundary detail.

    The base fields must agree with an independent scan of the same bytes.
    """
    check(type(base) is dict, "missing base proof")
    _keys(base, {"words", "different", "x", "y"}, "base proof")
    n = 3 * width * height
    if mode == "exact":
        x_counts = [0] * width
        y_counts = [0] * height
    else:
        x_counts = [0] * width
        y_counts = [0] * height
        exact = memoryview(baseline).cast("I")
        words = memoryview(actual).cast("I")
        for i, (a, b) in enumerate(zip(words, exact)):
            if a != b:
                row, col = divmod(i // 3, width)
                x_counts[col] += 1
                y_counts[row] += 1
    check(sum(x_counts) == base["different"], "base proof different mismatch")
    for axis, counts, size, step in (("x", x_counts, width, tile_x),
                                     ("y", y_counts, height, tile_y)):
        seams = list(range(step, size, step))
        changed = [counts[k - 1] + counts[k] for k in seams]
        tail = size - seams[-1]
        item = base[axis]
        check(item["seams"] == len(seams) and item["tail"] == tail and
              item["tailWords"] == tail * n // size and
              item["minChangedSides"] == min(changed) and
              item["tailChanged"] == sum(counts[-tail:]),
              "base proof %s mismatch" % axis)
    x_axis = [{"seam": k, "before": x_counts[k - 1],
               "after": x_counts[k]}
              for k in range(tile_x, width, tile_x)]
    y_axis = [{"seam": k, "before": y_counts[k - 1],
               "after": y_counts[k]}
              for k in range(tile_y, height, tile_y)]
    bounds = []
    if chunk_rows is not None:
        _integer(chunk_rows, "chunk_rows", 1, height)
        for boundary in range(chunk_rows, height, chunk_rows):
            bounds.append({"boundary": boundary,
                           "before": y_counts[boundary - 1],
                           "after": y_counts[boundary]})
    return {"x_sides": x_axis, "y_sides": y_axis,
            "chunk_bounds": bounds}


def validate_proof(proof, width, height, mode, tile_x, tile_y, chunk_rows,
                   expected_different=None):
    check(type(proof) is dict, "missing FP32 proof")
    _keys(proof, {"words", "different", "x", "y", "x_sides", "y_sides",
                  "chunk_bounds"}, "FP32 proof")
    n = 3 * width * height
    words = _integer(proof["words"], "proof words")
    check(words == n, "proof word count")
    different = _integer(proof["different"], "proof different", 0, n)
    if mode == "exact":
        check(different == 0, "FP32 verbatim exact mismatch")
    else:
        check(different > 0, "disconnected reset did not differ")
    if expected_different is not None:
        check(different == expected_different,
              "disconnected reset difference count")
    axes = {}
    for axis, size, step in (("x", width, tile_x), ("y", height, tile_y)):
        item = _keys(proof[axis], {
            "seams", "tail", "tailWords", "tailChanged",
            "minChangedSides"}, "proof " + axis)
        seams = _integer(item["seams"], axis + " seams", 0)
        tail = _integer(item["tail"], axis + " tail", 1)
        expected_seams = (size - 1) // step
        expected_tail = size - expected_seams * step
        check(seams == expected_seams and tail == expected_tail,
              "seam/tail geometry %s" % axis)
        tail_words = _integer(item["tailWords"], axis + " tailWords", 1)
        check(tail_words == tail * (n // size), "tail band words %s" % axis)
        lower = max(0, tail_words + different - n)
        upper = min(different, tail_words)
        _integer(item["tailChanged"], axis + " tailChanged", lower, upper)
        min_sides = _integer(item["minChangedSides"],
                             axis + " minChangedSides",
                             int(mode == "reset-" + axis),
                             min(different, 2 * (n // size)))
        sides = proof[axis + "_sides"]
        check(type(sides) is list and len(sides) == seams,
              "missing seam sides %s" % axis)
        side_sum = []
        for index, side in enumerate(sides):
            _keys(side, {"seam", "before", "after"},
                  "seam side %s" % axis)
            seam = step * (index + 1)
            check(side["seam"] == seam, "seam side coordinate %s" % axis)
            before = _integer(side["before"], "seam before", 0,
                              n // size)
            after = _integer(side["after"], "seam after", 0,
                             n // size)
            check(before <= different and after <= different,
                  "seam side exceeds changed words %s" % axis)
            side_sum.append(before + after)
            if mode == "exact":
                check(before == 0 and after == 0,
                      "exact seam side changed %s" % axis)
            elif mode == "reset-" + axis:
                check(before + after > 0,
                      "disconnected seam side unchanged %s" % axis)
        check(min(side_sum) == min_sides, "seam side min mismatch %s" % axis)
        axes[axis] = {
            "seams": seams, "tail": tail, "tailWords": tail_words,
            "tailChanged": item["tailChanged"],
            "minChangedSides": min_sides,
        }
    bounds = proof["chunk_bounds"]
    check(type(bounds) is list, "missing chunk bounds")
    if chunk_rows is None:
        check(bounds == [], "baseline chunk bounds must be empty")
    else:
        expected_boundaries = list(range(chunk_rows, height, chunk_rows))
        check(len(bounds) == len(expected_boundaries),
              "chunk boundary count")
        for expected_boundary, item in zip(expected_boundaries, bounds):
            _keys(item, {"boundary", "before", "after"}, "chunk boundary")
            check(item["boundary"] == expected_boundary,
                  "chunk boundary coordinate")
            before = _integer(item["before"], "chunk before", 0,
                              3 * width)
            after = _integer(item["after"], "chunk after", 0, 3 * width)
            check(before <= different and after <= different and
                  before + after <= different,
                  "chunk boundary exceeds changed words")
            if mode == "exact":
                check(before == 0 and after == 0,
                      "exact chunk boundary changed")
    return {
        "words": words,
        "different": different,
        "x": axes["x"],
        "y": axes["y"],
        "x_sides": len(proof["x_sides"]),
        "y_sides": len(proof["y_sides"]),
        "chunk_bounds": len(bounds),
        "exact_verbatim": mode == "exact" and different == 0,
        "seam_tail_ok": True,
        "disconnected_counterexample": mode != "exact" and different > 0,
        "repeat_arrays_separate": True,
    }


# ---------------------------------------------------------------------------
# Timing breakdown projection
# ---------------------------------------------------------------------------

def timing_components(entry, stats, arm):
    row = entry["row"]
    sample = entry["sample"]
    process_ms = row["process_ms"]
    guard = dict(row["guard_windows_ms"])
    if arm in ("host", "device"):
        breakdown = stats["timing_breakdown"]
        repeat = stats["repeat_verification"]
        repeats = repeat["repeats"]
        walls = [rec["repeat_wall_ms"] for rec in repeats]
        repeat_count = repeat["repeat_count"]
        drift = max(walls) - min(walls) if repeat_count > 1 else 0.0
        median_wall = sorted(walls)[len(walls) // 2]
        drift_fraction = drift / median_wall if median_wall > 0 else None
        return {
            "arm": arm,
            "phase_a_wall_ms": breakdown["phase_a_wall_ms"],
            "phase_b_wall_ms": breakdown["phase_b_wall_ms"],
            "phase_a_b_include_transfer_and_wait": True,
            "recompute_ms": breakdown["phase_b_wall_ms"],
            "transfer_unpack": dict(breakdown["transfer_unpack"]),
            "sync": dict(breakdown["sync"]),
            "drain_ms": breakdown["drain"]["drain_ms"],
            "guard_windows_ms": guard,
            "process_whole_ms": process_ms,
            "g_to_drained_ms": row["wallMs"],
            "start_to_wait_ms": row["start_to_wait_ms"],
            "summary_clock_ms": row["summary_clock_ms"],
            "repeat_count": repeat_count,
            "repeat_walls_ms": walls,
            "aa_drift_ms": drift,
            "aa_drift_fraction": drift_fraction,
            "aa_drift_warning": (repeat_count > 1 and
                                 drift_fraction is not None and
                                 drift_fraction > DRIFT_WARN_FRACTION),
            "repeat_restore_array_bytes": repeat["restore_array_bytes"],
            "repeat_reference_array_bytes": repeat["reference_array_bytes"],
            "stream_wall_available": True,
            "single_pass_wall_ms": None,
            "single_pass_wall_subtotal_ms": None,
        }
    breakdown = stats["dir21_breakdown"]
    stream_available = arm == "20"
    return {
        "arm": arm,
        "phase_a_wall_ms": None,
        "phase_b_wall_ms": None,
        "phase_a_b_include_transfer_and_wait": None,
        "single_pass_wall_ms": (
            breakdown["stream_wall_ms"] if stream_available else None),
        "single_pass_wall_subtotal_ms": breakdown["total_cost_ms"],
        "stream_wall_available": stream_available,
        "recompute_ms": None,
        "transfer_unpack": {
            "upload_bytes": breakdown["write_transfer_bytes"],
            "readback_bytes": breakdown["read_transfer_bytes"],
            "total_transfer_bytes": breakdown["total_transfer_bytes"],
            "copies": None,
            "map_ms_total": breakdown["host_map_ms"],
            "unmap_ms_total": breakdown["host_unmap_ms"],
            "pack_ms_total": breakdown["host_pack_ms"],
            "unpack_ms_total": breakdown["host_unpack_ms"],
        },
        "sync": {
            "elapsed_ms": breakdown["submit_to_wait_ms"],
            "fence_wait_ms_total": breakdown["pure_wait_ms"],
            "submissions": breakdown["submissions"],
            "fence_waits": breakdown["fence_waits"],
            "barriers": None,
        },
        "drain_ms": None,
        "guard_windows_ms": guard,
        "process_whole_ms": process_ms,
        "g_to_drained_ms": row["wallMs"],
        "start_to_wait_ms": row["start_to_wait_ms"],
        "summary_clock_ms": row["summary_clock_ms"],
        "repeat_count": 1,
        "repeat_walls_ms": None,
        "aa_drift_ms": None,
        "aa_drift_fraction": None,
        "aa_drift_warning": None,
        "repeat_restore_array_bytes": None,
        "repeat_reference_array_bytes": None,
        "note": (
            "V18/V20 single-pass baseline: no recompute phase, no separate "
            "queue-idle drain (left null), no same-process repeat array; "
            + ("V18 stream_wall_ms is the host+submit subtotal, not a "
               "measured stream wall clock (wall is G-to-DRAINED)"
               if arm == "18" else
               "V20 stream_wall_ms is the measured stream wall window")),
    }


# ---------------------------------------------------------------------------
# Schedule and whole-tier batch record validation
# ---------------------------------------------------------------------------

def batch_plan(index):
    check(index in range(5), "tier index")
    width, height = TIERS[index]
    arms = ["20", "host"] if (width, height) == (2048, 2048) else [
        "18", "20", "host", "device"]
    v24_arms = ["host"] if (width, height) == (2048, 2048) else [
        "host", "device"]
    qualification = [{"arm": arm, "mode": mode, "phase": "qualification",
                      "order": order, "direction": None,
                      "repeat_count": 1}
                     for order, (arm, mode) in enumerate(
                         (arm, mode) for arm in arms for mode in MODES)]
    normal = []
    order = len(qualification)
    for direction, sequence in (("forward", arms),
                                ("reverse", list(reversed(arms)))):
        for arm in sequence:
            normal.append({"arm": arm, "mode": "exact", "phase": "normal",
                           "order": order, "direction": direction,
                           "repeat_count": 1})
            order += 1
    repeat_sequence = (["host", "host"] if (width, height) == (2048, 2048)
                       else ["host", "device", "device", "host"])
    repeat = [{"arm": arm, "mode": "exact", "phase": "repeat",
               "order": order + index, "direction": None,
               "repeat_count": REPEAT_FIXED}
              for index, arm in enumerate(repeat_sequence)]
    return {
        "index": index,
        "width": width,
        "height": height,
        "arms": arms,
        "v24_arms": v24_arms,
        "repeat_sequence": repeat_sequence,
        "normal_repeat_count": 1,
        "repeat_count": REPEAT_FIXED,
        "schedule": qualification + normal + repeat,
        "qualification_count": len(qualification),
        "normal_count": len(normal),
        "repeat_count_entries": len(repeat),
        "expected_entries": len(qualification) + len(normal) + len(repeat),
    }


def _repeat_count(arm, phase=None):
    if phase == "repeat" and arm in ("host", "device"):
        return REPEAT_FIXED
    return 1


def validate_entry(entry, plan, row_schedule, trusted_files=None):
    check(type(entry) is dict, "missing entry")
    for key in ("arm", "mode", "phase", "order", "direction",
                "repeat_count", "launch_checks", "instant", "row", "sample",
                "stats", "proof", "reference_binding", "postExit"):
        check(key in entry, "missing entry field: %s" % key)
    check(entry["arm"] == row_schedule["arm"] and
          entry["mode"] == row_schedule["mode"] and
          entry["phase"] == row_schedule["phase"] and
          entry["order"] == row_schedule["order"] and
          entry["direction"] == row_schedule["direction"],
          "entry schedule/order/direction mismatch")
    check(entry["repeat_count"] == row_schedule["repeat_count"] and
          entry["repeat_count"] == _repeat_count(
              entry["arm"], entry["phase"]),
          "entry repeat count mismatch")
    if entry["phase"] == "repeat":
        check(entry["arm"] in plan["v24_arms"] and
              entry["repeat_count"] == REPEAT_FIXED,
              "repeat block arm/count")
    prestart = entry["launch_checks"]
    check(type(prestart) is dict, "missing pre-start record")
    check(entry["instant"] == prestart.get("final_instantaneous"),
          "entry instant mismatch")
    row = entry["row"]
    sample = entry["sample"]
    check(row.get("sample") == sample, "row/sample mismatch")
    check(row.get("instant") == entry["instant"], "row instant mismatch")
    check(row.get("postExit", entry.get("postExit")) == entry["postExit"],
          "post exit mismatch")
    child = validate_child_sample(row, prestart, sample)
    width, height = plan["width"], plan["height"]
    stats = entry["stats"]
    if entry["arm"] in ("host", "device"):
        stat_info = validate_v24_stats(
            stats, width, height, entry["arm"], entry["mode"],
            entry["repeat_count"])
        check(stats["timing"]["stream_wall_ms"] +
              stats["drain"]["drain_ms"] <= row["wallMs"],
              "V24 stream+drain exceeds G-to-DRAINED")
        chunk_rows = stat_info["chunk_rows"]
    else:
        stat_info = validate_baseline_stats(
            stats, width, height, entry["arm"], entry["mode"])
        chunk_rows = None
    proof = validate_proof(
        entry["proof"], width, height, entry["mode"], stats["tile_x"],
        stats["tile_y"], chunk_rows,
        expected_difference(plan["index"], entry["arm"], entry["mode"]))
    binding = validate_reference_binding(
        entry["reference_binding"], width, height, entry["arm"],
        entry["mode"], stats["tile_x"], stats["tile_y"], chunk_rows, proof,
        trusted_files=trusted_files)
    timing = timing_components(entry, stats, entry["arm"])
    return {
        "arm": entry["arm"],
        "mode": entry["mode"],
        "phase": entry["phase"],
        "order": entry["order"],
        "direction": entry["direction"],
        "repeat_count": entry["repeat_count"],
        "child": child,
        "stats": stat_info,
        "proof": proof,
        "reference_binding": binding,
        "timing": timing,
        "warnings": child["warnings_count"],
    }


def _validate_launches(record, entries, instant):
    launches = record.get("launches")
    check(type(launches) is list, "missing launches list")
    check(type(instant) is list, "missing top-level instant list")
    check(len(instant) == len(launches),
          "top-level instant/launches misalignment")
    for index, (launch, point) in enumerate(zip(launches, instant)):
        _keys(launch, {
            "index", "arm", "mode", "phase", "order", "direction",
            "repeat_count", "launch_checks", "instant", "complete",
            "error"}, "launch record")
        check(launch["index"] == index, "launch index mismatch")
        check(launch["instant"] == point, "launch/instant mismatch")
        if launch["complete"] is True:
            _keys(launch["launch_checks"], {
                "regular", "interim", "sensors", "final_instantaneous",
                "pre", "low", "complete"}, "launch pre-start")
            check(launch["launch_checks"]["complete"] is True,
                  "launch complete flag")
            check(launch["launch_checks"]["final_instantaneous"] == point,
                  "launch instant mismatch")
        else:
            check(launch["error"] is not None,
                  "incomplete launch missing first error")
    if record.get("passed") is True:
        check(len(entries) == len(launches) == len(instant),
              "entry/launch/instant count mismatch")
        for index, entry in enumerate(entries):
            check(entry["launch_checks"]["complete"] is True,
                  "entry launch incomplete")
            check(entry["instant"] == instant[index] ==
                  launches[index]["instant"], "entry instant alignment")
            for key in ("arm", "mode", "phase", "order", "direction",
                        "repeat_count"):
                check(launches[index][key] == entry[key],
                      "entry/launch %s mismatch" % key)
            check(launches[index]["error"] is None,
                  "passed entry has launch error")
    return {
        "launches": len(launches),
        "complete_launches": sum(
            1 for launch in launches if launch["complete"] is True),
        "incomplete_launches": sum(
            1 for launch in launches if launch["complete"] is not True),
        "instant_points": len(instant),
    }


def _compute_warnings(results):
    first = sum(1 for r in results if r["child"]["first_late"])
    gap = sum(1 for r in results if r["child"]["gap_late"])
    tail = sum(1 for r in results if r["child"]["tail_late"])
    entries = sum(1 for r in results if r["child"]["warnings_count"] > 0)
    return {
        "first_gt_250ms": first,
        "gap_gt_250ms": gap,
        "tail_gt_250ms": tail,
        "entries_with_warning": entries,
        "total_warning_events": first + gap + tail,
        "threshold_ms": 250,
        "reject_ms": 1000,
    }


def _compute_aa_drift(results, plan):
    repeat_results = [r for r in results if r["phase"] == "repeat"]
    check(len(repeat_results) == len(plan["repeat_sequence"]),
          "AA repeat block count")
    by_order = {r["order"]: r for r in repeat_results}
    per_arm = {}
    for arm in plan["v24_arms"]:
        blocks = []
        for row in plan["schedule"]:
            if row["phase"] != "repeat" or row["arm"] != arm:
                continue
            item = by_order.get(row["order"])
            check(item is not None and
                  item["arm"] == arm and
                  item["repeat_count"] == REPEAT_FIXED,
                  "AA repeat block missing/arm")
            timing = item["timing"]
            walls = timing["repeat_walls_ms"]
            check(type(walls) is list and len(walls) == REPEAT_FIXED,
                  "AA repeat walls count")
            drift = max(walls) - min(walls)
            median_wall = sorted(walls)[len(walls) // 2]
            fraction = drift / median_wall if median_wall > 0 else None
            blocks.append({
                "order": item["order"],
                "repeat_walls_ms": list(walls),
                "drift_ms": drift,
                "drift_fraction": fraction,
                "warning": fraction is not None and
                fraction > DRIFT_WARN_FRACTION,
            })
        check(len(blocks) == plan["repeat_sequence"].count(arm),
              "AA repeat blocks per arm")
        all_walls = [wall for block in blocks
                     for wall in block["repeat_walls_ms"]]
        drift = max(all_walls) - min(all_walls)
        median_wall = sorted(all_walls)[len(all_walls) // 2]
        fraction = drift / median_wall if median_wall > 0 else None
        per_arm[arm] = {
            "blocks": blocks,
            "block_orders": [block["order"] for block in blocks],
            "all_repeat_walls_ms": all_walls,
            "aa_drift_ms": drift,
            "aa_drift_fraction": fraction,
            "warning": bool(
                any(block["warning"] for block in blocks) or
                (fraction is not None and
                 fraction > DRIFT_WARN_FRACTION)),
            "threshold_fraction": DRIFT_WARN_FRACTION,
        }
    return per_arm


def _validate_failure_partial(partial):
    if partial is None:
        return None
    _keys(partial, {
        "stage", "pre_first_missing", "post_first_missing", "first",
        "gapMs", "tailMs", "ready_wait_ms", "drained_wait_ms", "wallMs",
        "process_ms", "g_start_ms", "start_to_wait_ms", "sampler_stop_ms",
        "handoff_verify_ms", "x_send_ms", "proc_wait_return_ms",
        "summary_clock_ms", "ownerFailure"},
        "failure partial")
    check(type(partial["stage"]) is str and partial["stage"] != "",
          "failure partial stage")
    check(partial["ownerFailure"] is None or
          (type(partial["ownerFailure"]) is str and
           partial["ownerFailure"] != ""),
          "failure partial ownerFailure")
    missing = _keys(partial["pre_first_missing"], {
        "no-instance", "no-positive-local", "events"},
        "failure partial pre-first")
    counts = {
        "no-instance": _integer(missing["no-instance"],
                                "failure no-instance", 0),
        "no-positive-local": _integer(missing["no-positive-local"],
                                      "failure no-positive-local", 0),
    }
    check(type(missing["events"]) is list, "failure pre-first events")
    observed = {"no-instance": 0, "no-positive-local": 0}
    previous_when = -1.0
    for event in missing["events"]:
        check(type(event) is list and len(event) == 2,
              "failure pre-first event")
        when, reason = event
        check(reason in observed, "failure pre-first reason")
        _number(when, "failure pre-first time", 0)
        check(when > previous_when, "failure pre-first event order")
        previous_when = when
        observed[reason] += 1
    check(counts == observed, "failure pre-first count mismatch")
    post = _keys(partial["post_first_missing"], {
        "no-instance", "no-positive-local", "events"},
        "failure partial post-first")
    post_counts = {
        "no-instance": _integer(post["no-instance"],
                                "failure post no-instance", 0),
        "no-positive-local": _integer(post["no-positive-local"],
                                      "failure post no-positive-local", 0),
    }
    check(type(post["events"]) is list, "failure post-first events")
    post_observed = {"no-instance": 0, "no-positive-local": 0}
    for event in post["events"]:
        check(type(event) is list and len(event) == 2,
              "failure post-first event")
        when, reason = event
        check(reason in post_observed, "failure post-first reason")
        _number(when, "failure post-first time", 0)
        post_observed[reason] += 1
    check(post_counts == post_observed,
          "failure post-first count mismatch")
    for key in ("first", "gapMs", "tailMs", "ready_wait_ms",
                "drained_wait_ms", "wallMs", "process_ms", "g_start_ms",
                "start_to_wait_ms", "sampler_stop_ms",
                "handoff_verify_ms", "x_send_ms", "proc_wait_return_ms",
                "summary_clock_ms"):
        if partial[key] is not None:
            _number(partial[key], "failure partial " + key, 0)
    if partial["first"] is not None:
        for event in missing["events"]:
            check(event[0] < partial["first"],
                  "failure pre-first event after first sample")
    return {
        "stage": partial["stage"],
        "ownerFailure": partial["ownerFailure"],
        "pre_first_missing": {
            "no-instance": counts["no-instance"],
            "no-positive-local": counts["no-positive-local"],
            "events": len(missing["events"]),
        },
        "post_first_missing": {
            "no-instance": post_counts["no-instance"],
            "no-positive-local": post_counts["no-positive-local"],
            "events": len(post["events"]),
        },
        "first_ms": partial["first"],
        "gap_ms": partial["gapMs"],
        "tail_ms": partial["tailMs"],
        "ready_wait_ms": partial["ready_wait_ms"],
        "drained_wait_ms": partial["drained_wait_ms"],
        "wall_ms": partial["wallMs"],
        "process_ms": partial["process_ms"],
        "g_start_ms": partial["g_start_ms"],
        "start_to_wait_ms": partial["start_to_wait_ms"],
        "x_send_ms": partial["x_send_ms"],
        "proc_wait_return_ms": partial["proc_wait_return_ms"],
        "summary_clock_ms": partial["summary_clock_ms"],
    }


def _original_screening(record, results, plan):
    section = record.get("original_screening_5pct")
    _keys(section, {
        "policy", "reported_separately", "threshold", "candidate_claimed",
        "aa15_release_claimed", "all_arms", "pairs"}, "original screening")
    check(section["reported_separately"] is True,
          "original 5% screening not reported separately")
    check(section["threshold"] == 0.05, "original screening threshold")
    check(section["candidate_claimed"] is False,
          "static verifier must not claim candidate")
    check(section["aa15_release_claimed"] is False,
          "AA15 release must not be claimed")
    normal = {(r["arm"], r["direction"]): r for r in results
              if r["phase"] == "normal"}
    expected_arms = {}
    for direction in ("forward", "reverse"):
        for arm in plan["arms"]:
            entry = normal.get((arm, direction))
            check(entry is not None, "missing normal arm entry")
            check(entry["repeat_count"] == plan["normal_repeat_count"] == 1,
                  "normal 5% entry repeat count must be 1")
            expected_arms[(arm, direction)] = {
                "arm": arm,
                "direction": direction,
                "order": entry["order"],
                "process_ms": entry["timing"]["process_whole_ms"],
            }
    all_arms = section["all_arms"]
    check(type(all_arms) is list and len(all_arms) == len(expected_arms),
          "all-arms screening coverage")
    seen_arms = set()
    checked_arms = []
    for item in all_arms:
        _keys(item, {"arm", "direction", "order", "process_ms"},
              "all-arms entry")
        key = (item["arm"], item["direction"])
        check(key in expected_arms, "unexpected all-arms entry")
        check(key not in seen_arms, "duplicate all-arms entry")
        seen_arms.add(key)
        want = expected_arms[key]
        check(item["order"] == want["order"], "all-arms order mismatch")
        check(_close(item["process_ms"], want["process_ms"], tol=1e-9),
              "all-arms process mismatch")
        checked_arms.append(want)
    check(seen_arms == set(expected_arms), "all-arms coverage")
    expected_pairs = {}
    for direction in ("forward", "reverse"):
        v20 = normal.get(("20", direction))
        check(v20 is not None, "missing V20 normal entry")
        p20 = v20["timing"]["process_whole_ms"]
        for arm in plan["v24_arms"]:
            v24 = normal.get((arm, direction))
            check(v24 is not None, "missing V24 normal entry")
            p24 = v24["timing"]["process_whole_ms"]
            reduction = 1.0 - p24 / p20
            expected_pairs[(arm, direction)] = {
                "direction": direction,
                "v24_arm": arm,
                "v20_order": v20["order"],
                "v24_order": v24["order"],
                "v20_process_ms": p20,
                "v24_process_ms": p24,
                "full_process_reduction": reduction,
                "meets_5pct": reduction >= 0.05,
            }
    pairs = section["pairs"]
    check(type(pairs) is list and len(pairs) == len(expected_pairs),
          "original screening pair coverage")
    seen = set()
    checked = []
    for pair in pairs:
        _keys(pair, {
            "direction", "v24_arm", "v20_order", "v24_order",
            "v20_process_ms", "v24_process_ms", "full_process_reduction",
            "meets_5pct"}, "screening pair")
        key = (pair["v24_arm"], pair["direction"])
        check(key in expected_pairs, "unexpected screening pair")
        check(key not in seen, "duplicate screening pair")
        seen.add(key)
        want = expected_pairs[key]
        for field in ("v20_order", "v24_order"):
            check(pair[field] == want[field], "screening %s mismatch" % field)
        for field in ("v20_process_ms", "v24_process_ms"):
            check(_close(pair[field], want[field], tol=1e-9),
                  "screening %s mismatch" % field)
        check(_close(pair["full_process_reduction"],
                     want["full_process_reduction"], tol=1e-9),
              "screening reduction mismatch")
        check(pair["meets_5pct"] is want["meets_5pct"],
              "screening threshold result mismatch")
        checked.append({**want, "full_process_reduction": (
            want["full_process_reduction"])})
    check(seen == set(expected_pairs), "screening pair coverage")
    return {
        "reported_separately": True,
        "threshold": 0.05,
        "candidate_claimed": False,
        "aa15_release_claimed": False,
        "aa15_note": "historical AA15 calibration/holdout not claimed",
        "all_arms": checked_arms,
        "pairs": checked,
    }


def validate_batch_record(record):
    check(type(record) is dict, "record must be a dict")
    required = {
        "schema", "label", "index", "width", "height", "arms",
        "pin", "build_lock", "repeat_plan", "approved",
        "previous_check", "controls_approved",
        "entries", "launches", "instant", "hosts", "passed", "valid",
        "promotion", "elapsed", "scan", "clean", "warnings", "aa_drift",
        "original_screening_5pct", "failure",
    }
    missing = required - set(record)
    check(not missing, "missing record fields: %s" % sorted(missing))
    check(record["schema"] == "iir25-tier-record-v1", "record schema")
    index = _integer(record["index"], "tier index", 0, 4)
    plan = batch_plan(index)
    check(record["label"] == "g%da" % index, "record label/index")
    check((record["width"], record["height"]) ==
          (plan["width"], plan["height"]), "record tier mismatch")
    check(record["arms"] == plan["arms"], "record arms mismatch")
    passed_flag = _bool(record["passed"], "passed")
    for key in ("pin", "build_lock"):
        value = record[key]
        check(value is None or (type(value) is str and value != ""),
              "invalid " + key)
        if passed_flag:
            check(type(value) is str and value != "", "missing " + key)
    _keys(record["repeat_plan"],
          {"count", "v24_only", "frozen_before_device",
           "normal_repeat_count", "repeat_sequence"}, "repeat plan")
    check(record["repeat_plan"]["count"] == REPEAT_FIXED and
          record["repeat_plan"]["v24_only"] is True and
          record["repeat_plan"]["frozen_before_device"] is True and
          record["repeat_plan"]["normal_repeat_count"] == 1 and
          record["repeat_plan"]["repeat_sequence"] ==
          plan["repeat_sequence"],
          "repeat plan mismatch")
    _keys(record["approved"], {"index", "previous"}, "approved file")
    check(record["approved"]["index"] == index, "approved index mismatch")
    if index == 0:
        check(record["approved"]["previous"] is None,
              "tier 0 previous must be null")
        _keys(record["previous_check"],
              {"required", "label", "exit", "passed", "index", "pin",
               "build_lock"},
              "previous check")
        check(record["previous_check"]["required"] is False and
              record["previous_check"]["label"] is None and
              record["previous_check"]["exit"] is None and
              record["previous_check"]["passed"] is None and
              record["previous_check"]["index"] is None and
              record["previous_check"]["pin"] is None and
              record["previous_check"]["build_lock"] is None,
              "tier 0 previous check")
    else:
        previous = record["approved"]["previous"]
        check(type(previous) is str and previous == "g%da" % (index - 1),
              "approved previous label")
        previous_check = _keys(record["previous_check"], {
            "required", "label", "exit", "passed", "index", "pin",
            "build_lock"}, "previous check")
        check(previous_check["required"] is True and
              previous_check["label"] == previous and
              previous_check["exit"] == 0 and
              previous_check["passed"] is True and
              previous_check["index"] == index - 1,
              "previous tier not passed/zero-exit")
        for key in ("pin", "build_lock"):
            value = previous_check[key]
            check(value is None or (type(value) is str and value != ""),
                  "invalid previous " + key)
            if passed_flag:
                check(value == record[key],
                      "previous qualification pin/build_lock mismatch")
            elif value is not None and record[key] is not None:
                check(value == record[key],
                      "previous qualification pin/build_lock mismatch")
    check(record["controls_approved"] is True, "controls not approved")
    _bool(record["promotion"], "promotion")
    check(record["promotion"] is False, "record must not promote")
    _bool(record["clean"], "clean")
    entries = record["entries"]
    check(type(entries) is list, "missing entries list")
    instant = record["instant"]
    launches = record["launches"]
    launch_info = _validate_launches(record, entries, instant)
    failed = not passed_flag
    if failed:
        check(record["valid"] == 0, "failed batch must have zero valid")
        check(entries == [], "failed batch entries must be empty")
        failure = _keys(record["failure"], {
            "reason", "message", "type", "stage", "entry_index", "hosts",
            "secondary", "partial", "unknown_start", "clean"},
            "failure")
        check(type(failure["reason"]) is str and failure["reason"] != "",
              "missing first error reason")
        check(type(failure["message"]) is str, "missing first error message")
        check(type(failure["type"]) is str and failure["type"] != "",
              "missing first error type")
        check(type(failure["stage"]) is str and failure["stage"] != "",
              "missing first error stage")
        check(failure["entry_index"] == len(launches),
              "first error entry index")
        check(_is_int(failure["hosts"]) and failure["hosts"] >= 0,
              "failure hosts")
        check(type(failure["secondary"]) is list,
              "missing secondary errors")
        _bool(failure["unknown_start"], "failure unknown_start")
        _bool(failure["clean"], "failure clean")
        check(failure["clean"] is True, "failed batch failure cleanup")
        partial = _validate_failure_partial(failure["partial"])
        check(record["clean"] is True, "failed batch not cleaned")
        scan_info = validate_failed_prescreen(record["scan"])
        summary = {
            "schema": "iir25-verification-summary-v1",
            "label": record["label"],
            "tier": plan,
            "passed": False,
            "valid_entries": 0,
            "expected_entries": plan["expected_entries"],
            "promotion": False,
            "clean": True,
            "failure": dict(failure),
            "failure_partial": partial,
            "launch": launch_info,
            "scan": scan_info,
            "warnings": None,
            "aa_drift": None,
            "original_screening_5pct": {
                "reported_separately": True,
                "candidate_claimed": False,
                "aa15_release_claimed": False,
                "pairs": None,
            },
            "fp32_verbatim": None,
            "seam_tail_disconnected": None,
            "same_process_repeats": None,
            "budget_ok": None,
            "missing_measurements": None,
        }
        return summary
    # Passed record.
    check(record["failure"] is None, "passed record has failure")
    check(record["valid"] == plan["expected_entries"],
          "valid entry count mismatch")
    check(record["hosts"] == plan["expected_entries"],
          "host count mismatch")
    check(len(entries) == plan["expected_entries"],
          "entry count mismatch")
    check(_is_number(record["elapsed"]) and
          0 < record["elapsed"] < 900, "group deadline")
    check(record["clean"] is True, "temp cleanup")
    scan_info = validate_prescreen(record["scan"], require_terminal=True)
    results = []
    seen = set()
    repeat_orders = []
    for entry, schedule in zip(entries, plan["schedule"]):
        info = validate_entry(entry, plan, schedule)
        key = (info["arm"], info["mode"], info["phase"],
               info["direction"])
        if info["phase"] == "repeat":
            repeat_orders.append(info["order"])
        else:
            check(key not in seen, "duplicate entry schedule")
            seen.add(key)
        results.append(info)
    check(seen == {(row["arm"], row["mode"], row["phase"],
                    row["direction"]) for row in plan["schedule"]
                   if row["phase"] != "repeat"},
          "incomplete entry schedule")
    check(repeat_orders == [row["order"] for row in plan["schedule"]
                            if row["phase"] == "repeat"],
          "incomplete repeat block schedule")
    # Warnings, AA drift and original screening are recomputed independently.
    warnings = _compute_warnings(results)
    check(record["warnings"] == warnings, "warning summary mismatch")
    aa_drift = _compute_aa_drift(results, plan)
    check(record["aa_drift"] == aa_drift, "AA drift summary mismatch")
    screening = _original_screening(record, results, plan)
    exact_total = sum(1 for row in plan["schedule"] if row["mode"] == "exact")
    exact_ok = sum(1 for r in results
                   if r["mode"] == "exact" and r["proof"]["exact_verbatim"])
    seam_ok = sum(1 for r in results if r["proof"]["seam_tail_ok"])
    repeat_entries = [r for r in results if r["phase"] == "repeat"]
    repeat_ok = sum(1 for r in repeat_entries
                    if r["stats"].get("repeat_identical") is True and
                    r["stats"].get("repeat_count") == REPEAT_FIXED and
                    r["repeat_count"] == REPEAT_FIXED)
    same_process_ok = (
        len(repeat_entries) == len(plan["repeat_sequence"]) and
        len(repeat_entries) > 0 and repeat_ok == len(repeat_entries))
    v18_peaks = [r["stats"]["peak_bytes"] for r in results
                 if r["arm"] == "18"]
    stream_peaks = [r["stats"]["peak_bytes"] for r in results
                    if r["arm"] != "18"]
    check(len(results) > 0, "missing allocation peaks")
    check(v18_peaks == [] or max(v18_peaks) <= V18_CAP,
          "V18 cumulative actual over 256 MiB")
    check(stream_peaks == [] or max(stream_peaks) <= BUDGET_BYTES,
          "V20/V24 cumulative actual over 4 MiB")
    check(all(r["stats"]["budget_ok"] for r in results),
          "budget validation failed")
    return {
        "schema": "iir25-verification-summary-v1",
        "label": record["label"],
        "tier": plan,
        "passed": True,
        "valid_entries": len(results),
        "expected_entries": plan["expected_entries"],
        "promotion": False,
        "clean": True,
        "launch": launch_info,
        "scan": scan_info,
        "warnings": warnings,
        "aa_drift": aa_drift,
        "original_screening_5pct": screening,
        "fp32_verbatim": exact_total > 0 and exact_ok == exact_total,
        "seam_tail_disconnected": seam_ok == len(results) and len(results) > 0,
        "same_process_repeats": same_process_ok,
        "budget_ok": True,
        "v18_cumulative_actual_peak_bytes": (
            max(v18_peaks) if v18_peaks else None),
        "v20_v24_cumulative_actual_peak_bytes": (
            max(stream_peaks) if stream_peaks else None),
        "missing_measurements": 0,
        "entries": results,
    }


def validate_record_file(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return validate_batch_record(data)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["--plan"]:
        print(json.dumps([batch_plan(index) for index in range(5)],
                         indent=2, sort_keys=True))
        return 0
    if not argv:
        print("usage: verify25.py <record.json>... | --plan",
              file=sys.stderr)
        return 2
    summaries = []
    for name in argv:
        try:
            summaries.append(validate_record_file(name))
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            print(json.dumps({"file": name, "ok": False,
                              "error": str(exc)}))
            return 1
    print(json.dumps({"ok": True, "records": summaries},
                     indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
