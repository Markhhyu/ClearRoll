"""Conservative matrix/TRC sRGB screen. No reassignment or colour conversion."""
import struct

import numpy as np


def require(condition):
    if not condition:
        raise ValueError("unsupported ICC")


def tags(blob):
    require(len(blob) >= 132 and int.from_bytes(blob[:4], "big") == len(blob))
    require(blob[12:16] in (b"mntr", b"scnr", b"spac"))
    require(blob[16:24] == b"RGB XYZ " and blob[36:40] == b"acsp")
    count = struct.unpack_from(">I", blob, 128)[0]
    end = 132 + 12 * count
    require(count <= 256 and end <= len(blob))
    result = {}
    for key, offset, length in struct.iter_unpack(">4sII", blob[132:end]):
        require(key not in result and offset >= end and offset % 4 == 0)
        require(length >= 8 and offset + length <= len(blob))
        require(not key.startswith((b"A2B", b"B2A", b"D2B", b"B2D")))
        result[key] = blob[offset:offset + length]
    return result


def fixed(tag, offset, n):
    return np.frombuffer(tag, dtype=">i4", count=n, offset=offset) / 65536.0


def transfer(tag, x):
    require(tag[4:8] == bytes(4))
    if tag[:4] == b"curv":
        n = struct.unpack_from(">I", tag, 8)[0]
        require(2 <= n <= 65536 and len(tag) == 12 + 2 * n)
        samples = np.frombuffer(tag, dtype=">u2", count=n, offset=12) / 65535.0
        require(np.all(np.diff(samples) >= 0))
        return np.interp(x, np.linspace(0, 1, n), samples)
    require(tag[:4] == b"para")
    kind = struct.unpack_from(">H", tag, 8)[0]
    require(kind in (3, 4) and tag[10:12] == bytes(2))
    require(len(tag) == (32 if kind == 3 else 40))
    g, a, b, c, d = fixed(tag, 12, 5)
    e, f = fixed(tag, 32, 2) if kind == 4 else (0, 0)
    require(0 < g < 5 and 0 <= d < 1 and a > 0 and c >= 0)
    return np.where(x >= d, np.maximum(a*x + b, 0)**g + e, c*x + f)


def compatible(blob, standard):
    try:
        src, dst = tags(blob), tags(standard)
        for name in (b"rXYZ", b"gXYZ", b"bXYZ"):
            require(src[name][:4] == b"XYZ " and len(src[name]) == 20)
            require(np.max(np.abs(fixed(src[name], 8, 3) - fixed(dst[name], 8, 3))) <= .002)
        d65, d50 = np.array([.95047, 1, 1.08883]), np.array([.9642, 1, .8249])
        white = src[b"wtpt"]
        require(white[:8] == b"XYZ " + bytes(4) and len(white) == 20)
        xyz = fixed(white, 8, 3)
        require((blob[8] == 2 and np.max(np.abs(xyz - d65)) <= .002)
                or (b"chad" in src and np.max(np.abs(xyz - d50)) <= .002))
        if b"chad" in src:
            tag = src[b"chad"]
            require(tag[:4] == b"sf32" and len(tag) == 44)
            matrix = fixed(tag, 8, 9).reshape(3, 3)
            require(np.max(np.abs(matrix @ d65 - d50)) <= .002)
        x = np.linspace(0, 1, 65536)
        expected = np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055)**2.4)
        for name in (b"rTRC", b"gTRC", b"bTRC"):
            actual = transfer(src[name], x)
            require(np.max(np.abs(actual - expected)) <= .005)
        return True
    except (KeyError, ValueError, struct.error):
        return False
