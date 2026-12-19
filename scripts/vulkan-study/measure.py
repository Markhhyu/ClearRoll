"""Compare Vulkan synchronization, slot reuse and FP16 on audited B1 float planes."""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from statistics import median

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/imaging-next"))
import native

b1, check = native.b1, native.check
evidence = native.evidence
CONTROLS = np.array([0, 1e-10, -1e-10, -0.25, 0.184, 1.0001, 2, 300], dtype="<f4")
NAMES = ("float32", "storage16", "arithmetic16")
SKIPS = {
    "loader",
    "device_api",
    "compute",
    "timeline",
    "sync2",
    "storage16",
    "arithmetic16",
    "push_feature",
    "push_limit",
}
PUSH_LABEL = "1.4-push/float32"
REFERENCE_LABEL = "1.4/float32"
PLAN = [(1, 1), (2, 1), (2, 1), (1, 1)]
FP32_PLAN = [(1, 0), *PLAN, (1, 0)]
PUSH_SKIPS = {"push_feature", "push_limit"}
PUSH_QUERY_KEYS = ("push_feature", "max_push_descriptors", "push_entry")
SKIP_FORBIDDEN = (
    "frames",
    "allocated",
    "scratch_bytes",
    "host_type",
    "host_flags",
    "heap",
    "heap_size",
    "gpu_us",
    "timestamp_bits",
    "period_ns",
    "batch_us_per_frame",
    "binding",
    "descriptor_pools",
    "descriptor_sets",
    "push_calls",
    "bind_calls",
    "output_sha256",
)


def is_int(value):
    return type(value) is int


def require_str(value, what):
    check(type(value) is str and bool(value), what)
    return value


def int_field(row, key):
    value = row.get(key)
    check(is_int(value), f"missing integer {key}")
    return value


def api_version(row, key):
    value = int_field(row, key)
    check(0 <= value < (1 << 32), f"invalid {key}")
    return value


def device_key(row):
    name = row.get("device")
    check(type(name) is str and bool(name.strip()), "missing device name")
    return " ".join(name.casefold().split())


def load_planes(root):
    record, _ = evidence.read_json(root / "baseline.json")
    build = root / "baseline"
    lib = build / "engine" / ("spektrafilm_engine.dll" if os.name == "nt" else "spektrafilm_engine.so")
    stages = build / ("study_stages.exe" if os.name == "nt" else "study_stages")
    inputs = {
        "library_sha256": b1.digest(lib),
        "probe_sha256": b1.digest(stages),
        "input_assets_sha256": b1.inputs_digest(build / "engine/resources"),
    }
    native.check_tests(build / "tests.xml")
    check(inputs == record["inputs"] and record["loss_latch"] == "injected", "baseline identity changed")
    folders = [build / f"{kind}-{api}" for api in evidence.APIS for kind in ("base", "repeat")]
    modes, receipts, gpu = evidence.audit_device(folders, inputs, set(), "B1")
    check(record["receipts"] == receipts and record["gpu"] == gpu, "baseline receipt mismatch")
    # Both reference APIs were replayed. Feed only the 1.2 planes to every candidate.
    planes = {"controls": CONTROLS}
    for route in b1.MODES:
        for stage in ("scene", *b1.STAGES):
            file = stage + ".f32"
            data = b1.read_array(build / "base-1.2" / route / file)
            expected = modes["1.2"][route]["files"][file]["sha256"]
            check(hashlib.sha256(data.tobytes()).hexdigest() == expected, "input drift")
            planes[route + "/" + stage] = data.ravel()
    return record, planes


