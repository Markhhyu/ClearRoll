"""RAW-03A stage analysis for probe stage directories.

Input is a private local directory written by the out-of-tree probe (one
render/export per process). Output is a desensitised summary: counts, ratios,
boolean matches and fixed-schema flags only. No path, pixel dump, hash/digest
value or real-image coordinate is ever copied into the summary.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np

import raw03a_model as model

# File names written by raw03a_tap.hpp / raw03a_gpu_tap.hpp.
RAW_FILE = "raw_bayer.u16"
HIGHLIGHT_FILE = "highlight.f32"
DEMOSAIC_FILE = "demosaic.f32"
DEMOSAIC_FLAGS_FILE = "demosaic_flags.u32"
PRINT_FILE = "print.f32"
GRADE_FILE = "grade.f32"
GRADE_FLAGS_FILE = "grade_flags.u32"
MATRIX_FILE = "matrix.f32"
CAM16_FILE = "cam16.f32"

FLAG_NAMES = (
    "cam_R_neg", "cam_G_neg", "cam_B_neg",
    "cam_R_gt1", "cam_G_gt1", "cam_B_gt1",
    "cam_clamped_low", "cam_clamped_high",
    "mat_R_neg", "mat_G_neg", "mat_B_neg",
    "mat_R_gt1", "mat_G_gt1", "mat_B_gt1",
    "mat_clamped_low", "mat_clamped_high",
    "recovered_used", "raw_at_white", "nonfinite",
)

# GPU RCD shader no longer fills these two bits: raw_at_white and
# recovered_used are computed on the CPU from raw_bayer.u16 and highlight.f32.
GPU_DISABLED_DEMOSAIC_FLAG_BITS = ("recovered_used", "raw_at_white")

SIGNED_ADJUSTMENT_KEYS = frozenset({
    "exposure", "contrast", "brightness", "highlights", "shadows",
    "blackPoint", "whitePoint", "saturation", "temperature", "tint",
})

GRADE_FLAG_NAMES = (
    "pre_R_neg", "pre_G_neg", "pre_B_neg",
    "pre_R_gt1", "pre_G_gt1", "pre_B_gt1",
    "clamped_low", "clamped_high", "quantized16",
    "post_any_zero", "post_all_zero", "post_any_one", "nonfinite",
)

MAX_SUMMARY_BYTES = 262144
MAX_LIST = 64


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1 << 20)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _read_f32(path: Path, w: int, h: int, c: int = 3) -> np.ndarray:
    data = np.fromfile(path, dtype="<f4")
    if data.size != w * h * c:
        raise ValueError(f"stage shape mismatch: {path.name}")
    return data.reshape(h, w, c)


def _read_u32(path: Path, w: int, h: int) -> np.ndarray:
    data = np.fromfile(path, dtype="<u4")
    if data.size != w * h:
        raise ValueError(f"flag shape mismatch: {path.name}")
    return data.reshape(h, w)


def _read_u16(path: Path, w: int, h: int) -> np.ndarray:
    data = np.fromfile(path, dtype="<u2")
    if data.size != w * h:
        raise ValueError(f"raw shape mismatch: {path.name}")
    return data.reshape(h, w)


def _flag_counts(flags: np.ndarray, names) -> dict:
    out = {}
    for bit, name in enumerate(names):
        out[name] = int(((flags >> np.uint32(bit)) & np.uint32(1)).sum())
    return out


def _ratio(part: int, total: int):
    return float(part) / float(total) if total else None


def _ring_stats(mask: np.ndarray):
    h, w = mask.shape
    out = {}
    for k in (1, 2, 4, 8, 16):
        if min(h, w) <= 2 * k:
            out[str(k)] = None
            continue
        ring = np.zeros((h, w), dtype=bool)
        ring[:k, :] = True
        ring[-k:, :] = True
        ring[:, :k] = True
        ring[:, -k:] = True
        out[str(k)] = {
            "ring": int(mask[ring].sum()),
            "interior": int(mask[~ring].sum()),
        }
    return out


def _buffer_compare(left: np.ndarray, right: np.ndarray, chunk_rows: int = 256):
    """Chunked before/after comparison for grade input versus output."""
    h, w = left.shape[:2]
    changed = 0
    max_abs = 0.0
    in_neg = out_neg = in_gt = out_gt = in_all_zero = out_all_zero = 0
    for y0 in range(0, h, chunk_rows):
        a = left[y0:y0 + chunk_rows].astype(np.float64, copy=False)
        b = right[y0:y0 + chunk_rows].astype(np.float64, copy=False)
        diff = np.abs(a - b)
        changed += int((diff > 0).any(axis=2).sum())
        if diff.size:
            max_abs = max(max_abs, float(diff.max()))
        in_neg += int((a < 0).any(axis=2).sum())
        out_neg += int((b < 0).any(axis=2).sum())
        in_gt += int((a > 1).any(axis=2).sum())
        out_gt += int((b > 1).any(axis=2).sum())
        in_all_zero += int(((a == 0).all(axis=2)).sum())
        out_all_zero += int(((b == 0).all(axis=2)).sum())
        del a, b, diff
    total = h * w
    return {
        "changed_pixels": changed,
        "changed_ratio": _ratio(changed, total),
        "max_abs_diff": max_abs,
        "input_negative_pixels": in_neg,
        "output_negative_pixels": out_neg,
        "input_above_one_pixels": in_gt,
        "output_above_one_pixels": out_gt,
        "input_all_zero_pixels": in_all_zero,
        "output_all_zero_pixels": out_all_zero,
    }


def _scale_from_meta(meta: dict) -> list[float]:
    cfa = [int(v) for v in meta["cfa"]]
    wb_norm = [float(v) for v in meta["wb_norm"]]
    inv_span = float(meta["inv_span"])
    return [wb_norm[cfa[s]] * inv_span for s in range(4)]


def _sensor_slot_map(w: int, h: int) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    return (((yy & 1) << 1) | (xx & 1)).astype(np.uint8)


def analyze_dir(directory, *, run="run", verify_model=True, actual_sha256=None,
                actual_bytes=None):
    """Analyze one probe stage directory and return (summary, masks)."""
    directory = Path(directory)
    if not (directory / "raw.json").is_file():
        raise ValueError("missing raw.json")
    meta = _json(directory / "raw.json")
    w, h = int(meta["w"]), int(meta["h"])
    out_w, out_h = int(meta["out_w"]), int(meta["out_h"])
    flip = int(meta["flip"])
    cfa = [int(v) for v in meta["cfa"]]
    black = [float(v) for v in meta["black"]]
    white = [float(v) for v in meta["white"]]
    scale = _scale_from_meta(meta)
    headroom = bool(meta["headroom"])
    if not (directory / RAW_FILE).is_file():
        raise ValueError("missing raw_bayer stage file")
    raw = _read_u16(directory / RAW_FILE, w, h)

    errors = []
    warnings = []
    oriented_shape = (w, h) if (flip & 4) else (h, w)
    if oriented_shape != (out_h, out_w):
        errors.append("raw_orientation_shape_mismatch")

    # ---- raw normalization and legal black border -------------------------
    slot = _sensor_slot_map(w, h)
    raw_slot = []
    for s in range(4):
        m = slot == s
        vals = raw[m].astype(np.float64)
        sig = np.maximum(vals - black[s], 0.0) * scale[s]
        raw_slot.append({
            "slot": s, "channel": int(cfa[s]), "count": int(m.sum()),
            "at_white": int((vals >= white[s]).sum()),
            "below_black": int((vals < black[s]).sum()),
            "zero": int((vals == 0).sum()),
            "at_black": int((vals == black[s]).sum()),
            "min": float(vals.min()) if vals.size else None,
            "max": float(vals.max()) if vals.size else None,
            "signal_gt1": int((sig > 1.0 + 1e-9).sum()),
            "signal_zero": int((sig <= 0.0).sum()),
            "signal_max": float(sig.max()) if sig.size else None,
        })
    raw_channel = {}
    for ch in range(3):
        slots = [s for s in range(4) if cfa[s] == ch]
        raw_channel[["R", "G", "B"][ch]] = {
            "at_white": sum(raw_slot[s]["at_white"] for s in slots),
            "below_black": sum(raw_slot[s]["below_black"] for s in slots),
            "zero": sum(raw_slot[s]["zero"] for s in slots),
            "signal_gt1": sum(raw_slot[s]["signal_gt1"] for s in slots),
            "signal_zero": sum(raw_slot[s]["signal_zero"] for s in slots),
        }
    raw_total = w * h
    active_area = {
        "w": w, "h": h, "out_w": out_w, "out_h": out_h,
        "raw_w": int(meta.get("raw_w", w)), "raw_h": int(meta.get("raw_h", h)),
        "left_margin": int(meta.get("left_margin", 0)),
        "top_margin": int(meta.get("top_margin", 0)),
        "right_margin": int(meta.get("right_margin", 0)),
        "bottom_margin": int(meta.get("bottom_margin", 0)),
        "legal_border_pixels": int(meta.get("border_pixels", 0)),
        "active_pixels": raw_total,
        "bayer_shape_matches_active": bool(raw.shape == (h, w)),
        "flip": flip, "cfa": cfa,
        "headroom": headroom,
        "wb_norm": [float(v) for v in meta["wb_norm"]],
        "exposure_restore": float(meta["exposure_restore"]),
        "inv_span": float(meta["inv_span"]),
        "black": black, "white": white,
        "scale": scale,
        "camera_to_output": [float(v) for v in meta["camera_to_output"]],
        "clipped_cells_mask_bits": int(meta.get("clipped_bits", 0)),
    }
    raw_block = {
        "pixels": raw_total,
        "sensor_saturated_pixels": int(sum(raw_slot[s]["at_white"] for s in range(4))),
        "sensor_saturated_ratio": _ratio(int(sum(raw_slot[s]["at_white"] for s in range(4))), raw_total),
        "below_black_pixels": int(sum(raw_slot[s]["below_black"] for s in range(4))),
        "active_zero_pixels": int(sum(raw_slot[s]["zero"] for s in range(4))),
        "wb_signal_gt1_pixels": int(sum(raw_slot[s]["signal_gt1"] for s in range(4))),
        "slots": raw_slot,
        "channels": raw_channel,
    }

    # ---- highlight reconstruction ----------------------------------------
    hl_block = {"applied": False, "present": (directory / "highlight.json").is_file()}
    highlight_cfa = None
    rec_used_sensor = None
    if hl_block["present"]:
        hl_meta = _json(directory / "highlight.json")
        hl_block.update({
            "applied": bool(hl_meta.get("applied", False)),
            "guided": bool(hl_meta.get("guided", False)),
            "can_recover": bool(hl_meta.get("can_recover", False)),
            "recovered_buffer": bool(hl_meta.get("recovered_buffer", False)),
            "rows_written": int(hl_meta.get("rows_written", 0)),
            "headroom": bool(hl_meta.get("headroom", headroom)),
        })
        hl_path = directory / HIGHLIGHT_FILE
        if hl_block["applied"] and not hl_path.is_file():
            errors.append("highlight_file_missing")
        elif hl_block["applied"]:
            highlight_cfa = np.fromfile(hl_path, dtype="<f4")
            if highlight_cfa.size != w * h:
                errors.append("highlight_shape_mismatch")
                highlight_cfa = None
            else:
                highlight_cfa = highlight_cfa.reshape(h, w)
                white_arr = np.asarray(white, dtype=np.float32)[slot]
                black_arr = np.asarray(black, dtype=np.float32)[slot]
                scale_arr = np.asarray(scale, dtype=np.float32)[slot]
                base = np.maximum(raw.astype(np.float32) - black_arr, np.float32(0.0)) * scale_arr
                clipped = raw.astype(np.float32) >= white_arr
                eps = np.float32(1e-7)
                hf = highlight_cfa.astype(np.float32, copy=False)
                changed_up = clipped & (hf > base + eps)
                changed_down = clipped & (hf < base - eps)
                still_base = clipped & (np.abs(hf - base) <= eps)
                at_one = clipped & (hf == np.float32(1.0))
                to_one_from_below = at_one & (base < np.float32(1.0) - eps)
                above_one = hf > np.float32(1.0) + eps
                below_zero = hf < -eps
                rec_used_sensor = changed_up
                hl_block.update({
                    "clipped_samples": int(clipped.sum()),
                    "recovered_changed_samples": int(changed_up.sum()),
                    "recovered_changed_up": int(changed_up.sum()),
                    "recovered_changed_down": int(changed_down.sum()),
                    "recovered_still_base": int(still_base.sum()),
                    "recovered_at_one": int(at_one.sum()),
                    "recovered_to_one_from_below": int(to_one_from_below.sum()),
                    "recovered_above_one": int(above_one.sum()),
                    "recovered_below_zero": int(below_zero.sum()),
                    "recovered_min": float(highlight_cfa.min()),
                    "recovered_max": float(highlight_cfa.max()),
                    "recovered_changed_ratio_of_clipped": _ratio(int(changed_up.sum()), int(clipped.sum())),
                    "recovered_used_source": "cpu_raw_bayer_and_highlight",
                })
                del hf, clipped, changed_up, changed_down, still_base, at_one
                del to_one_from_below, above_one, below_zero

    # ---- demosaic / matrix stage -----------------------------------------
    demosaic_meta = _json(directory / "demosaic.json")
    if not (directory / DEMOSAIC_FILE).is_file():
        raise ValueError("missing demosaic stage file")
    if not (directory / DEMOSAIC_FLAGS_FILE).is_file():
        raise ValueError("missing demosaic_flags stage file")
    demosaic_rgb = _read_f32(directory / DEMOSAIC_FILE, out_w, out_h, 3)
    flags = _read_u32(directory / DEMOSAIC_FLAGS_FILE, out_w, out_h)
    flag_counts = _flag_counts(flags, FLAG_NAMES)
    demosaic_post = model.channel_counts(demosaic_rgb)
    own_slot = model.orient(slot, flip)
    own_raw = model.orient(raw, flip)
    white_slot = np.asarray(white, dtype=np.float32)[own_slot]
    black_slot = np.asarray(black, dtype=np.float32)[own_slot]
    raw_at_white = own_raw.astype(np.float32) >= white_slot
    raw_below_black = own_raw.astype(np.float32) < black_slot
    rec_used = (model.orient(rec_used_sensor, flip) if rec_used_sensor is not None
                else np.zeros((out_h, out_w), dtype=bool))
    demosaic_block = {
        "kernel": demosaic_meta.get("kernel", "unknown"),
        "rcd": bool(demosaic_meta.get("rcd", False)),
        "headroom": bool(demosaic_meta.get("headroom", headroom)),
        "half_size": bool(demosaic_meta.get("half_size", False)),
        "flags_scope": ("pre_chroma_filter" if bool(demosaic_meta.get("rcd", False))
                        else "demosaic_output"),
        "demosaic_scope": ("post_chroma_filter" if bool(demosaic_meta.get("rcd", False))
                           else "demosaic_output"),
        "flags_note": ("RCD demosaic_flags are written by spk_bayer_rcd_rgb_strip before "
                       "spk_bayer_chroma_denoise/defringe writes demosaic.f32; flag counts are "
                       "pre-chroma boundary, post counts are post-chroma output"
                       if bool(demosaic_meta.get("rcd", False)) else
                       "Malvar demosaic_flags and demosaic.f32 come from the same stage"),
        "flags": flag_counts,
        "pre_clamp": {
            "camera_negative_pixels": int(((flags & np.uint32(0b111)) != 0).sum()),
            "camera_above_one_pixels": int(((flags & np.uint32(0b111000)) != 0).sum()),
            "camera_clamped_low_pixels": flag_counts["cam_clamped_low"],
            "camera_clamped_high_pixels": flag_counts["cam_clamped_high"],
            "matrix_negative_pixels": int(((flags & np.uint32(0b111 << 8)) != 0).sum()),
            "matrix_above_one_pixels": int(((flags & np.uint32(0b111 << 11)) != 0).sum()),
            "matrix_clamped_low_pixels": flag_counts["mat_clamped_low"],
            "matrix_clamped_high_pixels": flag_counts["mat_clamped_high"],
        },
        "post": demosaic_post,
        "gpu_flag_bits_unavailable": list(GPU_DISABLED_DEMOSAIC_FLAG_BITS),
        "raw_at_white_source": "cpu_raw_bayer",
        "recovered_used_source": "cpu_raw_bayer_and_highlight",
        "raw_at_white_pixels": int(raw_at_white.sum()),
        "raw_below_black_pixels": int(raw_below_black.sum()),
        "recovered_used_pixels": int(rec_used.sum()),
    }
    if flag_counts["raw_at_white"] or flag_counts["recovered_used"]:
        warnings.append("gpu_raw_highlight_flag_bits_ignored")

    # ---- print stage (PV1 no-film ProPhoto OETF) --------------------------
    print_rgb = None
    print_block = {"present": (directory / "print.json").is_file()}
    if print_block["present"] and not (directory / PRINT_FILE).is_file():
        errors.append("print_file_missing")
        print_block["present"] = False
    elif print_block["present"]:
        pmeta = _json(directory / "print.json")
        if int(pmeta.get("w", 0)) == out_w and int(pmeta.get("h", 0)) == out_h:
            print_rgb = _read_f32(directory / PRINT_FILE, out_w, out_h, 3)
            print_block.update({
                "kind": pmeta.get("kind", ""),
                "post": model.channel_counts(print_rgb),
            })
            expected = model.prophoto_oetf(demosaic_rgb)
            diff = np.abs(expected - print_rgb)
            print_block["oetf_max_abs_diff"] = float(diff.max()) if diff.size else 0.0
            print_block["oetf_close"] = bool(print_block["oetf_max_abs_diff"] <= 2e-5)
            del expected, diff
        else:
            errors.append("print_shape_mismatch")

    # ---- grade stage ------------------------------------------------------
    grade_meta = _json(directory / "grade.json")
    if int(grade_meta.get("w", 0)) != out_w or int(grade_meta.get("h", 0)) != out_h:
        errors.append("grade_shape_mismatch")
    if not (directory / GRADE_FILE).is_file():
        raise ValueError("missing grade stage file")
    grade_rgb = _read_f32(directory / GRADE_FILE, out_w, out_h, 3)
    grade_post = model.channel_counts(grade_rgb)
    grade_block = {"post": grade_post}
    grade_flags = None
    if (directory / "grade_flags.json").is_file() and not (directory / GRADE_FLAGS_FILE).is_file():
        errors.append("grade_flags_file_missing")
    if (directory / "grade_flags.json").is_file() and (directory / GRADE_FLAGS_FILE).is_file():
        grade_flags = _read_u32(directory / GRADE_FLAGS_FILE, out_w, out_h)
        gf = _flag_counts(grade_flags, GRADE_FLAG_NAMES)
        grade_block["flags"] = gf
        grade_block["pre_clamp"] = {
            "negative_pixels": int(((grade_flags & np.uint32(0b111)) != 0).sum()),
            "above_one_pixels": int(((grade_flags & np.uint32(0b111 << 3)) != 0).sum()),
            "clamped_low_pixels": gf["clamped_low"],
            "clamped_high_pixels": gf["clamped_high"],
            "quantized_pixels": gf["quantized16"],
        }
    else:
        grade_block["flags"] = None
        grade_block["pre_clamp"] = None
    grid = np.abs(grade_rgb.astype(np.float64) * 65535.0 - np.round(grade_rgb.astype(np.float64) * 65535.0))
    grade_block["off_16bit_grid_channels"] = int((grid > 1e-3).sum())
    grade_block["max_grid_error"] = float(grid.max()) if grid.size else 0.0
    del grid
    grade_block["input_stage"] = "print" if print_rgb is not None else "demosaic"
    grade_input = print_rgb if print_rgb is not None else demosaic_rgb
    grade_block["input_vs_output_max_abs_diff"] = float(np.abs(grade_input - grade_rgb).max()) if grade_rgb.size else 0.0
    grade_block["input_vs_output"] = _buffer_compare(grade_input, grade_rgb)

    # ---- output matrix / gamut mapping -----------------------------------
    matrix_rgb = None
    cam16_rgb = None
    matrix_block = {"present": (directory / "matrix.json").is_file()}
    if matrix_block["present"] and not (directory / MATRIX_FILE).is_file():
        errors.append("matrix_file_missing")
        matrix_block["present"] = False
    elif matrix_block["present"]:
        mmeta = _json(directory / "matrix.json")
        if int(mmeta.get("w", 0)) == out_w and int(mmeta.get("h", 0)) == out_h:
            matrix_rgb = _read_f32(directory / MATRIX_FILE, out_w, out_h, 3)
            matrix_block["post"] = model.channel_counts(matrix_rgb)
        else:
            errors.append("matrix_shape_mismatch")
    cam16_block = {"present": (directory / "cam16.json").is_file()}
    if cam16_block["present"] and not (directory / CAM16_FILE).is_file():
        errors.append("cam16_file_missing")
        cam16_block["present"] = False
    elif cam16_block["present"]:
        cmeta = _json(directory / "cam16.json")
        if int(cmeta.get("w", 0)) == out_w and int(cmeta.get("h", 0)) == out_h:
            cam16_rgb = _read_f32(directory / CAM16_FILE, out_w, out_h, 3)
            cam16_block["post"] = model.channel_counts(cam16_rgb)
        else:
            errors.append("cam16_shape_mismatch")

    # ---- pack: clamp, quantise, same-coordinate loss ---------------------
    pack_meta = _json(directory / "pack.json")
    bits = int(pack_meta["bits"])
    channels = int(pack_meta["channels"])
    pw, ph = int(pack_meta["w"]), int(pack_meta["h"])
    if (pw, ph) != (out_w, out_h):
        errors.append("pack_shape_mismatch")
    ext = {16: "u16", 8: "u8"}.get(bits, "f32")
    pack_path = directory / f"packed.{ext}"
    if bits == 16:
        packed = np.fromfile(pack_path, dtype="<u2")
    elif bits == 8:
        packed = np.fromfile(pack_path, dtype="u1")
    else:
        packed = np.fromfile(pack_path, dtype="<f4")
    if packed.size != pw * ph * channels:
        raise ValueError("packed stage shape mismatch")
    packed = packed.reshape(ph, pw, channels)
    rgb_packed = packed[..., :3]
    max_code = 65535 if bits == 16 else (255 if bits == 8 else None)
    prepack = cam16_rgb if cam16_rgb is not None else (
        matrix_rgb if matrix_rgb is not None else grade_rgb)
    pack_block = {"bits": bits, "channels": channels,
                  "encode_mode": int(pack_meta.get("encode_mode", 4)),
                  "target": pack_meta.get("target", "")}
    prepack_expected = "cam16" if cam16_rgb is not None else (
        "matrix" if matrix_rgb is not None else "grade")
    pack_block["prepack_stage"] = pack_meta.get("prepack_stage")
    if pack_block["prepack_stage"] is None:
        warnings.append("prepack_stage_missing")
    elif pack_block["prepack_stage"] != prepack_expected:
        errors.append("prepack_stage_mismatch")
    model_ok = None
    if bits in (8, 16):
        predicted = model.pack_codes(prepack, int(pack_meta.get("encode_mode", 4)), bits)
        mismatch = int((predicted != rgb_packed).sum())
        max_diff = int(np.abs(predicted.astype(np.int64) - rgb_packed.astype(np.int64)).max()) if predicted.size else 0
        pack_block["pack_model"] = {
            "mismatch_channels": mismatch,
            "max_abs_code_diff": max_diff,
            "exact": mismatch == 0,
            "close": max_diff <= 1,
        }
        model_ok = pack_block["pack_model"]["close"]
        del predicted
    else:
        pack_block["pack_model"] = None
    if max_code is not None:
        clip_mask = (rgb_packed == max_code).any(axis=2)
        zero_any = (rgb_packed == 0).any(axis=2)
        black_mask = (rgb_packed == 0).all(axis=2)
        total = pw * ph
        pack_block.update({
            "pixels": total,
            "channels_at_max": [int(v) for v in (rgb_packed == max_code).sum(axis=(0, 1))],
            "pixels_any_channel_at_max": int(clip_mask.sum()),
            "clip_ratio": _ratio(int(clip_mask.sum()), total),
            "channels_zero": [int(v) for v in (rgb_packed == 0).sum(axis=(0, 1))],
            "pixels_any_channel_zero": int(zero_any.sum()),
            "pixels_all_channels_zero": int(black_mask.sum()),
            "black_ratio": _ratio(int(black_mask.sum()), total),
            "clip_by_ring": _ring_stats(clip_mask),
            "black_by_ring": _ring_stats(black_mask),
        })
    else:
        clip_mask = np.zeros((ph, pw), dtype=bool)
        zero_any = np.zeros((ph, pw), dtype=bool)
        black_mask = np.zeros((ph, pw), dtype=bool)
        pack_block.update({
            "pixels": pw * ph, "channels_at_max": None, "pixels_any_channel_at_max": None,
            "clip_ratio": None, "channels_zero": None,
            "pixels_any_channel_zero": None, "pixels_all_channels_zero": None,
            "black_ratio": None, "clip_by_ring": None, "black_by_ring": None,
        })

    prepack_f = prepack.astype(np.float64, copy=False)
    neg_ch = np.isfinite(prepack_f) & (prepack_f < 0.0)
    gt_ch = np.isfinite(prepack_f) & (prepack_f > 1.0)
    nan_ch = ~np.isfinite(prepack_f)
    enc = model.cctf_encode(prepack, int(pack_meta.get("encode_mode", 4))).astype(np.float64)
    value16 = np.floor(np.clip(enc, 0.0, 1.0) * 65535.0 + 0.5)
    if max_code is None:
        codes = np.zeros_like(value16)
        round_zero = np.zeros_like(value16, dtype=bool)
        round_max = np.zeros_like(value16, dtype=bool)
    else:
        if bits == 8:
            codes = ((value16.astype(np.int64) * 255 + 32767) // 65535).astype(np.float64)
        else:
            codes = value16
        round_zero = np.isfinite(enc) & (enc > 0.0) & (codes < 0.5)
        round_max = np.isfinite(enc) & (enc < 1.0) & (enc > 0.0) & (
            codes >= float(max_code) - 0.5)
    prepack_neg_px = neg_ch.any(axis=2)
    prepack_gt1_px = gt_ch.any(axis=2)
    pack_block["prepack_loss"] = {
        "negative_channels": int(neg_ch.sum()),
        "negative_pixels": int(prepack_neg_px.sum()),
        "negative_to_zero_channels": int((neg_ch & (rgb_packed == 0)).sum()) if max_code is not None else None,
        "negative_to_black_pixels": int((prepack_neg_px & black_mask).sum()),
        "above_one_channels": int(gt_ch.sum()),
        "above_one_pixels": int(prepack_gt1_px.sum()),
        "above_one_to_max_channels": int((gt_ch & (rgb_packed == max_code)).sum()) if max_code is not None else None,
        "above_one_to_clip_pixels": int((prepack_gt1_px & clip_mask).sum()),
        "nonfinite_channels": int(nan_ch.sum()),
        "rounding_to_zero_channels": int(round_zero.sum()),
        "rounding_to_max_channels": int(round_max.sum()),
    }
    del neg_ch, gt_ch, nan_ch, enc, round_zero, round_max, value16, codes

    # ---- same-coordinate stage attribution -------------------------------
    cam_neg = (flags & np.uint32(0b111)) != 0
    cam_gt1 = (flags & np.uint32(0b111000)) != 0
    cam_cl_lo = (flags & np.uint32(1 << 6)) != 0
    cam_cl_hi = (flags & np.uint32(1 << 7)) != 0
    mat_neg = (flags & np.uint32(0b111 << 8)) != 0
    mat_gt1 = (flags & np.uint32(0b111 << 11)) != 0
    mat_cl_lo = (flags & np.uint32(1 << 14)) != 0
    mat_cl_hi = (flags & np.uint32(1 << 15)) != 0
    same = {
        "raw_saturated_pixels": int(raw_at_white.sum()),
        "raw_saturated_to_clip": int((raw_at_white & clip_mask).sum()),
        "raw_saturated_to_black": int((raw_at_white & black_mask).sum()),
        "raw_saturated_to_zero_any": int((raw_at_white & zero_any).sum()),
        "raw_below_black_pixels": int(raw_below_black.sum()),
        "raw_below_black_to_black": int((raw_below_black & black_mask).sum()),
        "recovered_used_pixels": int(rec_used.sum()),
        "recovered_used_to_clip": int((rec_used & clip_mask).sum()),
        "recovered_used_to_black": int((rec_used & black_mask).sum()),
        "recovered_used_source": "cpu_raw_bayer_and_highlight",
        "camera_negative_pixels": int(cam_neg.sum()),
        "camera_negative_to_black": int((cam_neg & black_mask).sum()),
        "camera_above_one_pixels": int(cam_gt1.sum()),
        "camera_above_one_to_clip": int((cam_gt1 & clip_mask).sum()),
        "camera_clamped_low_pixels": int(cam_cl_lo.sum()),
        "camera_clamped_low_to_black": int((cam_cl_lo & black_mask).sum()),
        "camera_clamped_high_pixels": int(cam_cl_hi.sum()),
        "camera_clamped_high_to_clip": int((cam_cl_hi & clip_mask).sum()),
        "matrix_negative_pixels": int(mat_neg.sum()),
        "matrix_negative_to_black": int((mat_neg & black_mask).sum()),
        "matrix_above_one_pixels": int(mat_gt1.sum()),
        "matrix_above_one_to_clip": int((mat_gt1 & clip_mask).sum()),
        "matrix_clamped_low_pixels": int(mat_cl_lo.sum()),
        "matrix_clamped_low_to_black": int((mat_cl_lo & black_mask).sum()),
        "matrix_clamped_high_pixels": int(mat_cl_hi.sum()),
        "matrix_clamped_high_to_clip": int((mat_cl_hi & clip_mask).sum()),
        "prepack_negative_pixels": int(prepack_neg_px.sum()),
        "prepack_negative_to_black": int((prepack_neg_px & black_mask).sum()),
        "prepack_above_one_pixels": int(prepack_gt1_px.sum()),
        "prepack_above_one_to_clip": int((prepack_gt1_px & clip_mask).sum()),
        "final_clip_pixels": int(clip_mask.sum()),
        "final_black_pixels": int(black_mask.sum()),
        "final_zero_any_pixels": int(zero_any.sum()),
    }
    if grade_flags is not None:
        gneg = (grade_flags & np.uint32(0b111)) != 0
        ggt1 = (grade_flags & np.uint32(0b111 << 3)) != 0
        gcl_lo = (grade_flags & np.uint32(1 << 6)) != 0
        gcl_hi = (grade_flags & np.uint32(1 << 7)) != 0
        g_all_zero = (grade_flags & np.uint32(1 << 10)) != 0
        same.update({
            "grade_pre_negative_pixels": int(gneg.sum()),
            "grade_pre_negative_to_black": int((gneg & black_mask).sum()),
            "grade_pre_above_one_pixels": int(ggt1.sum()),
            "grade_pre_above_one_to_clip": int((ggt1 & clip_mask).sum()),
            "grade_clamped_low_pixels": int(gcl_lo.sum()),
            "grade_clamped_low_to_black": int((gcl_lo & black_mask).sum()),
            "grade_clamped_high_pixels": int(gcl_hi.sum()),
            "grade_clamped_high_to_clip": int((gcl_hi & clip_mask).sum()),
            "grade_post_all_zero_pixels": int(g_all_zero.sum()),
            "grade_post_all_zero_to_final_black": int((g_all_zero & black_mask).sum()),
        })
        grade_stage_counts = {
            "grade_clamp_low": int(gcl_lo.sum()),
            "grade_clamp_high": int(gcl_hi.sum()),
            "grade_pre_negative": int(gneg.sum()),
            "grade_pre_above_one": int(ggt1.sum()),
        }
    else:
        grade_stage_counts = {
            "grade_clamp_low": 0, "grade_clamp_high": 0,
            "grade_pre_negative": int((grade_rgb < 0).any(axis=2).sum()),
            "grade_pre_above_one": int((grade_rgb > 1).any(axis=2).sum()),
        }

    # ---- first loss ------------------------------------------------------
    stages = {
        "raw_below_black_clamp": int(raw_below_black.sum()),
        "highlight_recovered_at_one_compat": int(hl_block.get("recovered_at_one", 0)) if not headroom else 0,
        "demosaic_camera_clamp": int((cam_cl_lo | cam_cl_hi).sum()),
        "demosaic_matrix_clamp": int((mat_cl_lo | mat_cl_hi).sum()),
        "grade_clamp": int((grade_stage_counts["grade_clamp_low"] + grade_stage_counts["grade_clamp_high"])),
        "grade_quantize16": int(grade_block["flags"]["quantized16"]) if grade_block["flags"] else 0,
        "pack_clamp": int(pack_block["prepack_loss"]["negative_channels"] +
                          pack_block["prepack_loss"]["above_one_channels"] +
                          pack_block["prepack_loss"]["nonfinite_channels"]),
        "pack_rounding_boundary": int(pack_block["prepack_loss"]["rounding_to_zero_channels"] +
                                      pack_block["prepack_loss"]["rounding_to_max_channels"]),
    }
    order_clamp = ["raw_below_black_clamp", "highlight_recovered_at_one_compat",
                   "demosaic_camera_clamp", "demosaic_matrix_clamp", "grade_clamp",
                   "pack_clamp", "pack_rounding_boundary"]
    order_loss = ["raw_below_black_clamp", "highlight_recovered_at_one_compat",
                  "demosaic_camera_clamp", "demosaic_matrix_clamp", "grade_clamp",
                  "grade_quantize16", "pack_clamp", "pack_rounding_boundary"]
    first_stage = next((name for name in order_clamp if stages[name] > 0), None)
    first_loss_stage = next((name for name in order_loss if stages[name] > 0), None)
    attribution = {
        "raw_saturated": int(raw_at_white.sum()),
        "raw_below_black": int(raw_below_black.sum()),
        "demosaic_camera_clamp": stages["demosaic_camera_clamp"],
        "demosaic_matrix_clamp": stages["demosaic_matrix_clamp"],
        "grade_clamp": stages["grade_clamp"],
        "pack_clamp": stages["pack_clamp"],
    }
    first_clip_order = [name for name in order_loss if _stage_to_same(name, "clip")]
    first_black_order = [name for name in order_loss if _stage_to_same(name, "black")]
    first_clip_stage = next((name for name in first_clip_order
                             if same.get(_stage_to_same(name, "clip"), 0) > 0), None)
    first_black_stage = next((name for name in first_black_order
                              if same.get(_stage_to_same(name, "black"), 0) > 0), None)
    first_loss = {
        "sensor_saturated_pixels": int(raw_at_white.sum()),
        "stage_event_counts": stages,
        "first_pipeline_clamp_stage": first_stage,
        "first_pipeline_loss_stage": first_loss_stage,
        "first_stage_reaching_final_clip": first_clip_stage,
        "first_stage_reaching_final_black": first_black_stage,
        "stage_counts": attribution,
    }

    # ---- path verification ----------------------------------------------
    path_meta = _json(directory / "path.json") if (directory / "path.json").is_file() else {}
    path_errors = []
    if not path_meta:
        path_errors.append("missing_path_meta")
    else:
        pv = int(path_meta.get("process_version", 0))
        wl = bool(path_meta.get("working_linear", False))
        demosaic_arm = str(path_meta.get("demosaic_arm", "default") or "default")
        output_arm = str(path_meta.get("output_arm", "default") or "default")
        expected_kernel = ("malvar" if demosaic_arm == "malvar" else
                           "rcd" if demosaic_arm == "rcd" else
                           ("rcd" if wl else "malvar"))
        if demosaic_arm not in ("default", "malvar", "rcd"):
            path_errors.append("invalid_demosaic_arm")
        if output_arm not in ("default", "lc_off", "lc_on", "matrix_only"):
            path_errors.append("invalid_output_arm")
        if output_arm in ("lc_off", "lc_on") and not wl and not bool(path_meta.get("export_intent", False)):
            path_errors.append("output_arm_preview_lc_not_applicable")
        if demosaic_meta.get("kernel") != expected_kernel:
            path_errors.append("demosaic_kernel_arm_mismatch")
        if (pv == 2) != wl:
            path_errors.append("process_version_working_linear_mismatch")
        if int(path_meta.get("call", 1)) != 1:
            warnings.append("multiple_requests_in_process")
        if int(path_meta.get("proof_long_edge", 0)) != 0:
            warnings.append("proof_request_stages_not_supported")
        if int(path_meta.get("geometry_steps", 0)) != 0:
            path_errors.append("geometry_not_empty")
        if int(path_meta.get("local_layers", 0)) != 0:
            path_errors.append("local_layers_not_supported")
        if bool(path_meta.get("look_lut", False)):
            path_errors.append("look_lut_not_supported")
        if wl:
            if path_meta.get("grade_kernel") != "spk_view_grade_linear":
                path_errors.append("pv2_grade_kernel_mismatch")
            if not path_meta.get("source_linear", False):
                path_errors.append("pv2_source_linear_mismatch")
        else:
            if path_meta.get("grade_kernel") not in ("spk_view_grade", "spk_view_grade_float"):
                path_errors.append("pv1_grade_kernel_mismatch")
            if path_meta.get("source_linear", False):
                path_errors.append("pv1_source_linear_mismatch")
            if path_meta.get("no_film") and int(path_meta.get("print_c", 0)) == 3:
                if path_meta.get("grade_kernel") != "spk_view_grade_float":
                    path_errors.append("pv1_no_film_grade_kernel_mismatch")
                if not print_block.get("present", False):
                    path_errors.append("pv1_no_film_print_stage_missing")
        if output_arm == "matrix_only":
            if path_meta.get("gamut_applied", False):
                path_errors.append("matrix_only_gamut_present")
            if not path_meta.get("matrix_applied", False):
                path_errors.append("matrix_only_matrix_missing")
            if cam16_block["present"]:
                path_errors.append("matrix_only_cam16_present")
        elif output_arm in ("lc_off", "lc_on"):
            if not path_meta.get("gamut_applied", False):
                path_errors.append("output_arm_gamut_missing")
            if not cam16_block["present"]:
                path_errors.append("output_arm_cam16_missing")
            want_lc = output_arm == "lc_on"
            if bool(path_meta.get("lightness_compression_active", False)) != want_lc:
                path_errors.append("output_arm_lightness_mismatch")
        else:
            if wl:
                if not path_meta.get("gamut_applied", False):
                    path_errors.append("pv2_gamut_missing")
                if not path_meta.get("lightness_compression_active", False):
                    path_errors.append("pv2_lightness_compression_missing")
            elif path_meta.get("gamut_applied", False):
                if path_meta.get("lightness_compression_active", False):
                    path_errors.append("pv1_gamut_lightness_should_be_off")
                if not cam16_block["present"]:
                    path_errors.append("pv1_gamut_stage_missing")
            else:
                if path_meta.get("export_intent", False):
                    path_errors.append("pv1_export_without_gamut")
        if path_meta.get("matrix_applied", False) != matrix_block["present"]:
            path_errors.append("matrix_stage_presence_mismatch")
        if path_meta.get("gamut_applied", False) != cam16_block["present"]:
            path_errors.append("cam16_stage_presence_mismatch")
        if demosaic_block["rcd"] and not hl_block["present"]:
            warnings.append("highlight_stage_missing_for_rcd")
    path_block = dict(path_meta)
    if bool(path_meta.get("gamut_applied", False)):
        path_block["lightness_compression_active"] = bool(
            path_meta.get("lightness_compression_active", False))
        path_block["lightness_compression_applicable"] = True
        path_block["lightness_compression_status"] = (
            "on" if path_block["lightness_compression_active"] else "off")
    else:
        path_block["lightness_compression_active"] = None
        path_block["lightness_compression_applicable"] = False
        path_block["lightness_compression_status"] = "not_applicable"
    path_block["path_errors"] = path_errors
    path_block["path_ok"] = len(path_errors) == 0
    grade_block["adjustments"] = path_meta.get("adjustments")

    # ---- equivalence -----------------------------------------------------
    equivalence = {
        "pack_model_ok": model_ok,
        "pack_model": pack_block.get("pack_model"),
        "print_oetf": {
            "present": print_block.get("present", False),
            "max_abs_diff": print_block.get("oetf_max_abs_diff"),
            "close": print_block.get("oetf_close"),
        },
        "malvar_oracle": None,
        "actual_output": None,
    }
    if verify_model and demosaic_meta.get("kernel") == "malvar" and out_w * out_h <= 2_000_000:
        oracle = model.malvar_oracle(raw, dict(meta, scale=scale), headroom,
                                     bool(meta.get("half_size", False)))
        diff = np.abs(oracle - demosaic_rgb)
        max_abs = float(diff.max()) if diff.size else 0.0
        equivalence["malvar_oracle"] = {
            "pixels": int(out_w * out_h),
            "max_abs_diff": max_abs,
            "close": bool(max_abs <= 2e-5),
        }
        del oracle, diff
    packed_digest = _sha256_file(pack_path)
    if actual_sha256 is not None:
        equivalence["actual_output"] = {
            "method": "hash",
            "match": packed_digest == actual_sha256.lower(),
        }
    if actual_bytes is not None:
        actual = Path(actual_bytes).read_bytes()
        raw_packed = pack_path.read_bytes()
        if channels == 4 and len(actual) == pw * ph * 3 * (bits // 8):
            # Compare RGB planes only for an RGBA16 render_view payload.
            item = np.dtype("<u2") if bits == 16 else np.dtype("u1")
            arr = np.frombuffer(raw_packed, dtype=item).reshape(ph, pw, 4)[..., :3]
            raw_packed = arr.tobytes()
        equivalence["actual_output"] = {
            "method": "bytes",
            "match": raw_packed == actual,
            "bytes": len(actual),
        }

    summary = {
        "tool": "raw03a",
        "schema": 1,
        "run": run,
        "active_area": active_area,
        "raw": raw_block,
        "highlight": hl_block,
        "demosaic": demosaic_block,
        "print": print_block,
        "grade": grade_block,
        "matrix": matrix_block,
        "cam16": cam16_block,
        "pack": pack_block,
        "same_coordinate": same,
        "first_loss": first_loss,
        "path": path_block,
        "equivalence": equivalence,
        "checks": {
            "errors": errors,
            "warnings": warnings,
            "ok": len(errors) == 0 and len(path_errors) == 0 and model_ok is not False,
        },
    }
    masks = {
        "clip": clip_mask,
        "black": black_mask,
        "pixels": pw * ph,
    }
    return summary, masks


def load_packed_rgb(directory):
    directory = Path(directory)
    pack_meta = _json(directory / "pack.json")
    bits = int(pack_meta["bits"])
    channels = int(pack_meta["channels"])
    pw, ph = int(pack_meta["w"]), int(pack_meta["h"])
    ext = {16: "u16", 8: "u8"}.get(bits, "f32")
    if bits == 16:
        packed = np.fromfile(directory / f"packed.{ext}", dtype="<u2")
    elif bits == 8:
        packed = np.fromfile(directory / f"packed.{ext}", dtype="u1")
    else:
        packed = np.fromfile(directory / f"packed.{ext}", dtype="<f4")
    if packed.size != pw * ph * channels:
        raise ValueError("packed stage shape mismatch")
    return packed.reshape(ph, pw, channels)[..., :3]


def _stage_to_same(name: str, kind: str) -> str:
    table = {
        "raw_below_black_clamp": f"raw_below_black_to_{kind}",
        "highlight_recovered_at_one_compat": f"recovered_used_to_{kind}",
        "demosaic_camera_clamp": f"camera_clamped_low_to_{kind}"
        if kind == "black" else "camera_clamped_high_to_clip",
        "demosaic_matrix_clamp": f"matrix_clamped_low_to_{kind}"
        if kind == "black" else "matrix_clamped_high_to_clip",
        "grade_clamp": f"grade_clamped_low_to_{kind}"
        if kind == "black" else "grade_clamped_high_to_clip",
        "grade_quantize16": "",
        "pack_clamp": f"prepack_negative_to_{kind}"
        if kind == "black" else "prepack_above_one_to_clip",
        "pack_rounding_boundary": "",
    }
    return table.get(name, "")


def compare_pair(left_masks, right_masks, left_packed, right_packed, *, variable=""):
    lp, rp = left_packed, right_packed
    if lp.shape != rp.shape:
        raise ValueError("comparison shape mismatch")
    l_clip, r_clip = left_masks["clip"], right_masks["clip"]
    l_black, r_black = left_masks["black"], right_masks["black"]
    diff = np.abs(lp.astype(np.int32) - rp.astype(np.int32))
    changed = (diff != 0).any(axis=2)
    total = int(lp.shape[0] * lp.shape[1])
    out = {
        "variable": variable,
        "pixels": total,
        "left": {
            "clip_pixels": int(l_clip.sum()), "clip_ratio": _ratio(int(l_clip.sum()), total),
            "black_pixels": int(l_black.sum()), "black_ratio": _ratio(int(l_black.sum()), total),
        },
        "right": {
            "clip_pixels": int(r_clip.sum()), "clip_ratio": _ratio(int(r_clip.sum()), total),
            "black_pixels": int(r_black.sum()), "black_ratio": _ratio(int(r_black.sum()), total),
        },
        "same_coordinate": {
            "clip_both": int((l_clip & r_clip).sum()),
            "clip_left_only": int((l_clip & ~r_clip).sum()),
            "clip_right_only": int((~l_clip & r_clip).sum()),
            "black_both": int((l_black & r_black).sum()),
            "black_left_only": int((l_black & ~r_black).sum()),
            "black_right_only": int((~l_black & r_black).sum()),
            "changed_pixels": int(changed.sum()),
            "changed_ratio": _ratio(int(changed.sum()), total),
            "max_abs_code_diff": int(diff.max()) if diff.size else 0,
        },
        "clip_delta_right_minus_left": int(r_clip.sum() - l_clip.sum()),
        "black_delta_right_minus_left": int(r_black.sum() - l_black.sum()),
    }
    if variable == "raw_mode":
        out["reversible_candidates"] = {
            "clip_recovered_by_right": out["same_coordinate"]["clip_left_only"],
            "clip_added_by_right": out["same_coordinate"]["clip_right_only"],
            "black_added_by_right": out["same_coordinate"]["black_right_only"],
        }
    elif variable == "process_version":
        out["reversible_candidates"] = {
            "clip_removed_by_right": out["same_coordinate"]["clip_left_only"],
            "black_added_by_right": out["same_coordinate"]["black_right_only"],
        }
    elif variable == "output_mapping":
        out["reversible_candidates"] = {
            "clip_removed_by_right": out["same_coordinate"]["clip_left_only"],
            "clip_added_by_right": out["same_coordinate"]["clip_right_only"],
            "black_added_by_right": out["same_coordinate"]["black_right_only"],
        }
    del diff, changed
    return out


def validate_summary(summary) -> None:
    """Reject path leakage, oversized arrays and inconsistent counts."""
    text = json.dumps(summary, ensure_ascii=True)
    if len(text.encode("utf-8")) > MAX_SUMMARY_BYTES:
        raise ValueError("summary too large")
    lowered = text.lower()
    for token in ("/users/", "/home/", "\\\\users\\\\",
                  ".arw", ".dng", ".tif", ".tiff", ".png", ".nef", ".cr3"):
        if token in lowered:
            raise ValueError(f"summary leaks local path or source name: {token}")
    if re.search(r"(?<![a-z0-9])[a-z]:[\\/]", lowered):
        raise ValueError("summary leaks a drive-qualified local path")
    if re.search(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", lowered):
        raise ValueError("summary contains a hash-like digest")
    def walk(node, key=None, path=()):
        if isinstance(node, dict):
            if len(node) > 512:
                raise ValueError("summary object too large")
            for child_key, value in node.items():
                if not isinstance(child_key, str):
                    raise ValueError("non-string key")
                lowered_key = child_key.lower()
                if "sha256" in lowered_key or "digest" in lowered_key:
                    raise ValueError("summary contains a digest field")
                walk(value, child_key, (*path, child_key))
        elif isinstance(node, list):
            if len(node) > MAX_LIST:
                raise ValueError("summary list too long")
            for value in node:
                walk(value, key, path)
        elif isinstance(node, float):
            if not math.isfinite(node):
                raise ValueError("non-finite summary number")
        elif isinstance(node, int) and not isinstance(node, bool):
            signed_adjustment = (
                len(path) >= 2 and path[-2] == "adjustments"
                and path[-1] in SIGNED_ADJUSTMENT_KEYS)
            delta = isinstance(key, str) and key.endswith("_delta_right_minus_left")
            if node < 0 and not (delta or signed_adjustment):
                raise ValueError("negative summary count")
    walk(summary)
    if "pack" in summary and summary["pack"].get("pixels"):
        total = summary["pack"]["pixels"]
        clip = summary["pack"].get("pixels_any_channel_at_max")
        black = summary["pack"].get("pixels_all_channels_zero")
        if clip is not None and clip > total:
            raise ValueError("clip count exceeds pixels")
        if black is not None and black > total:
            raise ValueError("black count exceeds pixels")
        if clip is not None and summary["pack"].get("clip_ratio") is not None:
            if abs(summary["pack"]["clip_ratio"] - clip / total) > 1e-9:
                raise ValueError("clip ratio mismatch")
    if "checks" in summary and "path" in summary:
        if summary["checks"].get("ok") and (
                summary["checks"].get("errors") or summary["path"].get("path_errors")):
            raise ValueError("ok summary carries errors")
