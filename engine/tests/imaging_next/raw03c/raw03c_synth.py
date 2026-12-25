"""RAW-03C synthetic Bayer DNG fixtures (CPU only, deterministic).

All images are generated from formulas and contain no camera data.  They are
small uncompressed Bayer DNGs (RGGB, identity colour matrix, black 0, white
65535) meant for the out-of-tree host GPU runs.  ``patches.dng`` is a 16x8
grid of 16x16 blocks covering dark steps, highlights, colour patches and
known clipping / negative-prone cells; ``ramp.dng`` is a 256x32 grey ramp.
"""

from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

import numpy as np

BLOCK = 16
COLS = 16
ROWS = 8
WIDTH = BLOCK * COLS
HEIGHT = BLOCK * ROWS

DARK_STEPS = [
    0.0, 0.0005, 0.001, 0.002, 0.003, 0.004, 0.006, 0.008,
    0.00824, 0.010, 0.012, 0.016, 0.020, 0.040, 0.080, 0.180,
]
HIGHLIGHTS = [
    0.180, 0.220, 0.280, 0.360, 0.450, 0.550, 0.650, 0.750,
    0.850, 0.900, 0.950, 0.980, 0.990, 0.995, 0.999, 1.0,
]
COLORS = [
    ("red", (0.40, 0.05, 0.05)), ("green", (0.05, 0.40, 0.05)),
    ("blue", (0.05, 0.05, 0.40)), ("yellow", (0.40, 0.35, 0.05)),
    ("cyan", (0.05, 0.35, 0.40)), ("magenta", (0.40, 0.05, 0.35)),
    ("skin_warm", (0.35, 0.20, 0.12)), ("sky", (0.15, 0.25, 0.45)),
    ("dark_red", (0.02, 0.003, 0.003)), ("dark_green", (0.003, 0.02, 0.003)),
    ("dark_blue", (0.003, 0.003, 0.02)), ("orange", (0.50, 0.20, 0.05)),
    ("grey_warm", (0.20, 0.18, 0.16)), ("grey_cool", (0.16, 0.18, 0.20)),
    ("neutral_018", (0.18, 0.18, 0.18)), ("neutral_010", (0.01, 0.01, 0.01)),
]
CLIP_CELLS = [
    ("all_saturated", (1.0, 1.0, 1.0)), ("r_saturated", (1.0, 0.0, 0.0)),
    ("g_saturated", (0.0, 1.0, 0.0)), ("b_saturated", (0.0, 0.0, 1.0)),
    ("all_zero", (0.0, 0.0, 0.0)), ("raw_1", (1.0 / 65535,) * 3),
    ("raw_2", (2.0 / 65535,) * 3), ("raw_4", (4.0 / 65535,) * 3),
    ("raw_8", (8.0 / 65535,) * 3), ("raw_16", (16.0 / 65535,) * 3),
    ("raw_32", (32.0 / 65535,) * 3), ("raw_64", (64.0 / 65535,) * 3),
    ("raw_128", (128.0 / 65535,) * 3), ("raw_256", (256.0 / 65535,) * 3),
    ("raw_512", (512.0 / 65535,) * 3), ("raw_1024", (1024.0 / 65535,) * 3),
]
WEDGE = [
    0.18, 0.18 * 2.0 ** 0.05, 0.18 * 2.0 ** -0.05,
    0.18 * 2.0 ** 0.5, 0.18 * 2.0 ** -0.5,
    0.09, 0.36, 0.10, 0.1273, 0.2546, 0.12, 0.15, 0.20, 0.25, 0.30, 0.50,
]


