"""Verify original host frames and independent T observations, without a device."""
from __future__ import annotations

import math
from pathlib import Path
import re

import numpy as np

from dcp_fixture import (H, W, MODEL, NAME, SIGNATURE, TABLE, WRONG, canonical, digest,
                         inputs_at, local, parse, read, require)
from dcp_rpc import ARMS, PARAMS, command_for, faulty, gpu_allowed, requests, validate_reply

CHANNELS = W * H * 3
ACTIVE = {"active.dcp", "wrong.dcp"}
MISSING = {"before": 1, "after": 1, "installed_before": 2, "installed_after": 2,
           "staged_before": 2, "staged_after": 2}
PROPHOTO = "ProPhoto RGB"
STAMP = re.compile(r"spektrafilm-native 0\.1\.0 \([A-Za-z]{3} [ \d]\d \d{4} "
                   r"\d\d:\d\d:\d\d, math=probed\)")


def fields(data, expected, label):
    for key, value in expected.items():
        require(key in data and canonical(data[key]) == canonical(value), f"{label}.{key}")


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def device(hello, resources):
    fields(hello, {"protocol": 1, "process_versions": [1, 2], "export_pipeline": False,
                   "resources_dir": resources}, "hello")
    require({"open", "redecode", "get_params", "render_linear_print", "render_view",
             "render_source", "close", "memory_report", "shutdown"} <= set(hello["methods"]),
            "missing method")
    caps = hello["capabilities"]
    fields(caps, {"engine": "spektrafilm.native", "version": hello["build_info"]}, "caps")
    require(STAMP.fullmatch(caps["version"]) and hello["host_version"], "build identity")
    backend = caps["backend"]
    fields(backend, {"working_precision": "float32", "render_core": "native-vulkan",
                     "gpu_available": True}, "backend")
    require(backend["vulkan_api_version"] in ("1.0", "1.2") and
            all(isinstance(backend[k], str) and backend[k].strip() not in ("", "none")
                for k in ("gpu", "math_mode")), "device identity")
    fields(hello["backend"], {"api": "vulkan", "available": True,
                              "device_name": backend["gpu"], "math_mode": backend["math_mode"],
                              "render_core": "native-vulkan"}, "host backend")
    identity = {key: backend[key] for key in
                ("gpu", "math_mode", "working_precision", "render_core", "vulkan_api_version")}
    return dict(identity, host_version=hello["host_version"], engine=caps["engine"],
                version=caps["version"])


def check_profile(data, profile, inputs):
    cct, weight = data["white_point_k"], data["weight_g"]
    require(numeric(cct) and cct >= 0 and numeric(weight) and weight == 1, "profile white")
    expected = {"requested": bool(profile), "present": bool(profile),
                "applied": profile in ACTIVE, "source": "file" if profile else "embedded",
                "encoding_ignored_for_2_5d": False, "ignored": [],
                "weight_g": weight, "white_point_k": cct,
                "unique_camera_model": WRONG if profile == "wrong.dcp" else MODEL}
    if profile:
        expected.update(path=str(inputs / profile), name=NAME, calibration_signature=SIGNATURE,
                        look_table={"hue": 2, "sat": 2, "val": 1, "encoding": "linear"})
        if profile == "identity.dcp":
            expected["reason"] = "camera profile tables leave colors unchanged"
    else:
        require(cct == 0, "inactive profile CCT")
        expected["reason"] = "DNG has no profile tables"
    require(canonical(data) == canonical(expected), "profile metadata")


def opened(result, session, profile, inputs):
    fields(result, {"process_version": 2, "session": session, "kind": "raw",
                    "width": W, "height": H, "full_resolution": True,
                    "detected_input": {"input_color_space": PROPHOTO, "input_cctf_decoding": False,
                                       "input_color_space_source": "caller"},
                    "output_color_space": PROPHOTO}, "open")
    fields(result["params"], {**PARAMS, "input_color_space": PROPHOTO,
                              "input_cctf_decoding": False, "output_color_space": PROPHOTO,
                              "output_cctf_encoding": True}, "params")
    fields(result["timings_ms"], {"prefetch_hit": False}, "open")
    raw = result["timings_ms"]["raw"]
    config = {k: raw[k] for k in ("fused_pack", "openmp_enabled", "workers")}
    require(type(config["fused_pack"]) is bool and type(config["openmp_enabled"]) is bool
            and type(config["workers"]) is int and config["workers"] >= 1
            and (config["openmp_enabled"] or config["workers"] == 1), "RAW configuration")
    meta = result["metadata"]
    fields(meta, {"make": "Synthetic", "model": "WP3I Fixture", "orientation": 1}, "camera")
    check_profile(meta["profile"], profile, inputs)
    fields(meta["lens_correction"], {"applied": False}, "lens")
    fields(meta["lens_opcodes"], {"requested": "ignore", "present": False, "applied": False,
                                  "lists": {"1": 0, "2": 0, "3": 0}, "applied_ids": [],
                                  "skipped_optional": [], "skipped_unsupported": [],
                                  "deferred_full_size": False}, "opcodes")
    cal = meta["color_calibration"]
    fields(cal, {"requested": "decoder", "available": False}, "calibration")
    require(not {"camera_to_output", "gain", "matrices_from"}.intersection(cal), "dual matrices")
    stable = {k: v for k, v in result.items() if k not in ("session", "timings_ms")}
    return dict(stable, raw_config=config)


