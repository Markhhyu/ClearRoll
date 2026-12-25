"""RAW-03A synthetic fixtures and stage-directory writer (CPU only).

All images here are generated from deterministic formulas or caller-supplied
arrays. They contain no camera data and are not evidence about any real photo.
The DNG writer produces a small uncompressed Bayer DNG for host-path smoke
runs; the stage-directory writer mirrors the files raw03a_tap.hpp produces so
the analyzer can be tested without a GPU.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

import raw03a_model as model


def write_dng(path, width, height, sample, *, raw_width=None, raw_height=None,
              crop_origin=(0, 0), crop_size=None, orientation=1,
              cfa=(0, 1, 1, 2), black=0, white=65535,
              color_matrix=None, model_name=b"RAW03A synthetic Bayer"):
    """Write a valid uncompressed Bayer DNG with only the raw IFD."""
    raw_width = int(raw_width or width)
    raw_height = int(raw_height or height)
    crop_size = tuple(crop_size or (width, height))
    tags = {}

    def tag(number, kind, count, value):
        tags[number] = (kind, count, value)

    def short(number, *values):
        tag(number, 3, len(values), struct.pack("<" + "H" * len(values), *values))

    def long(number, *values):
        tag(number, 4, len(values), struct.pack("<" + "I" * len(values), *values))

    long(254, 0)
    long(256, raw_width)
    long(257, raw_height)
    short(258, 16)
    short(259, 1)
    short(262, 32803)
    short(274, int(orientation))
    long(273, 0)
    short(277, 1)
    long(278, raw_height)
    long(279, raw_width * raw_height * 2)
    short(33421, 2, 2)
    tag(33422, 1, 4, bytes(int(v) & 255 for v in cfa))
    tag(50706, 1, 4, bytes([1, 4, 0, 0]))
    tag(50707, 1, 4, bytes([1, 1, 0, 0]))
    tag(50708, 2, len(model_name), model_name)
    short(50711, 1)
    long(50714, int(black))
    long(50717, int(white))
    long(50719, int(crop_origin[0]), int(crop_origin[1]))
    long(50720, int(crop_size[0]), int(crop_size[1]))
    if color_matrix is None:
        color_matrix = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    flat = [float(color_matrix[r][c]) for r in range(3) for c in range(3)]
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
                      for y in range(raw_height) for x in range(raw_width))
    with open(path, "wb") as handle:
        handle.write(b"II*\0" + struct.pack("<IH", 8, len(tags)) + b"".join(entries)
                     + struct.pack("<I", 0) + extra + pixels)


def highlight_gradient(w=64, h=32, *, black=512, white=65535):
    """Horizontal ramp that saturates R, G and B at different x positions."""
    def sample(x, y):
        channel = (0, 1, 1, 2)[((y & 1) << 1) | (x & 1)]
        gain = (1.30, 1.00, 0.80)[channel]
        base = black + int(round((x / max(1, w - 1)) * 1.25 * (white - black) * gain))
        # A known 2x2 fully saturated cell and one isolated saturated sample.
        if 8 <= x < 10 and 4 <= y < 6:
            return 65535
        if (x, y) == (20, 12):
            return 65535
        return min(65535, base)
    return sample


def dark_steps(w=52, h=24, *, black=1024, white=65535):
    """Vertical bands around black, plus a near-white and full-white band."""
    bands = [0, black // 2, black - 1, black, black + 1, black + 2,
             black + 8, black + 64, 4096, 8192, 32768, white - 1, white]
    def sample(x, y):
        index = min(len(bands) - 1, (x * len(bands)) // max(1, w))
        value = bands[index]
        if y == h - 1 and x % 7 == 0:
            value = 65535
        return max(0, min(65535, value))
    return sample


def legal_black_border(active_w=24, active_h=16, border=4, *, black=256, white=65535):
    """Border pixels are deliberately 0/65535; active pixels are mid-scale."""
    def sample(x, y):
        if x < border or y < border or x >= border + active_w or y >= border + active_h:
            return 65535 if ((x + y) & 1) else 0
        ax, ay = x - border, y - border
        if (ax, ay) in ((3, 3), (4, 4)):
            return 65535
        if (ax, ay) == (8, 8):
            return 0
        return black + 1000 + 400 * ax + 300 * ay
    return sample


def known_clip_cells(w=16, h=16, *, black=0):
    """Known single-channel, partial and all-channel clipping cells."""
    def sample(x, y):
        if 4 <= x < 6 and 4 <= y < 6:
            return 65535          # all four CFA samples of this cell saturated
        if (x, y) in ((8, 8), (9, 8), (8, 9)):
            return 65535          # one cell with three saturated samples
        if (x, y) == (11, 11):
            return 65535          # isolated saturated sample
        if (x, y) == (2, 2):
            return max(0, black - 1)
        if (x, y) == (2, 3):
            return black
        return 1000 + 300 * x + 200 * y
    return sample


def cases():
    """Named synthetic fixtures with dimensions and writer arguments."""
    return {
        "highlight_gradient": {
            "size": (64, 32), "sample": highlight_gradient(),
            "kwargs": {"black": 512, "white": 65535},
        },
        "dark_steps": {
            "size": (52, 24), "sample": dark_steps(),
            "kwargs": {"black": 1024, "white": 65535},
        },
        "known_clip_cells": {
            "size": (16, 16), "sample": known_clip_cells(),
            "kwargs": {"black": 0, "white": 65535},
        },
        "legal_black_border": {
            "size": (24, 16), "sample": legal_black_border(),
            "kwargs": {"raw_width": 32, "raw_height": 24, "crop_origin": (4, 4),
                       "crop_size": (24, 16), "black": 256, "white": 65535},
        },
    }


def write_cases(directory):
    """Write every named synthetic DNG into a caller-owned directory."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, spec in cases().items():
        path = directory / f"{name}.dng"
        write_dng(path, *spec["size"], spec["sample"], **spec["kwargs"])
        written.append(path)
    return written


