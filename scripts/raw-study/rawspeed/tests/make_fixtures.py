#!/usr/bin/env python3
"""Create local synthetic RAW fixtures for the RawSpeed probe tests.

The two baseline DNGs use the same generator and dimensions as
scripts/vulkan-study/reopen_smoke.py (1200x192, write_dng_without_preview).
All other fixtures are constructed locally in the requested output directory.
No camera files, private samples or other trees are read.
"""

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "engine" / "tests"))
import host_smoke  # noqa: E402

SIZE = (1200, 192)


def _is_link(path):
    path = Path(path)
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def prepare_fresh_output_dir(base):
    """Accept only a fresh/empty real directory; never delete or overwrite old data."""
    base = Path(base)
    check = base
    while True:
        if check.exists() or check.is_symlink() or _is_link(check):
            if _is_link(check):
                raise ValueError(f"output path contains a link/junction: {check}")
        parent = check.parent
        if parent == check:
            break
        check = parent
    if base.exists():
        if not base.is_dir():
            raise FileExistsError(f"output path is not a directory: {base}")
        if any(base.iterdir()):
            raise FileExistsError(
                f"output directory is not empty; refusing to modify old data: {base}")
    else:
        base.mkdir(parents=True, exist_ok=False)
    if any(base.iterdir()):
        raise FileExistsError(f"output directory is not empty: {base}")
    return base


def _absent(base, name):
    path = base / name
    if path.exists() or path.is_symlink() or _is_link(path):
        raise FileExistsError(f"refusing to overwrite existing output: {path}")
    return path


def _pack_rationals(values):
    data = b""
    for value in values:
        if isinstance(value, tuple):
            num, den = value
        else:
            num, den = value, 1
        data += struct.pack("<II", int(num), int(den))
    return data


def write_dng(path, w=128, h=96, sample=None, *, orientation=1,
              cfa=(0, 1, 1, 2), black=None, white=65535,
              as_shot_neutral=None, color_matrix1=None, color_matrix2=None,
              illuminant1=21, illuminant2=21, active_area=None,
              default_crop_origin=(0, 0), default_crop_size=None,
              black_repeat=None, black_values=None, compression=1,
              make=None, model=None, unique_model="SpektraLab test Bayer",
              extra_tags=None, strip_offset_override=None,
              strip_byte_count_override=None):
    """Small synthetic Bayer DNG writer in the same TIFF layout as host_smoke."""
    if sample is None:
        sample = lambda x, y: 8000 + 32 * x + 16 * y
    if default_crop_size is None:
        default_crop_size = (w, h)
    if black_values is None:
        if black is not None:
            black_values = [black]
        else:
            black_values = [0]
    if black_repeat is None:
        black_repeat = (1, 1) if len(black_values) == 1 else (2, 2)
    if as_shot_neutral is None:
        as_shot_neutral = [(1, 1), (1, 1), (1, 1)]
    if color_matrix1 is None:
        color_matrix1 = [1, 0, 0, 0, 1, 0, 0, 0, 1]

    tags = {}

    def tag(number, kind, count, value):
        tags[number] = (kind, count, value)

    def short(number, *values):
        tag(number, 3, len(values), struct.pack("<" + "H" * len(values), *values))

    def long(number, *values):
        tag(number, 4, len(values), struct.pack("<" + "I" * len(values), *values))

    long(254, 0)
    long(256, w)
    long(257, h)
    short(258, 16)
    short(259, compression)
    short(262, 32803)
    short(274, orientation)
    long(273, 0)
    short(277, 1)
    long(278, h)
    long(279, w * h * 2)
    short(33421, 2, 2)
    tag(33422, 1, 4, bytes(cfa))
    tag(50706, 1, 4, bytes([1, 4, 0, 0]))
    tag(50707, 1, 4, bytes([1, 1, 0, 0]))
    if make is not None:
        data = make.encode() + b"\0"
        tag(271, 2, len(data), data)
    if model is not None:
        data = model.encode() + b"\0"
        tag(272, 2, len(data), data)
    data = unique_model.encode() + b"\0"
    tag(50708, 2, len(data), data)
    short(50711, 1)
    if len(black_values) > 1 or black_repeat != (1, 1):
        short(50713, *black_repeat)
    long(50714, *[int(v) for v in black_values])
    long(50717, int(white))
    long(50719, int(default_crop_origin[0]), int(default_crop_origin[1]))
    long(50720, int(default_crop_size[0]), int(default_crop_size[1]))
    tag(50721, 10, 9,
        b"".join(struct.pack("<ii", int(round(v * 1000)), 1000)
                 for v in color_matrix1))
    if color_matrix2 is not None:
        tag(50722, 10, 9,
            b"".join(struct.pack("<ii", int(round(v * 1000)), 1000)
                     for v in color_matrix2))
        short(50779, illuminant2)
    tag(50728, 5, 3, _pack_rationals(as_shot_neutral))
    short(50778, illuminant1)
    if active_area is not None:
        long(50829, *[int(v) for v in active_area])
    if extra_tags:
        tags.update(extra_tags)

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
    if strip_offset_override is not None:
        pixels_at = strip_offset_override
    if strip_byte_count_override is not None:
        entries = [
            struct.pack("<HHII", 279, 4, 1, strip_byte_count_override)
            if number == 279 else entry
            for number, entry in entries
        ]
    entries = [
        struct.pack("<HHII", 273, 4, 1, pixels_at)
        if number == 273 else entry
        for number, entry in entries
    ]
    if compression == 1:
        pixels = b"".join(
            struct.pack("<H", max(0, min(65535, int(sample(x, y)))))
            for y in range(h) for x in range(w))
    else:
        pixels = bytes((i * 37 + 11) & 0xFF for i in range(min(w * h, 4096)))
    with open(path, "xb") as f:
        f.write(b"II*\0" + struct.pack("<IH", 8, len(tags)) +
                b"".join(entries) + struct.pack("<I", 0) + extra)
        f.write(pixels)