def pixels(request, result, blob):
    fields(result, {"process_version": 2, "generation": request["params"]["generation"]}, "render")
    require(not {"pair_info", "proof_stats", "proof_color_space", "subject_ai"}.intersection(result),
            "non-baseline render")
    key = request["method"]
    linear, source = key == "render_linear_print", key == "render_source"
    fmt, bpp, dtype = {"render_linear_print": ("rgb32f", 12, "<f4"),
                       "render_view": ("rgba16", 8, "<u2"), "render_source": ("rgba8", 4, "u1")}[key]
    image = {"width": W, "height": H, "format": fmt, "row_bytes": W * bpp,
             "color_space": PROPHOTO if linear else "sRGB"}
    if source:
        fields(result, {"source": "decoded"}, "source")
    else:
        fields(result, {"print_cached": False}, "render")
        fields(result["optical_dodge_burn"], {"active": False, "uploaded": False,
                                             "bytes": 0}, "optical")
        image.update(source_width=W, source_height=H)
        if linear:
            image["linear"] = True
        else:
            fields(result, {"tier": "full"}, "render")
            image.update(processed=True, geometry={})
    require(canonical(result["image"]) == canonical(image) and len(blob) == W * H * bpp, key)
    a = np.frombuffer(blob, dtype).reshape(H, W, -1)
    if linear:
        require(np.isfinite(a).all(), "nonfinite linear RGB")
    else:
        require((a[:, :, 3] == np.iinfo(a.dtype).max).all(), "alpha")
    rgb = a[..., :3]
    require(np.any(rgb != rgb[0, 0]) and np.any(rgb[..., 0] != rgb[..., 1]),
            "constant or achromatic image")


def memory(data):
    fields(data["pressure"], {"critical_events": 0, "warn_events": 0, "critical_pending": False},
           "pressure")
    fields(data["pool"], {"pending_bytes": 0, "pending_buffers": 0}, "pool")
    fields(data["persistent"], {"sessions": []}, "memory")
    fields(data["prefetch"], {"hits": 0, "cache_bytes": 0, "cache_entries": 0}, "prefetch")


def check_observation(folder, arm, i, profile, linear, inventory):
    """Observed installations only. A failed file request has its own evidence."""
    inventory.add(f"{i}.json")
    t = parse(read(folder / f"{i}.json"))
    active = profile in ACTIVE
    gpu = gpu_allowed(arm) and not active
    prepared_at = ("staged" if gpu_allowed(arm) else "lazy") if profile else ""
    fields(t, {"i": i, "source_revision": i, "gpu_enabled": gpu_allowed(arm),
               "profile": profile, "w": W, "h": H, "pv": 2, "headroom": False, "half": False,
               "bayer": gpu, "rcd": int(gpu), "malvar": 0, "cpu": int(not gpu),
               "interpolations": int(not gpu), "prepared": int(bool(profile)),
               "prepared_at": prepared_at, "changes": active, "hue_pixels": 0,
               "look_pixels": W * H if active else 0, "dual": 0, "lens": 0, "opcodes": 0}, "T")
    require(t["algorithm"] == "" if gpu else t["algorithm"] in ("ahd", "ppg", "vng", "xtrans"),
            "no actual interpolation name")
    for k, n in (("wb", 4), ("matrix", 9 if gpu else 12)):
        require(isinstance(t[k], list) and len(t[k]) == n and all(map(numeric, t[k])), "T " + k)
    # The decimal trace describes FP32 operands. Decimal roundoff may break a
    # dependency between their rows if sent straight to a binary64 rank test.
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        wb = np.asarray(t["wb"], dtype="<f4")
        bound = np.asarray(t["matrix"], dtype="<f4")
    require(np.isfinite(wb).all() and (wb > 0).all(), "invalid FP32 WB")
    require(np.isfinite(bound).all(), "invalid FP32 camera matrix")
    matrix = bound.reshape(3, -1)[:, :3].astype(np.float64)
    require(np.linalg.matrix_rank(matrix) == 3 and not np.array_equal(matrix, np.eye(3)),
            "degenerate camera matrix")
    out = {"backend": "gpu" if gpu else "cpu", "algorithm": t["algorithm"],
           "wb": t["wb"], "matrix": t["matrix"], "prepared_at": t["prepared_at"],
           "look_pixels": t["look_pixels"]}
    if not gpu:
        def raw(ext, length):
            name = f"{i}.{ext}.f32"
            inventory.add(name)
            return read(folder / name, length)

        before = raw("pre", CHANNELS * 4)
        after = raw("post", CHANNELS * 4)
        require(linear == after, "CPU post/linear mismatch")
        pre = np.frombuffer(before, "<f4").astype(np.float64)
        require(np.isfinite(pre).all() and pre.min() >= 0 and pre.max() <= 1,
                "CPU sidecar domain")
        if active:
            require(raw("look", len(TABLE)) == TABLE, "actual table")
            post = np.frombuffer(after, "<f4").astype(np.float64)
            err = np.abs(post - pre * .5)
            require(err.max() <= 1e-6 and np.abs(post - pre).max() > 1e-6 and
                    np.abs(post - pre * .25).max() > 1e-6, "single LookTable application")
            out["max_half_error"] = float(err.max())
        else:
            require(before == after, "off profile modified pixels")
        out["pre"] = before
    return out


