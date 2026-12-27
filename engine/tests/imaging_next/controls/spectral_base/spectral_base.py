"""Strict readback of the S baseline. No renderer or device API."""

import hashlib
import json
import math
from pathlib import Path

import numpy as np
from spectral_inputs import PROPHOTO, close, grey, require

SCENE_ID = "01536fb277ae2e3ffd56eb0d0fee9342af6008bcb2a62f66c7ddda62cf404498"
RECIPE_ID = "2028732d18f210257d5fc07bd4a21f5fc669ac6b104ccd1d7714746888882eba"
STAGES = (
    "film_scale_and_expose",
    "film_boost",
    "film_overscan",
    "film_blurs",
    "film_log_and_curves",
    "film_couplers",
    "film_grain",
    "print_spectral",
    "print_glare",
    "print_linear",
    "print_scan_finish",
    "print_output",
)
NODES = frozenset(
    [
        "preprocess.input_cast",
        "preprocess.crop_rescale",
        "filming.expose.upsample",
        "filming.develop.curves",
        "filming.develop.dir_couplers",
        "printing.minilab",
        "scanning.scan_spectral",
        "scanning.gamut_compress",
        "scanning.cctf",
    ]
)
TRACES = (
    *(("meter_stage", k) for k in ("frames", "sample", "evs_from", "legacy")),
    ("negative_stage", "meter"),
    ("film_stage", "prefix"),
    *(("film_segment_stage", k) for k in STAGES[:7]),
    ("film_stage", "segment"),
    *(("negative_stage", k) for k in ("film", "flush", "promote_begin")),
)
XFILES = {
    "open.json",
    "before.json",
    "after.json",
    "progress_id",
    "progress.json",
    "capabilities.json",
    "fresh.json",
    "held.json",
    "closed.json",
}
COMMON = {"params.json", "scene.f32", "stdout.txt", "stderr.txt", "packed.u16"}
RAW = {name + ".f32": (48, 64, 3) for name in STAGES}
RAW.update({"grey_exposure.f64": (3,), "grey_print_gain.f64": (3,)})
WIT = {
    "log_e.f32": (48, 64, 3),
    "pitch.f64": (1,),
    "diffusion.f64": (5,),
    "light.f64": (81,),
    "matrix.f64": (3, 3),
    "print_matrix.f64": (3, 3),
    "sensitivity.f64": (81, 3),
    "weights.f64": (81, 3),
    "wavelengths.f64": (81,),
    "lut.f64": (192, 192, 3),
}
FIXED = {
    "film_stock": "kodak_vision3_50d",
    "print_stock": "kodak_2383",
    "scan_film": False,
    "input_color_space": PROPHOTO,
    "input_cctf_decoding": False,
    "output_color_space": PROPHOTO,
    "output_cctf_encoding": True,
    "auto_exposure": False,
    "exposure_baseline_ev": 0,
    "camera_ssf_profile": "off",
    "grain_active": False,
    "grain_seed": 12403,
    "glare_active": False,
    "print_grain_amount": 0,
    "halation_active": False,
    "enlarger_lens_blur": 0,
    "contrast_mask_active": False,
    "scanner_unsharp_amount": 0,
    "scanner_lens_blur": 0,
}
ACTIVE = {
    **FIXED,
    "dir_couplers_active": True,
    "dir_couplers_amount": 1,
    "film_format_mm": 35,
    "exposure_compensation_ev": 0,
    "exposure_time_s": 0,
    "fuji_fourth_layer": "auto",
    "scene_latitude_active": False,
    "scene_latitude_b_active": False,
    "scene_curve": "",
    "striped": False,
    "strip_rows": 0,
    "strip_budget_bytes": 0,
    "halation_boost_ev": 0,
    "overscan_active": False,
    "print_exposure": 1,
    "camera_filter": "",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def decode(data):
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "duplicate field")
        for k, v in pairs:
            key = k.lower().replace("_", "")
            if key in {
                "vkresult",
                "vulkanresult",
                "exitcode",
                "deviceerrors",
                "deviceerror",
                "devicelost",
                "vulkanerror",
                "devicefailure",
                "error",
                "fatal",
            }:
                require(
                    v is None or v is False or v == "" or (type(v) is int and v == 0), "diagnostic error"
                )
        return dict(pairs)

    value = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    require(isinstance(value, dict) and canonical(value), "object")
    return value


