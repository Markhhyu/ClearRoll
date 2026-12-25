"""RAW-02B: registration veto and metadata-free native RGB16 files."""
import struct
import zlib

import numpy as np
from compare import rgb


def _edges(image, y, x):
    def light(a, b):
        return image[a, b].astype(np.float64) @ np.array([.2126, .7152, .0722])

    base = light(y, x)
    return np.hypot(light(y + 1, x) - base, light(y, x + 1) - base)


def registration(reference, candidate):
    """Reject detectable shift, reversal or ambiguous alignment. No correction."""
    rgb(reference, np.uint16)
    rgb(candidate, np.uint16, reference.shape)
    h, w = reference.shape[:2]
    if min(h, w) < 64:
        raise ValueError("insufficient field")
    y, x = np.mgrid[4:h-5:max(1, h//192), 4:w-5:max(1, w//192)]
    a = _edges(reference, y, x)
    a -= a.mean()
    scale = np.sqrt(np.sum(a*a))
    if scale == 0:
        raise ValueError("untextured reference")

    def ncc(array, i=0, j=0):
        b = _edges(array, y+i, x+j)
        b -= b.mean()
        norm = scale*np.sqrt(np.sum(b*b))
        return float(np.sum(a*b)/norm) if norm else 0.0

    zero = ncc(candidate)
    shift = max(ncc(candidate, i, j) for i in range(-4, 5) for j in range(-4, 5) if i or j)
    flip = max(ncc(np.flip(candidate, axes)) for axes in (0, 1, (0, 1)))
    if zero <= max(.25, shift, flip + .05):
        raise ValueError("ambiguous or displaced")
    return {"zero": zero, "alternative": shift, "reversed": flip}


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _header(image):
    h, w = image.shape[:2]
    return SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, 2, 0, 0, 0))


def encode(image):
    """RGB16, no scaling, overlays, ancillary chunks or source metadata."""
    rgb(image, np.uint16)
    encoder = zlib.compressobj(1)
    out = bytearray(_header(image))
    for n, row in enumerate(image, 1):
        block = encoder.compress(b"\0" + row.astype(">u2").tobytes())
        if n % 16 == 0:
            block += encoder.flush(zlib.Z_SYNC_FLUSH)
        if block:
            out.extend(_chunk(b"IDAT", block))
    out.extend(_chunk(b"IDAT", encoder.flush()))
    out.extend(_chunk(b"IEND", b""))
    return bytes(out)


def verify_png(blob, expected):
    """Read back this writer's restricted PNG dialect against the source array."""
    rgb(expected, np.uint16)
    head = _header(expected)
    if not blob.startswith(head):
        raise ValueError("header")
    pos = len(head)
    decoder = zlib.decompressobj()
    buf = bytearray()
    row_size = 1 + expected.shape[1]*6
    y = 0
    while blob[pos+4:pos+8] == b"IDAT":
        length = int.from_bytes(blob[pos:pos+4], "big")
        block = blob[pos+8:pos+8+length]
        if length > 2**20 or not block or decoder.eof or blob[pos:pos+12+length] != _chunk(b"IDAT", block):
            raise ValueError("chunk")
        pos += length + 12
        buf.extend(decoder.decompress(block, 2**22))
        if decoder.unconsumed_tail or decoder.unused_data:
            raise ValueError("stream")
        start = 0
        while len(buf)-start >= row_size:
            if (y >= len(expected) or buf[start] != 0 or
                    buf[start+1:start+row_size] != expected[y].astype(">u2").tobytes()):
                raise ValueError("pixel mismatch")
            start += row_size
            y += 1
        del buf[:start]
    if not decoder.eof or buf or y != len(expected) or blob[pos:] != _chunk(b"IEND", b""):
        raise ValueError("incomplete PNG")
