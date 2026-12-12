"""Controlled OpcodeList3 experiment on a flat field, a real RGGB plane or a native flat DNG.

Only the explicit --flat-dng route uses a camera-supplied opcode. In the other
two cases the polynomial is the existing WP-3I test vector, not lens data.
"""
import argparse
import json
import os
import shutil
from pathlib import Path
import tempfile
import threading

import numpy as np
import tifffile

import wp3i_fixtures as fixture
import wp3i_verify as verify


def plane(raw):
    if raw is None:
        return np.full((768, 1024), 12000, dtype="<u2")
    import rawpy
    with rawpy.imread(str(raw)) as frame:
        pattern = frame.raw_pattern
        if (pattern is None or pattern.shape != (2, 2)
                or bytes(frame.color_desc[v] for v in pattern.flat) != b"RGGB"):
            raise ValueError("expected an RGGB input")
        black = np.array(frame.black_level_per_channel)[pattern]
        result = np.empty_like(frame.raw_image_visible, dtype="<u2")
        for i, j in np.ndindex(2, 2):
            pixels = frame.raw_image_visible[i::2, j::2].astype(np.float32)
            white = frame.white_level
            if white <= black[i, j]:
                raise ValueError("invalid black/white range")
            normalized = (pixels - black[i, j]) / (white - black[i, j])
            result[i::2, j::2] = np.rint(normalized.clip(0, 1) * 65535)
        return result


def make_pair(folder, original):
    height, width = original.shape
    clean = folder / "unmodified.dng"
    shaded = folder / "shaded.dng"
    fixture.write_dng(clean, width=width, height=height, rggb16=original.tobytes())
    tag = fixture.opcode_list([(3, 0, fixture.vignette_payload())])
    spec = fixture.SPEC["opcode_vignette"]
    # Generate the inverse in the mosaic, before demosaic. Limit temporary
    # arrays to 128 rows, including on 33 MP inputs.
    weights = [1, *spec["k"]]
    cx, cy = width * spec["center_h"], height * spec["center_v"]
    radius2 = max(cx, width - cx)**2 + max(cy, height - cy)**2
    xx = (np.arange(width) + 0.5 - cx)**2
    result = np.empty_like(original)
    for start in range(0, height, 128):
        end = min(start + 128, height)
        yy = (np.arange(start, end) + 0.5 - cy)**2
        t = (xx + yy[:, None]) / radius2
        result[start:end] = np.rint(original[start:end] / np.polynomial.polynomial.polyval(t, weights))
    fixture.write_dng(shaded, width=width, height=height, rggb16=result.tobytes(),
                      opcode_lists=(None, None, tag))
    return clean, shaded, tag[:20].hex()


def render(host, image, target, enabled):
    decode = {"lens_opcodes": "apply"} if enabled else {}
    opened = verify.open_session(host, image, decode)
    if not opened.ok:
        raise RuntimeError(opened.message)
    session = opened.result["session"]
    try:
        report = opened.result["metadata"]["lens_opcodes"]
        if (report["applied"] != enabled or (enabled and (
                report["applied_ids"] != [3] or report["lists"] != {"1": 0, "2": 0, "3": 1}))):
            raise ValueError(f"expected only FixVignetteRadial(3): {report}")
        saved = verify.export_prophoto16(host, session, target)
        if not saved.ok:
            raise RuntimeError(saved.message)
        pixels = tifffile.memmap(target, mode="r")
        if pixels.dtype != np.uint16 or pixels.ndim != 3 or pixels.shape[2] != 3:
            raise ValueError("expected uncompressed ProPhoto RGB16")
        codes = pixels[4::8, 4::8, :].astype(np.float64) / 65535
        return np.where(codes < 1/32, codes / 16, codes ** 1.8)
    finally:
        verify.close(host, session)


def measure(before, after, reference):
    if not before.size or min(before.shape[:2]) < 5:
        raise ValueError("insufficient sampled pixels")
    if before.shape != after.shape or (reference is not None and reference.shape != before.shape):
        raise ValueError("render sizes differ")
    if reference is None:
        # A real flat target has no known unshaded reference. Normalize each
        # exposure by its own central mean and compare spatial nonuniformity.
        h, w, _ = before.shape
        def normalize(image):
            center = image[h*2//5:h*3//5, w*2//5:w*3//5].mean(axis=(0, 1))
            if np.any(center <= 0) or np.any(image >= 1) or np.any(image <= 0):
                raise ValueError("flat field needs nonzero center and highlight headroom")
            return image / center
        before, after, reference = normalize(before), normalize(after), 1.0

    def rmse(x):
        return float(np.sqrt(np.mean(np.square(x - reference))))

    return {"samples_rgb": before.shape[0] * before.shape[1],
            "before_rmse": rmse(before), "after_rmse": rmse(after)}


def experiment(args, folder):
    if args.flat_dng:
        shaded = folder / "native.dng"
        shutil.copyfile(args.flat_dng, shaded)
        clean = None
        with tifffile.TiffFile(shaded) as image:
            tag = image.pages[0].tags.get(51022)
            if tag is None:
                raise ValueError("expected OpcodeList3 in IFD0")
            header = bytes(tag.value[:20]).hex()
        mode = "supplied-flat-dng"
    else:
        clean, shaded, header = make_pair(folder, plane(args.rggb))
        mode = "tool-written-real-mosaic" if args.rggb else "synthetic-flat"
    app = verify.Host([str(args.host), "--resources", str(args.resources)])
    timer = threading.Timer(300, app.p.kill)
    timer.start()
    try:
        hello = verify.call(app, "hello")
        if not hello.ok or hello.result["backend"]["render_core"] != "native-vulkan":
            raise RuntimeError("expected the Vulkan host")
        target = folder / "render.tiff"
        reference = render(app, clean, target, False) if clean else None
        before = render(app, shaded, target, False)
        after = render(app, shaded, target, True)
        result = measure(before, after, reference)
        verify.call(app, "shutdown")
        if app.p.wait(timeout=10):
            raise RuntimeError("abnormal host exit")
        return {"mode": mode, "opcode_header": header, **result}
    finally:
        timer.cancel()
        if app.p.poll() is None:
            app.p.kill()
            app.p.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--rggb", type=Path)
    inputs.add_argument("--flat-dng", type=Path)
    with tempfile.TemporaryDirectory(prefix="clearroll-opcode-") as tmp:
        os.environ.update(LOCALAPPDATA=tmp, APPDATA=tmp, XDG_CACHE_HOME=tmp)
        report = experiment(parser.parse_args(), Path(tmp))
        print(json.dumps(report, indent=2, allow_nan=False))
        raise SystemExit(0 if report["after_rmse"] < report["before_rmse"] else 3)