def fields(data, expected):
    require(type(data) is dict, "fields")
    for k, v in expected.items():
        require(k in data and canonical(data[k]) == canonical(v), k)


def measured(v, why):
    require(type(v) in (int, float) and math.isfinite(v) and v >= 0, why)


def files(role):
    require(role in ("X", "R", "W"), "arm")
    extras = XFILES if role == "X" else (set(RAW) if role == "R" else set(RAW) | set(WIT))
    return extras | COMMON


def regular(path):
    require(not path.is_symlink() and not path.is_junction(), "link")


def folder_bytes(path, role):
    path = Path(path)
    regular(path)
    fs = files(role)
    require(path.is_dir() and {p.name for p in path.iterdir()} == fs, "membership")
    out = {}
    for name in sorted(fs):
        f = path / name
        regular(f)
        require(f.is_file() and 0 < f.stat().st_size <= 2**20, name)
        out[name] = f.read_bytes()
    return out


def stderr(data, role):
    clean = data.replace(b"\r\n", b"\n")
    require(clean.endswith(b"\n") and b"\r" not in clean, "diagnostic terminator")
    lines = clean[:-1].split(b"\n")
    expected = TRACES if role == "X" else ()
    require(len(lines) == 1 + len(expected) and lines[0] == b"vulkan dispatch: batched", "dispatch")
    for buf, (field, value) in zip(lines[1:], expected, strict=True):
        row = decode(buf)
        require(set(row) == {field, "ms"} and row[field] == value, "node order")
        measured(row["ms"], "timing")


def backend(data, device):
    require(isinstance(device, str) and device.strip(), "device")
    fields(data, {"engine": "spektrafilm.native", "schema_version": 1, "transport_version": 1})
    version = data["version"]
    require(
        isinstance(version, str)
        and version.startswith("spektrafilm-native 0.1.0 (")
        and version.endswith(", math=probed)"),
        "backend version",
    )
    b = data["backend"]
    math_mode = b["math_mode"]
    require(
        isinstance(math_mode, str)
        and (
            math_mode == "Vulkan probe passed (precise product + fused fma; full shader parity pending)"
            or (
                math_mode.startswith("Vulkan probe passed (exact Dekker split product; ")
                and math_mode.endswith("; full shader parity pending)")
            )
        ),
        "math probe",
    )
    fields(b["session_cache"], {"enabled": False, "entries": 0, "max_entries": 0})
    fields(b, {"host": "native"})
    fields(
        data["backend"],
        {
            "gpu": device,
            "gpu_available": True,
            "render_core": "native-vulkan",
            "spectral": "native",
            "vulkan_api_version": "1.2",
            "working_precision": "float32",
        },
    )


def memory(row, index):
    fields(row, {"suspended_bytes": 0})
    fields(row["pool"], {"pending_bytes": 0, "pending_buffers": 0})
    fields(row["pool"]["audit"], {"live_underflows": 0, "over_releases": 0, "reclaim_while_encoding": 0})
    fields(row["pressure"], {"critical_pending": False, "critical_events": 0, "warn_events": 0})
    current = row["persistent"]
    fields(current, {"cached_view_bytes": 0, "print_exposure_map_bytes": 0, "negatives": int(index == 1)})
    for k, live in (("source_bytes", index < 2), ("cached_negative_bytes", index == 1)):
        n = current[k]
        require(type(n) is int and (n >= 64 * 48 * 3 * 4 if live else n == 0), k)
    sessions = current["sessions"]
    require(type(sessions) is list and len(sessions) == int(index < 2), "session count")
    if sessions:
        fields(
            sessions[0],
            {
                "session_id": "s1",
                "residency_suspended": False,
                "suspended_bytes": 0,
                **{
                    k: current[k]
                    for k in (
                        "source_bytes",
                        "cached_negative_bytes",
                        "cached_view_bytes",
                        "print_exposure_map_bytes",
                        "negatives",
                    )
                },
            },
        )