def default_meta(raw, *, flip=0, cfa=(0, 1, 1, 2), black=None, white=None,
                 wb=(1.0, 1.0, 1.0, 1.0), headroom=False,
                 camera_to_output=None, exposure_restore=1.0,
                 raw_w=None, raw_h=None, left_margin=0, top_margin=0):
    h, w = raw.shape
    black = list(black or [0.0, 0.0, 0.0, 0.0])
    white = list(white or [65535.0, 65535.0, 65535.0, 65535.0])
    max_span = max(1.0, max(white) - min(black))
    inv_span = 1.0 / max_span
    cfa = [int(v) for v in cfa]
    wb = [float(v) for v in wb]
    if headroom:
        norm = max(wb)
        restore = max(wb) / min(wb)
    else:
        norm = min(wb)
        restore = 1.0
    wb_norm = [v / norm for v in wb]
    scale = [wb_norm[cfa[slot]] * inv_span for slot in range(4)]
    matrix = camera_to_output or [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    flat = [float(matrix[r][c]) for r in range(3) for c in range(3)]
    out_w, out_h = (h, w) if (flip & 4) else (w, h)
    return {
        "stage": "raw", "w": w, "h": h, "out_w": out_w, "out_h": out_h,
        "raw_w": int(raw_w or w), "raw_h": int(raw_h or h),
        "left_margin": int(left_margin), "top_margin": int(top_margin),
        "right_margin": max(0, int(raw_w or w) - int(left_margin) - w),
        "bottom_margin": max(0, int(raw_h or h) - int(top_margin) - h),
        "border_pixels": max(0, int(raw_w or w) * int(raw_h or h) - w * h),
        "flip": int(flip), "cfa": cfa, "black": black, "white": white,
        "wb_norm": wb_norm, "as_shot_wb": wb,
        "camera_to_output": flat, "inv_span": inv_span,
        "exposure_restore": float(restore), "headroom": bool(headroom),
        "half_size": False, "white_level": int(max(white)), "black_level": int(min(black)),
        "clipped_words": 0, "clipped_bits": 0, "process_warnings": 0,
        "decoder": "synthetic", "scale": scale,
    }


def write_stage_dir(directory, *, raw, meta, headroom=False, rcd=False,
                    highlight=None, demosaic=None, print_rgb=None,
                    grade_rgb=None, matrix_rgb=None, cam16_rgb=None,
                    pack_mode=0, target="sRGB", path=None, flags=None,
                    grade_flags=None, packed=None):
    """Write a synthetic stage directory with the probe's file names."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    raw = np.asarray(raw, dtype=np.uint16)
    meta = dict(meta)
    meta.setdefault("scale", [meta["wb_norm"][meta["cfa"][s]] * meta["inv_span"]
                              for s in range(4)])
    raw_meta = {key: value for key, value in meta.items() if key != "scale"}
    (directory / "raw.json").write_text(json.dumps(raw_meta, indent=2), encoding="utf-8")
    raw.tofile(directory / "raw_bayer.u16")
    if highlight is not None:
        hl = {"stage": "highlight", "applied": True, "w": meta["w"], "h": meta["h"],
              "headroom": bool(headroom), "can_recover": True,
              "guided": False, "recovered_buffer": True,
              "rows_written": meta["h"], "bytes": int(np.asarray(highlight).size * 4)}
        (directory / "highlight.json").write_text(json.dumps(hl, indent=2), encoding="utf-8")
        np.asarray(highlight, dtype=np.float32).tofile(directory / "highlight.f32")
    elif rcd:
        hl = {"stage": "highlight", "applied": False, "w": meta["w"], "h": meta["h"],
              "headroom": bool(headroom), "can_recover": False,
              "guided": False, "recovered_buffer": False,
              "rows_written": 0, "bytes": 0}
        (directory / "highlight.json").write_text(json.dumps(hl, indent=2), encoding="utf-8")
    if demosaic is None:
        demosaic = model.malvar_oracle(raw, meta, headroom, meta.get("half_size", False))
    demosaic = np.asarray(demosaic, dtype=np.float32)
    np.asarray(demosaic, dtype=np.float32).tofile(directory / "demosaic.f32")
    if flags is None:
        flags = np.zeros(demosaic.shape[:2], dtype=np.uint32)
    np.asarray(flags, dtype=np.uint32).tofile(directory / "demosaic_flags.u32")
    (directory / "demosaic_flags.json").write_text(json.dumps(
        {"stage": "demosaic_flags", "bytes": int(np.asarray(flags).size * 4),
         "w": demosaic.shape[1], "h": demosaic.shape[0], "format": "u32"},
        indent=2), encoding="utf-8")
    dm = {"stage": "demosaic", "bytes": int(demosaic.size * 4), "w": demosaic.shape[1],
          "h": demosaic.shape[0], "c": 3, "kernel": "rcd" if rcd else "malvar",
          "rcd": bool(rcd), "headroom": bool(headroom),
          "half_size": bool(meta.get("half_size", False)),
          "src_w": meta["w"], "src_h": meta["h"], "flip": meta["flip"],
          "cfa_packed": int(meta["cfa"][0] | (meta["cfa"][1] << 8)
                            | (meta["cfa"][2] << 16) | (meta["cfa"][3] << 24))}
    (directory / "demosaic.json").write_text(json.dumps(dm, indent=2), encoding="utf-8")
    if print_rgb is not None:
        print_rgb = np.asarray(print_rgb, dtype=np.float32)
        print_rgb.tofile(directory / "print.f32")
        (directory / "print.json").write_text(json.dumps(
            {"stage": "print", "bytes": int(print_rgb.size * 4),
             "w": print_rgb.shape[1], "h": print_rgb.shape[0], "c": 3,
             "kind": "pv1_prophoto_oetf"}, indent=2), encoding="utf-8")
    if grade_rgb is None:
        grade_rgb = demosaic if print_rgb is None else model.prophoto_oetf(print_rgb)
    grade_rgb = np.asarray(grade_rgb, dtype=np.float32)
    grade_rgb.tofile(directory / "grade.f32")
    (directory / "grade.json").write_text(json.dumps(
        {"stage": "grade", "bytes": int(grade_rgb.size * 4), "w": grade_rgb.shape[1],
         "h": grade_rgb.shape[0], "c": 3}, indent=2), encoding="utf-8")
    if grade_flags is not None:
        np.asarray(grade_flags, dtype=np.uint32).tofile(directory / "grade_flags.u32")
        (directory / "grade_flags.json").write_text(json.dumps(
            {"stage": "grade_flags", "bytes": int(np.asarray(grade_flags).size * 4),
             "w": grade_rgb.shape[1], "h": grade_rgb.shape[0], "format": "u32"},
            indent=2), encoding="utf-8")
    if matrix_rgb is not None:
        matrix_rgb = np.asarray(matrix_rgb, dtype=np.float32)
        matrix_rgb.tofile(directory / "matrix.f32")
        (directory / "matrix.json").write_text(json.dumps(
            {"stage": "matrix", "bytes": int(matrix_rgb.size * 4),
             "w": matrix_rgb.shape[1], "h": matrix_rgb.shape[0], "c": 3},
            indent=2), encoding="utf-8")
    if cam16_rgb is not None:
        cam16_rgb = np.asarray(cam16_rgb, dtype=np.float32)
        cam16_rgb.tofile(directory / "cam16.f32")
        (directory / "cam16.json").write_text(json.dumps(
            {"stage": "cam16", "bytes": int(cam16_rgb.size * 4),
             "w": cam16_rgb.shape[1], "h": cam16_rgb.shape[0], "c": 3},
            indent=2), encoding="utf-8")
    prepack = cam16_rgb if cam16_rgb is not None else (
        matrix_rgb if matrix_rgb is not None else grade_rgb)
    if packed is None:
        packed = model.pack_codes(prepack, pack_mode, 16)
    packed = np.asarray(packed)
    ext = {np.dtype(np.uint16): "u16", np.dtype(np.uint8): "u8"}.get(
        packed.dtype, "u16")
    packed.astype(packed.dtype.newbyteorder("<")).tofile(directory / f"packed.{ext}")
    bits = 16 if ext == "u16" else 8
    (directory / "pack.json").write_text(json.dumps(
        {"stage": "packed", "w": packed.shape[1], "h": packed.shape[0],
         "channels": int(packed.shape[2]), "bits": bits,
         "encode_mode": int(pack_mode), "target": target,
         "prepack_stage": "cam16" if cam16_rgb is not None else (
             "matrix" if matrix_rgb is not None else "grade"),
         "bytes": int(packed.size * packed.dtype.itemsize)}, indent=2), encoding="utf-8")
    if path is None:
        path = {
            "stage": "path", "call": 1, "process_version": 2 if headroom else 1,
            "working_linear": bool(headroom), "export_intent": True, "no_film": True,
            "rgba16": True, "linear_output": False, "proof_long_edge": 0,
            "target_space": target, "source_color_space": "ProPhoto RGB",
            "target_color_space": "sRGB", "grade_kernel": "spk_view_grade_linear"
            if headroom else "spk_view_grade_float",
            "matrix_applied": matrix_rgb is not None,
            "gamut_applied": cam16_rgb is not None,
            "source_linear": bool(headroom), "gamut_algorithm":
            "cam16ucs" if cam16_rgb is not None else "off",
            "lightness_compression_active": bool(headroom and cam16_rgb is not None),
            "adjustments_enabled": True, "geometry_steps": 0,
            "adjustments": {
                "enabled": True, "exposure": 0.0, "contrast": 0.0,
                "brightness": 0.0, "highlights": 0.0, "shadows": 0.0,
                "blackPoint": 0.0, "whitePoint": 0.0, "saturation": 0.0,
                "temperature": 0.0, "tint": 0.0,
            },
            "demosaic_arm": "default", "output_arm": "default",
            "prepack_stage": "cam16" if cam16_rgb is not None else (
                "matrix" if matrix_rgb is not None else "grade"),
            "local_layers": 0, "look_lut": False,
            "print_w": raw.shape[1], "print_h": raw.shape[0], "print_c": 3,
            "w": raw.shape[1], "h": raw.shape[0], "output_channels": 3,
            "bits": bits, "encode_mode": int(pack_mode),
        }
    (directory / "path.json").write_text(json.dumps(path, indent=2), encoding="utf-8")
    return directory


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True,
                        help="private local directory for synthetic DNGs")
    args = parser.parse_args()
    for item in write_cases(args.out):
        print(item.name)