def inspect(values, output, mode):
    check(output.size == 2 * values.size and np.isfinite(output).all(), "bad readback")
    actual, floor = output.reshape(2, -1)
    if mode == 0:
        check(actual.tobytes() == values.tobytes(), "FP32 copy changed bits")
    else:
        # Check the exact controls too. A shader alias must not pass for a precision experiment.
        check(actual[1] == 0 and actual[5] == 1 and actual[7] == 300, "FP16 storage control failed")
    if mode == 2:
        check(np.array_equal(floor, np.maximum(actual, 0)), "missing FP16 arithmetic control")
    else:
        check(np.array_equal(floor, np.maximum(actual, 0) + np.float32(1e-10)), "wrong FP32 floor")
    return actual, floor


def errors(planes, actual, floor):
    result = {}
    start = 0
    for name, ref in planes.items():
        end = start + ref.size
        current = actual[start:end]
        diff = np.abs(current.astype(np.float64) - ref)
        result[name] = {
            "count": ref.size,
            "changed": int(np.count_nonzero(current.view("<u4") != ref.view("<u4"))),
            "max_abs": float(diff.max()),
            "to_zero": int(np.count_nonzero((ref != 0) & (current == 0))),
            "invalid_log_input": int(np.count_nonzero(floor[start:end] <= 0)),
        }
        start = end
    check(start == len(actual) == len(floor), "incomplete plane inventory")
    return result


def base_identity(row):
    return (
        device_key(row),
        int_field(row, "driver"),
        int_field(row, "type"),
        api_version(row, "supported"),
    )


def full_identity(row):
    return base_identity(row) + (
        api_version(row, "loader"),
        int_field(row, "vendor"),
        int_field(row, "device_id"),
        require_str(row.get("device_uuid"), "missing device_uuid"),
        require_str(row.get("driver_uuid"), "missing driver_uuid"),
    )


def optional_identity(row):
    for key in ("vendor", "device_id"):
        if key in row:
            int_field(row, key)
    for key in ("device_uuid", "driver_uuid"):
        if key in row:
            require_str(row[key], f"bad {key}")


def memory_key(row):
    return int_field(row, "host_type"), int_field(row, "host_flags")


def workload_key(row):
    return (
        int_field(row, "frames"),
        int_field(row, "scratch_bytes"),
        int_field(row, "allocated"),
        int_field(row, "timestamp_bits"),
    )


def check_request(row, api, mode, depth, prefer=None, strict=True):
    for key, expected in (("api", api), ("mode", mode), ("depth", depth)):
        if strict or key in row:
            check(is_int(row.get(key)) and row[key] == expected, "wrong variant")
    cached = row.get("prefer_cached")
    if prefer is not None:
        check(is_int(cached) and cached == prefer, "wrong cache preference")
    elif "prefer_cached" in row:
        check(is_int(cached) and cached in (0, 1), "wrong cache preference")
    if strict or "map2" in row:
        check(is_int(row.get("map2")) and row["map2"] == int(api == 4), "wrong Vulkan path")


