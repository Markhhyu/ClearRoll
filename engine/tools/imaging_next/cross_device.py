"""Audit B1 base/repeat pairs on one GPU, then optionally measure drift against a second."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

import numpy as np

from cross_build import APIS, capture as b1

check = b1.check
PAIR = ("BASE12", "REPEAT12", "BASE10", "REPEAT10")
BUILD_KEYS = {"library_sha256", "probe_sha256", "input_assets_sha256"}


def unique_keys(items):
    result = dict(items)
    check(len(result) == len(items), "duplicate JSON key")
    return result


def canonical(value):
    # Comparing decoded dictionaries directly would allow 1 to replace True.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def read_json(path):
    raw = path.read_bytes()
    value = json.loads(raw, object_pairs_hook=unique_keys)
    canonical(value)  # also reject NaN, Infinity and numeric overflow
    return value, hashlib.sha256(raw).hexdigest()


def claim(path, seen):
    # Identify reused evidence even when two directories use different names.
    stat = path.stat()
    key = stat.st_dev, stat.st_ino
    check(key not in seen, f"shared evidence: {path.name}")
    seen.add(key)


def verify_mode(folder, mode, result, api, seen):
    check(result.keys() == {"backend", "cases", "ev_restore", "model", "probe_matched", "files"},
          f"{mode}: unexpected mode fields")
    for name in (*b1.FILES, "packed.u16", "params.json", "dll.json"):
        claim(folder / name, seen)
    dll, _ = read_json(folder / "dll.json")
    params, _ = read_json(folder / "params.json")
    check(canonical(params) == canonical(b1.recipe("50d_2383")), "wrong probe input")
    check(canonical(dll) == canonical({k: result[k] for k in ("backend", "cases", "ev_restore")}),
          "DLL record mismatch")
    check(result["ev_restore"] is True and result["probe_matched"] is True, "missing controls")
    backend = result["backend"]
    gpu = backend["gpu"]
    check(isinstance(gpu, str) and gpu.strip() and gpu.strip().casefold() != "unknown", "missing GPU")
    check(backend == dict(gpu=gpu, vulkan_api_version=api, render_core="native-vulkan",
                          working_precision="float32"), "wrong Vulkan API, core or precision")
    for name, case in result["cases"].items():
        check(case.keys() == {"params", "nodes"}, f"{mode}/{name}: unexpected case fields")
        expected = b1.recipe(name)
        actual = {k: case["params"][k] for k in expected}
        check(canonical(actual) == canonical(expected), f"{mode}/{name}: wrong recipe")
        # B1 starts at zero compensation and restores 50D to zero after the +1 EV control.
        ev = case["params"].get("exposure_compensation_ev", 0)
        check(type(ev) in (int, float) and ev == 0, f"{mode}/{name}: wrong exposure compensation parameter")
        nodes = case["nodes"]
        check(isinstance(nodes, list) and all(isinstance(n, str) and n.strip() for n in nodes)
              and nodes == sorted(set(nodes)), f"{mode}/{name}: invalid nodes")

    summary = b1.summarize(folder)
    for name in b1.FILES:
        check(canonical(summary[name]) == canonical(result["files"][name]), f"{mode}/{name}: evidence drift")
    check(b1.digest(folder / "packed.u16") == summary["50d_2383.u16"]["sha256"], "packed output mismatch")
    check((folder / "scene.f32").read_bytes() == b1.scene().tobytes(), "wrong B1 scene")
    for key in b1.CASES:
        frame = b1.read_array(folder / (key + ".u16"))
        check(np.all(frame[..., 3] == 65535) and np.ptp(frame[..., :3]) > 0, f"{mode}/{key}: invalid RGBA")


def read_run(folder, api, repeat, inputs, seen):
    claim(folder / "report.json", seen)
    report, digest = read_json(folder / "report.json")
    expected = {"version": 1, "status": "captured"}
    if repeat:
        expected.update(status="matched", differences={})
    for key, digest_expected in inputs.items():
        check(report.get(key) == digest_expected, f"wrong build inputs: {key}")
    metadata = {k: v for k, v in report.items() if k != "modes" and k not in inputs}
    check(canonical(metadata) == canonical(expected), "wrong status, version or report fields")
    b1.verify_coverage(report)
    for mode in b1.MODES:
        verify_mode(folder / mode, mode, report["modes"][mode], api, seen)
    # Both paths must start with the same effective session parameters.
    for name in b1.CASES:
        default, optical = (report["modes"][mode]["cases"][name]["params"] for mode in b1.MODES)
        check(canonical(default) == canonical(optical), f"{name}: effective parameters differ between modes")
    return report["modes"], digest


def audit_device(folders, inputs, seen, side):
    check(isinstance(inputs, dict) and inputs.keys() == BUILD_KEYS
          and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in inputs.values()),
          f"{side}: invalid build inputs")
    records, receipts = {}, {}
    for api, base, repeat in zip(APIS, folders[::2], folders[1::2], strict=True):
        where = f"{side} Vulkan {api}"
        try:
            modes, original = read_run(base, api, False, inputs, seen)
            where += " repeat"
            again, replay = read_run(repeat, api, True, inputs, seen)
            # Never apply a cross-device tolerance to a same-device replay.
            for mode in b1.MODES:
                for name in b1.FILES:
                    check(modes[mode]["files"][name] == again[mode]["files"][name],
                          f"{mode}/{name}: same-device drift")
                check(canonical(modes[mode]) == canonical(again[mode]), f"{mode}: replay metadata drift")
            records[api] = modes
            receipts[api] = {"base_sha256": original, "repeat_sha256": replay}
        except OSError as error:
            name = Path(error.filename).name if error.filename else "file"
            raise ValueError(f"{where}: unreadable {name}") from error
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ValueError(f"{where}: {error}") from error
    gpu = records[APIS[0]]["default"]["backend"]["gpu"]
    for mode in b1.MODES:
        for api in APIS:
            check(records[api][mode]["backend"]["gpu"] == gpu, f"{side}: GPU changed between APIs")
            check(canonical(records[api][mode]["cases"]) == canonical(records[APIS[0]][mode]["cases"]),
                  f"{side}/{mode}: cases changed between APIs")
    return records, receipts, " ".join(gpu.casefold().split())


def measure(a, b):
    # RGB16 counts exclude the invariant alpha. Widen before subtracting unsigned values.
    if a.dtype.kind == "u":
        a, b = a[..., :3], b[..., :3]
    bits = "<u" + str(a.itemsize)
    changed = a.view(bits) != b.view(bits)
    delta = b.astype(np.float64) - a.astype(np.float64)
    absolute = np.abs(delta)
    count = int(np.count_nonzero(changed))
    result = dict(elements=a.size, changed_elements=count, max_abs=float(absolute.max()),
                  mean_abs=float(absolute.mean()), p95_abs=float(np.percentile(absolute, 95)))
    if a.dtype.kind == "u":
        result["over_one_code"] = int(np.count_nonzero(absolute > 1))
    if count:
        # A sign-bit change at zero is still a byte difference.
        peak = absolute.argmax() if result["max_abs"] else changed.argmax()
        index = np.unravel_index(peak, a.shape)
        result.update(index=list(map(int, index)), left=a[index].item(), right=b[index].item())
        if a.ndim == 3:
            y, x, _ = index
            result["delta_crop"] = delta[max(0, y-1):y+2, max(0, x-1):x+2].tolist()
    return result


def compare_mode(left, right, a, b):
    check(canonical(a["cases"]) == canonical(b["cases"]), "cross-device parameter or node drift")
    files = {}
    for name in b1.FILES:
        arrays = []
        for folder, mode in ((left, a), (right, b)):
            array = b1.read_array(folder / name)
            check(hashlib.sha256(array.tobytes()).hexdigest() == mode["files"][name]["sha256"],
                  f"{name}: changed during audit")
            arrays.append(array)
        files[name] = measure(*arrays)
    changed = [name for name in b1.FILES if files[name]["changed_elements"]]
    stage = next((name for name in b1.STAGES if name + ".f32" in changed), None)
    return {"first_changed": next(iter(changed), None), "first_changed_stage": stage, "files": files}


def audit(inputs, left, right=None):
    seen = set()
    a, first, gpu = audit_device(left, inputs, seen, "left")
    result = {"format": "b5-device-v1", "scope": "single_device", "equivalence": "unassessed",
              "inputs": inputs, "left": first, "arrays_per_api": len(b1.MODES) * len(b1.FILES)}
    if right is not None:
        b, second, other = audit_device(right, inputs, seen, "right")
        check(gpu != other, "same GPU label: independent devices not established")
        result.update(scope="cross_device_diagnostic", right=second, comparisons={})
        for api, lbase, rbase in zip(APIS, left[::2], right[::2], strict=True):
            result["comparisons"][api] = {
                mode: compare_mode(lbase / mode, rbase / mode, a[api][mode], b[api][mode])
                for mode in b1.MODES
            }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("library", "resources", "probe"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--left", type=Path, required=True, nargs=4, metavar=PAIR)
    parser.add_argument("--right", type=Path, nargs=4, metavar=PAIR)
    args = parser.parse_args()
    try:
        inputs = dict(library_sha256=b1.digest(args.library), probe_sha256=b1.digest(args.probe),
                      input_assets_sha256=b1.inputs_digest(args.resources))
        with np.errstate(over="raise", invalid="raise"):
            print(json.dumps(audit(inputs, args.left, args.right), allow_nan=False))
    except OSError:
        sys.exit("B5 evidence rejected: unreadable reference or array")
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, ArithmeticError) as error:
        sys.exit(f"B5 evidence rejected: {error}")


if __name__ == "__main__":
    main()
