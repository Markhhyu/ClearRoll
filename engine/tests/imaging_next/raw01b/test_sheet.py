"""Synthetic in-memory self-tests for RAW01B native ROI/PNG tooling."""

import copy
import hashlib
import struct
import unittest
import zlib
from unittest.mock import patch

import numpy as np
import sheet


def make_pattern(height, width, dtype=np.uint8, seed=0):
    yy, xx = np.mgrid[0:height, 0:width]
    if dtype == np.uint8:
        arr = np.empty((height, width, 3), dtype=np.uint8)
        arr[..., 0] = (xx * 7 + yy * 3 + seed * 11 + 1) % 256
        arr[..., 1] = (xx * 5 + yy * 13 + seed * 17 + 2) % 256
        arr[..., 2] = (xx * 11 + yy * 7 + seed * 19 + 3) % 256
        return arr
    if dtype == np.uint16:
        arr = np.empty((height, width, 3), dtype=np.uint16)
        arr[..., 0] = (xx * 4099 + yy * 7919 + seed * 1237 + 0x1234) % 65536
        arr[..., 1] = (xx * 104729 + yy * 4099 + seed * 7919 + 0x2345) % 65536
        arr[..., 2] = (xx * 7919 + yy * 104729 + seed * 4099 + 0x3456) % 65536
        return arr
    raise AssertionError("unsupported test dtype")


def make_side(
    pixels,
    *,
    native=(0, 0),
    native_size=None,
    pv=1,
    surface="preview",
    id="S01-R01",
    frame="F01",
    color="sRGB",
    bit_depth=None,
    upright=True,
    unscaled=True,
):
    height, width = int(pixels.shape[0]), int(pixels.shape[1])
    if native_size is None:
        native_size = (width, height)
    if bit_depth is None:
        bit_depth = 8 if pixels.dtype == np.uint8 else 16
    return {
        "pixels": pixels,
        "native": native,
        "native_size": native_size,
        "upright": upright,
        "unscaled": unscaled,
        "id": id,
        "frame": frame,
        "pv": pv,
        "surface": surface,
        "output": {"color": color, "bit_depth": bit_depth},
    }


def parse_png(data):
    assert isinstance(data, bytes)
    assert data[:8] == sheet.PNG_SIGNATURE
    pos = 8
    chunks = []
    while pos < len(data):
        assert pos + 12 <= len(data)
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        pos += 4
        kind = data[pos:pos + 4]
        pos += 4
        body = data[pos:pos + length]
        pos += length
        crc = struct.unpack(">I", data[pos:pos + 4])[0]
        pos += 4
        assert (zlib.crc32(kind + body) & 0xFFFFFFFF) == crc
        chunks.append((kind, body))
    names = [kind for kind, _ in chunks]
    assert names[0] == b"IHDR" and names[-1] == b"IEND"
    assert chunks[-1][1] == b""
    width, height, bits, color_type, comp, flt, interlace = struct.unpack(
        ">IIBBBBB", chunks[0][1]
    )
    assert color_type == 2 and comp == 0 and flt == 0 and interlace == 0
    idat = b"".join(body for kind, body in chunks if kind == b"IDAT")
    raw = zlib.decompress(idat)
    bytes_per_channel = bits // 8
    stride = 1 + width * 3 * bytes_per_channel
    assert len(raw) == height * stride
    dtype = np.uint8 if bits == 8 else np.uint16
    pixels = np.empty((height, width, 3), dtype=dtype)
    for y in range(height):
        row = raw[y * stride:(y + 1) * stride]
        assert row[0] == 0
        if bits == 8:
            pixels[y] = np.frombuffer(row[1:], dtype=np.uint8).reshape(width, 3)
        else:
            pixels[y] = (
                np.frombuffer(row[1:], dtype=">u2").astype(np.uint16)
                .reshape(width, 3)
            )
    return {
        "names": names,
        "chunks": chunks,
        "width": width,
        "height": height,
        "bits": bits,
        "pixels": pixels,
        "raw": raw,
        "stride": stride,
    }


def canvas_digest(pixels):
    if pixels.dtype == np.uint8:
        raw = pixels.tobytes(order="C")
    else:
        raw = pixels.astype(">u2").tobytes(order="C")
    return hashlib.sha256(raw).hexdigest()