def check_run_evidence(row, api, mode, depth, prefer, push, require_sha=False, gpu=None):
    check(is_int(row.get("header_version")) and row["header_version"] == 371, "unexpected Vulkan headers")
    check_request(row, api, mode, depth, prefer)
    version = (1 << 22) + (api << 12)
    check(
        api_version(row, "loader") >= version and api_version(row, "supported") >= version,
        "API below request",
    )
    identity = full_identity(row) if api == 4 else base_identity(row)
    if api != 4:
        optional_identity(row)
    if gpu is not None:
        check(identity[0] == gpu, "B1 device mismatch")
    check(int_field(row, "timeline") == 1, "missing completions")
    frames = int_field(row, "frames")
    check(frames == 10, "missing completions")
    check(int_field(row, "sync2") == int(api >= 3), "wrong Vulkan path")
    storage16 = int_field(row, "storage16")
    arithmetic16 = int_field(row, "arithmetic16")
    check(not mode or storage16 == 1, "missing storage16")
    check(mode != 2 or arithmetic16 == 1, "missing arithmetic16")
    if push:
        check(is_int(row.get("push_feature")) and row["push_feature"] == 1, "missing push capability")
        check(
            is_int(row.get("max_push_descriptors")) and row["max_push_descriptors"] >= 2,
            "insufficient maxPushDescriptors",
        )
        check(is_int(row.get("push_entry")) and row["push_entry"] == 1, "missing push entry")
        check(row.get("binding") == "push", "push path not actually bound")
        check(
            int_field(row, "descriptor_pools") == 0 and int_field(row, "descriptor_sets") == 0,
            "push allocated descriptors",
        )
        check(
            int_field(row, "push_calls") == frames and int_field(row, "bind_calls") == 0,
            "wrong push counts",
        )
    else:
        check(not any(key in row for key in PUSH_QUERY_KEYS), "push capability on descriptor-set path")
        check(row.get("binding") == "descriptor_set", "missing descriptor set binding")
        check(
            int_field(row, "descriptor_pools") == 1 and int_field(row, "descriptor_sets") == depth,
            "descriptor allocation",
        )
        check(
            int_field(row, "push_calls") == 0 and int_field(row, "bind_calls") == frames, "wrong set counts"
        )
    memory = memory_key(row)
    workload = workload_key(row)
    if require_sha:
        require_str(row.get("output_sha256"), "missing output digest")
    return identity, memory, workload


def check_skip_evidence(row, api, mode, depth, prefer, push, gpu=None):
    check(is_int(row.get("header_version")) and row["header_version"] == 371, "unexpected Vulkan headers")
    check_request(row, api, mode, depth, prefer if push else None, strict=push)
    if not push and "prefer_cached" in row and prefer is not None:
        check(row["prefer_cached"] == prefer, "wrong cache preference")
    if push:
        check(api == 4 and mode == 0, "push variant requires Vulkan 1.4 FP32")
    else:
        check(not any(key in row for key in PUSH_QUERY_KEYS), "push capability on descriptor-set path")
    reason = row.get("skip")
    check(type(reason) is str and reason in SKIPS, "unrecognized skip")
    check(not any(key in row for key in SKIP_FORBIDDEN), "measurement evidence on skipped run")
    loader = api_version(row, "loader")
    version = (1 << 22) + (api << 12)
    if reason == "loader":
        check(loader < version, "bad loader skip")
        check(
            not any(
                key in row
                for key in (
                    "device",
                    "type",
                    "driver",
                    "supported",
                    "vendor",
                    "device_id",
                    "device_uuid",
                    "driver_uuid",
                    "timeline",
                    "sync2",
                    "storage16",
                    "arithmetic16",
                    *PUSH_QUERY_KEYS,
                )
            ),
            "evidence after loader skip",
        )
        return
    check_device(row, gpu)
    int_field(row, "type")
    int_field(row, "driver")
    supported = api_version(row, "supported")
    if reason == "device_api":
        check(loader >= version and supported < version, "bad device skip")
        check(
            not any(
                key in row
                for key in (
                    "vendor",
                    "device_id",
                    "device_uuid",
                    "driver_uuid",
                    "timeline",
                    "sync2",
                    "storage16",
                    "arithmetic16",
                    *PUSH_QUERY_KEYS,
                )
            ),
            "evidence after device_api skip",
        )
        return
    check(loader >= version and supported >= version, "bad device skip")
    if api == 4:
        full_identity(row)
    else:
        base_identity(row)
        optional_identity(row)
    timeline = int_field(row, "timeline")
    sync2 = int_field(row, "sync2")
    storage16 = int_field(row, "storage16")
    arithmetic16 = int_field(row, "arithmetic16")
    if push:
        check(is_int(row.get("push_feature")) and row["push_feature"] in (0, 1), "missing push query")
        check(
            is_int(row.get("max_push_descriptors")) and row["max_push_descriptors"] >= 0,
            "missing push limit",
        )
        check("push_entry" not in row, "push entry on skipped run")
    else:
        check(not any(key in row for key in PUSH_QUERY_KEYS), "push capability on descriptor-set path")
        check(reason not in PUSH_SKIPS, "push skip on descriptor-set path")
    if reason == "timeline":
        check(timeline == 0, "bad timeline skip")
        return
    check(timeline == 1, "bad skip ordering")
    if api >= 3:
        if reason == "sync2":
            check(sync2 == 0, "bad sync2 skip")
            return
        check(sync2 == 1, "bad skip ordering")
    else:
        check(sync2 == 0, "bad sync2 evidence")
        check(reason != "sync2", "bad sync2 skip")
    if mode:
        if reason == "storage16":
            check(storage16 == 0, "bad storage skip")
            return
        check(storage16 == 1, "bad skip ordering")
    else:
        check(reason != "storage16", "bad storage skip")
    if mode == 2:
        if reason == "arithmetic16":
            check(arithmetic16 == 0, "bad arithmetic skip")
            return
        check(arithmetic16 == 1, "bad skip ordering")
    else:
        check(reason != "arithmetic16", "bad arithmetic skip")
    if push:
        if reason == "push_feature":
            check(row["push_feature"] == 0, "bad push feature skip")
            return
        check(row["push_feature"] == 1, "bad skip ordering")
        if reason == "push_limit":
            check(row["max_push_descriptors"] < 2, "bad push limit skip")
            return
        check(row["max_push_descriptors"] >= 2, "bad skip ordering")
    else:
        check(reason not in PUSH_SKIPS, "push skip on descriptor-set path")
    check(reason == "compute", "bad skip reason")


