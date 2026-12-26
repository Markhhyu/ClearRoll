"""Offline rules for the seven synthetic, explicit-off B1 triples."""

import json
import math
import struct

import numpy as np


W, H = 128, 96
CASES = tuple(("SONY", m) for m in ("ILCE-7M4", "ILCE-7M3", "ILCE-7RM2", "FX3",
                                    "ILCE-7M40", "Unknown")) + (("", ""),)
PARAMS = dict(film_stock="kodak_vision3_50d", print_stock="kodak_2383", scan_film=False,
              camera_ssf_profile="off", input_color_space="ProPhoto RGB",
              input_cctf_decoding=False, output_color_space="ProPhoto RGB",
              output_cctf_encoding=True, auto_exposure=False, exposure_baseline_ev=0,
              grain_active=False, grain_seed=12403, glare_active=False, print_grain_amount=0,
              halation_active=False, enlarger_lens_blur=0, contrast_mask_active=False,
              scanner_unsharp_amount=0, scanner_lens_blur=0, overscan_active=False,
              date_imprint_active=False)
DECODE = dict(raw_mode="compatible16", half_size=False, lens_correction=False,
              input_color_space_override="auto")
REQUEST = dict(process_version=2, params=PARAMS, decode=dict(
    DECODE, white_balance={"mode": "as_shot"}, color_calibration="decoder"))
