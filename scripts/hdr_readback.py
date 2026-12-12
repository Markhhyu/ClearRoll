#!/usr/bin/env python3
"""Read back ClearRoll's experimental ISO gain-map JPEGs without libultrahdr.

Supports only the forward, sRGB, full-size three-channel profile in the WP-3J
study. The optional raw files are comparison data, never reconstruction inputs.
"""
import argparse
from dataclasses import dataclass
from io import BytesIO
import json
import math
from pathlib import Path
import struct

import numpy as np
from PIL import Image, ImageCms, JpegImagePlugin

NAMESPACE = b"urn:iso:std:iso:ts:21496:-1\0"


@dataclass(frozen=True)
class MapInfo:
    base_stops: float
    alternate_stops: float
    minimum: np.ndarray
    maximum: np.ndarray
    gamma: np.ndarray
    base_offset: np.ndarray
    alternate_offset: np.ndarray

    def weight(self, headroom):
        if not math.isfinite(headroom) or headroom < 1:
            raise ValueError("display headroom must be finite and at least 1")
        t = (math.log2(headroom) - self.base_stops) / (self.alternate_stops - self.base_stops)
        return min(1.0, max(0.0, t))


def payload(frame):
    packets = [data[len(NAMESPACE):] for marker, data in frame.applist
               if marker == "APP2" and data.startswith(NAMESPACE)]
    if len(packets) != 1 or not packets[0].startswith(bytes(4)):
        raise ValueError("expected one ISO 21496-1 version 0.0 packet per JPEG")
    return packets[0]


def parse_map(data):
    # Field order follows Skia src/codec/SkGainmapInfo.cpp. This profile has
    # separate denominators and uses the base primaries for all three channels.
    if len(data) != 5 + 17 * 8 or data[:5] != b"\0\0\0\0\xc0":
        raise ValueError("expected three-channel forward metadata in base colour space")
    cursor = 5

    def ratio(signed=False):
        nonlocal cursor
        n, d = struct.unpack_from(">iI" if signed else ">II", data, cursor)
        cursor += 8
        if not d:
            raise ValueError("zero denominator")
        return n / d

    base, alternate = ratio(), ratio()
    channels = [[ratio(True), ratio(True), ratio(), ratio(True), ratio(True)] for _ in range(3)]
    info = MapInfo(base, alternate, *np.asarray(channels, dtype=np.float32).T)
    if not base < alternate or np.any(info.minimum > info.maximum) or np.any(info.gamma <= 0):
        raise ValueError("invalid forward headroom, gain range or gamma")
    return info


def read_profile(base, gain):
    if base.format != "MPO" or base.n_frames != 2 or len(payload(base)) != 4:
        raise ValueError("expected an SDR primary JPEG and one gain-map JPEG")
    profile = ImageCms.ImageCmsProfile(BytesIO(base.info["icc_profile"]))
    if ImageCms.getProfileName(profile).strip() != "sRGB built-in":
        raise ValueError("expected the study's sRGB profile")
    gain.seek(1)
    if gain.size != base.size or any(JpegImagePlugin.get_sampling(f) != 0 for f in (base, gain)):
        raise ValueError("expected equal dimensions and 4:4:4 sampling")
    if bytes(layer[0] for layer in base.layer) != bytes([1, 2, 3]):
        raise ValueError("expected a YCbCr base")
    ids = bytes(layer[0] for layer in gain.layer)
    if ids not in (b"RGB", bytes([1, 2, 3])):
        raise ValueError("unexpected gain component identifiers")
    base.draft("YCbCr", base.size)
    if base.mode != "YCbCr" or gain.mode != "RGB":
        raise ValueError("unsupported JPEG decoding modes")
    return parse_map(payload(gain)), "RGB" if ids == b"RGB" else "YCbCr"


def linear_base(ycc):
    # Full-range JPEG BT.601, preserving fractions until after the inverse sRGB curve.
    y, cb, cr = np.moveaxis(ycc.astype(np.float32), -1, 0)
    cb -= 128
    cr -= 128
    rgb = np.stack([y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr,
                    y + 1.772 * cb], axis=-1)
    rgb = np.clip(rgb / 255, 0, 1)
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def reconstruct(base, codes, info, weight):
    # See Skia include/private/SkGainmapInfo.h. Codes represent gain, not sRGB colour.
    if weight == 0:
        return base
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        fraction = (codes.astype(np.float32) / 255) ** (1 / info.gamma)
        stops = info.minimum + fraction * (info.maximum - info.minimum)
        return (base + info.base_offset) * np.exp2(stops * weight) - info.alternate_offset


def read_plane(path, w, h, channels, dtype):
    if path.stat().st_size != w * h * channels * np.dtype(dtype).itemsize:
        raise ValueError(f"wrong size for {channels}-channel comparison plane")
    return np.memmap(path, mode="r", dtype=dtype, shape=(h, w, channels))


def report_error(error):
    p95, p999 = np.percentile(error, [95, 99.9], overwrite_input=True)
    return dict(p95=float(p95), p999=float(p999), maximum=float(error.max()))


def measure(path, headroom=4, control=None, target=None):
    with Image.open(path) as base, Image.open(path) as gain:
        info, encoding = read_profile(base, gain)
        w, h = base.size
        weight = info.weight(headroom)
        planes = {}
        if control:
            planes["control"] = read_plane(control, w, h, 4, "<f2")
        if target:
            if info.base_stops != 0 or info.alternate_stops != 2 or weight != 1:
                raise ValueError("the 0..4 target requires the study's full gain")
            planes["target"] = read_plane(target, w, h, 3, "<f4")
        errors = {k: np.empty((h, w, 3), np.float32) for k in planes}
        above = 0
        peak = 0.0
        for y in range(0, h, 128):
            end = min(y + 128, h)
            box = (0, y, w, end)
            linear = linear_base(np.asarray(base.crop(box)))
            hdr = reconstruct(linear, np.asarray(gain.crop(box)), info, weight)
            above += int(np.count_nonzero(np.any(hdr > 1, axis=-1)))
            peak = max(peak, float(hdr.max()))
            for name, plane in planes.items():
                expected = plane[y:end, :, :3].astype(np.float32)
                if not np.isfinite(expected).all():
                    raise ValueError("non-finite comparison value")
                if name == "target":
                    np.clip(expected, 0, 4, out=expected)
                errors[name][y:end] = np.abs(hdr - expected)
        return dict(size=[w, h], gain_encoding=encoding, weight=weight, peak=peak,
                    above_white_pixels=above, **{k: report_error(v) for k, v in errors.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jpeg", type=Path)
    parser.add_argument("--headroom", type=float, default=4, help="display white ratio (default 4)")
    parser.add_argument("--control", type=Path, help="linear RGBA half-float decoder output at the same headroom")
    parser.add_argument("--target", type=Path, help="linear RGB float32 pre-gamut capture from the study")
    args = parser.parse_args()
    try:
        result = measure(args.jpeg, args.headroom, args.control, args.target)
    except (OSError, KeyError, ValueError, FloatingPointError, ImageCms.PyCMSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