def check_device(row, gpu=None):
    key = device_key(row)
    if gpu is not None:
        check(key == gpu, "B1 device mismatch")
    return key


def validate(row, api, mode, depth, count, gpu, push=False, prefer=None):
    # A stale binary can still produce plausible driver capability skips.
    if push:
        check(api == 4 and mode == 0, "push variant requires Vulkan 1.4 FP32")
    if "skip" in row:
        check_skip_evidence(row, api, mode, depth, prefer, push, gpu)
        return
    check_run_evidence(row, api, mode, depth, prefer, push, gpu=gpu)
    expected = depth * (count + 1) * (2 if mode else 4)
    minimum = expected + depth * (count + 1) * 12
    check(row["scratch_bytes"] == expected and minimum <= row["allocated"] <= 32 << 20, "wrong allocation")
    check(0 <= row["timestamp_bits"] <= 64, "timestamp width")
    samples = row["gpu_us"]
    check(type(samples) is list, "incomplete timestamps")
    check(len(samples) == (10 if row["timestamp_bits"] else 0), "incomplete timestamps")
    check(
        all(type(value) in (int, float) and math.isfinite(value) and value >= 0 for value in samples),
        "invalid timestamps",
    )
    check(
        type(row["batch_us_per_frame"]) in (int, float) and 0 < row["batch_us_per_frame"] < math.inf,
        "invalid batch time",
    )


def check_skip_pair(reference, candidate, reason):
    check(api_version(reference, "loader") == api_version(candidate, "loader"), "skip loader mismatch")
    if reason == "loader":
        return
    check(base_identity(reference) == base_identity(candidate), "skip device identity mismatch")
    if reason == "device_api":
        return
    check(full_identity(reference) == full_identity(candidate), "skip device identity mismatch")


def check_same_run(left, right, depth, prefer):
    left_info = check_run_evidence(left, 4, 0, depth, prefer, False, require_sha=True)
    right_info = check_run_evidence(right, 4, 0, depth, prefer, True, require_sha=True)
    check(left_info[0] == right_info[0], "push device identity mismatch")
    check(left_info[1] == right_info[1], "push memory identity mismatch")
    check(left_info[2] == right_info[2], "push workload mismatch")
    check(left["output_sha256"] == right["output_sha256"], "push output drift")


