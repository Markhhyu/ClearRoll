#!/usr/bin/env python3
"""Check a rotated, cropped and locally graded PV2 print before and after HDR encoding."""
import argparse
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import numpy as np


def crop_box(width, height):
    """An asymmetric pixel-aligned crop, odd in both dimensions, without scaling."""
    return width // 11, height // 5, (width * 3 // 5) | 1, (height // 2) | 1


def recipe(width, height, masks):
    x, y, w, h = crop_box(width, height)
    geometry = dict(quarterTurns=1, crop=dict(x=x / width, y=y / height, width=w / width, height=h / height))
    adjustments = dict(exposure=2)
    if masks:
        adjustments["localAdjustments"] = [
            dict(kind="linear", x0=0.15, y0=0.3, x1=0.75, y1=0.6, feather=0.45, exposure=-1),
            dict(kind="radial", cx=0.32, cy=0.65, radius=0.19, radiusY=0.12, feather=0.5, exposure=0.5),
        ]
    return dict(geometry=geometry, adjustments=adjustments)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def capture(args, photo, root, name):
    from host_hdr_feasibility import isolated_host
    from host_proof import good

    folder = root / name
    folder.mkdir()
    probe = name != "stock"
    exe = args.probe if probe else args.host
    with isolated_host(exe, args.resources, folder, capture=probe) as host:
        hello, _ = good(host, "hello")
        backend = hello["backend"]
        assert backend["render_core"] == "native-vulkan"
        params = dict(grain_active=False, glare_active=False, halation_active=False, auto_exposure=False,
                      film_stock="kodak_portra_400", print_stock="kodak_portra_endura")
        opened, _ = good(host, "open", dict(path=str(photo), process_version=2, params=params,
                                            decode={"raw_mode": "headroom"}))
        assert opened["kind"] == "raw"
        width, height = opened["width"], opened["height"]
        if name == "original":
            edits = dict(adjustments=dict(exposure=2))
            size = width, height
        else:
            edits = recipe(width, height, name != "turned")
            _, _, w, h = crop_box(width, height)
            size = h, w
        dest = folder / "base.jpg"
        sid = opened["session"]
        receipt, _ = good(host, "export_frame", dict(
            session=sid, process_version=2, source_path=str(photo), params=params, format="jpeg",
            color_space="sRGB", path=str(dest), quality=98, long_edge=0, **edits))
        assert (receipt["width"], receipt["height"]) == size
        assert receipt["exif_copied"] and dest.stat().st_size == receipt["bytes"]
        good(host, "close", {"session": sid})
        good(host, "shutdown")
        assert host.p.wait(timeout=20) == 0
    plane = folder / "pre-gamut.rgb32f"
    if probe:
        assert plane.stat().st_size == size[0] * size[1] * 12
    else:
        assert not plane.exists()
    return backend["device_name"], size


def capture_set(args, root):
    before = digest(args.raw)
    photo = root / ("input" + args.raw.suffix)
    shutil.copyfile(args.raw, photo)
    frames = {k: capture(args, photo, root, k) for k in ("original", "turned", "stock", "masked")}
    assert len({device for device, _ in frames.values()}) == 1
    assert frames["stock"] == frames["masked"] == frames["turned"]
    assert digest(root / "stock/base.jpg") == digest(root / "masked/base.jpg"), "probe changed SDR"
    assert digest(root / "turned/base.jpg") != digest(root / "masked/base.jpg"), "missing local edits"
    assert digest(args.raw) == before == digest(photo)
    return dict(device=frames["stock"][0], original=frames["original"][1], output=frames["stock"][1],
                identical_sdr=True, edits_visible=True)


def expected_gain(width, height, start, end):
    """Evaluate the two fixed masks at output pixel centres, independently of the GPU."""
    x = (np.arange(width) + 0.5) / width
    y = ((np.arange(start, end) + 0.5) / height)[:, None]

    def smooth(t):
        t = np.clip(t, 0, 1)
        return t * t * (3 - 2 * t)

    along = ((x - 0.15) * 0.6 + (y - 0.3) * 0.3) / 0.45
    linear = smooth((along - 0.275) / 0.45)
    distance = np.hypot((x - 0.32) / 0.19, (y - 0.65) / 0.12)
    radial = smooth((1 - distance) / 0.25)
    return np.exp2(-linear + 0.5 * radial).astype(np.float32)


