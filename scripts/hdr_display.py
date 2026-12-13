#!/usr/bin/env python3
"""WP-3J Windows HDR study. Capture only our own dual-image WebView2 popup."""
import argparse
from itertools import permutations
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np

from hdr_map_scale import gain_codes, measure
from hdr_peak import read_rgb
from hdr_peak_stress import write_base

LEVELS = (.18, .5, 1., 1.25, 1.5, 2., 3., 4.)
RGB_LEVELS = ((.5, .5, .5), *permutations((.5, 1., 2.)), (2., 2., 2.))


def rgb_chart():
    patches = np.repeat(np.array(RGB_LEVELS, np.float32), 64, axis=0)
    return np.broadcast_to(patches, (128, 512, 3))


def chart():
    return np.broadcast_to(np.repeat(np.array(LEVELS, np.float32), 64)[None, :, None],
                           (128, 512, 3))


def unpack(raw, w, h):
    if len(raw) != (h+32) * 2*w * 8:
        raise ValueError("wrong FP16 frame size")
    pixels = np.frombuffer(raw, dtype="<f2").reshape(h+32, 2*w, 4).astype(np.float32)
    if not np.isfinite(pixels).all() or not (pixels[..., 3] == 1).all():
        raise ValueError("expected an opaque finite window")
    white, gray, high, ready = [np.median(pixels[8:24, x-4:x+4, :3], axis=(0, 1))
                                for x in (w//4, 3*w//4, 5*w//4, 7*w//4)]
    # Relative to the CSS white in this frame, not an assumed SDR brightness setting.
    if (white.min() <= 0 or not np.allclose(gray / white, .216, atol=.015)
            or not np.allclose(ready / white, 1, atol=.01)):
        raise ValueError("missing calibration strip or unfinished image decode")
    if not np.allclose(high / white, 1, atol=.01):
        raise ValueError("WebView2 did not report dynamic-range: high")
    scene = pixels[32:, :, :3] / white
    return scene[:, :w], scene[:, w:], white.tolist()


def score(left, right, reference):
    if (left.shape != right.shape or left.shape != reference.shape or left.ndim != 3
            or left.shape[-1] != 3 or not left.size
            or not all(np.isfinite(p).all() for p in (left, right, reference))):
        raise ValueError("invalid comparison planes")

    def metrics(p):
        peak = p.max(axis=2)
        return dict(peak=float(peak.max()), above_white=int((peak > 1.01).sum()))
    if left.max() > 1.01 or left.max() <= 0 or (reference.max() > 1.1 and right.max() <= 1.01):
        raise ValueError("missing SDR control or lost HDR highlights")
    error = np.abs(right - reference.astype(np.float32))
    return dict(sdr=metrics(left), displayed=metrics(right), decoded=metrics(reference),
                mean_abs=float(error.mean()), p95=float(np.percentile(error, 95)),
                maximum=float(error.max()))


def window(exe, folder, w, h, second):
    with TemporaryDirectory(prefix="clearroll-display-") as name:
        root = Path(name)
        shutil.copyfile(folder / "base.jpg", root / "base.jpg")
        shutil.copyfile(folder / second, root / "pair.jpg")
        return capture_window(exe, root, w, h)


def capture_window(exe, root, w, h, *options):
    env = dict(os.environ, WEBVIEW2_USER_DATA_FOLDER=str(root / "webview"))
    raw = subprocess.run([exe, str(w), str(h), *options], cwd=root, env=env, check=True,
                         stdout=subprocess.PIPE, timeout=30).stdout
    # Allow the WebView2 helper processes to release the disposable profile.
    deadline = time.monotonic() + 10
    while True:
        try:
            shutil.rmtree(root / "webview")
            break
        except FileNotFoundError:
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.1)
    return unpack(raw, w, h)


def validate_chart(left, right):
    def centers(rgb):
        return [float(np.median(rgb[48:80, x-8:x+8])) for x in range(32, 512, 64)]
    sdr, hdr = centers(left), centers(right)
    levels = np.array(LEVELS)
    if not np.allclose(sdr, levels/(1+levels), atol=.02):
        raise ValueError(f"SDR chart mismatch: {sdr}")
    if not np.allclose(hdr, levels, rtol=.02, atol=.01):
        raise ValueError(f"expected 4x HDR chart: {hdr}")
    return dict(sdr_steps=sdr, hdr_steps=hdr)


def validate_rgb(left, right, reference):
    """Check the three channels separately, including the independent decoder."""
    def centers(rgb):
        return np.array([np.median(rgb[48:80, x-8:x+8], axis=(0, 1))
                         for x in range(32, 512, 64)])

    sdr, hdr, decoded = map(centers, (left, right, reference))
    if not np.allclose(sdr, .5, rtol=0, atol=.02):
        raise ValueError(f"expected a neutral SDR base: {sdr}")
    for name, actual, expected in (("decoded", decoded, RGB_LEVELS),
                                   ("displayed", hdr, RGB_LEVELS),
                                   ("display vs decoder", hdr, decoded)):
        if not np.allclose(actual, expected, rtol=.02, atol=.01):
            raise ValueError(f"{name} RGB chart mismatch: {actual} vs {expected}")
    return dict(sdr_rgb=sdr.tolist(), hdr_rgb=hdr.tolist(), decoded_rgb=decoded.tolist(),
                center_max_abs_rgb=np.abs(hdr - decoded).max(axis=0).tolist())


def study(args, folder, plane, synthetic):
    h, w, _ = plane.shape
    measure(args.uhdr, folder, plane, gain_codes(folder, plane), 1)
    info = {}
    if synthetic:
        a, b, _ = window(args.display, folder, w, h, "base.jpg")
        info["control_max"] = float(np.abs(a-b).max())
        if info["control_max"] > .01 or max(a.max(), b.max()) > 1.01:
            raise ValueError("dual SDR control failed")
    left, right, white = window(args.display, folder, w, h, "pair.jpg")
    # Detach the small reference before validation. A traceback holding the
    # memory map would prevent Windows from deleting the temporary directory.
    ref = np.array(read_rgb(folder / "decoded.raw", plane.shape), copy=True)
    stats = score(left, right, ref)
    if synthetic:
        info.update(validate_rgb(left, right, ref) if args.rgb else validate_chart(left, right))
    return dict(size=[w, h], white=white, **info, **stats)


def raw_study(args, folder):
    from host_hdr_full import capture_pair, digest
    before = digest(args.raw)
    pair = capture_pair(args, args.raw, folder, exposure=2, long_edge=512)
    w, h = pair["stock"]["size"]
    target = np.memmap(folder / "probe/pre-gamut.rgb32f", mode="r", dtype="<f4", shape=(h, w, 3))
    try:
        result = study(args, folder / "probe", target, False)
    finally:
        del target
    assert before == digest(args.raw) == digest(folder / ("input" + args.raw.suffix))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("display", "uhdr", "host", "probe", "resources", "raw"):
        parser.add_argument("--" + key, type=Path, required=key in ("display", "uhdr"))
    parser.add_argument("--rgb", action="store_true",
                        help="test per-channel gains over a neutral base instead of gray steps")
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__ or "CLEARROLL_TEST_HDR_CAPTURE" in os.environ:
        parser.error("requires Windows, assertions and no inherited HDR capture")
    for key, path in vars(args).items():
        if isinstance(path, Path):
            setattr(args, key, path.resolve(strict=True))
    inputs = (args.host, args.probe, args.resources, args.raw)
    if args.rgb and any(inputs):
        parser.error("--rgb cannot be combined with RAW mode")
    if any(inputs) and (not all(inputs) or args.host.samefile(args.probe)):
        parser.error("RAW mode needs --raw, --resources and distinct --host and --probe")
    sys.path.append(str(Path(__file__).resolve().parents[1] / "engine" / "tests"))
    with TemporaryDirectory(prefix="clearroll-hdr-") as name:
        folder = Path(name)
        if args.raw:
            result = raw_study(args, folder)
        else:
            plane = rgb_chart() if args.rgb else chart()
            # write_base maps 1 to linear 0.5. Only the gain map carries color.
            write_base(folder / "base.jpg", np.ones_like(plane) if args.rgb else plane)
            result = study(args, folder, plane, True)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
