"""Controlled 24, 34.56, 45.44 MP Bayer images. No external photos."""
from pathlib import Path
import hashlib
import json
import struct
import sys

import numpy as np
from raw_probe import write_dng

SIZES = {"A": (6000, 4000), "B": (7200, 4800), "C": (8256, 5504)}


def files(folder):
    return {key: folder / (key + ".dng") for key in SIZES}


def fingerprint(folder):
    result = {}
    for key, path in files(folder).items():
        with path.open("rb") as file:
            result[key] = hashlib.file_digest(file, "sha256").hexdigest()
    return result


def create(folder):
    folder.mkdir(parents=True)
    # Reuse the small raw03a Bayer header. Rescale all dimensional tags,
    # then write vectorized rows instead of per-sample Python calls.
    template = folder / "header.dng"
    write_dng(template, 4, 4, lambda x, y: 0)
    for i, (key, path) in enumerate(files(folder).items()):
        w, h = SIZES[key]
        header = bytearray(template.read_bytes()[:-32])
        count, = struct.unpack_from("<H", header, 8)
        tags = {struct.unpack_from("<H", header, k)[0]: k + 8 for k in range(10, 10+12*count, 12)}
        for tag, value in [(256, w), (257, h), (278, h), (279, 2*w*h)]:
            struct.pack_into("<I", header, tags[tag], value)
        pos, = struct.unpack_from("<I", header, tags[50720])
        struct.pack_into("<II", header, pos, w, h)
        x = np.arange(w, dtype=np.int32)[None, :]
        with path.open("xb") as out:
            out.write(header)
            for row in range(0, h, 128):
                y = np.arange(row, min(row+128, h), dtype=np.int32)[:, None]
                ramp = 1100 + ((x * 32000 // w + y * 19000 // h + i * 16500) % 50000)
                fine = (((x // 12) ^ (y // 16)) & 1) * 2600
                channel = x%2 + y%2
                factor = np.array([[118,100,82],[78,103,120],[90,117,78]], np.int32)[i][channel]
                scene = (ramp + fine) * factor // 100
                # Asymmetric, differently placed landmarks survive crop and downsampling.
                scene[(x > (i+1)*w//6) & (x < (i+2)*w//6) & (y < h//3)] = 58000
                out.write(np.clip(scene, 0, 65535).astype("<u2").tobytes())
    (folder / "source.json").write_text(json.dumps(fingerprint(folder)), encoding="utf8")
    print("Generated", SIZES)


if __name__ == "__main__":
    create(Path(sys.argv[1]).resolve())
