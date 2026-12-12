#!/usr/bin/env python3
"""WP-3J: hold the full-size SDR JPEG fixed and vary only gain-map resolution."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np


def spans(length, count):
    """Source indices and exact overlap lengths, in units of 1/count."""
    start = np.arange(count, dtype=np.int64) * length
    first = start // count
    for step in range((length + count - 1) // count + 1):
        index = first + step
        left = np.maximum(start, index * count)
        right = np.minimum(start + length, (index + 1) * count)
        yield np.minimum(index, length - 1), np.maximum(0, right - left)


def shrink(codes, divisor):
    """Average pre-JPEG RGB log-gain codes without dropping partial rows or columns."""
    if (codes.ndim != 3 or codes.shape[2] != 3 or codes.dtype != np.uint8
            or not codes.size or divisor not in (1, 2, 4)):
        raise ValueError("expected nonempty RGB8 codes and a 1, 2 or 4 divisor")
    if divisor == 1:
        return codes
    h, w = codes.shape[:2]
    rows, cols = (h + divisor - 1) // divisor, (w + divisor - 1) // divisor
    result = np.empty((rows, cols, 3), np.uint8)
    vertical = list(spans(h, rows))
    horizontal = list(spans(w, cols))
    for start in range(0, rows, 32):
        band = slice(start, min(rows, start + 32))
        strip = np.zeros((band.stop - start, w, 3), np.int64)
        for index, weight in vertical:
            strip += codes[index[band]] * weight[band, None, None]
        block = np.zeros((len(strip), cols, 3), np.int64)
        for index, weight in horizontal:
            block += strip[:, index] * weight[None, :, None]
        result[band] = np.rint(block / (w * h))
    return result


def crossings(white):
    """Pixels adjacent to a reference-white transition, on either side."""
    edge = np.zeros_like(white)
    vertical = white[:-1] != white[1:]
    horizontal = white[:, :-1] != white[:, 1:]
    edge[:-1] |= vertical
    edge[1:] |= vertical
    edge[:, :-1] |= horizontal
    edge[:, 1:] |= horizontal
    return edge


def errors(target, actual):
    if target.shape != actual.shape or target.ndim != 3 or target.shape[-1] != 3:
        raise ValueError("unexpected decoded dimensions")
    h, w, _ = target.shape
    white = np.empty((h, w), bool)
    delta = np.empty((h, w, 3), np.float32)
    missed = extra = over_four = 0
    for start in range(0, h, 64):
        band = slice(start, start + 64)
        rgb = actual[band].astype(np.float32)
        if not np.isfinite(rgb).all() or not np.isfinite(target[band]).all():
            raise ValueError("non-finite pixels")
        white[band] = target[band].max(axis=2) > 1
        brightest = rgb.max(axis=2)
        above = brightest > 1
        over_four += int(np.count_nonzero(brightest > 4))
        missed += int(np.count_nonzero(white[band] & ~above))
        extra += int(np.count_nonzero(~white[band] & above))
        delta[band] = np.abs(rgb - np.clip(target[band], 0, 4))
    boundary = crossings(white)
    count = int(white.sum())
    decoded_above = count - missed + extra
    if not boundary.any() or decoded_above == 0:
        raise ValueError("need reference-white transitions and decoded highlights")
    edge = float(np.percentile(delta[boundary], 95))
    # Capture the maximum before percentile partitions the error buffer in place.
    y, x, channel = map(int, np.unravel_index(delta.argmax(), delta.shape))
    maximum = float(delta[y, x, channel])
    peak = dict(x=x, y=y, channel="RGB"[channel],
                target=float(np.clip(target[y, x, channel], 0, 4)),
                decoded=float(actual[y, x, channel]))
    p95 = float(np.percentile(delta, 95, overwrite_input=True))
    return dict(target_above=count, decoded_above=decoded_above, missed=missed, extra=extra,
                decoded_over_four=over_four, peak=peak,
                boundary_pixels=int(boundary.sum()), boundary_p95=edge, p95=p95, maximum=maximum)


def gain_codes(folder, plane):
    """Match the full-size RGB Q95 control in #211 before JPEG compression."""
    from PIL import Image, JpegImagePlugin
    from host_hdr_feasibility import write_map_config, ycbcr_linear
    from host_hdr_full import bands

    h, w, _ = plane.shape
    offset = 1 / 64
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    with Image.open(folder / "base.jpg") as base:
        assert base.size == (w, h) and JpegImagePlugin.get_sampling(base) == 0
        base.draft("YCbCr", base.size)
        assert base.mode == "YCbCr"

        def stops(rows):
            linear = ycbcr_linear(base.crop((0, rows.start, w, rows.stop)))
            target = np.clip(plane[rows], 0, 4).astype("<f2").astype(float)
            return np.log2((target + offset) / (linear + offset))

        for band in bands(h):
            level = stops(band)
            low = np.minimum(low, level.min(axis=(0, 1)))
            high = np.maximum(high, level.max(axis=(0, 1)))
        if not np.isfinite((low, high)).all() or not np.all(high > low):
            raise ValueError("no usable gain range")
        codes = np.empty((h, w, 3), np.uint8)
        for band in bands(h):
            codes[band] = np.rint(255 * (stops(band) - low) / (high - low))
    write_map_config(folder, low, high, offset)
    return codes


