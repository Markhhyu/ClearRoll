#!/usr/bin/env python3
"""Stress full-size Q95 gain maps on a small export, with a fixed SDR base per case."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageCms

from hdr_peak import LIMIT, feedback, read_rgb
from hdr_map_scale import gain_codes, measure


def edge_chart(phase):
    """Odd dimensions exercise partial JPEG blocks. Shift the ridge one column per phase."""
    if phase not in range(8):
        raise ValueError("expected a JPEG column phase from 0 through 7")
    y, x = np.indices((65, 97))
    distance = x - (24 + phase + y // 2)
    plane = np.empty((*x.shape, 3), dtype=np.float32)
    plane[:] = [0.015, 0.06, 0.14]
    plane[distance > 0] = [1.4, 0.5, 0.12]
    plane[distance == 0] = [4.2, 3.95, 3.7]
    plane[distance == -1] = [0.4, 1.1, 3.99]
    plane[distance == 1] = [3.98, 0.2, 0.03]
    return plane


def write_base(path, plane):
    """Synthetic fixture only. A simple shoulder keeps detail near the bright ridge."""
    mapped = plane / (1 + plane)
    srgb = np.where(mapped <= 0.0031308, 12.92 * mapped, 1.055 * mapped ** (1 / 2.4) - 0.055)
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
    exif = Image.Exif()
    exif[0x010E] = "ClearRoll synthetic HDR edge"
    with Image.fromarray(np.rint(srgb * 255).astype(np.uint8)) as image:
        image.save(path, quality=98, subsampling=0, icc_profile=profile.tobytes(), exif=exif)


def validate(*planes):
    shape = planes[0].shape
    if (len(shape) != 3 or shape[-1] != 3 or not planes[0].size
            or any(p.shape != shape or not np.isfinite(p).all() for p in planes)):
        raise ValueError("expected matching finite RGB planes")


def overflow(target, decoded):
    validate(target, decoded)
    high = target.max(axis=2) > LIMIT
    out = decoded.max(axis=2) > LIMIT
    return dict(source_over=int(high.sum()), both_over=int((out & high).sum()),
                decode_only=int((out & ~high).sum()))


def quality(target, before, after):
    """Per-pixel change in absolute RGB error on a common, clipped target."""
    validate(target, before, after)
    ref = np.clip(target.astype(float), 0, LIMIT)
    delta = np.abs(after - ref).sum(axis=2) - np.abs(before - ref).sum(axis=2)
    return dict(l1_delta=float(delta.sum()), improved_pixels=int((delta < 0).sum()),
                worsened_pixels=int((delta > 0).sum()))


def assess(app, folder, target, mode):
    codes = gain_codes(folder, target)
    control, meta = measure(app, folder, target, codes, 1)
    before = read_rgb(folder / "decoded.raw", target.shape).copy()
    partition = overflow(target, before)
    if partition["both_over"] + partition["decode_only"] != control["decoded_over_four"]:
        raise ValueError("inconsistent native overflow count")
    report = feedback(app, folder, target, codes, control, meta, mode=mode)
    after = read_rgb(folder / "decoded.raw", target.shape)
    metrics = quality(target, before, after)
    if not np.isclose(metrics["l1_delta"], report["new_l1"] - report["old_l1"], rtol=0, atol=1e-7):
        raise ValueError("changed-channel and full-image error sums disagree")
    return dict(**partition, **metrics, **report)


def compare(app, folder, target):
    results = {}
    for mode in ("uniform", "local"):
        work = folder / mode
        work.mkdir()
        shutil.copyfile(folder / "base.jpg", work / "base.jpg")
        results[mode] = assess(app, work, target, mode)
    first = results["uniform"]["rounds"][0]
    second = results["local"]["rounds"][0]
    if first["native"] != second["native"] or first["independent_over"] != second["independent_over"]:
        raise ValueError("inconsistent unmodified controls")
    return results


def analyze(args, folder, target):
    if args.stages_only:
        from hdr_peak_stages import evaluate
        return dict(stages=evaluate(args.uhdr, folder, target))
    return dict(results=compare(args.uhdr, folder, target))


def run_raw(args, photo, exposure, root):
    from host_hdr_full import capture_pair, digest

    initial = digest(photo)
    capture = capture_pair(args, photo, root, exposure=exposure, long_edge=512)
    folder = root / "probe"
    w, h = capture["stock"]["size"]
    target = np.memmap(folder / "pre-gamut.rgb32f", mode="r", dtype="<f4", shape=(h, w, 3))
    try:
        report = analyze(args, folder, target)
    finally:
        del target
    assert initial == digest(photo) == digest(root / ("input" + photo.suffix))
    return dict(exposure=exposure, capture=capture, **report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uhdr", type=Path, required=True)
    parser.add_argument("--stages-only", action="store_true",
                        help="compare Q95 and Q100 gain JPEGs and both readers without applying feedback")
    for key in ("host", "probe", "resources", "raw"):
        parser.add_argument("--" + key, type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("use Windows Python with assertions enabled")
    for key, path in vars(args).items():
        if isinstance(path, Path):
            setattr(args, key, path.resolve(strict=True))
    sys.path.append(str(Path(__file__).resolve().parents[1] / "engine" / "tests"))
    if args.raw is not None:
        if not (args.host and args.probe and args.resources) or args.host.samefile(args.probe):
            parser.error("RAW mode requires distinct hosts and resources")
        if "CLEARROLL_TEST_HDR_CAPTURE" in os.environ:
            parser.error("leave CLEARROLL_TEST_HDR_CAPTURE unset")
        for exposure in (2, 3, 4):
            with TemporaryDirectory(prefix="clearroll-hdr-raw-") as tmp:
                result = run_raw(args, args.raw, exposure, Path(tmp))
            print(json.dumps(result, allow_nan=False), flush=True)
    else:
        if args.host or args.probe or args.resources:
            parser.error("provide --raw with the host options")
        for phase in range(8):
            with TemporaryDirectory(prefix="clearroll-hdr-edge-") as tmp:
                plane = edge_chart(phase)
                write_base(Path(tmp) / "base.jpg", plane)
                result = dict(phase=phase, **analyze(args, Path(tmp), plane))
            print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