def check_batch_consistency(rows, push_rows=None):
    all_rows = list(rows) + (list(push_rows) if push_rows is not None else [])
    ident = full_identity(all_rows[0])
    for row in all_rows:
        check(full_identity(row) == ident, "1.4 batch device identity mismatch")
    for prefer in sorted({prefer for _, prefer in FP32_PLAN}):
        group = [row for (depth, p), row in zip(FP32_PLAN, rows) if p == prefer]
        if push_rows is not None:
            group += [row for (depth, p), row in zip(FP32_PLAN, push_rows) if p == prefer]
        memory = memory_key(group[0])
        for row in group:
            check(memory_key(row) == memory, "1.4 batch memory identity mismatch")
    if push_rows is not None:
        limit = int_field(push_rows[0], "max_push_descriptors")
        for row in push_rows:
            check(int_field(row, "max_push_descriptors") == limit, "push limit drift")


def check_push_structure(results, gpu=None):
    check(PUSH_LABEL in results, "missing push variant")
    candidate = results[PUSH_LABEL]
    check(type(candidate) is dict, "bad variant record")
    push_runs = "runs" in candidate
    if push_runs:
        check(
            REFERENCE_LABEL in results and "runs" in results[REFERENCE_LABEL],
            "unpaired push descriptor path",
        )
        reference = results[REFERENCE_LABEL]
        check(type(reference) is dict, "bad variant record")
        ref_list, push_list = reference["runs"], candidate["runs"]
        check(type(ref_list) is list and type(push_list) is list, "bad run list")
        check(len(ref_list) == len(push_list) == len(FP32_PLAN), "push pair count mismatch")
        for (depth, prefer), left, right in zip(FP32_PLAN, ref_list, push_list):
            check_same_run(left, right, depth, prefer)
            if gpu is not None:
                check(device_key(left) == gpu and device_key(right) == gpu, "push device mismatch")
        check_batch_consistency(ref_list, push_list)
        return ref_list, push_list
    check(REFERENCE_LABEL in results, "missing 1.4 reference")
    reference = results[REFERENCE_LABEL]
    check(type(reference) is dict, "bad variant record")
    ref_runs = "runs" in reference
    check_skip_evidence(candidate, 4, 0, FP32_PLAN[0][0], FP32_PLAN[0][1], True, gpu)
    if ref_runs:
        ref_list = reference["runs"]
        check(type(ref_list) is list and len(ref_list) == len(FP32_PLAN), "reference run count")
        for (depth, prefer), left in zip(FP32_PLAN, ref_list):
            check_run_evidence(left, 4, 0, depth, prefer, False, require_sha=True)
            if gpu is not None:
                check(device_key(left) == gpu, "push device mismatch")
        check_batch_consistency(ref_list)
        check(candidate["skip"] in PUSH_SKIPS, "impossible push skip")
        check(full_identity(candidate) == full_identity(ref_list[0]), "push device identity mismatch")
        return ref_list, None
    check_skip_evidence(reference, 4, 0, FP32_PLAN[0][0], FP32_PLAN[0][1], False, gpu)
    check(candidate["skip"] == reference["skip"], "skip mismatch")
    check_skip_pair(reference, candidate, candidate["skip"])
    return None, None


def output_path(out, api, mode, index, push=False):
    return out / (f"4-0-push-{index}.bin" if push else f"{api}-{mode}-{index}.bin")