NODES = {"filming.expose.upsample", "filming.develop.curves",
         "printing.minilab", "scanning.scan_spectral"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def fields(value, expected, label):
    require(isinstance(value, dict) and expected.keys() <= value.keys(), label + " missing")
    require(canonical({k: value[k] for k in expected}) == canonical(expected), label + " mismatch")


def check_open(index, opened, *, cameras=CASES):
    require(type(index) is int and 1 <= index <= len(cameras), "case number")
    fields(opened, dict(width=W, height=H, kind="raw", process_version=2, full_resolution=True,
                        output_color_space="ProPhoto RGB"), "open")
    fields(opened.get("timings_ms"), {"prefetch_hit": False}, "prefetch")
    fields(opened.get("params"), PARAMS, "recipe")
    fields(opened.get("detected_input"), dict(input_color_space="ProPhoto RGB",
           input_cctf_decoding=False, input_color_space_source="caller"), "linear input")
    make, model = cameras[index - 1]
    meta = opened.get("metadata")
    require(isinstance(meta, dict), "metadata")
    require({k: meta[k] for k in ("make", "model") if k in meta} ==
            (dict(make=make, model=model) if make else {}), "decoded camera identity")
    for name in ("profile", "lens_correction", "color_calibration"):
        if name in meta:
            require(meta[name].get("applied", False) is False, "unexpected " + name)


def _settings(value):
    fields(value, dict(decode=DECODE, color_calibration="decoder",
                       camera_profile_requested=False, lens_opcodes=False,
                       custom_white_balance=False, headroom=False, bayer_version=2), "resident decode")
    for name, length in (("wb", 4), ("camera_to_output", 12)):
        v = value.get(name)
        require(type(v) is list and len(v) == length and
                all(type(x) in (float, int) and math.isfinite(x) for x in v) and any(v), name)
    require(all(x > 0 for x in value["wb"][:3]), "WB channels")
    require(type(value.get("restore")) in (float, int)
            and math.isfinite(value["restore"]) and value["restore"] > 0, "restore")


def check_tap(tap, arm, index, *, cameras=CASES):
    """Parse CB1T/CB1N little-endian words, camera hint, matrices, then two RGB planes."""
    require(type(tap) is bytes and len(tap) >= 36, "missing trace")
    tag, w, h, c, node, applied, colour, off, size = struct.unpack_from("<4s8I", tap)
    require(tag == b"CB1" + arm.encode() and (w, h, c) == (W, H, 3), "trace identity")
    require(node in (1, 2) and (applied, colour, off) == (0, 1, 1), "dispatch or response")
    require(type(index) is int and 1 <= index <= len(cameras), "trace case number")
    make, model = cameras[index - 1]
    hint = (make + " " + model).encode() if make else b""
    require(size == len(hint) and tap[36:36+size] == hint, "pipeline camera hint")
    start = 36 + size
    require(len(tap) == start + 180 + 2 * W * H * 3 * 4, "trace length")
    base = np.frombuffer(tap, "<f8", 9, start)
    require(np.isfinite(base).all() and not np.array_equal(base, np.eye(3).ravel())
            and np.any(base), "invalid TC-B")
    require(base.tobytes() == tap[start+72:start+144], "TC-B changed")
    require(base.astype("<f4").tobytes() == tap[start+144:start+180], "bound TC-B differs")
    planes = np.frombuffer(tap, "<f4", offset=start+180).reshape(2, -1, 3)
    require(np.isfinite(planes).all() and all(np.any(p != p[0]) for p in planes), "linear samples")
    return node


def _pixels(raw, fmt):
    size = 1 if fmt == "rgba8" else 2
    require(type(raw) is bytes and len(raw) == W*H*4*size, fmt + " length")
    rgb = np.frombuffer(raw, "<u1" if size == 1 else "<u2").reshape(-1, 4)[:, :3]
    require(np.any(rgb != rgb[0]) and np.any(rgb[:, 0] != rgb[:, 1]), fmt + " empty or neutral")


def check_io(r):
    fields(r, dict(exit=0, returncode=0, timeout=False, drained=True, pending=0), "host completion")
    streams = r.get("streams")
    require(isinstance(streams, dict), "missing pipe receipt")
    for name in ("stdout", "stderr"):
        stats = streams.get(name)
        fields(stats, dict(eof=True, error_lines=0, vk_error=0, device_lost=0,
                           result_minus4=0, out_of_memory=0), name)
        require(type(stats.get("lines")) is int and stats["lines"] >= int(name == "stdout"),
                "missing line count")
    fields(streams["stdout"], dict(tail_bytes=0), "stdout tail")


def check_row(r, *, cameras=CASES):
    arm = r["arm"]
    require(arm in ("X", "T", "N"), "unknown arm")
    check_io(r)
    fields(r["backend"], dict(api="vulkan", available=True), "backend")
    require(all(type(r["backend"].get(k)) is str and r["backend"][k]
                for k in ("device_name", "render_core", "math_mode")), "device fields")
    check_open(r["case"], r["open"], cameras=cameras)
    fields(r["before"], {"params": r["open"]["params"]}, "get_params")
    require(canonical(r["before"]) == canonical(r["after"]), "state changed")
    source = dict(width=W, height=H, row_bytes=W*4, format="rgba8", color_space="sRGB")
    fields(r["source"], dict(source="decoded", process_version=2, image=source), "source")
    render = r["render"]
    fields(render, dict(tier="full", reprinted=False, negative_was_cached=False,
           image=dict(source, row_bytes=W*8, format="rgba16", color_space="ProPhoto RGB")), "print")
    pid = render.get("engine_progress_id")
    require(type(pid) is str and pid, "missing engine progress")
    progress = r["progress"]
    fields(progress, dict(progress_id=pid, pct=100, auto_exposure_ev=None,
                           memory_pressure_critical=False), "completion")
    times = progress.get("node_times")
    require(isinstance(times, dict) and NODES <= times.keys()
            and all(type(t) in (float, int) and math.isfinite(t) and t >= 0 for t in times.values()),
            "film nodes not witnessed")
    _pixels(r["source_bytes"], "rgba8")
    _pixels(r["pixels"], "rgba16")
    if arm == "X":
        require(r["tap"] is None and "b1" not in r["before"], "X was instrumented")
        return None
    _settings(r["before"].get("b1"))
    return check_tap(r["tap"], arm, r["case"], cameras=cameras)


def check_triplet(rows, *, cameras=CASES):
    require(len(rows) == 3 and {r["arm"] for r in rows} == set("XTN"), "missing/duplicate arm")
    by_arm = {r["arm"]: r for r in rows}
    x, t, n = (by_arm[a] for a in "XTN")
    require(len({r["host"] for r in rows}) == 3, "duplicate host binary")
    for r in (x, t, n):
        check_row(r, cameras=cameras)
    for r in (t, n):
        # spk_build_info includes each engine.cpp compile date/time.
        for k in ("case", "input", "resources", "backend"):
            require(canonical(x[k]) == canonical(r[k]), k + " drift")
        require(x["build_info"].split(" (")[0] == r["build_info"].split(" (")[0], "engine version")
        for k in ("metadata", "params", "detected_input"):
            require(canonical(x["open"][k]) == canonical(r["open"][k]), "open " + k)
        require(x["source_bytes"] == r["source_bytes"], "decoded pixels differ")
        require(x["pixels"] == r["pixels"], "printed pixels differ")
    require(canonical(t["before"]["b1"]) == canonical(n["before"]["b1"]), "RAW drift")
    require(t["tap"][4:] == n["tap"][4:], "device traces differ")
    return check_tap(t["tap"], "T", t["case"], cameras=cameras)