def examine_public(blobs, device):
    status = decode(blobs["stdout.txt"])
    require(canonical(status) == canonical({"api": "spk_render", "tier": "full", "code": 0}), "public run")
    opened = decode(blobs["open.json"])
    stable = []
    for caps in (decode(blobs["capabilities.json"]), opened["capabilities"]):
        backend(caps, device)
        del caps["backend"]["session_cache"]
        stable.append(canonical(caps))
    require(stable[0] == stable[1], "backend identity")
    fields(
        opened,
        {
            "session_id": "s1",
            "detected_input": {
                "input_cctf_decoding": False,
                "input_color_space": PROPHOTO,
                "input_color_space_source": "caller",
            },
        },
    )
    fields(opened["meta"], {"width": 64, "height": 48, "source": "<in-process>"})
    amount = opened["coupler_monotone_scale"]
    measured(amount, "scale")
    require(amount <= 1, "scale")
    params = opened["params"]
    for step in ("before", "after"):
        require(canonical(params) == canonical(decode(blobs[step + ".json"])), "parameters drift")
    require(blobs["progress_id"] == b"p2", "progress id")
    progress = decode(blobs["progress.json"])
    fields(
        progress,
        {
            "cancelled": False,
            "done": True,
            "pct": 100,
            "stage": "scanning.cctf",
            "progress_id": "p2",
            "auto_exposure_ev": None,
            "memory_pressure_critical": False,
        },
    )
    require("strip_segments" not in progress, "strip mode")
    times = progress["node_times"]
    require(type(times) is dict and set(times) == NODES, "node coverage")
    for v in times.values():
        measured(v, "node time")
    for index, label in enumerate(("fresh", "held", "closed")):
        memory(decode(blobs[label + ".json"]), index)
    return params


def numeric(buf, name, shape):
    t = {".f64": "<f8", ".f32": "<f4", ".u16": "<u2"}[name[-4:]]
    img = np.frombuffer(buf, t).reshape(shape)
    require(np.isfinite(img).all(), name)
    return img


def validate_witness(w, material, exposure):
    for name in ("matrix", "print_matrix", "sensitivity", "weights", "light", "wavelengths"):
        close(w[name + ".f64"], material[name], name)
    close(w["pitch.f64"], [35000 / 64], "pitch")
    close(w["diffusion.f64"], [16, 30, 200, 0.06, 1], "DIR")
    lut = w["lut.f64"]
    require(np.min(np.ptp(lut, axis=(0, 1))) > 0, "table")
    raw = grey(material["matrix"], lut)
    close(exposure, raw, "film grey")
    require(
        np.max(abs(raw - grey(material["print_matrix"], lut))) > 2e-12 * (1 + abs(raw).max()),
        "grey matrix ambiguity",
    )
    require(np.max(abs(raw - grey(material["matrix"], lut.transpose(1, 0, 2)))) > 1e-6, "grey axes")
    return float(abs(raw - exposure).max())


def check_log(plane, observed):
    # spk_log_curves uses a per-channel multiplier of 1 on this path.
    safe = np.maximum(plane, np.float32(0)) + np.float32(1e-10)
    reference = np.log10(safe.astype(np.float64))
    require(np.max(np.abs(reference - observed)) <= 3e-5, "exposure to log")