class SheetTests(unittest.TestCase):
    def assert_reason(self, reason, func, *args, **kwargs):
        with self.assertRaises(ValueError) as ctx:
            func(*args, **kwargs)
        self.assertEqual(str(ctx.exception), reason)

    def assert_panel(self, parsed, layout_rect, expected):
        x, y, w, h = layout_rect
        self.assertEqual(w, expected.shape[1])
        self.assertEqual(h, expected.shape[0])
        self.assertTrue(
            np.array_equal(parsed["pixels"][y:y + h, x:x + w, :], expected)
        )

    def test_encode_png_uint8_uint16_big_endian_and_chunks(self):
        arr8 = np.array(
            [[[0, 1, 2], [253, 254, 255]]], dtype=np.uint8
        )
        png8 = sheet.encode_png_rgb(arr8)
        parsed8 = parse_png(png8)
        self.assertEqual(parsed8["names"], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(parsed8["bits"], 8)
        self.assertEqual((parsed8["width"], parsed8["height"]), (2, 1))
        self.assertTrue(np.array_equal(parsed8["pixels"], arr8))

        arr16 = np.array(
            [[[0x1234, 0xABCD, 0x00FF], [0x8000, 0x0001, 0xFFFF]]],
            dtype=np.uint16,
        )
        png16 = sheet.encode_png_rgb(arr16)
        parsed16 = parse_png(png16)
        self.assertEqual(parsed16["names"], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(parsed16["bits"], 16)
        self.assertTrue(np.array_equal(parsed16["pixels"], arr16))
        expected_bytes = struct.pack(
            ">HHHHHH",
            0x1234, 0xABCD, 0x00FF, 0x8000, 0x0001, 0xFFFF,
        )
        self.assertEqual(parsed16["raw"][1:13], expected_bytes)

        self.assert_reason("invalid_pixels", sheet.encode_png_rgb, "path.png")
        self.assert_reason("invalid_pixels", sheet.encode_png_rgb, [[[1, 2, 3]]])
        self.assert_reason(
            "invalid_dtype", sheet.encode_png_rgb,
            np.zeros((2, 2, 3), dtype=np.float32),
        )
        self.assert_reason(
            "invalid_pixels", sheet.encode_png_rgb,
            np.zeros((2, 2), dtype=np.uint8),
        )
        self.assert_reason(
            "invalid_pixels", sheet.encode_png_rgb,
            np.zeros((2, 2, 4), dtype=np.uint8),
        )

    def test_render_pv_mode_all_surfaces_and_single_pixel_diff(self):
        height, width = 20, 40
        y0, x0, channel = 7, 13, 1
        for surface in ("source", "preview", "export"):
            with self.subTest(surface=surface):
                left_arr = make_pattern(height, width, np.uint8, seed=3)
                right_arr = left_arr.copy()
                old = int(right_arr[y0, x0, channel])
                right_arr[y0, x0, channel] = np.uint8((old + 9) % 256)
                expected_abs = abs(
                    int(right_arr[y0, x0, channel]) - int(left_arr[y0, x0, channel])
                )
                left = make_side(left_arr, pv=1, surface=surface)
                right = make_side(right_arr, pv=2, surface=surface)
                roi = (4, 3, width - 6, height - 5)
                result = sheet.render_pair(left, right, roi, "pv")
                self.assertEqual(
                    set(result), {"png", "crops", "layout", "diff"}
                )
                self.assertEqual(
                    result["crops"]["left"],
                    {"native": roi, "rows": (3, 18), "cols": (4, 38)},
                )
                self.assertEqual(
                    result["crops"]["right"],
                    {"native": roi, "rows": (3, 18), "cols": (4, 38)},
                )
                parsed = parse_png(result["png"])
                self.assertEqual(
                    parsed["names"], [b"IHDR", b"IDAT", b"IEND"]
                )
                self.assertEqual(
                    (parsed["width"], parsed["height"]),
                    result["layout"]["size"],
                )
                left_rect = result["layout"]["left"]
                right_rect = result["layout"]["right"]
                self.assertGreater(right_rect[0], left_rect[0] + left_rect[2])
                self.assertEqual(left_rect[1], right_rect[1])
                expected_crop = left_arr[3:18, 4:38, :]
                self.assert_panel(parsed, left_rect, expected_crop)
                expected_right = right_arr[3:18, 4:38, :]
                self.assert_panel(parsed, right_rect, expected_right)
                diff = result["diff"]
                self.assertEqual(diff["changed_pixels"], 1)
                self.assertEqual(diff["total_pixels"], 34 * 15)
                self.assertEqual(diff["max_abs"], expected_abs)
                self.assertAlmostEqual(
                    diff["mean_abs"], expected_abs / (34 * 15 * 3)
                )
                self.assertFalse(diff["identical"])
                self.assertEqual(diff["dtype"], "uint8")
                header = parsed["pixels"][:left_rect[1], :, :]
                footer = parsed["pixels"][left_rect[1] + left_rect[3]:, :, :]
                self.assertTrue(np.any(header != 0))
                self.assertTrue(np.any(footer != 0))
                lines = sheet._header_lines("A", left, roi)
                self.assertEqual(
                    lines[0], f"A ID=S01-R01 F=F01 PV=1 {surface.upper()}"
                )
                self.assertIn("OUT COLOR=SRGB BIT=8", lines)
                self.assertIn("ROI 4,3 34X15 100%", lines)
                self.assertIn("S01-R01", lines[0])
                self.assertIn("F01", lines[0])
                self.assertIn(surface.upper(), lines[0])

    def test_preview_export_same_pv_and_different_origins_boundary(self):
        full = make_pattern(12, 20, np.uint8, seed=5)
        left = make_side(
            full, native=(0, 0), native_size=(20, 12),
            pv=2, surface="preview",
        )
        right = make_side(
            full[1:12, 1:20], native=(1, 1), native_size=(20, 12),
            pv=2, surface="export",
        )
        roi = (8, 4, 12, 8)
        result = sheet.render_pair(left, right, roi, "preview_export")
        self.assertEqual(
            result["crops"]["left"],
            {"native": roi, "rows": (4, 12), "cols": (8, 20)},
        )
        self.assertEqual(
            result["crops"]["right"],
            {"native": roi, "rows": (3, 11), "cols": (7, 19)},
        )
        expected = full[4:12, 8:20, :]
        parsed = parse_png(result["png"])
        self.assert_panel(parsed, result["layout"]["left"], expected)
        self.assert_panel(parsed, result["layout"]["right"], expected)
        self.assertTrue(result["diff"]["identical"])
        self.assertEqual(result["diff"]["changed_pixels"], 0)
        self.assertEqual(result["diff"]["max_abs"], 0)
        self.assertEqual(result["diff"]["mean_abs"], 0.0)

    def test_asymmetric_one_pixel_and_one_pixel_offset(self):
        full = make_pattern(8, 12, np.uint8, seed=7)
        left = make_side(full, native=(0, 0), native_size=(12, 8),
                         pv=1, surface="preview")
        right = make_side(full[:, 1:], native=(1, 0), native_size=(12, 8),
                          pv=2, surface="preview")
        result = sheet.render_pair(left, right, (1, 2, 7, 4), "pv")
        expected = full[2:6, 1:8, :]
        parsed = parse_png(result["png"])
        self.assert_panel(parsed, result["layout"]["left"], expected)
        self.assert_panel(parsed, result["layout"]["right"], expected)
        self.assertEqual(result["crops"]["left"]["cols"], (1, 8))
        self.assertEqual(result["crops"]["right"]["cols"], (0, 7))
        self.assert_reason(
            "roi_out_of_bounds", sheet.render_pair, left, right,
            (0, 2, 7, 4), "pv",
        )

        base = make_pattern(6, 10, np.uint8, seed=9)
        shifted = np.roll(base, 1, axis=1)
        left = make_side(base, pv=1, surface="preview")
        right = make_side(shifted, pv=2, surface="preview")
        result = sheet.render_pair(left, right, (0, 0, 10, 6), "pv")
        parsed = parse_png(result["png"])
        self.assert_panel(parsed, result["layout"]["left"], base)
        self.assert_panel(parsed, result["layout"]["right"], shifted)
        self.assertGreater(result["diff"]["changed_pixels"], 0)
        self.assertGreater(result["diff"]["max_abs"], 0)

    def test_roi_and_native_bounds_and_1x1_pixels(self):
        height, width = 12, 16
        base = make_pattern(height, width, np.uint8, seed=2)
        left = make_side(base, pv=1, surface="preview")
        right = make_side(base.copy(), pv=2, surface="preview")
        for roi in (
            (0, 0, width, height),
            (width - 4, height - 4, 4, 4),
            (width - 1, height - 1, 1, 1),
            (0, 0, 1, 1),
        ):
            with self.subTest(roi=roi):
                result = sheet.render_pair(left, right, roi, "pv")
                parsed = parse_png(result["png"])
                crop = base[roi[1]:roi[1] + roi[3], roi[0]:roi[0] + roi[2]]
                self.assert_panel(parsed, result["layout"]["left"], crop)
                self.assert_panel(parsed, result["layout"]["right"], crop)
        for roi in (
            (width, 0, 1, 1), (0, height, 1, 1),
            (width - 1, 0, 2, 1), (0, height - 1, 1, 2),
        ):
            self.assert_reason(
                "roi_out_of_bounds", sheet.render_pair, left, right, roi, "pv"
            )
        for roi in (
            (-1, 0, 1, 1), (0, 0, 0, 1), (0, 0, 1, 0),
            (True, 0, 1, 1), (0, 0, 1), (0, 0, "1", 1), "roi",
        ):
            self.assert_reason(
                "invalid_roi", sheet.render_pair, left, right, roi, "pv"
            )

        bad = make_side(base, native=(1, 0), native_size=(width, height),
                        pv=1, surface="preview")
        self.assert_reason(
            "array_out_of_frame", sheet.render_pair, bad, right,
            (0, 0, 1, 1), "pv",
        )
        bad = make_side(base, native=(-1, 0), pv=1, surface="preview")
        self.assert_reason(
            "invalid_native_origin", sheet.render_pair, bad, right,
            (0, 0, 1, 1), "pv",
        )
        bad = make_side(base, native=(True, 0), pv=1, surface="preview")
        self.assert_reason(
            "invalid_native_origin", sheet.render_pair, bad, right,
            (0, 0, 1, 1), "pv",
        )
        bad = make_side(base, native_size=(0, height), pv=1, surface="preview")
        self.assert_reason(
            "invalid_native_size", sheet.render_pair, bad, right,
            (0, 0, 1, 1), "pv",
        )
        right_big = make_side(base, native=(0, 0), native_size=(width + 1, height),
                              pv=2, surface="preview")
        self.assert_reason(
            "native_size_mismatch", sheet.render_pair, left, right_big,
            (0, 0, 1, 1), "pv",
        )

        tiny_l = np.array([[[12, 34, 56]]], dtype=np.uint8)
        tiny_r = np.array([[[78, 90, 123]]], dtype=np.uint8)
        left = make_side(tiny_l, pv=1, surface="preview")
        right = make_side(tiny_r, pv=2, surface="preview")
        result = sheet.render_pair(left, right, (0, 0, 1, 1), "pv")
        parsed = parse_png(result["png"])
        self.assert_panel(parsed, result["layout"]["left"], tiny_l)
        self.assert_panel(parsed, result["layout"]["right"], tiny_r)
        self.assertTrue(np.any(parsed["pixels"][:result["layout"]["left"][1]] != 0))
        self.assertTrue(
            np.any(parsed["pixels"][result["layout"]["left"][1] + 1:] != 0)
        )

    def test_orientation_scale_and_source_mismatch_rejected(self):
        base = make_pattern(8, 12, np.uint8, seed=1)
        left = make_side(base, pv=1, surface="preview")
        right = make_side(base.copy(), pv=2, surface="preview")
        roi = (0, 0, 12, 8)
        for value in (False, 1, 0, "yes", None):
            bad = copy.deepcopy(left)
            bad["upright"] = value
            self.assert_reason("not_upright", sheet.render_pair, bad, right,
                               roi, "pv")
        bad = copy.deepcopy(left)
        del bad["upright"]
        self.assert_reason("input_fields", sheet.render_pair, bad, right,
                           roi, "pv")
        for value in (False, 1, 0, "yes", None):
            bad = copy.deepcopy(left)
            bad["unscaled"] = value
            self.assert_reason("scaled_not_allowed", sheet.render_pair, bad,
                               right, roi, "pv")
        bad = copy.deepcopy(left)
        del bad["unscaled"]
        self.assert_reason("input_fields", sheet.render_pair, bad, right,
                           roi, "pv")

        full = make_pattern(8, 12, np.uint8, seed=2)
        half = full[::2, ::2]
        self.assertEqual(half.shape[:2], (4, 6))
        half_l = make_side(half, native=(0, 0), native_size=(12, 8),
                           pv=1, surface="source")
        full_r = make_side(full, native=(0, 0), native_size=(12, 8),
                           pv=2, surface="source")
        self.assert_reason(
            "source_not_full_frame", sheet.render_pair, half_l, full_r, roi, "pv"
        )
        shifted_l = make_side(full[:, 1:], native=(1, 0), native_size=(12, 8),
                              pv=1, surface="source")
        self.assert_reason(
            "source_not_full_frame", sheet.render_pair, shifted_l, full_r,
            (1, 0, 11, 8), "pv",
        )
        u16 = make_pattern(8, 12, np.uint16, seed=3)
        left16 = make_side(u16, pv=1, surface="source")
        right16 = make_side(u16.copy(), pv=2, surface="source")
        self.assert_reason(
            "source_not_rgb8", sheet.render_pair, left16, right16,
            (0, 0, 12, 8), "pv",
        )

    def test_color_and_bit_depth_rejections(self):
        base = make_pattern(6, 8, np.uint8, seed=4)
        left = make_side(base, pv=1, surface="preview")
        right = make_side(base.copy(), pv=2, surface="preview")
        roi = (0, 0, 8, 6)
        for color in ("srgb", "sRGB ", "Display P3", ""):
            bad = copy.deepcopy(left)
            bad["output"]["color"] = color
            self.assert_reason("color_not_srgb", sheet.render_pair, bad, right,
                               roi, "pv")
        for color in (None, 1, ["sRGB"]):
            bad = copy.deepcopy(left)
            bad["output"]["color"] = color
            self.assert_reason("invalid_output", sheet.render_pair, bad, right,
                               roi, "pv")
        bad = copy.deepcopy(left)
        del bad["output"]["color"]
        self.assert_reason("invalid_output", sheet.render_pair, bad, right,
                           roi, "pv")
        bad = copy.deepcopy(left)
        bad["output"]["extra"] = "x"
        self.assert_reason("invalid_output", sheet.render_pair, bad, right,
                           roi, "pv")
        bad = copy.deepcopy(left)
        bad["output"] = "sRGB"
        self.assert_reason("invalid_output", sheet.render_pair, bad, right,
                           roi, "pv")
        bad = copy.deepcopy(left)
        bad["output"]["bit_depth"] = 16
        self.assert_reason("bit_depth_mismatch", sheet.render_pair, bad, right,
                           roi, "pv")
        for depth in (True, 12, "8", None):
            bad = copy.deepcopy(left)
            bad["output"]["bit_depth"] = depth
            self.assert_reason("invalid_output", sheet.render_pair, bad, right,
                               roi, "pv")
        u16 = make_pattern(6, 8, np.uint16, seed=5)
        left16 = make_side(u16, pv=1, surface="preview")
        bad16 = copy.deepcopy(left16)
        bad16["output"]["bit_depth"] = 8
        right16 = make_side(u16.copy(), pv=2, surface="preview")
        self.assert_reason("bit_depth_mismatch", sheet.render_pair, bad16,
                           right16, roi, "pv")
        self.assert_reason("dtype_mismatch", sheet.render_pair, left, right16,
                           roi, "pv")

    def test_identity_frame_pv_surface_mode_relations(self):
        base = make_pattern(6, 8, np.uint8, seed=6)
        left = make_side(base, pv=1, surface="preview")
        right = make_side(base.copy(), pv=2, surface="preview")
        roi = (0, 0, 8, 6)
        bad = copy.deepcopy(right)
        bad["id"] = "S01-R02"
        self.assert_reason("id_mismatch", sheet.render_pair, left, bad, roi, "pv")
        bad = copy.deepcopy(right)
        bad["frame"] = "F02"
        self.assert_reason("frame_mismatch", sheet.render_pair, left, bad, roi, "pv")
        for pv in (0, 3, True, "1", None):
            bad = copy.deepcopy(left)
            bad["pv"] = pv
            self.assert_reason("invalid_pv", sheet.render_pair, bad, right,
                               roi, "pv")
        for surface in ("raw", "", None, 1):
            bad = copy.deepcopy(left)
            bad["surface"] = surface
            self.assert_reason("invalid_surface", sheet.render_pair, bad, right,
                               roi, "pv")
        for mode in ("compare", "", None, 1):
            self.assert_reason("invalid_mode", sheet.render_pair, left, right,
                               roi, mode)
        same_pv = copy.deepcopy(right)
        same_pv["pv"] = 1
        self.assert_reason("pv_relation", sheet.render_pair, left, same_pv,
                           roi, "pv")
        export_r = copy.deepcopy(right)
        export_r["surface"] = "export"
        self.assert_reason("surface_relation", sheet.render_pair, left,
                           export_r, roi, "pv")

        left_pe = make_side(base, pv=2, surface="preview")
        right_pe = make_side(base.copy(), pv=2, surface="export")
        ok = sheet.render_pair(left_pe, right_pe, roi, "preview_export")
        self.assertEqual(set(ok), {"png", "crops", "layout", "diff"})
        self.assert_reason(
            "pv_relation", sheet.render_pair,
            make_side(base, pv=1, surface="preview"), right_pe, roi,
            "preview_export",
        )
        self.assert_reason(
            "surface_relation", sheet.render_pair,
            make_side(base, pv=2, surface="export"), left_pe, roi,
            "preview_export",
        )
        self.assert_reason(
            "surface_relation", sheet.render_pair,
            left_pe, make_side(base, pv=2, surface="source"), roi,
            "preview_export",
        )

    def test_illegal_ids_frames_and_pixel_arrays(self):
        base = make_pattern(6, 8, np.uint8, seed=7)
        left = make_side(base, pv=1, surface="preview")
        right = make_side(base.copy(), pv=2, surface="preview")
        roi = (0, 0, 8, 6)
        for bad_id in (
            "", "S1-R01", "S01-R1", "s01-r01", "S01_R01",
            "S01-R01 ", "S01/R01", "S01-R01\x7f", "S01-R01\x80", 123, None,
        ):
            bad = copy.deepcopy(left)
            bad["id"] = bad_id
            self.assert_reason("invalid_id", sheet.render_pair, bad, right,
                               roi, "pv")
        for bad_frame in (
            "", "F 01", "F/01", "F\\01", "F01\x7f", "F01\x80",
            "F" * 17, 1, None,
        ):
            bad = copy.deepcopy(left)
            bad["frame"] = bad_frame
            self.assert_reason("invalid_frame", sheet.render_pair, bad, right,
                               roi, "pv")
        bad = copy.deepcopy(left)
        bad["extra"] = 1
        self.assert_reason("input_fields", sheet.render_pair, bad, right,
                           roi, "pv")
        bad = copy.deepcopy(left)
        del bad["id"]
        self.assert_reason("input_fields", sheet.render_pair, bad, right,
                           roi, "pv")
        self.assert_reason("input_not_dict", sheet.render_pair, [], right,
                           roi, "pv")

        bad_pixels = (
            ("path.png", "invalid_pixels"),
            ([[[1, 2, 3]]], "invalid_pixels"),
            (np.zeros((2, 2), dtype=np.uint8), "invalid_pixels"),
            (np.zeros((2, 2, 4), dtype=np.uint8), "invalid_pixels"),
            (np.zeros((0, 2, 3), dtype=np.uint8), "invalid_pixels"),
            (np.zeros((2, 2, 3), dtype=np.float32), "invalid_dtype"),
            (np.zeros((2, 2, 3), dtype=np.int32), "invalid_dtype"),
            (np.zeros((2, 2, 3), dtype=bool), "invalid_dtype"),
            (np.zeros((2, 2, 3), dtype=np.uint32), "invalid_dtype"),
        )
        for pixels, reason in bad_pixels:
            bad = copy.deepcopy(left)
            bad["pixels"] = pixels
            self.assert_reason(reason, sheet.render_pair, bad, right, roi, "pv")

    def test_labels_do_not_cover_pixels_and_srgb_header(self):
        zeros = np.zeros((6, 8, 3), dtype=np.uint8)
        left = make_side(zeros, pv=1, surface="preview")
        right = make_side(zeros.copy(), pv=2, surface="preview")
        roi = (0, 0, 8, 6)
        result = sheet.render_pair(left, right, roi, "pv")
        parsed = parse_png(result["png"])
        lx, ly, lw, lh = result["layout"]["left"]
        rx, ry, rw, rh = result["layout"]["right"]
        self.assertTrue(np.all(parsed["pixels"][ly:ly + lh, lx:lx + lw, :] == 0))
        self.assertTrue(np.all(parsed["pixels"][ry:ry + rh, rx:rx + rw, :] == 0))
        self.assertTrue(np.any(parsed["pixels"][:ly, :, :] != 0))
        self.assertTrue(np.any(parsed["pixels"][ly + lh:, :, :] != 0))
        for tag, side in (("A", left), ("B", right)):
            lines = sheet._header_lines(tag, side, roi)
            self.assertIn("OUT COLOR=SRGB BIT=8", lines)
            self.assertIn("ROI 0,0 8X6 100%", lines)
            self.assertIn("S01-R01", lines[0])
        changed = copy.deepcopy(left)
        changed_right = copy.deepcopy(right)
        changed["id"] = "S01-R02"
        changed_right["id"] = "S01-R02"
        result2 = sheet.render_pair(changed, changed_right, roi, "pv")
        parsed2 = parse_png(result2["png"])
        self.assertFalse(
            np.array_equal(
                parsed["pixels"][:ly, :, :], parsed2["pixels"][:ly, :, :]
            )
        )
        self.assertTrue(
            np.array_equal(
                parsed["pixels"][ly:ly + lh, lx:lx + lw, :],
                parsed2["pixels"][ly:ly + lh, lx:lx + lw, :],
            )
        )

    def test_preferred_roi_widths_384_512_640(self):
        self.assertEqual(sheet.PREFERRED_ROI_WIDTHS, (384, 512, 640))
        for width in sheet.PREFERRED_ROI_WIDTHS:
            with self.subTest(width=width):
                arr = make_pattern(6, width, np.uint8, seed=width % 7)
                left = make_side(arr, pv=1, surface="preview")
                right = make_side(arr.copy(), pv=2, surface="preview")
                roi = (0, 0, width, 6)
                result = sheet.render_pair(left, right, roi, "pv")
                parsed = parse_png(result["png"])
                self.assertEqual(
                    result["layout"]["left"][2:], (width, 6)
                )
                self.assertEqual(
                    result["layout"]["right"][2:], (width, 6)
                )
                self.assert_panel(parsed, result["layout"]["left"], arr)
                self.assert_panel(parsed, result["layout"]["right"], arr)
                self.assertEqual(parsed["names"], [b"IHDR", b"IDAT", b"IEND"])

    def test_uint16_render_big_endian_panel_bytes(self):
        height, width = 5, 7
        left_arr = make_pattern(height, width, np.uint16, seed=4)
        left_arr[0, 0] = (0x1234, 0xABCD, 0xFF00)
        right_arr = left_arr.copy()
        right_arr[0, 0] = (0x1234, 0xABCD, 0x0001)
        left = make_side(left_arr, pv=1, surface="preview")
        right = make_side(right_arr, pv=2, surface="preview")
        roi = (0, 0, width, height)
        result = sheet.render_pair(left, right, roi, "pv")
        parsed = parse_png(result["png"])
        self.assertEqual(parsed["bits"], 16)
        self.assertEqual(parsed["names"], [b"IHDR", b"IDAT", b"IEND"])
        self.assert_panel(parsed, result["layout"]["left"], left_arr)
        self.assert_panel(parsed, result["layout"]["right"], right_arr)
        self.assertEqual(result["diff"]["dtype"], "uint16")
        expected_max = abs(0xFF00 - 0x0001)
        self.assertEqual(result["diff"]["max_abs"], expected_max)
        self.assertGreater(result["diff"]["changed_pixels"], 0)
        lx, ly = result["layout"]["left"][:2]
        offset = ly * parsed["stride"] + 1 + lx * 3 * 2
        expected_bytes = struct.pack(">HHH", 0x1234, 0xABCD, 0xFF00)
        self.assertEqual(parsed["raw"][offset:offset + 6], expected_bytes)

    def test_helpers_crop_diff_and_validation(self):
        arr = make_pattern(5, 7, np.uint16, seed=8)
        crop, coords = sheet.crop_native(arr, (1, 2), (2, 3, 2, 2))
        self.assertEqual(coords, {
            "native": (2, 3, 2, 2), "rows": (1, 3), "cols": (1, 3)
        })
        self.assertTrue(np.array_equal(crop, arr[1:3, 1:3, :]))
        self.assertEqual(crop.dtype, arr.dtype)
        self.assert_reason("invalid_pixels", sheet.crop_native, "x.png", (0, 0),
                           (0, 0, 1, 1))
        self.assert_reason("invalid_native_origin", sheet.crop_native, arr,
                           (-1, 0), (0, 0, 1, 1))
        self.assert_reason("invalid_roi", sheet.crop_native, arr, (0, 0),
                           (0, 0, 0, 1))
        self.assert_reason("roi_out_of_bounds", sheet.crop_native, arr, (0, 0),
                           (6, 0, 2, 1))

        same = arr.copy()
        stats = sheet.pixel_diff(arr, same)
        self.assertTrue(stats["identical"])
        self.assertEqual(stats["changed_pixels"], 0)
        self.assertEqual(stats["max_abs"], 0)
        self.assertEqual(stats["mean_abs"], 0.0)
        changed = same.copy()
        changed[1, 2, 0] = 0 if int(changed[1, 2, 0]) != 0 else 1
        delta = abs(int(changed[1, 2, 0]) - int(same[1, 2, 0]))
        stats = sheet.pixel_diff(arr, changed)
        self.assertFalse(stats["identical"])
        self.assertEqual(stats["changed_pixels"], 1)
        self.assertEqual(stats["total_pixels"], 35)
        self.assertEqual(stats["max_abs"], delta)
        self.assertAlmostEqual(stats["mean_abs"], delta / (35 * 3))
        self.assertEqual(stats["dtype"], "uint16")
        self.assert_reason(
            "shape_mismatch", sheet.pixel_diff, arr, arr[:4]
        )
        self.assert_reason(
            "dtype_mismatch", sheet.pixel_diff, arr,
            arr.astype(np.uint8),
        )
        self.assert_reason("invalid_pixels", sheet.pixel_diff, arr, "right")

    def test_pure_memory_no_file_io_no_mutation_deterministic(self):
        base = make_pattern(10, 14, np.uint8, seed=11)
        left = make_side(base, pv=1, surface="preview")
        right = make_side(base.copy(), pv=2, surface="preview")
        left_before = copy.deepcopy(left)
        right_before = copy.deepcopy(right)
        result_before = np.array_equal(left["pixels"], right["pixels"])
        with patch("builtins.open", side_effect=AssertionError("file I/O")):
            first = sheet.render_pair(left, right, (2, 1, 8, 6), "pv")
            second = sheet.render_pair(left, right, (2, 1, 8, 6), "pv")
            sheet.crop_native(base, (0, 0), (0, 0, 4, 4))
            sheet.pixel_diff(base, base)
            sheet.encode_png_rgb(base)
        self.assertEqual(first["png"], second["png"])
        self.assertEqual(first["crops"], second["crops"])
        self.assertEqual(first["layout"], second["layout"])
        self.assertEqual(first["diff"], second["diff"])
        self.assertTrue(np.array_equal(left["pixels"], left_before["pixels"]))
        self.assertTrue(np.array_equal(right["pixels"], right_before["pixels"]))
        self.assertEqual(
            {k: v for k, v in left.items() if k != "pixels"},
            {k: v for k, v in left_before.items() if k != "pixels"},
        )
        self.assertEqual(
            {k: v for k, v in right.items() if k != "pixels"},
            {k: v for k, v in right_before.items() if k != "pixels"},
        )
        self.assertTrue(result_before)
        for forbidden in ("os", "pathlib", "socket", "subprocess", "open"):
            self.assertNotIn(forbidden, vars(sheet))
        self.assert_reason(
            "invalid_pixels", sheet.crop_native, "private/path.png",
            (0, 0), (0, 0, 1, 1),
        )

    def test_frozen_canvas_pixels_unchanged(self):
        height, width = 10, 12
        left_arr = make_pattern(height, width, np.uint8, seed=3)
        right_arr = left_arr.copy()
        right_arr[2, 4, 1] = np.uint8((int(right_arr[2, 4, 1]) + 9) % 256)
        left = make_side(left_arr, pv=1, surface="preview")
        right = make_side(right_arr, pv=2, surface="preview")
        result8 = sheet.render_pair(left, right, (1, 1, 8, 6), "pv")
        parsed8 = parse_png(result8["png"])
        self.assertEqual(parsed8["names"], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual((parsed8["width"], parsed8["height"]), (254, 67))
        self.assertEqual(parsed8["bits"], 8)
        self.assertEqual(
            canvas_digest(parsed8["pixels"]),
            "9082420f85673ff1fbc1304f91e73df5e66f9d24105de1a832ec9a8a74348e7b",
        )
        repeat8 = sheet.render_pair(left, right, (1, 1, 8, 6), "pv")
        self.assertEqual(repeat8, result8)
        self.assertEqual(repeat8["png"], result8["png"])
        self.assertEqual(result8["diff"], {
            "identical": False, "changed_pixels": 1, "total_pixels": 48,
            "max_abs": 9, "mean_abs": 0.0625, "dtype": "uint8",
        })
        self.assertEqual(result8["crops"], {
            "left": {"native": (1, 1, 8, 6), "rows": (1, 7), "cols": (1, 9)},
            "right": {"native": (1, 1, 8, 6), "rows": (1, 7), "cols": (1, 9)},
        })
        self.assertEqual(result8["layout"], {
            "size": (254, 67), "left": (4, 44, 8, 6), "right": (130, 44, 8, 6),
        })

        left_arr16 = make_pattern(height, width, np.uint16, seed=4)
        right_arr16 = left_arr16.copy()
        right_arr16[1, 2, 0] = np.uint16(
            (int(right_arr16[1, 2, 0]) + 0x1234) % 65536
        )
        left16 = make_side(left_arr16, pv=2, surface="preview")
        right16 = make_side(right_arr16, pv=2, surface="export")
        result16 = sheet.render_pair(left16, right16, (0, 0, width, height),
                                     "preview_export")
        parsed16 = parse_png(result16["png"])
        self.assertEqual(parsed16["names"], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual((parsed16["width"], parsed16["height"]), (254, 89))
        self.assertEqual(parsed16["bits"], 16)
        self.assertEqual(
            canvas_digest(parsed16["pixels"]),
            "361f5827516fd6d0cf395dacc0b59495274cc11061961bcf97b0bca253bc16f0",
        )
        repeat16 = sheet.render_pair(
            left16, right16, (0, 0, width, height), "preview_export"
        )
        self.assertEqual(repeat16, result16)
        self.assertEqual(repeat16["png"], result16["png"])
        self.assertEqual(result16["diff"], {
            "identical": False, "changed_pixels": 1, "total_pixels": 120,
            "max_abs": 4660, "mean_abs": 12.944444444444445,
            "dtype": "uint16",
        })
        self.assertEqual(result16["crops"], {
            "left": {"native": (0, 0, 12, 10), "rows": (0, 10), "cols": (0, 12)},
            "right": {"native": (0, 0, 12, 10), "rows": (0, 10), "cols": (0, 12)},
        })
        self.assertEqual(result16["layout"], {
            "size": (254, 89), "left": (4, 53, 12, 10), "right": (130, 53, 12, 10),
        })

    def test_masked_and_subclass_arrays_rejected(self):
        base = make_pattern(4, 6, np.uint8, seed=1)
        masked_false = np.ma.array(base, mask=False)
        masked_true = np.ma.array(
            base, mask=np.zeros(base.shape, dtype=bool)
        )
        masked_true.mask[0, 0, 0] = True

        class ArraySubclass(np.ndarray):
            pass

        subclass = base.view(ArraySubclass)
        for bad in (masked_false, masked_true, subclass):
            with self.subTest(array=type(bad).__name__):
                self.assertIsInstance(bad, np.ndarray)
                self.assertIsNot(type(bad), np.ndarray)
                self.assert_reason("invalid_pixels", sheet.encode_png_rgb, bad)
                self.assert_reason(
                    "invalid_pixels", sheet.crop_native, bad, (0, 0),
                    (0, 0, 2, 2),
                )
                self.assert_reason(
                    "invalid_pixels", sheet.pixel_diff, bad, base
                )
                left = make_side(bad, pv=1, surface="preview")
                right = make_side(base.copy(), pv=2, surface="preview")
                self.assert_reason(
                    "invalid_pixels", sheet.render_pair, left, right,
                    (0, 0, 6, 4), "pv",
                )
                left = make_side(base.copy(), pv=1, surface="preview")
                right = make_side(bad, pv=2, surface="preview")
                self.assert_reason(
                    "invalid_pixels", sheet.render_pair, left, right,
                    (0, 0, 6, 4), "pv",
                )

    def test_readonly_and_strided_builtin_ndarray_accepted(self):
        base = make_pattern(8, 10, np.uint8, seed=2)
        readonly = base.copy()
        readonly.setflags(write=False)
        self.assertIs(type(readonly), np.ndarray)
        writable_pair = sheet.render_pair(
            make_side(base, pv=1, surface="preview"),
            make_side(base.copy(), pv=2, surface="preview"),
            (1, 1, 6, 5), "pv",
        )
        readonly_pair = sheet.render_pair(
            make_side(readonly, pv=1, surface="preview"),
            make_side(readonly.copy(), pv=2, surface="preview"),
            (1, 1, 6, 5), "pv",
        )
        self.assertEqual(readonly_pair, writable_pair)
        self.assertFalse(readonly.flags.writeable)
        self.assertEqual(
            sheet.encode_png_rgb(readonly), sheet.encode_png_rgb(base)
        )

        full = make_pattern(8, 10, np.uint8, seed=3)
        strided = full[::2, ::2, :]
        negative = full[::-1, ::-1, :]
        for view in (strided, negative):
            with self.subTest(strides=view.strides):
                self.assertIs(type(view), np.ndarray)
                self.assertFalse(view.flags.c_contiguous)
                contiguous = np.ascontiguousarray(view)
                self.assertEqual(
                    sheet.encode_png_rgb(view),
                    sheet.encode_png_rgb(contiguous),
                )
                side_l = make_side(view, pv=1, surface="preview")
                side_r = make_side(view.copy(), pv=2, surface="preview")
                result = sheet.render_pair(side_l, side_r, (0, 0, 5, 4), "pv")
                parsed = parse_png(result["png"])
                expected = view[0:4, 0:5, :]
                self.assert_panel(parsed, result["layout"]["left"], expected)
                self.assert_panel(parsed, result["layout"]["right"], expected)
                self.assertTrue(result["diff"]["identical"])

    def test_error_reasons_finite_and_no_dead_output_mismatch(self):
        self.assertEqual(
            len(sheet.ERROR_REASONS), len(set(sheet.ERROR_REASONS))
        )
        self.assertNotIn("output_mismatch", sheet.ERROR_REASONS)
        for code in sheet.ERROR_REASONS:
            self.assertIs(type(code), str)
            self.assertTrue(code)

if __name__ == "__main__":
    unittest.main()