def write_arw6_like(path, w=64, h=48):
    """Synthetic non-DNG TIFF carrying the Sony ARW6 compression marker."""
    tags = {}

    def tag(number, kind, count, value):
        tags[number] = (kind, count, value)

    def short(number, *values):
        tag(number, 3, len(values), struct.pack("<" + "H" * len(values), *values))

    def long(number, *values):
        tag(number, 4, len(values), struct.pack("<" + "I" * len(values), *values))

    make = b"SONY\0"
    model = b"ILCE-7M5\0"
    tag(271, 2, len(make), make)
    tag(272, 2, len(model), model)
    long(256, w)
    long(257, h)
    short(258, 14)
    short(259, 32766)
    short(262, 32803)
    short(274, 1)
    long(273, 0)
    short(277, 1)
    long(278, h)
    long(279, w * h * 2)
    short(33421, 2, 2)
    tag(33422, 1, 4, bytes([0, 1, 1, 2]))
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
    entries = [
        struct.pack("<HHII", 273, 4, 1, pixels_at)
        if number == 273 else entry
        for number, entry in entries
    ]
    with open(path, "xb") as f:
        f.write(b"II*\0" + struct.pack("<IH", 8, len(tags)) +
                b"".join(entries) + struct.pack("<I", 0) + extra)
        f.write(bytes((i * 13 + 7) & 0xFF for i in range(w * h * 2)))