def process(receipt, output):
    status = receipt["process"]
    stderr = read(output / "stderr.bin")
    lines = list(stderr.split(b"\n"))
    n = len(lines) - int(lines[-1] == b"")
    fields(status, {"timeout": False, "exit": 0, "stdout_drained": True, "stderr_drained": True,
                    "stderr_sha256": digest(stderr), "stderr_lines": n,
                    "stderr_faults": 0, "stdout_faults": 0, "events": 0}, "process")
    require(not faulty(stderr.decode("utf-8", "replace")), "stderr device fault")
    require(read(output / "stage") == b"drained", "capture incomplete")


def load(mode, arm, inputs, output):
    require(mode in ("X", "T") and arm in ARMS, "arm label")
    inputs, output = local(inputs), local(output)
    receipt = parse(read(output / "receipt.json"))
    fields(receipt, {"mode": mode, "arm": arm, "gpu_allowed": gpu_allowed(arm),
                     "inputs": inputs_at(inputs)}, "receipt")
    process(receipt, output)
    command = receipt["command"]
    host, resources = Path(command[0]), Path(command[2])
    require(command == command_for(host, resources) and host.is_absolute() and resources.is_absolute(),
            "host command")
    rpc = receipt["rpc"]
    session = rpc[1]["reply"]["result"]["session"]
    require(isinstance(session, str) and session, "session id")
    plan = requests(arm, inputs, session)
    require(len(rpc) == len(plan), "RPC count")
    require({p.name for p in output.iterdir() if p.suffix in (".f32", ".u16", ".u8")}
            == {name for _, _, name in plan if name}, "pixel inventory")
    samples, device_id, current = [], None, None
    for row, (request, step, name) in zip(rpc, plan):
        fields(row, {"request": request}, "RPC order")
        method = request["method"]
        missing = method == "redecode" and step == 2
        result = validate_reply(request, row["reply"], missing)
        blob = read(output / name) if name else b""
        require(row["payload"] == digest(blob), "payload digest")
        if method == "hello":
            device_id = device(result, str(resources))
        elif method in ("open", "redecode"):
            if not missing:
                current = opened(result, session, ARMS[arm][step], inputs)
                if gpu_allowed(arm) and ARMS[arm][step] not in ACTIVE:
                    require(not current["raw_config"]["fused_pack"], "unexpected CPU packing")
            samples.append({"open": current, "raw": {}})
        elif method == "get_params":
            fields(result, {"params": current["params"]}, "effective params")
        elif name:
            pixels(request, result, blob)
            samples[step]["raw"][method] = blob
        elif method == "memory_report":
            memory(result)
        else:
            require(result == {}, method + " acknowledgement")

    if mode == "T":
        trace = output / "T"
        inventory = set()
        i = 0
        for step, profile in enumerate(ARMS[arm]):
            if profile == "missing.dcp":
                inventory.add("missing.json")
                fields(parse(read(trace / "missing.json")), MISSING, "T missing")
                continue
            item = samples[step]
            item["T"] = check_observation(trace, arm, i, profile,
                                          item["raw"]["render_linear_print"], inventory)
            i += 1
        require({p.name for p in trace.iterdir()} == inventory, "T trace inventory")
    else:
        require(not (output / "T").exists(), "X unexpectedly traced")
    if arm == "R":
        require(samples[2]["raw"] == samples[1]["raw"], "failed request changed pixels")
        require(samples[0]["raw"] == samples[3]["raw"] == samples[4]["raw"] and
                canonical(samples[0]["open"]) == canonical(samples[4]["open"]),
                "profile state not restored")
    return {"device": device_id, "samples": samples, "command": command}
