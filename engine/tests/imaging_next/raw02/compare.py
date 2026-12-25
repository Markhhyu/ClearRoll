"""RAW-02. Full-frame integer diagnostics, native crops and local TIFF pairs."""

import io
import struct
import zlib

import numpy as np


def native_shape(size):
    if (
        type(size) not in (tuple, list)
        or len(size) != 2
        or not all(type(n) is int and n > 0 for n in size)
    ):
        raise ValueError("expected positive integer width and height")
    return size[1], size[0], 3


def rgb(image, dtype, shape=None):
    if (
        type(image) is not np.ndarray
        or image.dtype != dtype
        or (shape is not None and image.shape != shape)
        or image.ndim != 3
        or image.shape[2] != 3
        or min(image.shape) <= 0
    ):
        raise ValueError("RGB geometry or depth")


def surfaces(view, proof, export, size):
    """Caller binds independent upright (width, height) and verifies route and ICC."""
    shape = native_shape(size)
    height, width, _ = shape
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
    rgb(reference, np.uint16)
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
    """Copy same-depth RGB8 or RGB16 into one PNG. Labels belong in the index."""
    dtype = (
        np.uint8 if type(left) is np.ndarray and left.dtype == np.uint8 else np.uint16
    )
    rgb(left, dtype)
    rgb(right, dtype, left.shape)
    if type(box) not in (list, tuple) or len(box) != 3:
        raise ValueError("bounds")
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
    pixels = np.concatenate((left[roi], right[roi]), axis=1).astype(
        left.dtype.newbyteorder(">"), copy=False
    )

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", side * 2, side, pixels.itemsize * 8, 2, 0, 0, 0)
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

    shape = native_shape(size)
    if (
        type(icc) is not bytes
        or not icc
        or any(type(s) is not io.BytesIO for s in (left, right))
    ):
        raise ValueError("expected TIFF bytes in memory and a reference profile")

    def read(stream):
        with tifffile.TiffFile(stream) as tif:
            if len(tif.pages) != 1:
                raise ValueError("single image required")
            page = tif.pages[0]
            if (
                tif.byteorder != "<"
                or page.compression != 1
                or page.bitspersample != 16
                or page.subifds
                or page.photometric != 2
                or page.planarconfig != 1
                or page.shape != shape
                or page.dtype != np.uint16
                or page.tags.valueof(274) != 1
                or page.tags.valueof(34675) != icc
            ):
                raise ValueError("TIFF mismatch")
            image = page.asarray()
            rgb(image, np.uint16, shape)
            return image

    try:
        return read(left), read(right)
    except (
        tifffile.TiffFileError,
        IndexError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        struct.error,
        OverflowError,
    ) as exc:
        raise ValueError("invalid or incompatible TIFF") from exc
