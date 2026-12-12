#!/usr/bin/env python3
"""WP-3J HDR feasibility probe. Synthetic images or local RAW copies, no production codec dependency."""
import argparse
from contextlib import chdir, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer
from unittest.mock import patch

import numpy as np
import OpenEXR
from PIL import Image, JpegImagePlugin

from host_proof import good
from host_smoke import Host

# Linear Rec.709. Both rows contain above-white samples, including single-channel ones.
GRAY = [1 / 64, 1 / 16, 0.18, 0.5, 0.75, 1, 2, 4]
COLOR = [[0.5, 0.1, 0.025], [0.3, 0.5, 0.05], [0.01, 0.08, 0.25], [0.8, 0.5, 0.25],
         [1.5, 0.25, 0.125], [0.5, 2, 0.125], [0.125, 0.25, 2], [4, 2, 1]]
TILE = 64
W, H = len(GRAY) * TILE, 2 * TILE
ISO = b"urn:iso:std:iso:ts:21496:-1\x00"


def chart():
    patches = np.array([[[v] * 3 for v in GRAY], COLOR], dtype="f")
    return patches.repeat(TILE, axis=0).repeat(TILE, axis=1)


def edges():
    """Retain the gray controls. Cross JPEG block boundaries on the lower row."""
    data = chart()
    y, x = np.indices((TILE, W))
    phase = (x + y // 3) % 127
    gradient = np.exp2(np.linspace(-6, 2, W))
    lower = data[TILE:]
    lower[:] = gradient[None, :, None]
    lower[phase < 32] = [0.01, 0.08, 0.25]
    lower[phase == 32] = [4, 2, 1]
    lower[(phase > 32) & (phase < 64)] = [1.5, 0.25, 0.125]
    return data


def centers(rgb):
    return rgb[TILE // 2::TILE, TILE // 2::TILE]


def grays(rgb):
    return centers(rgb)[0, :, 1].astype(float).round(6).tolist()


def sdr(path, scale=None, size=(W, H), *, expect_rgb=None):
    width, height = size
    with Image.open(path) as image:
        assert image.size == size
        base = np.array(image.convert("RGB")), image.info["icc_profile"], image.info["exif"]
        if scale:
            assert image.format == "MPO" and image.n_frames == 2
            image.seek(1)
            assert image.size == (width // scale, height // scale)
            if expect_rgb is not None:
                # Sampling alone cannot distinguish RGB and YCbCr 4:4:4.
                ids = bytes(layer[0] for layer in image.layer)
                assert ids == (b"RGB" if expect_rgb else bytes([1, 2, 3])), ids
            return base, JpegImagePlugin.get_sampling(image), np.asarray(image.convert("RGB"))
        assert image.format == "JPEG"
        return base


def srgb_linear(base):
    v = base.astype(float) / 255
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def jpeg_linear(path):
    """Keep fractions in the JPEG YCbCr -> sRGB conversion before linearizing."""
    with Image.open(path) as im:
        assert im.format == "JPEG" and JpegImagePlugin.get_sampling(im) == 0
        im.draft("YCbCr", im.size)
        assert im.mode == "YCbCr"
        return ycbcr_linear(im)


def ycbcr_linear(im):
    y, cb, cr = np.asarray(im, dtype=float).transpose(2, 0, 1)
    # BT.601 full-range JPEG as in libultrahdr v1.5.1 p3YuvToRgb.
    r = y + 1.402 * (cr - 128)
    b = y + 1.772 * (cb - 128)
    g = (y - 0.299 * r - 0.114 * b) / 0.587
    return srgb_linear(np.clip(np.stack([r, g, b], axis=2), 0, 255))


def encode_map(folder, linear, reference, offset, subsampling, quality, keep_rgb):
    """libultrahdr scenario 4. Keep the SDR bitstream fixed across experiments."""
    # Same half-float intent as scenario 3. Android Ultra HDR v1.1 suggests
    # offset=1/64 for both terms to bound near-black gain. Compare with 1e-7.
    target = reference.astype("<f2").astype(float)
    gain = np.log2((target + offset) / (linear + offset))
    lo = gain.min(axis=(0, 1))
    hi = gain.max(axis=(0, 1))
    assert np.all(hi > lo), "fixture must exercise gain in each channel"
    codes = np.rint(255 * (gain - lo) / (hi - lo)).astype(np.uint8)
    Image.fromarray(codes).save(folder / "map.jpg", quality=quality, subsampling=subsampling, keep_rgb=keep_rgb)
    return write_map_config(folder, lo, hi, offset), codes


def write_map_config(folder, lo, hi, offset):
    # The CLI takes *linear* ratios for the endpoints and display capacities.
    fields = {"minContentBoost": np.exp2(lo), "maxContentBoost": np.exp2(hi),
              "offsetSdr": [offset] * 3, "offsetHdr": [offset] * 3, "gamma": [1] * 3,
              "hdrCapacityMin": [1], "hdrCapacityMax": [4], "useBaseColorSpace": [1]}
    config = "".join(f"--{key} {' '.join(map(str, values))}\n" for key, values in fields.items())
    (folder / "map.cfg").write_text(config, encoding="ascii")
    return fields


def precision_metrics(linear, reference, fields, codes, stored, masks):
    """Hold base, gain endpoints and offset fixed across both reconstruction stages."""
    lo = np.log2(fields["minContentBoost"])
    hi = np.log2(fields["maxContentBoost"])
    offset = fields["offsetSdr"][0]

    def reconstruct(values):
        gain = np.exp2(lo + (hi - lo) * (values / 255))
        error = np.abs((linear + offset) * gain - offset - reference)
        result = {"p95": float(np.percentile(error, 95))}
        if masks is not None and masks["dark"].any():
            result["dark_p95"] = float(np.percentile(error[masks["dark"]], 95))
        return result

    return dict(quantized=reconstruct(codes), jpeg=reconstruct(stored),
                max_code_delta=int(np.abs(codes.astype(np.int16) - stored).max()))


def round_trip(app, folder, reference, scale, quality, offset=None, subsampling=None, *,
               masks=None, float_base=False, keep_rgb=False, diagnose=False):
    h, w, channels = reference.shape
    assert channels == 3
    base, icc, exif = sdr(folder / "base.jpg", size=(w, h))
    name = f"gain-{scale}-{quality}-{offset}-{subsampling}-{float_base}-{keep_rgb}"
    output = folder / f"{name}.jpg"

    def run(*args):
        subprocess.run([app, *args], cwd=folder, check=True, timeout=60, stdout=sys.stderr)

    if offset is None:
        rgba = np.ones((h, w, 4), dtype="<f2")
        rgba[:, :, :3] = reference
        rgba.tofile(folder / "linear.raw")
        # 4x the library's 203 nit SDR reference white. Both intents use Rec.709.
        run("-m", "0", "-p", "linear.raw", "-i", "base.jpg", "-w", str(w), "-h", str(h),
            "-a", "4", "-t", "0", "-C", "0", "-c", "0", "-M", "1", "-s", str(scale),
            "-Q", str(quality), "-L", "812", "-z", output.name)
    else:
        assert scale == 1
        linear = jpeg_linear(folder / "base.jpg") if float_base else srgb_linear(base)
        fields, codes = encode_map(folder, linear, reference, offset, subsampling, quality, keep_rgb)
        run("-m", "0", "-i", "base.jpg", "-g", "map.jpg", "-f", "map.cfg", "-c", "0", "-z", output.name)
    assert output.read_bytes().count(ISO) == 2, "expected ISO packets in base and gain JPEGs"
    (fallback, icc_out, exif_out), sampling, gain_codes = sdr(
        output, scale, (w, h), expect_rgb=keep_rgb if diagnose else None)
    same_metadata = bool(icc and exif and (icc, exif) == (icc_out, exif_out))
    assert same_metadata, "base metadata changed"
    sdr_error = int(np.abs(base.astype(int) - fallback).max())
    assert sdr_error == 0, f"SDR changed by {sdr_error} codes"

    run("-m", "1", "-j", output.name, "-o", "0", "-O", "4",
        "-z", f"{name}.raw", "-f", f"{name}.txt")
    metadata = dict(line.split(maxsplit=1) for line in (folder / f"{name}.txt").read_text().splitlines()
                    if line.strip())
    if offset is not None:
        assert sampling == subsampling
        for key, expected in fields.items():
            actual = [float(v) for v in metadata["--" + key].split()]
            np.testing.assert_allclose(actual, expected, rtol=1e-5, atol=1e-10)
    capacity = [float(metadata[key]) for key in ("--hdrCapacityMin", "--hdrCapacityMax")]
    np.testing.assert_allclose(capacity, [1, 4], atol=1e-4)
    decoded = np.fromfile(folder / f"{name}.raw", "<f2").reshape(h, w, 4)[:, :, :3].astype("f")
    assert np.isfinite(decoded).all() and decoded.max() > 1
    # Separate numerical replay of the full-size gamma-1 image pair. Metadata
    # still comes from libultrahdr; do not claim independent ISO conformance.
    replay_max = None
    if scale == 1:
        def field(key):
            return np.array(metadata["--" + key].split(), dtype=float)

        assert np.all(field("gamma") == 1) and metadata["--useBaseColorSpace"] == "1"
        lo = np.log2(field("minContentBoost"))
        hi = np.log2(field("maxContentBoost"))
        gain = np.exp2(lo + (hi - lo) * (gain_codes / 255))
        replay = (srgb_linear(fallback) + field("offsetSdr")) * gain - field("offsetHdr")
        replay_max = float(np.abs(replay - reference).max())
    error = np.abs(decoded - reference)
    y, x, channel = np.unravel_index(error.argmax(), error.shape)
    result = dict(mode="native" if offset is None else "custom",
                  offset=float(metadata["--offsetSdr"].split()[0]), subsampling=sampling, replay_max=replay_max,
                  scale=scale, quality=quality, bytes=output.stat().st_size, capacity=capacity,
                  sdr_max_code_error=sdr_error, icc_exif_equal=same_metadata,
                  worst_xy_channel=[int(x), int(y), "RGB"[channel]],
                  p95=float(np.percentile(error, 95)), maximum=float(error.max()))
    if masks is None:
        result.update(decoded_green=grays(decoded), center_max=float(centers(error).max()))
    else:
        result["p999"] = float(np.percentile(error, 99.9))
        result["region_p95"] = {key: float(np.percentile(error[mask], 95)) if mask.any() else None
                                for key, mask in masks.items()}
    if diagnose:
        result.update(float_base=float_base, keep_rgb=keep_rgb, code_digest=hashlib.sha256(codes).digest(),
                      stages=precision_metrics(linear, reference, fields, codes, gain_codes, masks))
    return result


def add_q100_trial(trials, app, folder, reference, precision, masks=None):
    """Matched 2x2 comparison on the exact same JPEG base and half-float target."""
    if not precision:
        trials.append(round_trip(app, folder, reference, 1, 100, 1 / 64, 0, masks=masks))
        return None
    matrix = [round_trip(app, folder, reference, 1, 100, 1 / 64, 0, masks=masks,
                         float_base=floating, keep_rgb=rgb, diagnose=True)
              for floating in (False, True) for rgb in (False, True)]
    # The only change within a pair must happen after 8-bit quantization.
    for ycc, rgb in (matrix[:2], matrix[2:]):
        assert ycc["code_digest"] == rgb["code_digest"]
        assert ycc["stages"]["quantized"] == rgb["stages"]["quantized"]
    for trial in matrix:
        del trial["code_digest"]
    # The first cell is the existing custom Q100 trial. Preserve its JSON schema.
    trials.append({k: v for k, v in matrix[0].items() if k not in ("float_base", "keep_rgb", "stages")})
    return matrix


def check_film_comparison(trials):
    """Relative regression on the fixed synthetic film recipe, not a product threshold."""
    for quality in (98, 100):
        full = [t for t in trials if t["scale"] == 1 and t["quality"] == quality
                and t["subsampling"] == 0]  # Pillow 0 = 4:4:4
        baseline, = [t for t in full if t["mode"] == "native"]
        candidate, = [t for t in full if t["mode"] == "custom" and t["offset"] == 1 / 64]
        for metric in ("maximum", "p95", "replay_max"):
            assert candidate[metric] < baseline[metric], (quality, metric, candidate, baseline)


def linear_print(host, req):
    header, raw = good(host, "render_linear_print", req)
    image = header["image"]
    assert image["color_space"] == "ProPhoto RGB" and image["linear"] and image["format"] == "rgb32f"
    w, h = image["width"], image["height"]
    assert header["process_version"] == 2 and image["row_bytes"] == 12 * w
    linear = np.frombuffer(raw, "<f4").reshape(h, w, 3)
    assert np.isfinite(linear).all()
    plan, _ = good(host, "prepare_linear_view", {**req, "print_width": w, "print_height": h, "display": "srgb"})
    transform = plan["transform"]
    assert transform["target_color_space"] == "sRGB"
    matrix = np.array(transform["matrix"], dtype="f").reshape(3, 3)
    return linear, matrix


def measure(host, app, root, source, pixels, session, params, bypass, ev, precision):
    folder = root / ("control" if bypass else "film")
    folder.mkdir()
    req = dict(session=session, process_version=2, params=params, no_film=bypass, generation=1)
    linear, matrix = linear_print(host, req)
    assert linear.shape == pixels.shape
    # Research reference only. Same exposure-only gain as view_process.cpp, no
    # curves, masks, geometry or SDR CAM16 compression. Count clamped samples.
    candidate = (linear * 2 ** ev) @ matrix.T
    assert np.isfinite(candidate).all()
    if bypass:
        # Neutral levels test headroom independently of the two chromatic adaptations.
        np.testing.assert_allclose(linear[:TILE], pixels[:TILE], atol=1e-4)
    reference = pixels if bypass else np.clip(candidate, 0, 4)

    export = dict(**req, source_path=str(source), color_space="sRGB", adjustments={"exposure": ev})
    for fmt, filename in [("exr", "target.exr"), ("jpeg", "base.jpg")]:
        result, _ = good(host, "export_frame", dict(**export, format=fmt, quality=98, path=str(folder / filename)))
        assert (result["width"], result["height"]) == (W, H)
        if fmt == "exr":
            assert result["encoding"] == "linear"
    target = OpenEXR.File(str(folder / "target.exr")).channels()["RGB"].pixels
    assert target.dtype == np.float32 and target.shape == reference.shape and np.isfinite(target).all()
    jpeg = folder / "base.jpg"
    assert ISO not in jpeg.read_bytes()
    trials = [round_trip(app, folder, reference, scale, quality)
              for scale, quality in [(1, 98), (4, 98), (1, 100)]]
    trials.extend(round_trip(app, folder, reference, 1, 98, offset, sampling)
                  for offset, sampling in [(1e-7, 0), (1 / 64, 2), (1 / 64, 0)])
    comparison = add_q100_trial(trials, app, folder, reference, precision)
    if bypass:
        # Detect a decoder returning only the base, or a wrong transfer function.
        for trial in trials + (comparison or []):
            np.testing.assert_allclose(trial["decoded_green"][-3:], [1, 2, 4], rtol=0.02)
    else:
        assert not np.allclose(linear[:TILE], pixels[:TILE]), "film path not exercised"
        check_film_comparison(trials)
    result = dict(fixture=source.stem, no_film=bypass, exposure_ev=ev, print_green=grays(linear),
                  reference_green=grays(reference),
                  matrix_vs_chart_max=float(np.abs(candidate - reference).max()) if bypass else None,
                  clipped_channels=0 if bypass else int(np.count_nonzero(candidate != reference)),
                  exr_green=grays(target), exr_range=[float(target.min()), float(target.max())],
                  jpeg_green=grays(sdr(jpeg)[0]), jpeg_bytes=jpeg.stat().st_size, trials=trials)
    if precision:
        # Only gate the fixed charts. Unseen RAWs report improvements or regressions.
        baseline, = [t for t in trials if t["mode"] == "native" and t["quality"] == 100]
        candidate, = [t for t in comparison if t["float_base"] and t["keep_rgb"]]
        for key in ("p95", "maximum", "replay_max"):
            assert candidate[key] < baseline[key], (source.stem, bypass, key, candidate[key], baseline[key])
        result["precision"] = comparison
    return result


def region_masks(reference):
    """Fixed for both encoders. Measure strong local transitions without labeling subjects."""
    peak = reference.max(axis=2)
    dx = np.abs(np.diff(reference, axis=1, prepend=reference[:, :1])).max(axis=2)
    dy = np.abs(np.diff(reference, axis=0, prepend=reference[:1])).max(axis=2)
    contrast = np.maximum(dx, dy)
    return {"above_white": peak > 1, "dark": peak <= 0.18,
            "edges": contrast > np.percentile(contrast, 95)}


def measure_raw(host, app, root, photo, index, params, ev, precision):
    """Use one cached live print for both intents. Never compare live with a full export."""
    folder = root / f"raw-{index}"
    folder.mkdir()
    source = folder / ("source" + photo.suffix)
    shutil.copyfile(photo, source)
    params = dict(params, preview_long_edge=1024)
    opened, _ = good(host, "open", dict(path=str(source), process_version=2, params=params,
                                        decode={"raw_mode": "headroom"}))
    assert opened["kind"] == "raw"
    for key in ("film_stock", "print_stock", "preview_long_edge"):
        assert opened["params"][key] == params[key]
    sid = opened["session"]
    req = dict(session=sid, process_version=2, tier="live", generation=1, display="srgb")
    linear, matrix = linear_print(host, req)
    h, w = linear.shape[:2]
    # engine.cpp downscale truncates each dimension after multiplying by
    # the double scale. Even the long edge can lose a pixel to rounding.
    original = (opened["width"], opened["height"])
    scale = min(1, params["preview_long_edge"] / max(original))
    expected = tuple(max(1, int(n * scale)) for n in original)
    assert (w, h) == expected, ((w, h), original, expected)
    print(f"RAW {index}: {original} -> {(w, h)}", file=sys.stderr)

    # Give both paths exactly the same even-sized rectangle for libultrahdr.
    width, height = w - w % 2, h - h % 2
    linear = linear[:height, :width]
    candidate = (linear * 2 ** ev) @ matrix.T
    assert np.isfinite(candidate).all()
    reference = np.clip(candidate, 0, 4)
    view, payload = good(host, "render_view", dict(**req, format="rgba16", adjustments={"exposure": ev}))
    output = view["image"]
    assert view["print_cached"] and view["tier"] == "live" and view["process_version"] == 2
    assert (output["width"], output["height"], output["color_space"]) == (w, h, "sRGB")
    assert output["format"] == "rgba16" and output["row_bytes"] == 8 * w
    rgba = np.frombuffer(payload, "<u2").reshape(h, w, 4)[:height, :width]
    base = folder / "base.jpg"
    write = dict(path=str(base), source_path=str(source), width=width, height=height,
                 format="jpeg", quality=98, color_space="sRGB")
    result, _ = good(host, "write_image", write, rgba.tobytes())
    assert result["exif_copied"] and ISO not in base.read_bytes()
    good(host, "close", {"session": sid})

    masks = region_masks(reference)
    assert masks["above_white"].any(), f"RAW {index} has no above-white samples at {ev:+g} EV"
    trials = [round_trip(app, folder, reference, 1, 100, masks=masks)]
    comparison = add_q100_trial(trials, app, folder, reference, precision, masks)
    assert all(t["subsampling"] == 0 for t in trials)
    result = dict(index=index, format=photo.suffix.lower(), source_size=[opened["width"], opened["height"]],
                  live_size=[w, h], size=[width, height], jpeg_bytes=base.stat().st_size, exposure_ev=ev,
                  clipped_channels=int(np.count_nonzero(candidate != reference)),
                  region_pixels={k: int(v.sum()) for k, v in masks.items()}, trials=trials)
    if precision:
        result["precision"] = comparison
    return result


@contextmanager
def isolated_host(exe, resources, folder, *, capture=False):
    """Redirect host caches and limit blocked pipe reads to a single test run."""
    isolated = {key: str(folder) for key in ("APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME",
                                              "CLEARROLL_TEST_DATA_DIR", "CLEARROLL_RETOUCH_CACHE_DIR")}
    if capture:
        isolated["CLEARROLL_TEST_HDR_CAPTURE"] = "1"
    cmd = [str(exe.resolve(strict=True)), "--resources", str(resources.resolve(strict=True))]
    with chdir(folder), patch.dict(os.environ, isolated):
        host = Host(cmd)
    deadline = Timer(600, host.p.kill)
    deadline.start()
    try:
        yield host
    finally:
        deadline.cancel()
        if host.p.poll() is None:
            host.p.kill()
        host.p.wait(timeout=15)


def evaluate(args, root):
    with isolated_host(args.host, args.resources, root) as host:
        hello, _ = good(host, "hello")
        backend = hello["backend"]
        assert backend["api"] == "vulkan" and backend["render_core"] == "native-vulkan"
        params = dict(grain_active=False, glare_active=False, halation_active=False, auto_exposure=False,
                      film_stock="kodak_portra_400", print_stock="kodak_portra_endura")
        cases = []
        fixtures = () if args.raw else (chart, edges)
        for fixture in fixtures:
            folder = root / fixture.__name__
            folder.mkdir()
            source = folder / f"{fixture.__name__}.exr"
            pixels = fixture()
            OpenEXR.File({}, {"RGB": pixels}).write(str(source))
            opened, _ = good(host, "open", dict(path=str(source), process_version=2, params=params))
            for key in ("film_stock", "print_stock"):
                assert opened["params"][key] == params[key]
            sid = opened["session"]
            for bypass, ev in [(True, 0), (False, 2)]:
                cases.append(measure(host, args.uhdr.resolve(), folder, source, pixels, sid, params, bypass, ev,
                                     args.precision))
            good(host, "close", {"session": sid})
        for index, photo in enumerate(args.raw, start=1):
            cases.append(measure_raw(host, args.uhdr.resolve(), root, photo, index, params,
                                     args.raw_ev, args.precision))
        good(host, "shutdown")
        status = host.p.wait(timeout=15)
        assert status == 0, status
        stocks = {k: v for k, v in params.items() if "stock" in k}
        return dict(device=backend["device_name"], stocks=stocks, cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("--host", "--resources", "--uhdr"):
        parser.add_argument(option, type=Path, required=True)
    parser.add_argument("--raw", type=Path, nargs="+", default=[],
                        help="compare full-size Q100 gain maps on 1024 px live RAW prints instead of charts")
    parser.add_argument("--precision", action="store_true", help="compare base precision and RGB gain JPEGs")
    parser.add_argument("--raw-ev", type=int, choices=(1, 2), default=2, help="RAW grade exposure in stops")
    if not __debug__:
        parser.error("run without -O to enable checks")
    with TemporaryDirectory(prefix="clearroll-hdr-") as directory:
        print(json.dumps(evaluate(parser.parse_args(), Path(directory)), indent=2, allow_nan=False))