def check_edits(original, turned, masked):
    """Compare exact integer crop geometry first. Isolate mask error from resampling noise."""
    x, y, w, h = crop_box(original.shape[1], original.shape[0])
    expected = np.rot90(original[y:y+h, x:x+w], -1)
    if not expected.shape == turned.shape == masked.shape:
        raise ValueError("crop or orientation mismatch")
    geometry_peak = mask_peak = 0.0
    lighter = darker = 0
    for start in range(0, w, 128):
        end = min(start + 128, w)
        rows = slice(start, end)
        gain = expected_gain(h, w, start, end)
        geo = np.abs(turned[rows] - expected[rows])
        delta = np.abs(masked[rows] - turned[rows] * gain[..., None])
        if not np.isfinite(geo).all() or not np.isfinite(delta).all():
            raise ValueError("non-finite print")
        geometry_peak = max(geometry_peak, float(geo.max()))
        mask_peak = max(mask_peak, float(delta.max()))
        change = masked[rows, :, 1] - turned[rows, :, 1]
        lighter += int(np.count_nonzero(change > 0.001))
        darker += int(np.count_nonzero(change < -0.001))
    if mask_peak > 1e-4 or not lighter or not darker:
        raise ValueError(f"check local exposure or choose a frame with a visible effect ({mask_peak=})")
    geometry = registration(expected, turned)
    if geometry["centre"] > 1e-4:
        raise ValueError(f"integer crop and GPU output diverge: {geometry}")
    return dict(geometry_max=geometry_peak, mask_max=mask_peak, lighter=lighter, darker=darker,
                geometry_mae=geometry)


OFFSETS = {"centre": (0, 0), "left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def registration(target, decoded, render=None):
    """Translate only the specified plane. Compare a common interior, without edge wrapping."""
    height, width = target.shape[:2]
    if height < 3 or width < 3 or decoded.shape[:2] != (height, width):
        raise ValueError("incompatible registration dimensions")
    totals = dict.fromkeys(OFFSETS, 0.0)
    for start in range(1, height - 1, 128):
        end = min(start + 128, height - 1)
        expected = target[start:end, 1:-1]
        if render:
            expected = np.clip(expected, 0, 4)
        for name, (dx, dy) in OFFSETS.items():
            block = decoded[start+dy:end+dy, 1+dx:width-1+dx, :3]
            actual = render(start, end, block) if render else block.astype(np.float32)
            totals[name] += float(np.abs(actual - expected).sum(dtype=np.float64))
    errors = {k: v / ((height - 2) * (width - 2) * 3) for k, v in totals.items()}
    if not all(errors["centre"] < v for k, v in errors.items() if k != "centre"):
        raise ValueError(f"one-pixel shift or insufficient texture to establish alignment: {errors}")
    return errors


def gain_registration(path, target):
    from PIL import Image
    from hdr_readback import linear_base, read_profile, reconstruct

    with Image.open(path) as base, Image.open(path) as gain:
        info, encoding = read_profile(base, gain)
        assert encoding == "RGB" and info.weight(4) == 1
        # Reuse the same SDR pixels across all five trials. Only the gain codes move.
        row, linear = None, None

        def render(start, end, codes):
            nonlocal row, linear
            if start != row:
                box = (1, start, base.width - 1, end)
                linear = linear_base(np.asarray(base.crop(box)))
                row = start
            return reconstruct(linear, codes, info, 1.0)

        return registration(target, np.asarray(gain), render)


def planes(root, metrics):
    def read(name, key):
        w, h = metrics[key]
        return np.memmap(root / name / "pre-gamut.rgb32f", mode="r", shape=(h, w, 3), dtype="<f4")
    return read("original", "original"), read("turned", "output"), read("masked", "output")


def inspect(app, root, metrics):
    from host_hdr_full import compare, intents

    original, turned, masked = planes(root, metrics)
    metrics["edits"] = check_edits(original, turned, masked)
    folder = root / "masked"
    stats, boundary = intents(folder, masked, [95])
    metrics["target"] = stats
    metrics["hdr"] = compare(app, folder, masked, boundary, 95)
    w, h = metrics["output"]
    decoded = np.memmap(folder / "decoded.raw", mode="r", shape=(h, w, 4), dtype="<f2")
    metrics["registration"] = registration(np.clip(masked, 0, 4), decoded)
    metrics["gain_mae"] = gain_registration(folder / "candidate-95.jpg", masked)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("host", "probe", "resources", "uhdr", "raw"):
        parser.add_argument("--" + opt, type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("use Windows CPython without -O for the native experiment")
    for key, path in vars(args).items():
        setattr(args, key, path.resolve(strict=True))
    if args.host.samefile(args.probe):
        parser.error("--probe must be a separate test host")
    if "CLEARROLL_TEST_HDR_CAPTURE" in os.environ:
        parser.error("unset CLEARROLL_TEST_HDR_CAPTURE before launching the experiment")
    sys.path.append(str(Path(__file__).resolve().parents[1] / "engine" / "tests"))
    if any(find_spec(module) is None for module in ("host_hdr_full", "host_hdr_feasibility", "hdr_readback")):
        parser.error("add engine/tests from PR #211 and scripts from PR #215 to PYTHONPATH")
    with TemporaryDirectory(prefix="clearroll-hdr-alignment-") as temp:
        root = Path(temp)
        metrics = inspect(args.uhdr, root, capture_set(args, root))
    print(json.dumps(metrics, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