def verify_pair(folder, path, size):
    from PIL import Image, JpegImagePlugin
    from host_hdr_feasibility import ISO
    from host_hdr_full import bands

    assert path.read_bytes().count(ISO) == 2
    with Image.open(folder / "base.jpg") as base, Image.open(path) as pair:
        assert pair.format == "MPO" and pair.n_frames == 2
        assert pair.size == base.size and pair.mode == base.mode == "RGB"
        for key in ("exif", "icc_profile"):
            assert base.info[key] and pair.info[key] == base.info[key]
        for band in bands(base.height):
            box = (0, band.start, base.width, band.stop)
            assert pair.crop(box).tobytes() == base.crop(box).tobytes()
        pair.seek(1)
        assert pair.size == size and JpegImagePlugin.get_sampling(pair) == 0
        assert bytes(layer[0] for layer in pair.layer) == b"RGB"


def measure(app, folder, plane, codes, divisor, *, quality=95):
    from PIL import Image

    def run(*args):
        subprocess.run([app, *args], cwd=folder, check=True, timeout=180, stdout=sys.stderr)

    with Image.fromarray(shrink(codes, divisor)) as image:
        size = image.size
        image.save(folder / "gain.jpg", quality=quality, keep_rgb=True, subsampling=0)
    pair = folder / "pair.jpg"
    run("-m", "0", "-i", "base.jpg", "-g", "gain.jpg", "-f", "map.cfg", "-c", "0", "-z", pair.name)
    verify_pair(folder, pair, size)
    run("-m", "1", "-j", pair.name, "-o", "0", "-O", "4", "-z", "decoded.raw", "-f", "decoded.txt")
    h, w = plane.shape[:2]
    raw = folder / "decoded.raw"
    assert raw.stat().st_size == h * w * 8
    decoded = np.memmap(raw, dtype="<f2", mode="r", shape=(h, w, 4))
    stats = errors(plane, decoded[:, :, :3])
    meta = dict(line.split(maxsplit=1) for line in (folder / "decoded.txt").read_text().splitlines()
                if line.strip())
    assert float(meta["--hdrCapacityMin"]) == 1 and float(meta["--hdrCapacityMax"]) == 4
    for key in ("--offsetHdr", "--offsetSdr"):
        assert all(float(v) == 1 / 64 for v in meta[key].split())
    stats.update(divisor=divisor, map_size=size, bytes=pair.stat().st_size,
                 map_bytes=(folder / "gain.jpg").stat().st_size, sdr_equal=True, icc_exif_equal=True)
    return stats, meta


def evaluate(app, folder, size):
    w, h = size
    plane = np.memmap(folder / "pre-gamut.rgb32f", dtype="<f4", mode="r", shape=(h, w, 3))
    codes = gain_codes(folder, plane)
    control, metadata = measure(app, folder, plane, codes, 1)
    results = [control]
    for divisor in (2, 4):
        stats, decoded = measure(app, folder, plane, codes, divisor)
        if decoded != metadata:
            raise ValueError("gain metadata changed with resolution")
        results.append(stats)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "probe", "resources", "raw", "uhdr"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        parser.error("use Windows Python with assertions enabled")
    for key, path in vars(args).items():
        setattr(args, key, path.resolve(strict=True))
    if args.host.samefile(args.probe) or "CLEARROLL_TEST_HDR_CAPTURE" in os.environ:
        parser.error("use distinct hosts and leave CLEARROLL_TEST_HDR_CAPTURE unset")
    sys.path.append(str(Path(__file__).resolve().parents[1] / "engine" / "tests"))
    try:
        from host_hdr_full import capture_pair, digest
    except ImportError as exc:
        parser.error(f"{exc}. Check PYTHONPATH and dependencies of PR #211")

    before = digest(args.raw)
    with TemporaryDirectory(prefix="clearroll-hdr-scale-") as tmp:
        root = Path(tmp)
        result = capture_pair(args, args.raw, root)
        result["scales"] = evaluate(args.uhdr, root / "probe", result["stock"]["size"])
        assert before == digest(args.raw) == digest(root / ("input" + args.raw.suffix))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