def probe_variant(build, out, args, gpu, planes, values, source, api, mode, push):
    label = PUSH_LABEL if push else f"1.{api}/{NAMES[mode]}"
    program = build / ("vk_study.exe" if os.name == "nt" else "vk_study")
    runs = []
    first = None
    metrics = None
    plan = FP32_PLAN if mode == 0 else PLAN
    for index, (depth, prefer) in enumerate(plan):
        dest = output_path(out, api, mode, index, push)
        command = [
            program,
            str(api),
            str(mode),
            str(depth),
            str(args.device),
            source,
            build / f"pass{mode}.spv",
            dest,
            str(prefer),
        ]
        if push:
            command.append("--require-push" if args.require_push else "--push")
        raw = subprocess.check_output(command, timeout=45, cwd=out, text=True)
        try:
            row = json.loads(raw, object_pairs_hook=evidence.unique_keys)
        except json.JSONDecodeError:
            print(raw[:4096], file=sys.stderr)
            raise
        validate(row, api, mode, depth, values.size, gpu, push=push, prefer=prefer)
        if "skip" in row:
            check(not runs and not dest.exists(), "unexpected partial skip")
            print(label, "skipped", row["skip"], flush=True)
            return row
        check(row["prefer_cached"] == prefer and row["host_flags"] & 6 == 6, "wrong host memory")
        check(dest.stat().st_size == 2 * values.size * 4, "bad readback size")
        data = np.fromfile(dest, dtype="<f4")
        actual, floor = inspect(values, data, mode)
        if first is None:
            first = data
            metrics = errors(planes, actual, floor)
        else:
            check(first.tobytes() == data.tobytes(), "slot or repeat changed bits")
        row["output_sha256"] = b1.digest(dest)
        runs.append(row)
    live = [v for k, v in metrics.items() if k != "controls"]
    summary = {k: sum(v[k] for v in live) for k in ("count", "changed", "to_zero", "invalid_log_input")}
    summary["max_abs"] = max(v["max_abs"] for v in live)
    if mode == 0:
        summary["cache_comparison"] = (
            "same_type" if runs[0]["host_type"] == runs[1]["host_type"] else "distinct"
        )
        summary["first_available_us"] = median(
            r["batch_us_per_frame"] for r in runs if not r["prefer_cached"]
        )
    for d in (1, 2):
        selected = [r for r in runs if r["depth"] == d and r["prefer_cached"]]
        times = [t for r in selected for t in r["gpu_us"][2:]]
        summary[f"slots_{d}"] = {
            "gpu_us": median(times) if times else None,
            "batch_us_per_frame": median(r["batch_us_per_frame"] for r in selected),
            "allocated_bytes": selected[0]["allocated"],
        }
    print(label, json.dumps(summary), flush=True)
    return {"runs": runs, "planes": metrics, "summary": summary}


def probe(build, out, args, gpu, planes):
    values = np.concatenate(list(planes.values()))
    source = out / "input.f32"
    values.tofile(source)
    results = {}
    for api in (2, 3, 4):
        for mode in range(3):
            label = f"1.{api}/{NAMES[mode]}"
            results[label] = probe_variant(build, out, args, gpu, planes, values, source, api, mode, False)
    if args.push:
        results[PUSH_LABEL] = probe_variant(build, out, args, gpu, planes, values, source, 4, 0, True)
    return results


