#!/usr/bin/env python3
"""Full-resolution PV2 gain-map experiment. Requires a separate test-only host."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from PIL import Image, JpegImagePlugin

from host_hdr_feasibility import ISO, isolated_host, write_map_config, ycbcr_linear
from host_proof import good


def peak_working_set(handle):
    """Windows PROCESS_MEMORY_COUNTERS, bytes. Query before releasing the handle."""
    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong),
                    ("peak", ctypes.c_size_t), ("remaining", ctypes.c_size_t * 7)]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not ctypes.windll.kernel32.K32GetProcessMemoryInfo(
            ctypes.c_void_p(handle), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError()
    return counters.peak


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def export(exe, resources, source, root, *, capture, exposure=2, long_edge=0):
    """Launch each binary in its own empty directory with the same copied RAW."""
    folder = root / ("probe" if capture else "stock")
    folder.mkdir()
    dest = folder / "base.jpg"
    with isolated_host(exe, resources, folder, capture=capture) as host:
        hello, _ = good(host, "hello")
        backend = hello["backend"]
        assert backend["render_core"] == "native-vulkan" and backend["api"] == "vulkan"
        params = dict(grain_active=False, glare_active=False, halation_active=False, auto_exposure=False,
                      film_stock="kodak_portra_400", print_stock="kodak_portra_endura")
        opened, _ = good(host, "open", dict(path=str(source), process_version=2, params=params,
                                            decode={"raw_mode": "headroom"}))
        assert opened["kind"] == "raw"
        for key in ("film_stock", "print_stock"):
            assert opened["params"][key] == params[key]
        sid = opened["session"]
        opts = dict(session=sid, process_version=2, source_path=str(source), params=params,
                    format="jpeg", color_space="sRGB", path=str(dest), quality=98, long_edge=long_edge,
                    adjustments={"exposure": exposure})
        start = perf_counter()
        receipt, _ = good(host, "export_frame", opts)
        elapsed = perf_counter() - start
        assert receipt["exif_copied"] and receipt["bytes"] == dest.stat().st_size
        size = [receipt["width"], receipt["height"]]
        original = [opened["width"], opened["height"]]
        if long_edge and long_edge < max(original):
            assert size == [max(1, int(n * long_edge / max(original) + 0.5)) for n in original]
        else:
            assert size == original
        memory, _ = good(host, "memory_report")
        good(host, "close", {"session": sid})
        good(host, "shutdown")
        status = host.p.wait(timeout=20)
        assert status == 0, status
        plane = folder / "pre-gamut.rgb32f"
        if capture:
            assert plane.stat().st_size == size[0] * size[1] * 12
        else:
            assert not plane.exists()
        return dict(device=backend["device_name"], size=size, jpeg_bytes=dest.stat().st_size,
                    export_s=round(elapsed, 3), host_peak_rss=memory["process_peak_rss_bytes"],
                    gpu_pool_high_water=memory["pool"]["frame_high_water_bytes"])


def capture_pair(args, photo, folder, *, exposure=2, long_edge=0):
    source = folder / ("input" + photo.suffix)
    shutil.copyfile(photo, source)
    stock = export(args.host, args.resources, source, folder, capture=False, exposure=exposure, long_edge=long_edge)
    probe = export(args.probe, args.resources, source, folder, capture=True, exposure=exposure, long_edge=long_edge)
    assert stock["size"] == probe["size"] and stock["device"] == probe["device"]
    assert digest(folder / "stock/base.jpg") == digest(folder / "probe/base.jpg"), "SDR changed"
    return dict(stock=stock, probe=probe, identical_jpeg=True)


def bands(height):
    for y in range(0, height, 64):
        yield slice(y, min(y + 64, height))


def intents(folder, plane, qualities):
    """Two passes across the whole frame keep the map endpoints global."""
    h, w, _ = plane.shape
    offset = 1 / 64
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    codes = np.empty((h, w, 3), np.uint8)
    white = np.empty((h, w), bool)
    low = high = 0
    with Image.open(folder / "base.jpg") as base:
        assert base.size == (w, h) and JpegImagePlugin.get_sampling(base) == 0
        base.draft("YCbCr", base.size)
        assert base.mode == "YCbCr"

        def gain(rows):
            linear = ycbcr_linear(base.crop((0, rows.start, w, rows.stop)))
            target = np.clip(plane[rows], 0, 4).astype("<f2").astype(float)
            return np.log2((target + offset) / (linear + offset))

        with (folder / "intent.raw").open("wb") as raw:
            for rows in bands(h):
                rgb = plane[rows]
                assert np.isfinite(rgb).all()
                white[rows] = rgb.max(axis=2) > 1
                low += int(np.count_nonzero(rgb < 0))
                high += int(np.count_nonzero(rgb > 4))
                rgba = np.ones((*rgb.shape[:2], 4), dtype="<f2")
                rgba[:, :, :3] = np.clip(rgb, 0, 4)
                rgba.tofile(raw)
                g = gain(rows)
                lo = np.minimum(lo, g.min(axis=(0, 1)))
                hi = np.maximum(hi, g.max(axis=(0, 1)))
        over = int(white.sum())
        assert over and np.all(hi > lo), "no above-white pixels or no gain variation"
        for rows in bands(h):
            codes[rows] = np.rint(255 * (gain(rows) - lo) / (hi - lo)).astype(np.uint8)
    with Image.fromarray(codes) as image:
        for quality in qualities:
            image.save(folder / f"map-{quality}.jpg", quality=quality, keep_rgb=True, subsampling=0)
    write_map_config(folder, lo, hi, offset)

    # Include both sides of each 4-connected crossing of reference white.
    boundary = np.zeros_like(white)
    for axis in (0, 1):
        change = np.diff(white, axis=axis)
        view = boundary.swapaxes(0, axis)
        change = change.swapaxes(0, axis)
        view[:-1] |= change
        view[1:] |= change
    stats = dict(above_white_pixels=over, negative_channels=low, over_four_channels=high,
                 boundary_pixels=int(boundary.sum()))
    return stats, boundary


def verify_base(folder, path, size, custom):
    assert path.read_bytes().count(ISO) == 2
    with Image.open(folder / "base.jpg") as base, Image.open(path) as pair:
        assert pair.format == "MPO" and pair.n_frames == 2 and pair.size == base.size == size
        for key in ("exif", "icc_profile"):
            assert base.info[key] and pair.info[key] == base.info[key]
        assert pair.mode == base.mode == "RGB"
        for rows in bands(size[1]):
            box = (0, rows.start, size[0], rows.stop)
            assert pair.crop(box).tobytes() == base.crop(box).tobytes(), "SDR fallback changed"
        pair.seek(1)
        assert pair.size == size and JpegImagePlugin.get_sampling(pair) == 0
        if custom:
            assert bytes(layer[0] for layer in pair.layer) == b"RGB"


def compare(app, folder, plane, boundary, quality=None):
    h, w, _ = plane.shape
    custom = quality is not None
    name = "reference" if not custom else ("candidate" if quality == 100 else f"candidate-{quality}")
    path = folder / f"{name}.jpg"

    def run(*args):
        # CPython on Windows retains the process handle until the Popen is released.
        with subprocess.Popen([app, *args], cwd=folder, stdout=sys.stderr) as proc:
            try:
                status = proc.wait(timeout=180)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
            if status:
                raise subprocess.CalledProcessError(status, proc.args)
            return peak_working_set(int(proc._handle))

    start = perf_counter()
    if custom:
        encode_rss = run("-m", "0", "-i", "base.jpg", "-g", f"map-{quality}.jpg",
                         "-f", "map.cfg", "-c", "0", "-z", path.name)
    else:
        encode_rss = run("-m", "0", "-i", "base.jpg", "-p", "intent.raw", "-w", str(w), "-h", str(h),
                         "-a", "4", "-t", "0", "-C", "0", "-c", "0", "-M", "1", "-s", "1", "-Q", "100",
                         "-L", "812", "-z", path.name)
    encode_s = perf_counter() - start
    verify_base(folder, path, (w, h), custom)
    start = perf_counter()
    decode_rss = run("-m", "1", "-j", path.name, "-o", "0", "-O", "4", "-z", "decoded.raw", "-f", "decoded.txt")
    decode_s = perf_counter() - start
    meta = dict(line.split(maxsplit=1) for line in (folder / "decoded.txt").read_text().splitlines()
                if line.strip())
    assert float(meta["--hdrCapacityMin"]) == 1 and float(meta["--hdrCapacityMax"]) == 4
    if custom:
        for key in ("--offsetHdr", "--offsetSdr"):
            assert all(float(v) == 1 / 64 for v in meta[key].split())
    assert (folder / "decoded.raw").stat().st_size == h * w * 8
    decoded = np.memmap(folder / "decoded.raw", dtype="<f2", mode="r", shape=(h, w, 4))
    error = np.empty_like(plane, subok=False)
    above = 0
    for rows in bands(h):
        rgb = decoded[rows, :, :3].astype("f")
        assert np.isfinite(rgb).all()
        above += int(np.count_nonzero(rgb.max(axis=2) > 1))
        error[rows] = np.abs(rgb - np.clip(plane[rows], 0, 4))
    assert above, "decoded only SDR"
    boundary_p95 = float(np.percentile(error[boundary], 95)) if boundary.any() else None
    maximum = float(error.max())
    p95, p999 = np.percentile(error, [95, 99.9], overwrite_input=True)
    return dict(bytes=path.stat().st_size, encode_s=round(encode_s, 3), decode_s=round(decode_s, 3),
                encoder_peak_rss=encode_rss, decoder_peak_rss=decode_rss,
                sdr_equal=True, icc_exif_equal=True, above_white_pixels=above,
                boundary_p95=boundary_p95, p95=float(p95), p999=float(p999), maximum=maximum)


def evaluate_files(app, folder, size, qualities):
    w, h = size
    plane = np.memmap(folder / "pre-gamut.rgb32f", dtype="<f4", mode="r", shape=(h, w, 3))
    start = perf_counter()
    stats, boundary = intents(folder, plane, qualities)
    stats["prepare_s"] = round(perf_counter() - start, 3)
    stats["reference"] = compare(app, folder, plane, boundary)
    stats["candidate"] = compare(app, folder, plane, boundary, 100)
    if len(qualities) > 1:
        stats["sweep"] = {q: compare(app, folder, plane, boundary, q) for q in qualities[1:]}
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "probe", "resources", "uhdr", "raw"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--sweep", action="store_true", help="also evaluate RGB gain maps at Q99, Q98, Q95 and Q90")
    parser.add_argument("--save-to", type=Path, help="new private folder for output JPEGs, including EXIF")
    if sys.platform != "win32":
        parser.error("this probe requires a Windows MinGW host build")
    if not __debug__:
        parser.error("run without -O to enable checks")
    args = parser.parse_args()
    for key in ("host", "probe", "resources", "uhdr", "raw"):
        setattr(args, key, getattr(args, key).resolve(strict=True))
    if args.save_to and args.save_to.exists():
        parser.error("--save-to requires a new directory")
    assert args.host != args.probe and "CLEARROLL_TEST_HDR_CAPTURE" not in os.environ
    before = digest(args.raw)
    with TemporaryDirectory(prefix="clearroll-hdr-full-") as tmp:
        root = Path(tmp)
        metrics = capture_pair(args, args.raw, root)
        qualities = [100, 99, 98, 95, 90] if args.sweep else [100]
        metrics["codec"] = evaluate_files(args.uhdr, root / "probe", metrics["stock"]["size"], qualities)
        if args.save_to:
            args.save_to.mkdir(mode=0o700)
            names = ["base.jpg", "reference.jpg", "candidate.jpg"]
            for name in names + [f"candidate-{q}.jpg" for q in qualities[1:]]:
                with (root / "probe" / name).open("rb") as src, (args.save_to / name).open("xb") as dest:
                    shutil.copyfileobj(src, dest)
    metrics["python_peak_rss"] = peak_working_set(-1)
    assert digest(args.raw) == before
    print(json.dumps(metrics, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
