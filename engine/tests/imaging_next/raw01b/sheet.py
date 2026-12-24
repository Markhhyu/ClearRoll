"""Pure-memory RAW01B native ROI diff and side-by-side lossless PNG sheet tool."""

import struct
import zlib

import numpy as np

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SIDE_FIELDS = (
    "pixels",
    "native",
    "native_size",
    "upright",
    "unscaled",
    "id",
    "frame",
    "pv",
    "surface",
    "output",
)
MODES = ("pv", "preview_export")
SURFACES = ("source", "preview", "export")
PREFERRED_ROI_WIDTHS = (384, 512, 640)
ERROR_REASONS = (
    "input_not_dict",
    "input_fields",
    "invalid_pixels",
    "invalid_dtype",
    "dtype_mismatch",
    "invalid_native_origin",
    "invalid_native_size",
    "array_out_of_frame",
    "native_size_mismatch",
    "not_upright",
    "scaled_not_allowed",
    "invalid_id",
    "id_mismatch",
    "invalid_frame",
    "frame_mismatch",
    "invalid_pv",
    "invalid_surface",
    "invalid_output",
    "color_not_srgb",
    "bit_depth_mismatch",
    "invalid_mode",
    "pv_relation",
    "surface_relation",
    "source_not_full_frame",
    "source_not_rgb8",
    "invalid_roi",
    "roi_out_of_bounds",
    "shape_mismatch",
    "invalid_label",
)

PAD = 4
GUTTER = 6
GLYPH_WIDTH = 5
GLYPH_HEIGHT = 7
CHAR_ADVANCE = 6
LINE_HEIGHT = 9
MIN_COLUMN_WIDTH = 120

_FRAMECHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-"
)
_OUTPUT_FIELDS = frozenset(("color", "bit_depth"))


def _glyph(*rows):
    return tuple(int(row, 2) for row in rows)