def compare_push(results, out, gpu, input_sha):
    require_str(input_sha, "missing input digest")
    ref_list, push_list = check_push_structure(results, gpu)
    candidate = results[PUSH_LABEL]
    if push_list is None:
        return {
            "status": "skipped",
            "reference": REFERENCE_LABEL,
            "candidate": PUSH_LABEL,
            "skip": candidate["skip"],
            "device": gpu,
            "input_sha256": input_sha,
        }
    pairs = []
    for index, ((depth, prefer), left, right) in enumerate(zip(FP32_PLAN, ref_list, push_list)):
        left_path = output_path(out, 4, 0, index)
        right_path = output_path(out, 4, 0, index, True)
        left_bytes, right_bytes = left_path.read_bytes(), right_path.read_bytes()
        check(
            b1.digest(left_path) == left["output_sha256"]
            and b1.digest(right_path) == right["output_sha256"],
            "pair digest mismatch",
        )
        pairs.append(
            {
                "index": index,
                "depth": depth,
                "prefer_cached": prefer,
                "reference_sha256": left["output_sha256"],
                "push_sha256": right["output_sha256"],
                "bytes": len(left_bytes),
                "reference_bytes": len(left_bytes),
                "push_bytes": len(right_bytes),
                "reference_binding": left["binding"],
                "push_binding": right["binding"],
                "reference_descriptor_pools": left["descriptor_pools"],
                "reference_descriptor_sets": left["descriptor_sets"],
                "reference_push_calls": left["push_calls"],
                "reference_bind_calls": left["bind_calls"],
                "push_descriptor_pools": right["descriptor_pools"],
                "push_descriptor_sets": right["descriptor_sets"],
                "push_push_calls": right["push_calls"],
                "push_bind_calls": right["bind_calls"],
                "identical": left_bytes == right_bytes,
            }
        )
    depths = sorted({pair["depth"] for pair in pairs})
    check(depths == [1, 2], "push slots incomplete")
    return {
        "status": "compared",
        "reference": REFERENCE_LABEL,
        "candidate": PUSH_LABEL,
        "device": gpu,
        "input_sha256": input_sha,
        "plan": [
            {"index": index, "depth": depth, "prefer_cached": prefer}
            for index, (depth, prefer) in enumerate(FP32_PLAN)
        ],
        "depths": depths,
        "pairs": pairs,
        "all_identical": all(pair["identical"] for pair in pairs),
        "reference_binding": "descriptor_set",
        "candidate_binding": "push",
    }


def verify_push(record):
    check(type(record) is dict, "bad push comparison")
    check(record.get("status") == "compared", "incomplete push comparison")
    check(
        record.get("reference") == REFERENCE_LABEL and record.get("candidate") == PUSH_LABEL,
        "push identity",
    )
    require_str(record.get("device"), "push identity missing")
    require_str(record.get("input_sha256"), "push identity missing")
    check(
        record.get("reference_binding") == "descriptor_set" and record.get("candidate_binding") == "push",
        "push binding mismatch",
    )
    pairs = record.get("pairs")
    check(type(pairs) is list and len(pairs) == len(FP32_PLAN), "push pair count mismatch")
    expected_plan = [
        {"index": index, "depth": depth, "prefer_cached": prefer}
        for index, (depth, prefer) in enumerate(FP32_PLAN)
    ]
    check(record.get("plan") == expected_plan, "push plan mismatch")
    first = None
    for index, ((depth, prefer), pair) in enumerate(zip(FP32_PLAN, pairs)):
        check(type(pair) is dict, "bad push pair")
        expected = (
            ("index", index, "push pair order"),
            ("depth", depth, "push plan mismatch"),
            ("prefer_cached", prefer, "push plan mismatch"),
            ("reference_descriptor_pools", 1, "reference allocation mismatch"),
            ("reference_descriptor_sets", depth, "reference allocation mismatch"),
            ("reference_push_calls", 0, "reference binding mismatch"),
            ("reference_bind_calls", 10, "reference binding mismatch"),
            ("push_descriptor_pools", 0, "push allocation mismatch"),
            ("push_descriptor_sets", 0, "push allocation mismatch"),
            ("push_push_calls", 10, "push binding mismatch"),
            ("push_bind_calls", 0, "push binding mismatch"),
        )
        for field, value, reason in expected:
            check(is_int(pair.get(field)) and pair[field] == value, reason)
        check(
            pair.get("reference_binding") == "descriptor_set" and pair.get("push_binding") == "push",
            "push binding mismatch",
        )
        ref_sha = require_str(pair.get("reference_sha256"), "empty output digest")
        push_sha = require_str(pair.get("push_sha256"), "empty output digest")
        check(ref_sha == push_sha, "push output drift")
        if first is None:
            first = ref_sha
        else:
            check(ref_sha == first, "push output drift")
        for field in ("reference_bytes", "push_bytes", "bytes"):
            check(is_int(pair.get(field)) and pair[field] > 0, "push output bytes")
        check(pair["bytes"] == pair["reference_bytes"] == pair["push_bytes"], "push output bytes")
        check(pair.get("identical") is True, "push output mismatch")
    check(sorted({pair["depth"] for pair in pairs}) == [1, 2], "push slots incomplete")
    check(record.get("depths") == [1, 2], "push slots incomplete")
    check(record.get("all_identical") is True, "push output mismatch")


