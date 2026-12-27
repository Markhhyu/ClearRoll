"""Synthetic input, bounded parameter controls and PV2 request shapes for the host witness."""

from __future__ import annotations

import json
import math
import struct
import zlib

import numpy as np
from cache_fixture import name
from cache_fixture import require as check
from frame_check import H, W, pixels

PARAMS = {
    "film_stock": "kodak_vision3_50d",
    "print_stock": "kodak_2383",
    "scan_film": False,
    "auto_exposure": False,
    "auto_exposure_method": "balanced",
    "exposure_compensation_ev": 0,
    "camera_filter": "",
    "camera_ssf_profile": "off",
    "digital_intermediate": False,
    "grain_seed": 12403,
    "grain_active": False,
    "glare_active": False,
    "print_grain_amount": 0,
    "halation_active": False,
    "contrast_mask_active": False,
    "scanner_unsharp_amount": 0,
    "scanner_lens_blur": 0,
    "overscan_active": False,
    "date_imprint_active": False,
    "preview_long_edge": 1600,
    "filter_shift_scale": 40,
}


def make_png():
    y, x = np.indices((H, W))
    luma = 1800 + (x * 285 + y * 175)
    patch = ((x // 8) ^ (y // 6)) % 2
    rgb = np.stack([luma + 9800 * patch, luma + 2100 * (1 - patch), luma + 4600 * (1 - patch)], axis=-1)
    rgb[6:30, 13:38] = [59500, 50100, 48200]
    check(rgb.min() > 0 and rgb.max() < 65535, "fixture range")
    payload = b"".join(b"\0" + row.tobytes() for row in rgb.astype(">u2"))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    ihdr = struct.pack(">IIBBBBB", W, H, 16, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(payload, 0))
        + chunk(b"IEND", b"")
    )


def same(a, b, why):
    def encode(x):
        return json.dumps(x, sort_keys=True, allow_nan=False)

    check(encode(a) == encode(b), why)


def require_params(values, stock):
    fixed = {
        **PARAMS,
        "film_stock": stock,
        "input_color_space": "ProPhoto RGB",
        "input_cctf_decoding": False,
        "output_color_space": "ProPhoto RGB",
        "output_cctf_encoding": True,
    }
    for key, wanted in fixed.items():
        value = values[key]
        if type(wanted) in (float, int):
            check(
                type(value) in (float, int) and math.isfinite(value) and abs(value - wanted) <= 1e-6,
                "wrong " + key,
            )
        else:
            same(value, wanted, "wrong " + key)
    for channel in "cmy":
        x = values[channel + "_filter_neutral"]
        check(type(x) in (float, int) and math.isfinite(x) and 0 <= x <= 200, "neutral")


def check_idle_exposure(params, progress):
    check(params["auto_exposure"] is False, "auto exposure")
    for key in ("exposure_compensation_ev", "exposure_baseline_ev"):
        check(type(params[key]) in (float, int) and params[key] == 0, "unexpected EV")
    check("auto_exposure_ev" in progress and progress["auto_exposure_ev"] is None, "optional EV")


def step_delta(c):
    return {"film_stock": name(c), "print_stock": PARAMS["print_stock"]}


def negative(reply):
    same(reply["code"], "bad_request", "unexpected code")
    check(reply["message"].startswith("set_params: no profile 'cache_trial' ("), "missing profile cause")


def params_for(outlet, generation, path=None):
    check(outlet in ("linear", "view", "tiff") and type(generation) is int and generation > 0, "request")
    common = {
        "process_version": 2,
        "geometry": {},
        "adjustments": {},
        "tier": "full",
        "long_edge": 0,
        "generation": generation,
    }
    if outlet == "tiff":
        check(type(path) is str and bool(path), "destination")
        return "export_frame", {
            **common,
            "path": path,
            "format": "tiff16",
            "color_space": "sRGB",
            "tiff_compression": "none",
        }
    check(path is None, "unexpected path")
    if outlet == "view":
        return "render_view", {**common, "display": "srgb", "format": "rgba16", "export_intent": False}
    return "render_linear_print", {**common, "display": "srgb", "tier": "live"}


def check_open(reply):
    keys = ("width", "height", "full_resolution", "kind", "process_version", "output_color_space")
    same([reply[k] for k in keys], [W, H, True, "png", 2, "ProPhoto RGB"], "open")
    same(
        reply["input_profile"],
        {"source": "user-override", "profile_name": "Linear ProPhoto RGB"},
        "interpretation",
    )
    check(
        reply["detected_input"]["input_color_space"] == "ProPhoto RGB"
        and reply["detected_input"]["input_cctf_decoding"] is False,
        "decode",
    )
    check(reply["timings_ms"]["prefetch_hit"] is False, "prefetch")
    require_params(reply["params"], PARAMS["film_stock"])
    check(type(reply["session"]) is str and reply["session"], "session")
    return reply["session"]


def check_reply(outlet, reply, generation):
    same(reply["generation"], generation, "generation")
    same(reply["print_cached"], outlet == "tiff", "print cache")
    if outlet != "tiff":
        same(reply["process_version"], 2, "version")
    if outlet == "linear":
        image = reply["image"]
        keys = (
            "width",
            "height",
            "source_width",
            "source_height",
            "row_bytes",
            "format",
            "color_space",
            "linear",
        )
        same(
            [image[k] for k in keys],
            [W, H, W, H, W * 12, "rgb32f", "ProPhoto RGB", True],
            "linear metadata",
        )
    else:
        check("source" not in reply["timings_ms"], "private source")
        if outlet == "tiff":
            same([reply["width"], reply["height"], reply["color_space"]], [W, H, "sRGB"], "tiff")
        else:
            same([outlet, reply["tier"]], ["view", "full"], "display")
            image = reply["image"]
            keys = (
                "format",
                "color_space",
                "width",
                "height",
                "row_bytes",
                "processed",
                "source_width",
                "source_height",
                "geometry",
            )
            same([image[k] for k in keys], ["rgba16", "sRGB", W, H, 8 * W, True, W, H, {}], "view metadata")


def display_rgb(data):
    check(len(data) == W * H * 8, "size")
    rgba = np.frombuffer(data, dtype="<u2").reshape(-1, 4)
    check(np.all(rgba[:, 3] == 65535), "alpha")
    rgb = rgba[:, :3].tobytes()
    pixels(rgb, "view")
    return rgb
