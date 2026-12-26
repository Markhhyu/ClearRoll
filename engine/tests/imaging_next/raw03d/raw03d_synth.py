"""RAW-03D synthetic low-light Bayer DNG fixtures (CPU only, deterministic).

No camera data, no real image, no private path/hash.  ``lowlight_ramp.dng``
is a 3:2 grid of 16x16 grey blocks with dense raw codes 0..32 plus logarithmic
low-light steps; ``nearzero_patches.dng`` contains neutral, single-channel
R/G/B, RGB all-zero, near-zero combinations and fixed low-light colour
patches.  Both are RGGB, identity colour matrix, black 0, white 65535.
"""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

import numpy as np

BLOCK = 16
COLS = 48
ROWS = 32
WIDTH = BLOCK * COLS
HEIGHT = BLOCK * ROWS
CFA = (0, 1, 1, 2)

LOWLIGHT_CODES = [
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
    16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31,
    32, 40, 48, 56, 64, 80, 96, 128, 160, 192, 256, 384, 512, 768,
    1024, 2048,
]
SINGLE_CHANNEL_CODES = [0, 1, 2, 3, 4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256]
NEARZERO_COMBOS = [
    (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1),
    (1, 1, 0), (1, 0, 1), (0, 1, 1), (1, 1, 1),
    (2, 0, 0), (0, 2, 0), (0, 0, 2), (2, 1, 0),
    (1, 2, 0), (2, 0, 1), (0, 2, 1), (0, 1, 2),
    (2, 2, 2), (4, 2, 1), (1, 2, 4), (4, 1, 2),
    (8, 0, 0), (0, 8, 0), (0, 0, 8), (8, 8, 8),
    (16, 0, 0), (0, 16, 0), (0, 0, 16), (16, 8, 4),
    (32, 16, 8), (64, 32, 16), (128, 64, 32), (256, 128, 64),
    (1, 2, 3), (4, 8, 16), (32, 64, 128), (128, 32, 8),
    (2, 4, 8), (8, 4, 2), (3, 6, 12), (12, 6, 3),
    (0, 32, 0), (32, 0, 0), (0, 0, 32), (64, 0, 0),
    (0, 64, 0), (0, 0, 64), (256, 256, 256), (512, 512, 512),
]
FIXED_COLORS = [
    (0.18, 0.18, 0.18), (0.10, 0.10, 0.10), (0.05, 0.05, 0.05),
    (0.02, 0.02, 0.02), (0.01, 0.01, 0.01), (0.005, 0.005, 0.005),
    (0.1, 0.05, 0.02), (0.02, 0.01, 0.005), (0.05, 0.02, 0.01),
    (0.18, 0.10, 0.05), (0.10, 0.18, 0.05), (0.05, 0.10, 0.18),
    (0.4, 0.1, 0.05), (0.05, 0.3, 0.2), (0.02, 0.01, 0.005),
    (0.5, 0.25, 0.1), (0.25, 0.5, 0.2), (0.2, 0.25, 0.55),
    (0.01, 0.0, 0.0), (0.0, 0.01, 0.0), (0.0, 0.0, 0.01),
    (0.001, 0.0005, 0.0002), (0.0001, 0.00005, 0.00002),
    (0.00001, 0.000005, 0.000002),
]


def write_dng(path, width, height, sample, *, cfa=(0, 1, 1, 2), black=0,
              white=65535, orientation=1, model_name=b"RAW03D synthetic Bayer"):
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
    grid = [[("fill_neutral_0", (0.0, 0.0, 0.0)) for _ in range(COLS)]
            for _ in range(ROWS)]
    for r in range(ROWS):
        for c in range(COLS):
            if r % 4 == 0:
                code = LOWLIGHT_CODES[c]
                grid[r][c] = (f"gray_raw_{code}", (code / 65535.0,) * 3)
            elif r % 4 == 1:
                code = SINGLE_CHANNEL_CODES[c % 16]
                ch = c // 16
                rgb = [0.0, 0.0, 0.0]
                rgb[ch] = code / 65535.0
                grid[r][c] = (f"{'RGB'[ch]}_raw_{code}", tuple(rgb))
            elif r % 4 == 2:
                combo = NEARZERO_COMBOS[c]
                grid[r][c] = (f"combo_{combo[0]}_{combo[1]}_{combo[2]}",
                              tuple(v / 65535.0 for v in combo))
            else:
                idx = (c + (r // 4) * COLS) % len(FIXED_COLORS)
                rgb = FIXED_COLORS[idx]
                grid[r][c] = (f"color_{idx}", rgb)
    return grid


PATCH_GRID = _patch_grid()


def _sample_patches(x, y):
    row, col = _block_index(x, y)
    _name, rgb = PATCH_GRID[row][col]
    channel = CFA[((y & 1) << 1) | (x & 1)]
    return int(round(max(0.0, min(1.0, rgb[channel])) * 65535))


def _sample_lowlight_ramp(x, y):
    _row, col = _block_index(x, y)
    return LOWLIGHT_CODES[col]


def _sample_nearzero_patches(x, y):
    return _sample_patches(x, y)


def write_cases(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    ramp = directory / "lowlight_ramp.dng"
    write_dng(ramp, WIDTH, HEIGHT, _sample_lowlight_ramp, cfa=CFA)
    patches = directory / "nearzero_patches.dng"
    write_dng(patches, WIDTH, HEIGHT, _sample_nearzero_patches, cfa=CFA)
    meta = {
        "lowlight_ramp": {
            "file": ramp.name, "width": WIDTH, "height": HEIGHT,
            "block": BLOCK, "cols": COLS, "rows": ROWS, "cfa": list(CFA),
            "codes": LOWLIGHT_CODES,
        },
        "nearzero_patches": {
            "file": patches.name, "width": WIDTH, "height": HEIGHT,
            "block": BLOCK, "cols": COLS, "rows": ROWS, "cfa": list(CFA),
            "blocks": [
                {"row": r, "col": c, "name": PATCH_GRID[r][c][0],
                 "rgb_linear": list(PATCH_GRID[r][c][1])}
                for r in range(ROWS) for c in range(COLS)
            ],
        },
    }
    (directory / "cases.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return [ramp, patches]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True,
                        help="private local directory for synthetic DNGs")
    args = parser.parse_args()
    for path in write_cases(args.out):
        print(path.name)


if __name__ == "__main__":
    main()