_FONT = {
    " ": _glyph("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    "A": _glyph("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": _glyph("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": _glyph("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": _glyph("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": _glyph("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": _glyph("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": _glyph("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": _glyph("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": _glyph("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": _glyph("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": _glyph("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": _glyph("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": _glyph("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": _glyph("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": _glyph("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": _glyph("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": _glyph("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": _glyph("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": _glyph("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": _glyph("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": _glyph("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": _glyph("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": _glyph("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": _glyph("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": _glyph("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": _glyph("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": _glyph("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": _glyph("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": _glyph("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": _glyph("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": _glyph("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": _glyph("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": _glyph("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": _glyph("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": _glyph("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": _glyph("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "-": _glyph("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    ".": _glyph("00000", "00000", "00000", "00000", "00000", "00110", "00110"),
    "_": _glyph("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "=": _glyph("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    ",": _glyph("00000", "00000", "00000", "00000", "00110", "00100", "01000"),
    "%": _glyph("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "/": _glyph("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
}


def _fail(reason):
    raise ValueError(reason)


def _is_int(value):
    return type(value) is int


def _pixels_info(pixels):
    if type(pixels) is not np.ndarray:
        _fail("invalid_pixels")
    if pixels.dtype == np.dtype(np.uint8):
        bits, name = 8, "uint8"
    elif pixels.dtype == np.dtype(np.uint16):
        bits, name = 16, "uint16"
    else:
        _fail("invalid_dtype")
    if (
        pixels.ndim != 3
        or pixels.shape[2] != 3
        or pixels.shape[0] < 1
        or pixels.shape[1] < 1
    ):
        _fail("invalid_pixels")
    return bits, name


def _pair(value, reason, minimum):
    if type(value) not in (tuple, list) or len(value) != 2:
        _fail(reason)
    for item in value:
        if not _is_int(item) or item < minimum:
            _fail(reason)
    return (value[0], value[1])


def _parse_roi(roi):
    if type(roi) not in (tuple, list) or len(roi) != 4:
        _fail("invalid_roi")
    for item in roi:
        if not _is_int(item):
            _fail("invalid_roi")
    x, y, w, h = (int(item) for item in roi)
    if x < 0 or y < 0 or w < 1 or h < 1:
        _fail("invalid_roi")
    return (x, y, w, h)


def _valid_id(value):
    if type(value) is not str or len(value) != 7:
        return False
    return (
        "A" <= value[0] <= "Z"
        and "0" <= value[1] <= "9"
        and "0" <= value[2] <= "9"
        and value[3] == "-"
        and "A" <= value[4] <= "Z"
        and "0" <= value[5] <= "9"
        and "0" <= value[6] <= "9"
    )


def _valid_frame(value):
    return (
        type(value) is str
        and 1 <= len(value) <= 16
        and all(ch in _FRAMECHARS for ch in value)
    )


def _validate_side(side):
    if type(side) is not dict:
        _fail("input_not_dict")
    if set(side) != set(SIDE_FIELDS):
        _fail("input_fields")
    pixels = side["pixels"]
    bits, dtype_name = _pixels_info(pixels)
    origin = _pair(side["native"], "invalid_native_origin", 0)
    native_size = _pair(side["native_size"], "invalid_native_size", 1)
    if type(side["upright"]) is not bool or side["upright"] is not True:
        _fail("not_upright")
    if type(side["unscaled"]) is not bool or side["unscaled"] is not True:
        _fail("scaled_not_allowed")
    identifier = side["id"]
    if not _valid_id(identifier):
        _fail("invalid_id")
    frame = side["frame"]
    if not _valid_frame(frame):
        _fail("invalid_frame")
    pv = side["pv"]
    if not _is_int(pv) or pv not in (1, 2):
        _fail("invalid_pv")
    surface = side["surface"]
    if type(surface) is not str or surface not in SURFACES:
        _fail("invalid_surface")
    output = side["output"]
    if type(output) is not dict or set(output) != _OUTPUT_FIELDS:
        _fail("invalid_output")
    color = output["color"]
    if type(color) is not str:
        _fail("invalid_output")
    if color != "sRGB":
        _fail("color_not_srgb")
    depth = output["bit_depth"]
    if not _is_int(depth) or depth not in (8, 16):
        _fail("invalid_output")
    if depth != bits:
        _fail("bit_depth_mismatch")

    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    if origin[0] + width > native_size[0] or origin[1] + height > native_size[1]:
        _fail("array_out_of_frame")
    if surface == "source":
        if bits != 8:
            _fail("source_not_rgb8")
        if origin != (0, 0) or (width, height) != native_size:
            _fail("source_not_full_frame")
    return {
        "pixels": pixels,
        "bits": bits,
        "dtype": dtype_name,
        "shape": (height, width),
        "origin": origin,
        "native_size": native_size,
        "id": identifier,
        "frame": frame,
        "pv": pv,
        "surface": surface,
        "output": {"color": "sRGB", "bit_depth": depth},
    }


def _crop_from_side(side, roi):
    x, y, w, h = roi
    ox, oy = side["origin"]
    c0 = x - ox
    r0 = y - oy
    height, width = side["shape"]
    if c0 < 0 or r0 < 0 or c0 + w > width or r0 + h > height:
        _fail("roi_out_of_bounds")
    crop = side["pixels"][r0:r0 + h, c0:c0 + w, :]
    coords = {
        "native": (x, y, w, h),
        "rows": (r0, r0 + h),
        "cols": (c0, c0 + w),
    }
    return crop, coords


def crop_native(pixels, native_origin, roi):
    """Crop one native-coordinate ROI at 1:1 without scaling."""
    _pixels_info(pixels)
    origin = _pair(native_origin, "invalid_native_origin", 0)
    rect = _parse_roi(roi)
    x, y, w, h = rect
    c0 = x - origin[0]
    r0 = y - origin[1]
    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    if c0 < 0 or r0 < 0 or c0 + w > width or r0 + h > height:
        _fail("roi_out_of_bounds")
    crop = pixels[r0:r0 + h, c0:c0 + w, :].copy()
    coords = {
        "native": rect,
        "rows": (r0, r0 + h),
        "cols": (c0, c0 + w),
    }
    return crop, coords


def pixel_diff(left, right):
    """Return exact integer absolute-difference statistics for two RGB arrays."""
    left_bits, _ = _pixels_info(left)
    right_bits, _ = _pixels_info(right)
    if left.shape != right.shape:
        _fail("shape_mismatch")
    if left_bits != right_bits:
        _fail("dtype_mismatch")
    a = left.astype(np.int64, copy=False)
    b = right.astype(np.int64, copy=False)
    delta = np.abs(a - b)
    max_abs = int(delta.max())
    changed_pixels = int(np.any(delta != 0, axis=2).sum())
    total_pixels = int(left.shape[0] * left.shape[1])
    mean_abs = float(int(delta.sum(dtype=np.int64))) / float(total_pixels * 3)
    return {
        "identical": max_abs == 0,
        "changed_pixels": changed_pixels,
        "total_pixels": total_pixels,
        "max_abs": max_abs,
        "mean_abs": mean_abs,
        "dtype": "uint8" if left_bits == 8 else "uint16",
    }


def _png_chunk(kind, data):
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", crc)
    )


def _encode_png(pixels):
    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    if pixels.dtype == np.dtype(np.uint8):
        bits = 8
        flat = np.ascontiguousarray(pixels, dtype=np.uint8).reshape(
            height, width * 3
        )
        stride = 1 + width * 3
        rows = np.empty((height, stride), dtype=np.uint8)
        rows[:, 0] = 0
        rows[:, 1:] = flat
    else:
        bits = 16
        be = np.ascontiguousarray(pixels, dtype=">u2")
        flat = be.reshape(height, width * 3).view(np.uint8).reshape(
            height, width * 3 * 2
        )
        stride = 1 + width * 3 * 2
        rows = np.empty((height, stride), dtype=np.uint8)
        rows[:, 0] = 0
        rows[:, 1:] = flat
    compressed = zlib.compress(rows.tobytes(), 9)
    ihdr = struct.pack(">IIBBBBB", width, height, bits, 2, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def encode_png_rgb(pixels):
    """Encode an HWC RGB uint8/uint16 array as lossless metadata-free PNG bytes."""
    _pixels_info(pixels)
    return _encode_png(pixels)


def _wrap_text(text, max_chars):
    max_chars = max(1, int(max_chars))
    lines = []
    remaining = text.strip()
    while len(remaining) > max_chars:
        cut = remaining.rfind(" ", 0, max_chars + 1)
        if cut <= 0:
            cut = max_chars
        lines.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    lines.append(remaining)
    return tuple(lines)


def _wrap_lines(lines, max_chars):
    wrapped = []
    for line in lines:
        wrapped.extend(_wrap_text(line, max_chars))
    return tuple(wrapped)


def _header_lines(tag, side, roi):
    x, y, w, h = roi
    return (
        (
            f"{tag} ID={side['id']} F={side['frame'].upper()} "
            f"PV={side['pv']} {side['surface'].upper()}"
        ),
        f"ROI {x},{y} {w}X{h} 100%",
        f"OUT COLOR=SRGB BIT={side['output']['bit_depth']}",
    )


def _draw_text(canvas, x, y, text, color):
    cursor = x
    for raw_char in text.upper():
        glyph = _FONT.get(raw_char)
        if glyph is None:
            _fail("invalid_label")
        for gy, row in enumerate(glyph):
            for gx in range(GLYPH_WIDTH):
                if row & (1 << (GLYPH_WIDTH - 1 - gx)):
                    py = y + gy
                    px = cursor + gx
                    if 0 <= py < canvas.shape[0] and 0 <= px < canvas.shape[1]:
                        canvas[py, px, :] = color
        cursor += CHAR_ADVANCE


def _compose(left, right, crop_left, crop_right, roi, diff, mode):
    crop_h, crop_w = int(crop_left.shape[0]), int(crop_left.shape[1])
    column_width = max(crop_w, MIN_COLUMN_WIDTH)
    canvas_width = 2 * column_width + GUTTER + 2 * PAD
    max_chars = max(1, column_width // CHAR_ADVANCE)
    left_lines = _wrap_lines(_header_lines("A", left, roi), max_chars)
    right_lines = _wrap_lines(_header_lines("B", right, roi), max_chars)
    header_lines = max(len(left_lines), len(right_lines))
    header_height = PAD + header_lines * LINE_HEIGHT + PAD

    mode_text = "PV" if mode == "pv" else "PREVIEW_EXPORT"
    footer_text = (
        f"MODE={mode_text} DIFF CHANGED={diff['changed_pixels']}/"
        f"{diff['total_pixels']} MAX={diff['max_abs']}"
    )
    footer_chars = max(1, (canvas_width - 2 * PAD) // CHAR_ADVANCE)
    footer_lines = _wrap_text(footer_text, footer_chars)
    footer_height = PAD + len(footer_lines) * LINE_HEIGHT + PAD
    canvas_height = header_height + crop_h + footer_height
    canvas = np.zeros((canvas_height, canvas_width, 3), dtype=left["pixels"].dtype)

    left_x = PAD
    right_x = PAD + column_width + GUTTER
    canvas[header_height:header_height + crop_h, left_x:left_x + crop_w, :] = crop_left
    canvas[header_height:header_height + crop_h, right_x:right_x + crop_w, :] = crop_right

    text_color = int(np.iinfo(canvas.dtype).max)
    for index, line in enumerate(left_lines):
        _draw_text(canvas, left_x, PAD + index * LINE_HEIGHT, line, text_color)
    for index, line in enumerate(right_lines):
        _draw_text(canvas, right_x, PAD + index * LINE_HEIGHT, line, text_color)
    footer_y = header_height + crop_h + PAD
    for index, line in enumerate(footer_lines):
        _draw_text(canvas, PAD, footer_y + index * LINE_HEIGHT, line, text_color)

    divider_x = PAD + column_width + GUTTER // 2
    canvas[header_height:header_height + crop_h, divider_x, :] = text_color
    layout = {
        "size": (canvas_width, canvas_height),
        "left": (left_x, header_height, crop_w, crop_h),
        "right": (right_x, header_height, crop_w, crop_h),
    }
    return canvas, layout


def render_pair(left, right, roi, mode):
    """Validate declarations, crop both sides by native ROI, diff and render PNG."""
    if type(mode) is not str or mode not in MODES:
        _fail("invalid_mode")
    lhs = _validate_side(left)
    rhs = _validate_side(right)
    if lhs["native_size"] != rhs["native_size"]:
        _fail("native_size_mismatch")
    if lhs["frame"] != rhs["frame"]:
        _fail("frame_mismatch")
    if lhs["id"] != rhs["id"]:
        _fail("id_mismatch")
    if lhs["bits"] != rhs["bits"]:
        _fail("dtype_mismatch")
    if mode == "pv":
        if lhs["surface"] != rhs["surface"]:
            _fail("surface_relation")
        if {lhs["pv"], rhs["pv"]} != {1, 2}:
            _fail("pv_relation")
    else:
        if lhs["surface"] != "preview" or rhs["surface"] != "export":
            _fail("surface_relation")
        if lhs["pv"] != rhs["pv"]:
            _fail("pv_relation")

    rect = _parse_roi(roi)
    crop_left, coords_left = _crop_from_side(lhs, rect)
    crop_right, coords_right = _crop_from_side(rhs, rect)
    diff = pixel_diff(crop_left, crop_right)
    canvas, layout = _compose(lhs, rhs, crop_left, crop_right, rect, diff, mode)
    return {
        "png": _encode_png(canvas),
        "crops": {"left": coords_left, "right": coords_right},
        "layout": layout,
        "diff": diff,
    }
