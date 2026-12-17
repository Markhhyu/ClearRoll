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
SKIPS = {"loader", "device_api", "compute", "timeline", "sync2", "storage16", "arithmetic16"}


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


def validate(row, api, mode, depth, count, gpu):
    # A stale binary can still produce plausible driver capability skips.
    check(row.get("header_version") == 371, "unexpected Vulkan headers")
    if "skip" in row:
        check(row["skip"] in SKIPS and "frames" not in row, "unrecognized skip")
        version = (1 << 22) + (api << 12)
        if row["skip"] == "loader":
            check(row["loader"] < version, "bad loader skip")
            return
        check(" ".join(row["device"].casefold().split()) == gpu, "B1 device mismatch")
        check(
            row["loader"] >= version and (row["supported"] < version) == (row["skip"] == "device_api"),
            "bad device skip",
        )
        if row["skip"] == "timeline":
            check(not row["timeline"], "bad timeline skip")
        if row["skip"] == "storage16":
            check(mode > 0 and not row["storage16"], "bad storage skip")
        if row["skip"] == "arithmetic16":
            check(mode == 2 and not row["arithmetic16"], "bad arithmetic skip")
        if row["skip"] == "sync2":
            check(api >= 3 and not row["sync2"], "bad sync2 skip")
        return
    check((row["api"], row["mode"], row["depth"]) == (api, mode, depth), "wrong variant")
    check(" ".join(row["device"].casefold().split()) == gpu, "B1 device mismatch")
    check(
        row["loader"] >= (1 << 22) + (api << 12) and row["supported"] >= (1 << 22) + (api << 12),
        "API below request",
    )
    check(row["frames"] == 10 and row["timeline"] == 1, "missing completions")
    check(row["map2"] == int(api == 4) and row["sync2"] == int(api >= 3), "wrong Vulkan path")
    check(not mode or row["storage16"] == 1, "missing storage16")
    check(mode != 2 or row["arithmetic16"] == 1, "missing arithmetic16")
    expected = depth * (count + 1) * (2 if mode else 4)
    minimum = expected + depth * (count + 1) * 12
    check(row["scratch_bytes"] == expected and minimum <= row["allocated"] <= 32 << 20, "wrong allocation")
    check(0 <= row["timestamp_bits"] <= 64, "timestamp width")
    samples = row["gpu_us"]
    check(len(samples) == (10 if row["timestamp_bits"] else 0), "incomplete timestamps")
    check(all(math.isfinite(t) and t >= 0 for t in samples), "invalid timestamps")
    check(0 < row["batch_us_per_frame"] < math.inf, "invalid batch time")


def probe(build, out, args, gpu, planes):
    values = np.concatenate(list(planes.values()))
    source = out / "input.f32"
    values.tofile(source)
    program = build / ("vk_study.exe" if os.name == "nt" else "vk_study")
    results = {}
    for api in (2, 3, 4):
        for mode in range(3):
            label = f"1.{api}/{NAMES[mode]}"
            runs = []
            first = None
            # The first-available controls bracket the cached single-slot samples.
            plan = [(1, 1), (2, 1), (2, 1), (1, 1)]
            if mode == 0:
                plan = [(1, 0), *plan, (1, 0)]
            for index, (depth, prefer) in enumerate(plan):
                dest = out / f"{api}-{mode}-{index}.bin"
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
                raw = subprocess.check_output(command, timeout=45, cwd=out, text=True)
                try:
                    row = json.loads(raw, object_pairs_hook=evidence.unique_keys)
                except json.JSONDecodeError:
                    print(raw[:4096], file=sys.stderr)
                    raise
                validate(row, api, mode, depth, values.size, gpu)
                if "skip" in row:
                    check(not runs and not dest.exists(), "unexpected partial skip")
                    results[label] = row
                    print(label, "skipped", row["skip"], flush=True)
                    break
                check(row["prefer_cached"] == prefer and row["host_flags"] & 6 == 6, "wrong host memory")
                data = np.fromfile(dest, dtype="<f4")
                actual, floor = inspect(values, data, mode)
                if first is None:
                    first = data
                    metrics = errors(planes, actual, floor)
                else:
                    check(first.tobytes() == data.tobytes(), "slot or repeat changed bits")
                row["output_sha256"] = b1.digest(dest)
                runs.append(row)
            else:
                live = [v for k, v in metrics.items() if k != "controls"]
                summary = {
                    k: sum(v[k] for v in live) for k in ("count", "changed", "to_zero", "invalid_log_input")
                }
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
                results[label] = {"runs": runs, "planes": metrics, "summary": summary}
                print(label, json.dumps(summary), flush=True)
    return results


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
    return done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--require", nargs="+", default=["1.2/float32", "1.3/float32"])
    args = parser.parse_args()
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
    path = out / "report.json"
    b1.write_json(path, report)
    report["variants"] = probe(build, out, args, record["gpu"], planes)
    report["input_sha256"] = b1.digest(out / "input.f32")
    b1.write_json(path, report)
    done = decide(report["variants"])
    check(set(args.require) <= set(done), "required device path unavailable")
    report.update(status="measured", completed=done, skipped=sorted(set(report["variants"]) - set(done)))
    b1.write_json(path, report)
    print("measured", done, "skipped", report["skipped"])


if __name__ == "__main__":
    main()
