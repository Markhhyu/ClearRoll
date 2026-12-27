"""Independent offline RAW-07 seam counts. Run with DATA OUT.json.

Only complete, valid bundles produce a report. A nonzero aligned count is
retained for the caller to classify, even when the reader exits successfully.
The device, dispatch, CFA metadata and package identity are outside this check.
"""

import json
import math
import stat
import struct
import sys
from pathlib import Path

WIDTH, HEIGHT = 39, 537
PIXELS = WIDTH * HEIGHT
STRIDE = WIDTH * 3
RGB_BYTES = 3 * 4
PATTERNS = ("RGGB", "GRBG", "GBRG", "BGGR")
FRAMES = ("open", "rotate", "again")
WINDOWS = ((248, 264), (504, 520))
FLOATS = struct.Struct(f"<{3 * PIXELS}f")


class Invalid(Exception):
    """Only fixed labels and codes are safe to disclose."""


def require(condition, label, reason):
    if not condition:
        raise Invalid(f"{label} {reason}")


def inspected(path, label, directory=False):
    info = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    require(expected_type(info.st_mode), label, "wrong_type")
    require(not (getattr(info, "st_file_attributes", 0) & 0x400), label, "reparse_point")
    return info


def members(folder, names, label):
    inspected(folder, label, directory=True)
    require({item.name for item in folder.iterdir()} == names, label, "member_set")


def read(path, size, label):
    require(inspected(path, label).st_size == size, label, "length")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    require(len(raw) == size, label, "short_or_long_read")
    return raw


def expected_mosaic():
    codes = bytearray(2 * PIXELS)
    for y in range(HEIGHT):
        phase = y % 16
        for x in range(WIDTH):
            bright = (x + phase // 2) % 7 < 3
            code = 3000 + phase * 400 + (18000 if bright else 0)
            struct.pack_into("<H", codes, 2 * (y * WIDTH + x), code)
    return bytes(codes)


def unrotate(raw):
    # Sensor (x, y) lands at (536 - y, x) in the 537-wide rotated frame.
    # Move complete RGB words as bytes, preserving signed zero and every bit.
    upright = bytearray(len(raw))
    for y in range(HEIGHT):
        for x in range(WIDTH):
            src = (x * HEIGHT + HEIGHT - 1 - y) * RGB_BYTES
            dst = (y * WIDTH + x) * RGB_BYTES
            upright[dst : dst + RGB_BYTES] = raw[src : src + RGB_BYTES]
    return bytes(upright)


def seam(words, values, start, end, label):
    different = displaced = 0
    peak = 0.0
    first = None
    # The flat position is in the *current* full sensor plane, not the window
    # or the earlier reference rows. Each interval includes both endpoints.
    for i in range(start * STRIDE, (end + 1) * STRIDE):
        aligned = i - 128 * STRIDE
        wrong = i - 127 * STRIDE
        if words[i] != words[aligned]:
            different += 1
            if first is None:
                first = i
            peak = max(peak, abs(values[i] - values[aligned]))
        if words[i] != words[wrong]:
            displaced += 1
    require(displaced > 0, label, f"insensitive_{start}")
    return [different, displaced, peak, first]


def measure(raw, label):
    values = FLOATS.unpack(raw)
    require(all(map(math.isfinite, values)), label, "nonfinite")
    require(max(values) > 0.0 and min(values) < 1.0, label, "black_or_saturated")
    first_pixel = values[:3]
    varied = any(values[i : i + 3] != first_pixel for i in range(3, len(values), 3))
    require(varied, label, "uniform_rgb")
    # Comparing two raw words does not depend on native byte order. Magnitudes
    # use little-endian FP32 decoded into Python binary64 before subtraction.
    words = memoryview(raw).cast("I")
    return [seam(words, values, a, b, label) for a, b in WINDOWS]


def inspect(root):
    members(root, {arm + cfa for cfa in PATTERNS for arm in "UT"}, "bundle")
    inputs = {"mosaic.u16", *(frame + ".f32" for frame in FRAMES)}
    mosaic = expected_mosaic()
    rows = {}
    for cfa in PATTERNS:
        reference = None
        for arm in "UT":
            group = arm + cfa
            folder = root / group
            members(folder, inputs, group)
            actual = read(folder / "mosaic.u16", len(mosaic), group)
            require(actual == mosaic, group, "mosaic")
            opening = None
            for frame in FRAMES:
                label = group + "/" + frame
                raw = read(folder / (frame + ".f32"), FLOATS.size, label)
                if frame == "rotate":
                    raw = unrotate(raw)
                rows[label] = measure(raw, label)
                if frame == "open":
                    opening = raw
                    if arm == "U":
                        reference = raw
                require(raw == opening, label, "orientation_or_reopen")
                require(raw == reference, label, "instrumentation_difference")
    require(len(rows) == 24, "bundle", "frame_count")
    return {"rows": rows}


def main(args):
    if len(args) != 2:
        print("usage: strip_read_a.py DATA OUT.json", file=sys.stderr)
        return 2
    root, out = map(Path, args)
    if out.suffix.lower() != ".json" or ":" in out.name:
        print("expected a new JSON report", file=sys.stderr)
        return 2
    try:
        result = inspect(root)
    except Invalid as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, struct.error):
        print("invalid or unreadable bundle", file=sys.stderr)
        return 1
    try:
        with out.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write("\n")
    except OSError:
        print("cannot create new report", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