def write_non_dng_bayer(path, w=64, h=48):
    """Synthetic non-DNG uncompressed Bayer TIFF accepted by LibRaw."""
    tags = {}

    def tag(number, kind, count, value):
        tags[number] = (kind, count, value)

    def short(number, *values):
        tag(number, 3, len(values), struct.pack("<" + "H" * len(values), *values))

    def long(number, *values):
        tag(number, 4, len(values), struct.pack("<" + "I" * len(values), *values))

    make = b"SpektraLab\0"
    model = b"test Bayer\0"
    tag(271, 2, len(make), make)
    tag(272, 2, len(model), model)
    long(254, 0)
    long(256, w)
    long(257, h)
    short(258, 16)
    short(259, 1)
    short(262, 32803)
    short(274, 1)
    long(273, 0)
    short(277, 1)
    long(278, h)
    long(279, w * h * 2)
    short(33421, 2, 2)
    tag(33422, 1, 4, bytes([0, 1, 1, 2]))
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
    entries = [
        struct.pack("<HHII", 273, 4, 1, pixels_at)
        if number == 273 else entry
        for number, entry in entries
    ]
    pixels = b"".join(
        struct.pack("<H", 1000 + x + y)
        for y in range(h) for x in range(w))
    with open(path, "xb") as f:
        f.write(b"II*\0" + struct.pack("<IH", 8, len(tags)) +
                b"".join(entries) + struct.pack("<I", 0) + extra)
        f.write(pixels)


def write_non_dng_32767(path, w=64, h=48):
    """Non-DNG Sony-like TIFF with Compression=32767 (RawSpeed-capable path)."""
    tags = {}

    def tag(number, kind, count, value):
        tags[number] = (kind, count, value)

    def short(number, *values):
        tag(number, 3, len(values), struct.pack("<" + "H" * len(values), *values))

    def long(number, *values):
        tag(number, 4, len(values), struct.pack("<" + "I" * len(values), *values))

    make = b"SONY\0"
    model = b"ILCE-7M5\0"
    tag(271, 2, len(make), make)
    tag(272, 2, len(model), model)
    long(254, 0)
    long(256, w)
    long(257, h)
    short(258, 14)
    short(259, 32767)
    short(262, 32803)
    short(274, 1)
    long(273, 0)
    short(277, 1)
    long(278, h)
    long(279, w * h * 2)
    short(33421, 2, 2)
    tag(33422, 1, 4, bytes([0, 1, 1, 2]))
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
    entries = [
        struct.pack("<HHII", 273, 4, 1, pixels_at)
        if number == 273 else entry
        for number, entry in entries
    ]
    with open(path, "xb") as f:
        f.write(b"II*\0" + struct.pack("<IH", 8, len(tags)) +
                b"".join(entries) + struct.pack("<I", 0) + extra)
        f.write(bytes((i * 29 + 5) & 0xFF for i in range(w * h * 2)))