def check_pack(rgb, frame):
    # Permit only the two actual single-precision rounding orders.
    clipped = np.clip(rgb, np.float32(0), np.float32(1))
    separate = clipped * np.float32(65535) + np.float32(0.5)
    joined = (clipped.astype(np.float64) * 65535 + 0.5).astype(np.float32)
    actual = frame[:, :, :3]
    require(((separate.astype("<u2") == actual) | (joined.astype("<u2") == actual)).all(), "final packing")


def stages(blobs, role, material):
    a = {k: numeric(blobs[k], k, shape) for k, shape in RAW.items()}
    d = [blobs[k + ".f32"] for k in STAGES]
    require(
        all(d[i] == d[j] for i, j in ((0, 1), (1, 2), (2, 3), (5, 6), (7, 8), (9, 10))), "inactive node"
    )
    for i in (4, 5, 7, 9, 11):
        require(not np.array_equal(a[STAGES[i] + ".f32"], a[STAGES[i - 1] + ".f32"]), "no contrast")
    require(all(np.min(np.ptp(a[k + ".f32"], axis=(0, 1))) > 0 for k in STAGES), "flat")
    exp, gain = a["grey_exposure.f64"], a["grey_print_gain.f64"]
    require(
        min(exp) > 0 and min(gain) > 0 and gain[0] == gain[1] == gain[2] and not np.array_equal(exp, gain),
        "grey",
    )
    if role == "W":
        arrays = {k: numeric(blobs[k], k, shape) for k, shape in WIT.items()}
        require(
            blobs["log_e.f32"] not in d and np.min(np.ptp(arrays["log_e.f32"], axis=(0, 1))) > 0,
            "log plane",
        )
        check_log(a["film_blurs.f32"], arrays["log_e.f32"])
        return validate_witness(arrays, material, exp)
    return None


def verify(blobs, role, device, scene, material):
    require(set(blobs) == files(role), "file list")
    require(digest(scene) == SCENE_ID and digest(blobs["params.json"]) == RECIPE_ID, "input id")
    require(blobs["scene.f32"] == scene and blobs["params.json"] == canonical(FIXED), "inputs")
    parsed = numeric(scene, "scene.f32", (48, 64, 3))
    require(
        parsed.min() < 0 and parsed.max() > 1 and (parsed[8, 40] != parsed[8, 48]).all(), "fixed patches"
    )
    stderr(blobs["stderr.txt"], role)
    diff = None
    if role == "X":
        params = examine_public(blobs, device)
        include = {
            "scene.f32",
            "params.json",
            "packed.u16",
            "capabilities.json",
            "open.json",
            "before.json",
            "after.json",
        }
    else:
        status = decode(blobs["stdout.txt"])
        fields(status, {"api": "1.2", "gpu": device, "minilab": True, "model": "hanatos2025"})
        params = status["params"]
        diff = stages(blobs, role, material)
        include = set(blobs) - {"stdout.txt", "stderr.txt"}
    fields(params, ACTIVE)
    frame = numeric(blobs["packed.u16"], "packed.u16", (48, 64, 4))
    require((frame[:, :, 3] == 65535).all() and min(np.ptp(frame[:, :, :3], axis=(0, 1))) > 0, "packed")
    if role != "X":
        check_pack(numeric(blobs["print_output.f32"], "print_output.f32", (48, 64, 3)), frame)
    return {
        "role": role,
        "values": {k: digest(blobs[k]) for k in sorted(include)},
        "params": digest(canonical(params)),
        "grey_error": diff,
    }


ORDER = "XRWWRX"


def same(previous, current):
    require(len(previous) < len(ORDER) and ORDER[len(previous)] == current["role"], "order")
    for item in previous:
        require(item["params"] == current["params"], "arm parameters")
        a, b = item["values"], current["values"]
        for k in sorted(set(a) & set(b)):
            require(a[k] == b[k], k)
        if item["role"] == current["role"]:
            require(item == current, "repeat")