def write_dng(path, width, height, sample, *, cfa=(0, 1, 1, 2), black=0,
              white=65535, orientation=1, model_name=b"RAW03C synthetic Bayer"):
    """Write a valid uncompressed 16-bit Bayer DNG with only the raw IFD."""
    tags = {}

    def tag(number, kind, count, value):
        tags[number] = (kind, count, value)

    def short(number, *values):
        tag(number, 3, len(values), struct.pack("<" + "H" * len(values), *values))

    def long(number, *values):
        tag(number, 4, len(values), struct.pack("<" + "I" * len(values), *values))

    long(254, 0)
    long(256, width)
    long(257, height)
    short(258, 16)
    short(259, 1)
    short(262, 32803)
    short(274, int(orientation))
    long(273, 0)
    short(277, 1)
    long(278, height)
    long(279, width * height * 2)
    short(33421, 2, 2)
    tag(33422, 1, 4, bytes(int(v) & 255 for v in cfa))
    tag(50706, 1, 4, bytes([1, 4, 0, 0]))
    tag(50707, 1, 4, bytes([1, 1, 0, 0]))
    tag(50708, 2, len(model_name), model_name)
    short(50711, 1)
    long(50714, int(black))
    long(50717, int(white))
    long(50719, 0, 0)
    long(50720, int(width), int(height))
    flat = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    tag(50721, 10, 9, b"".join(struct.pack("<ii", int(round(v * 10000)), 10000)
                               for v in flat))
    tag(50728, 5, 3, struct.pack("<IIIIII", 1, 1, 1, 1, 1, 1))
    short(50778, 21)

    extra_at = 8 + 2 + 12 * len(tags) + 4
    extra = b""
    entries = []
    for number, (kind, count, value) in sorted(tags.items()):
        if len(value) <= 4:
            field = value.ljust(4, b"\0")
        else:
            field = struct.pack("<I", extra_at + len(extra))
            extra += value + (b"\0" if len(value) % 2 else b"")
        entries.append((number, struct.pack("<HHI", number, kind, count) + field))
    pixels_at = extra_at + len(extra)
    entries = [struct.pack("<HHII", 273, 4, 1, pixels_at) if number == 273 else entry
               for number, entry in entries]
    pixels = b"".join(struct.pack("<H", int(np.clip(sample(x, y), 0, 65535)))
                      for y in range(height) for x in range(width))
    with open(path, "wb") as handle:
        handle.write(b"II*\0" + struct.pack("<IH", 8, len(tags)) + b"".join(entries)
                     + struct.pack("<I", 0) + extra + pixels)


def _block_index(x, y):
    return y // BLOCK, x // BLOCK


def _patch_grid():
    grid = [[("mid_grey", (0.18, 0.18, 0.18)) for _ in range(COLS)]
            for _ in range(ROWS)]
    for col, value in enumerate(DARK_STEPS):
        grid[0][col] = (f"dark_{col}", (value, value, value))
    for col, value in enumerate(HIGHLIGHTS):
        grid[1][col] = (f"high_{col}", (value, value, value))
    for col, (name, rgb) in enumerate(COLORS):
        grid[2][col] = (name, rgb)
    for col, (name, rgb) in enumerate(CLIP_CELLS):
        grid[3][col] = (name, rgb)
    for col, value in enumerate(DARK_STEPS):
        grid[4][col] = (f"dark_dup_{col}", (value, value, value))
    for col, (name, rgb) in enumerate(COLORS):
        grid[5][col] = (f"{name}_dup", rgb)
    for col, value in enumerate(WEDGE):
        grid[6][col] = (f"wedge_{col}", (value, value, value))
        grid[7][col] = (f"wedge_dup_{col}", (value, value, value))
    return grid


PATCH_GRID = _patch_grid()
CFA = (0, 1, 1, 2)


def _sample_patches(x, y):
    row, col = _block_index(x, y)
    _name, rgb = PATCH_GRID[row][col]
    channel = CFA[((y & 1) << 1) | (x & 1)]
    return int(round(max(0.0, min(1.0, rgb[channel])) * 65535))


def _sample_ramp(x, y):
    # 256 columns: raw 0..65535 grey ramp, rows identical.
    return int(round(x * 65535 / 255))


def write_cases(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    patches = directory / "patches.dng"
    write_dng(patches, WIDTH, HEIGHT, _sample_patches, cfa=CFA)
    ramp = directory / "ramp.dng"
    write_dng(ramp, 256, 32, _sample_ramp, cfa=CFA)
    meta = {
        "patches": {
            "file": patches.name, "width": WIDTH, "height": HEIGHT,
            "block": BLOCK, "cols": COLS, "rows": ROWS, "cfa": list(CFA),
            "blocks": [
                {"row": r, "col": c, "name": PATCH_GRID[r][c][0],
                 "rgb_linear": list(PATCH_GRID[r][c][1])}
                for r in range(ROWS) for c in range(COLS)
            ],
        },
        "ramp": {"file": ramp.name, "width": 256, "height": 32, "cfa": list(CFA)},
    }
    (directory / "cases.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return [patches, ramp]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True,
                        help="private local directory for synthetic DNGs")
    args = parser.parse_args()
    for path in write_cases(args.out):
        print(path.name)


if __name__ == "__main__":
    main()

