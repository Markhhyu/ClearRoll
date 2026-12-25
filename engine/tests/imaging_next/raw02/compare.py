"""RAW-02. Full-frame integer diagnostics, native crops and local TIFF pairs."""

import struct
import zlib

import numpy as np


def rgb(image, dtype, shape):
    if (
        not isinstance(image, np.ndarray)
        or image.dtype != dtype
        or image.shape != shape
        or len(shape) != 3
        or shape[2] != 3
        or min(shape) <= 0
    ):
        raise ValueError("RGB geometry or depth")


def surfaces(view, proof, export, size):
    """Caller binds independent upright (width, height) and verifies route and ICC."""
    width, height = size
    shape = (height, width, 3)
    rgb(view, np.uint16, shape)
    rgb(proof, np.uint8, shape)
    rgb(export, np.uint16, shape)
    l1 = over = peak = proof_peak = 0
    for y in range(0, height, 128):
        rows = slice(y, y + 128)
        target = export[rows].astype(np.int32)
        delta = np.abs(view[rows].astype(np.int32) - target)
        l1 += int(delta.sum(dtype=np.int64))
        over += int(np.count_nonzero(delta.max(axis=2) >= 514))
        peak = max(peak, int(delta.max()))
        q = (target + 128) // 257
        proof_peak = max(proof_peak, int(np.abs(proof[rows] - q).max()))
    return {
        "pixels": width * height,
        "l1": l1,
        "over": over,
        "peak": peak,
        "proof_peak": proof_peak,
    }


def regions(reference, side=512):
    """Choose five disjoint windows on one fixed reference, without a comparison image."""
    rgb(reference, np.uint16, reference.shape)
    if type(side) is not int or side < 5:
        raise ValueError("side")
    height, width, _ = reference.shape
    candidates = {}
    for y in range(0, height - side + 1, side):
        for x in range(0, width - side + 1, side):
            r, g, b = (
                np.moveaxis(
                    reference[y : y + side : 4, x : x + side : 4].astype(np.float32),
                    2,
                    0,
                )
                / 65535
            )
            lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
            warm = (
                (r > g)
                & (g > b)
                & (r - b > 0.06)
                & (r - b < 0.40)
                & (lum > 0.25)
                & (lum < 0.88)
            )
            texture = (
                np.abs(np.diff(lum, axis=0)).mean()
                + np.abs(np.diff(lum, axis=1)).mean()
            )
            candidates[x, y] = (
                texture,
                warm.mean(),
                (lum >= 0.85).mean(),
                ((lum < 0.22) & (lum > 0.02)).mean(),
                lum.std(),
            )
    if len(candidates) < 5:
        raise ValueError("insufficient area")
    result = {}
    for i, label in enumerate(("detail", "warm", "light", "dark", "contrast")):
        xy = max(candidates, key=lambda k: candidates[k][i])
        score = candidates.pop(xy)[i]
        result[label] = (*xy, side, float(score))
    return result


def panel(left, right, box):
    """Return a 16-bit truecolour PNG with an exact left/right split."""
    rgb(left, np.uint16, left.shape)
    rgb(right, np.uint16, left.shape)
    x, y, side = box
    if (
        any(type(n) is not int for n in box)
        or min(x, y) < 0
        or side <= 0
        or x + side > left.shape[1]
        or y + side > left.shape[0]
    ):
        raise ValueError("bounds")
    roi = np.s_[y : y + side, x : x + side]
    pixels = np.concatenate((left[roi], right[roi]), axis=1).astype(">u2")

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", side * 2, side, 16, 2, 0, 0, 0)
    scan = b"".join(b"\0" + row.tobytes() for row in pixels)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(scan))
        + chunk(b"IEND", b"")
    )


def tiff_pair(left, right, size, icc):
    """Open only prepared in-memory streams. No source path discovery or image registration."""
    import tifffile

    def read(stream):
        with tifffile.TiffFile(stream) as tif:
            page = tif.pages[0]
            if (
                tif.byteorder != "<"
                or page.compression != 1
                or len(tif.pages) != 1
                or page.photometric != 2
                or page.planarconfig != 1
                or page.shape != (size[1], size[0], 3)
                or page.dtype != np.uint16
                or page.tags.valueof(274) != 1
                or not icc
                or page.tags.valueof(34675) != icc
            ):
                raise ValueError("TIFF mismatch")
            return page.asarray()

    return read(left), read(right)