def make_all(base):
    base = Path(base)
    prepare_fresh_output_dir(base)
    made = {}

    # Exact reopen_smoke.py DNG pair (same generator, size and gradients).
    a = _absent(base, "a.dng")
    b = _absent(base, "b.dng")
    host_smoke.write_dng_without_preview(a, *SIZE)
    host_smoke.write_dng_without_preview(
        b, *SIZE, sample=lambda x, y: 45000 - 28 * x - 12 * y)
    made["base_a"] = a
    made["base_b"] = b
    # Same pixels/layout as a.dng; only the ColorMatrix1 tag differs.
    matrix = _absent(base, "matrix.dng")
    write_dng(matrix, *SIZE, color_matrix1=[1, 0, 0, 0, 1, 0, 0, 0, 0.9])
    made["matrix"] = matrix

    # Orientation 6 via the same tracked generator.
    o = _absent(base, "orientation6.dng")
    host_smoke.write_dng_without_preview(
        o, 128, 96, sample=lambda x, y: 9000 + 20 * x + 9 * y, orientation=6)
    made["orientation6"] = o

    # Black/white/WB/CFA/orientation metadata preservation variant.
    meta = base / "meta.dng"
    write_dng(
        meta, 128, 96, sample=lambda x, y: 7000 + 17 * x + 11 * y,
        orientation=6, cfa=(2, 1, 1, 0), black=512, white=4000,
        as_shot_neutral=[(1, 2), (1, 1), (1, 4)])
    made["meta"] = meta

    # DefaultCropOrigin (odd) relative to an ActiveArea crop.
    crop = base / "crop.dng"
    write_dng(
        crop, 128, 96, sample=lambda x, y: 6000 + 23 * x + 7 * y,
        active_area=(2, 2, 94, 126),
        default_crop_origin=(3, 5), default_crop_size=(100, 72))
    made["crop"] = crop

    # 2x2 BlackLevel pattern at an even crop origin.
    blk = base / "black2x2.dng"
    write_dng(
        blk, 128, 96, sample=lambda x, y: 5000 + 19 * x + 5 * y,
        black=0, black_values=[100, 200, 300, 400],
        black_repeat=(2, 2), white=4095,
        as_shot_neutral=[(1, 3), (1, 1), (1, 2)])
    made["black2x2"] = blk
    # Odd effective crop origin with a non-uniform 2x2 black pattern: RawSpeed
    # leaves the black slots unshifted while the CFA moves, so the adapter
    # must not adopt it.
    blk_odd = base / "black2x2_odd.dng"
    write_dng(
        blk_odd, 128, 96, sample=lambda x, y: 5200 + 18 * x + 6 * y,
        active_area=(2, 2, 96, 128),
        default_crop_origin=(1, 3), default_crop_size=(100, 72),
        black_values=[100, 200, 300, 400], black_repeat=(2, 2), white=4095,
        as_shot_neutral=[(1, 3), (1, 1), (1, 2)])
    made["black2x2_odd"] = blk_odd

    # Dual-illuminant calibration: RawSpeed can decode but the adapter must
    # explicitly keep LibRaw because the second calibration is unconfirmed.
    dual = base / "dual.dng"
    write_dng(
        dual, 128, 96, sample=lambda x, y: 8500 + 15 * x + 13 * y,
        color_matrix1=[1, 0, 0, 0, 1, 0, 0, 0, 1],
        color_matrix2=[1.1, 0, 0, 0, 1, 0, 0, 0, 0.9],
        illuminant1=21, illuminant2=21)
    made["dual"] = dual

    # Unsupported DNG feature / compression (lossy JPEG, not built here).
    unsup = base / "unsupported_lossy.dng"
    write_dng(
        unsup, 64, 48, compression=7,
        sample=lambda x, y: 1000 + x + y)
    made["unsupported_lossy"] = unsup
    unsup_cfa = base / "unsupported_cfa.dng"
    write_dng(
        unsup_cfa, 64, 48, cfa=(0, 0, 1, 2),
        sample=lambda x, y: 1200 + 2 * x + y)
    made["unsupported_cfa"] = unsup_cfa

    # Wrong images: PNG and ordinary 16-bit RGB TIFF.
    png = _absent(base, "wrong.png")
    host_smoke.write_png(png, 64, 48)
    made["wrong_png"] = png
    rgb = _absent(base, "wrong_rgb.tiff")
    host_smoke.write_tiff16(rgb, 64, 48)
    made["wrong_rgb_tiff"] = rgb

    # Corrupt: full header/IFD, but strip offset points past EOF.
    corrupt = base / "corrupt.dng"
    write_dng(
        corrupt, 64, 48, strip_offset_override=10_000_000,
        sample=lambda x, y: 2000 + 3 * x + 2 * y)
    made["corrupt"] = corrupt

    # ARW6 protection fixture (no DNGVersion; Sony + compression 32766).
    arw6 = base / "arw6_like.tiff"
    write_arw6_like(arw6)
    made["arw6_like"] = arw6
    non_dng = _absent(base, "non_dng.tiff")
    write_non_dng_bayer(non_dng)
    made["non_dng"] = non_dng
    non_dng_32767 = _absent(base, "non_dng_32767.tiff")
    write_non_dng_32767(non_dng_32767)
    made["non_dng_32767"] = non_dng_32767
    empty = _absent(base, "empty.bin")
    with open(empty, "xb"):
        pass
    made["empty"] = empty
    return made


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    try:
        made = make_all(args.out)
    except (FileExistsError, ValueError, OSError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    for name, path in sorted(made.items()):
        print(f"{name} {path.stat().st_size}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