def decide(results):
    done = [name for name, r in results.items() if "runs" in r]
    check("1.2/float32" in done, "missing Vulkan 1.2 control")
    reference = results["1.2/float32"]["runs"][0]["output_sha256"]
    for api in (2, 3, 4):
        key = f"1.{api}/float32"
        if key in done:
            check(results[key]["runs"][0]["output_sha256"] == reference, "API drift")
        for mode in ("storage16", "arithmetic16"):
            candidate = f"1.{api}/{mode}"
            if candidate in done:
                check(key in done, "unpaired mixed precision")
                check(results[candidate]["summary"]["changed"] > 0, "missing precision sensitivity")
    if PUSH_LABEL in results:
        _, push_list = check_push_structure(results)
        if push_list is not None:
            for run in push_list:
                check(run["output_sha256"] == reference, "push reference drift")
    return done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--require", nargs="+", default=["1.2/float32", "1.3/float32"])
    parser.add_argument(
        "--push", action="store_true", help="also run the optional Vulkan 1.4 core push descriptor study"
    )
    parser.add_argument(
        "--require-push",
        action="store_true",
        help="force the push descriptor path and fail when unavailable",
    )
    args = parser.parse_args()
    args.require = list(args.require)
    if args.require_push:
        args.push = True
        for label in (REFERENCE_LABEL, PUSH_LABEL):
            if label not in args.require:
                args.require.append(label)
    out = args.out.resolve()
    check(
        not out.is_relative_to(ROOT) and not out.is_relative_to(args.baseline.resolve()),
        "use fresh external output",
    )
    out.mkdir(parents=True)
    for key in (
        "APPDATA",
        "LOCALAPPDATA",
        "TMPDIR",
        "TMP",
        "TEMP",
        "XDG_CACHE_HOME",
        "CLEARROLL_TEST_DATA_DIR",
        "WEBVIEW2_USER_DATA_FOLDER",
    ):
        os.environ[key] = str(out)
    build = args.build.resolve(strict=True)
    record, planes = load_planes(args.baseline.resolve(strict=True))
    report = {
        "schema": 1,
        "probe_sha256": b1.digest(build / ("vk_study.exe" if os.name == "nt" else "vk_study")),
        "status": "incomplete",
        "baseline": record,
        "checkout": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=15
        ).strip(),
        "shaders": {str(i): b1.digest(build / f"pass{i}.spv") for i in range(3)},
    }
    if args.push:
        report["push_experiment"] = {"enabled": True, "required": bool(args.require_push)}
    path = out / "report.json"
    b1.write_json(path, report)
    report["variants"] = probe(build, out, args, record["gpu"], planes)
    report["input_sha256"] = b1.digest(out / "input.f32")
    b1.write_json(path, report)
    comparison = None
    if args.push:
        comparison = compare_push(report["variants"], out, record["gpu"], report["input_sha256"])
        report["push_comparison"] = comparison
        b1.write_json(path, report)
    if comparison is not None and comparison["status"] == "compared":
        verify_push(comparison)
    if args.require_push:
        check(
            comparison is not None and comparison["status"] == "compared",
            "required push descriptor path unavailable",
        )
    done = decide(report["variants"])
    check(set(args.require) <= set(done), "required device path unavailable")
    report.update(status="measured", completed=done, skipped=sorted(set(report["variants"]) - set(done)))
    b1.write_json(path, report)
    print("measured", done, "skipped", report["skipped"])


if __name__ == "__main__":
    main()
