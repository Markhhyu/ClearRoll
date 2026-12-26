"""Read only the host's standard linear float RGB scanline export in a private test.

Narrow fixture reader, not an EXR importer. No filenames, pixels or digests
are returned from the pair comparison.
"""
import struct
import zlib
from contextlib import ExitStack

from ladder import check
from test_dir09_oracle import quality_fp32


def exact(stream, n):
    data = stream.read(n)
    check(len(data) == n, "truncated EXR")
    return data


def name(stream):
    text = bytearray()
    while len(text) <= 255:
        b = exact(stream, 1)
        if b == b"\0":
            return bytes(text)
        text.extend(b)
    raise ValueError("EXR name")


def payload(attribute, mime):
    kind, value = attribute
    prefix = struct.pack("<I", len(mime))+mime
    check(kind == b"bytes" and value.startswith(prefix), "EXR hint")
    return value[len(prefix):]


def orientation(data):
    check(data.startswith(b"II*\0\x08\0\0\0") and len(data) >= 14, "IFD")
    n, = struct.unpack_from("<H", data, 8)
    check(14+12*n <= len(data), "IFD size")
    tags = [struct.unpack_from("<HHII", data, 10+12*i) for i in range(n)]
    check([item for item in tags if item[0] == 274] == [(274, 3, 1, 1)], "orientation")


CHROMA = struct.pack("<8f", .64, .33, .30, .60, .15, .06, .3127, .329)
XYZ = {b"wtpt": (.9642, 1., .8249), b"rXYZ": (.4361, .2225, .0139),
       b"gXYZ": (.3851, .7169, .0971), b"bXYZ": (.1431, .0606, .7142)}


def profile(p):
    # Host output.cpp make_icc, Linear sRGB, matrix adapted to D50.
    check(len(p) >= 240 and p[:4] == struct.pack(">I", len(p))
          and p[12:24] == b"mntrRGB XYZ " and p[36:40] == b"acsp"
          and p[128:132] == struct.pack(">I", 9), "EXR ICC")
    tags = {}
    for i in range(9):
        k, at, n = struct.unpack_from(">4sII", p, 132+i*12)
        check(k not in tags and at >= 240 and n and at+n <= len(p), "ICC tag")
        tags[k] = p[at:at+n]
    desc = b"Linear sRGB\0"
    check(tags.get(b"desc", b"").startswith(b"desc"+bytes(4)+struct.pack(">I", len(desc))+desc)
          and b"cprt" in tags, "profile")
    for k, expected in XYZ.items():
        x = tags.get(k, b"")
        check(len(x) == 20 and x[:8] == b"XYZ "+bytes(4)
              and all(abs(v/65536-e) < .001 for v,e in zip(struct.unpack(">3i", x[8:]), expected)),
              "ICC matrix")
    curve = tags.get(b"rTRC", b"")
    check(curve == tags.get(b"gTRC") == tags.get(b"bTRC") and len(curve) == 2060
          and curve[:12] == b"curv"+bytes(4)+struct.pack(">I", 1024)
          and all(abs(code-i*65535/1023) <= .51
                  for i, code in enumerate(struct.unpack(">1024H", curve[12:]))), "linear")
    # Only the UTC creation date in make_icc changes between processes.
    return p[:24]+p[36:]


def header(stream, dims):
    w, h = dims
    check(struct.unpack("<II", exact(stream, 8)) == (20000630, 2), "EXR header")
    attrs = {}
    while key := name(stream):
        kind = name(stream)
        length, = struct.unpack("<I", exact(stream, 4))
        check(length <= 2**20 and len(attrs) < 64 and key not in attrs, "EXR field")
        attrs[key] = (kind, exact(stream, length))
    box = (b"box2i", struct.pack("<4i", 0, 0, w-1, h-1))
    check(attrs[b"dataWindow"] == attrs[b"displayWindow"] == box
          and attrs[b"lineOrder"] == (b"lineOrder", b"\0")
          and attrs[b"compression"] == (b"compression", b"\x03"), "EXR layout")
    channels = b"".join(k + b"\0" + struct.pack("<4I", 2, 0, 1, 1)
                        for k in (b"B", b"G", b"R")) + b"\0"
    check(attrs[b"channels"] == (b"chlist", channels), "EXR float")
    icc = profile(payload(attrs[b"iccProfile"], b"application/vnd.iccprofile"))
    orientation(payload(attrs[b"exif"], b"image/tiff"))
    kind, xy = attrs[b"chromaticities"]
    check(kind == b"chromaticities" and xy == CHROMA, "EXR space")
    count = (h+15)//16
    return (icc, xy), struct.unpack(f"<{count}Q", exact(stream, count*8))


def block(stream, offset, y, size):
    import numpy as np
    check(stream.tell() == offset, "EXR offset")
    start, packed = struct.unpack("<iI", exact(stream, 8))
    check(y == start and 0 < packed <= size, "EXR stripe")
    data = exact(stream, packed)
    if packed < size:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(data, size+1)
        check(len(raw) == size and decoder.eof and not decoder.unused_data, "EXR ZIP")
        # OpenEXR ZIP first separates even/odd bytes, then differences them.
        values = np.frombuffer(raw, dtype=np.uint8).copy()
        values[1:] -= np.uint8(128)
        np.cumsum(values, dtype=np.uint8, out=values)
        data = values.reshape(2, -1).T.copy().tobytes()
    values = np.frombuffer(data, dtype="<f4")
    check(np.isfinite(values).all(), "EXR finite")
    return values


def compare(paths, dims, captures):
    import numpy as np
    check(len(captures) == 2 and all(c["linear"] is True and c["uncached"] is True for c in captures),
          "capture")
    w, h = dims
    count = outliers = 0
    maximum = 0.
    with ExitStack() as stack:
        check(len(paths) == 2 and paths[0] != paths[1], "pair")
        streams = [stack.enter_context(p.open("rb")) for p in paths]
        (a, oa), (b, ob) = [header(f, dims) for f in streams]
        check(a == b, "EXR metadata")
        for i, (pa, pb) in enumerate(zip(oa, ob, strict=True)):
            y = 16*i
            size = min(16, h-y)*12*w
            av, bv = (block(f, p, y, size) for f, p in zip(streams, (pa, pb)))
            delta = np.abs(np.subtract(av, bv, dtype=np.float64))
            count += delta.size
            maximum = max(maximum, float(delta.max()))
            qa, qb = ((np.clip(x, 0, 1)*65535.0 + .5).astype(np.int32) for x in (av, bv))
            outliers += int(np.count_nonzero(np.abs(qa-qb) > 1))
        check(not any(f.read(1) for f in streams), "EXR trailing")
    flags = dict(finite=True, linear=True, uncached=True, sameRecipe=True,
                 isolated=True, orientation=True, icc=True)
    quality_fp32(dims, count, maximum, outliers, **flags)
    return dict(count=count, maximum=maximum, outliers=outliers, **flags)
