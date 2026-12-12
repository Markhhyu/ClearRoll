#!/usr/bin/env python3
"""Deterministic synthetic fixtures for the WP-3I independent verification (t5).

Every byte written here is reproducible: no timestamps, no random numbers, no
external files. The fixture *specification* (matrices, illuminants, opcode
parameters, profile tables) is frozen in `SPEC` below and is re-implemented a
second time, independently, in `engine/tests/wp3i_math_verify.cpp` (the C++
suite recomputes the reference values from the same numbers and compares them
with the engine's parsed/derived results).

Sources for the fixture numbers:
  * ColorMatrix1 is LibRaw 0.22.3's `adobe_coeff` table entry for "ILCE-7M4"
    (`src/tables/colordata.cpp`, 1024-scaled). That table is an open-source
    reconstruction, not a vendor measurement: marked `estimated` in the design.
  * ColorMatrix2 is a deterministic warm-light variant (row 0 * 1.02, row 2 *
    0.97); no camera was measured for it. Marked `estimated`.
  * CalibrationIlluminant codes and the DNG tag numbers are DNG 1.7 /
    `dng_tag_codes.h` values; the opcode payloads are DNG 1.7 chapter 7.
  * Profile table dimensions/orders follow DNG 1.7 (value outer, hue middle,
    saturation inner) and the SDK `skipSat0` variant.

Usage:
    py -3 engine/tests/wp3i_fixtures.py --out build/wp3i/t5-verify/fixtures
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
from pathlib import Path

# ---------------------------------------------------------------------------
# Frozen fixture specification (shared with wp3i_math_verify.cpp).

A7IV_CM1 = [
    (7460, 1024), (-2365, 1024), (-588, 1024),
    (-5687, 1024), (13442, 1024), (2474, 1024),
    (-624, 1024), (1156, 1024), (6584, 1024),
]
A7IV_CM2 = [
    (7609, 1024), (-2365, 1024), (-588, 1024),
    (-5687, 1024), (13442, 1024), (2474, 1024),
    (-624, 1024), (1156, 1024), (6386, 1024),
]
ILLUMINANT_STANDARD_LIGHT_A = 17   # 2850 K
ILLUMINANT_D65 = 21                # 6500 K
ILLUMINANT_UNKNOWN = 255           # not in the SDK temperature table

# CameraCalibration is optional in DNG and defaults to identity. The fixtures
# spell it out because LibRaw leaves its `dng_color[].calibration` array at
# zero when the tag is absent, so a DNG without it is a separate regression
# fixture (`no_calibration.dng`) rather than the normal dual-illuminant case.
IDENTITY_CAL = [(1, 1), (0, 1), (0, 1),
                (0, 1), (1, 1), (0, 1),
                (0, 1), (0, 1), (1, 1)]

# ForwardMatrix fixtures (camera -> XYZ, rows sum to 1 before the SDK's
# `NormalizeForwardMatrix` rescales them to FM * (1,1,1) == PCStoXYZ). The
# numbers are synthetic construction fixtures, not a camera measurement; they
# only exercise the ForwardMatrix branch.
FM1 = [
    (600, 1000), (300, 1000), (100, 1000),
    (200, 1000), (700, 1000), (100, 1000),
    (50, 1000), (150, 1000), (800, 1000),
]
FM2 = [
    (590, 1000), (300, 1000), (110, 1000),
    (210, 1000), (690, 1000), (100, 1000),
    (60, 1000), (140, 1000), (800, 1000),
]

# Deterministic profile tables. `profile_table` enumerates H*S*V entries in the
# SDK order: value outer, hue middle, saturation inner, three floats each.
def profile_table(h: int, s: int, v: int, kind: str) -> list[float]:
    out: list[float] = []
    for vv in range(v):
        for hh in range(h):
            for ss in range(s):
                if kind == "hs1":
                    hue = 8.0 * math.sin((hh + 1) * 0.7 + ss * 0.3)
                    sat = 0.85 + 0.05 * ss + 0.02 * hh
                    val = 1.0
                elif kind == "hs2":
                    hue = 3.0 * math.cos((hh + 1) * 0.9 - ss * 0.4)
                    sat = 0.95 + 0.02 * ss
                    val = 1.0
                elif kind == "look":
                    hue = -6.0 + 3.0 * hh
                    sat = 1.0 + 0.02 * ss
                    val = 1.0
                elif kind == "srgb":
                    hue = 10.0 * (hh - 1.5)
                    sat = 0.9 + 0.05 * ss
                    val = 0.95 + 0.05 * vv
                elif kind == "skip":
                    hue = 5.0 * hh
                    sat = 1.0
                    val = 1.0 + 0.1 * ss
                elif kind == "zero":
                    hue, sat, val = 0.0, 1.0, 1.0
                else:
                    raise ValueError(kind)
                out.extend((hue, sat, val))
    return out


def skip_sat0_table(h: int, s: int, v: int, kind: str) -> list[float]:
    """The same table with the sat=0 row omitted (SDK `skipSat0` layout)."""
    full = profile_table(h, s, v, kind)
    out: list[float] = []
    for vv in range(v):
        for hh in range(h):
            for ss in range(1, s):
                at = ((vv * h + hh) * s + ss) * 3
                out.extend(full[at : at + 3])
    return out


SPEC = {
    "cm1": A7IV_CM1,
    "cm2": A7IV_CM2,
    "illuminant1": ILLUMINANT_STANDARD_LIGHT_A,
    "illuminant2": ILLUMINANT_D65,
    "profile_hs_dims": [6, 4, 1],
    "profile_hs": profile_table(6, 4, 1, "hs1"),
    "profile_hs2": profile_table(6, 4, 1, "hs2"),
    "profile_look_dims": [5, 3, 1],
    "profile_look": profile_table(5, 3, 1, "look"),
    "profile_srgb_dims": [4, 3, 2],
    "profile_srgb": profile_table(4, 3, 2, "srgb"),
    "profile_skip_dims": [3, 3, 1],
    "profile_skip_full": profile_table(3, 3, 1, "skip"),
    "profile_zero_dims": [3, 2, 1],
    "profile_zero": profile_table(3, 2, 1, "zero"),
    "opcode_warp": {"k": [1.0, -0.08, 0.02, 0.0], "tangential": [0.0, 0.0],
                    "center_h": 0.5, "center_v": 0.5},
    "opcode_vignette": {"k": [0.35, -0.08, 0.02, 0.0, 0.0],
                        "center_h": 0.5, "center_v": 0.5},
}

# ---------------------------------------------------------------------------
# TIFF writing (classic little-endian, one IFD0, no extra IFDs).

U16 = 3
U32 = 4
SRATIONAL = 10
RATIONAL = 5
FLOAT = 11
BYTE = 1
ASCII = 2


class Tag:
    __slots__ = ("tag", "kind", "count", "data")

    def __init__(self, tag: int, kind: int, count: int, data: bytes):
        self.tag, self.kind, self.count, self.data = tag, kind, count, data


def _srationals(values):
    return b"".join(struct.pack("<ii", n, d) for n, d in values)


def _rationals(values):
    return b"".join(struct.pack("<II", n, d) for n, d in values)


def _u32s(values):
    return struct.pack("<" + "I" * len(values), *values)


def _u16s(values):
    return struct.pack("<" + "H" * len(values), *values)


def _floats(values):
    return struct.pack("<" + "f" * len(values), *values)


def _ascii(text: str) -> bytes:
    return text.encode("ascii") + b"\0"


def make_tiff(tags: list[Tag]) -> bytes:
    tags = sorted(tags, key=lambda t: t.tag)
    out = bytearray(b"II*\x00" + struct.pack("<I", 8))
    out += struct.pack("<H", len(tags))
    data_at = 8 + 2 + 12 * len(tags) + 4
    extra = bytearray()
    offsets = []
    for tag in tags:
        if len(tag.data) <= 4:
            offsets.append(None)
        else:
            offsets.append(data_at + len(extra))
            extra += tag.data
            if len(extra) % 2:
                extra += b"\0"
    for tag, offset in zip(tags, offsets):
        out += struct.pack("<HHI", tag.tag, tag.kind, tag.count)
        if offset is None:
            out += tag.data.ljust(4, b"\0")
        else:
            out += struct.pack("<I", offset)
    out += struct.pack("<I", 0)
    out += extra
    return bytes(out)


# ---------------------------------------------------------------------------
# DNG writer. A small uncompressed RGGB CFA image; the tags are the subset
# LibRaw 0.22.3's DNG path reads (verified against `metadata/tiff.cpp`).

def write_dng(
    path: Path,
    *,
    cm1=A7IV_CM1,
    cm2=None,
    illuminant1=ILLUMINANT_STANDARD_LIGHT_A,
    illuminant2=None,
    fm1=None,
    fm2=None,
    cal1=None,
    cal2=None,
    analog_balance=None,
    as_shot_neutral=None,
    opcode_lists=(None, None, None),
    profile=None,
    rggb16=None,
    width=64,
    height=48,
) -> None:
    tags: list[Tag] = []
    tags.append(Tag(254, U32, 1, _u32s([0])))
    tags.append(Tag(256, U32, 1, _u32s([width])))
    tags.append(Tag(257, U32, 1, _u32s([height])))
    tags.append(Tag(258, U16, 1, _u16s([16])))
    tags.append(Tag(259, U16, 1, _u16s([1])))          # uncompressed
    tags.append(Tag(262, U16, 1, _u16s([32803])))      # CFA
    tags.append(Tag(271, ASCII, len(_ascii("Synthetic")), _ascii("Synthetic")))
    tags.append(Tag(272, ASCII, len(_ascii("WP3I Fixture")), _ascii("WP3I Fixture")))
    tags.append(Tag(273, U32, 1, _u32s([0])))          # strip offset, patched below
    tags.append(Tag(277, U16, 1, _u16s([1])))
    tags.append(Tag(278, U32, 1, _u32s([height])))
    tags.append(Tag(279, U32, 1, _u32s([width * height * 2])))
    tags.append(Tag(284, U16, 1, _u16s([1])))
    tags.append(Tag(33421, U16, 2, _u16s([2, 2])))
    tags.append(Tag(33422, BYTE, 4, bytes([0, 1, 1, 2])))   # RGGB
    tags.append(Tag(50706, BYTE, 4, bytes([1, 4, 0, 0])))   # DNGVersion 1.4
    tags.append(Tag(50707, BYTE, 4, bytes([1, 1, 0, 0])))
    tags.append(Tag(50708, ASCII, len(_ascii("Synthetic WP3I")), _ascii("Synthetic WP3I")))
    tags.append(Tag(50711, U16, 1, _u16s([1])))             # CFALayout
    tags.append(Tag(50714, U32, 1, _u32s([0])))             # BlackLevel
    tags.append(Tag(50717, U32, 1, _u32s([65535])))         # WhiteLevel
    tags.append(Tag(50719, U32, 2, _u32s([0, 0])))          # DefaultCropOrigin
    tags.append(Tag(50720, U32, 2, _u32s([width, height]))) # DefaultCropSize
    if cm1 is not None:
        tags.append(Tag(50721, SRATIONAL, 9, _srationals(cm1)))
        tags.append(Tag(50778, U16, 1, _u16s([illuminant1])))
    if cm2 is not None:
        tags.append(Tag(50722, SRATIONAL, 9, _srationals(cm2)))
        if illuminant2 is not None:
            tags.append(Tag(50779, U16, 1, _u16s([illuminant2])))
    if fm1 is not None:
        tags.append(Tag(50964, SRATIONAL, 9, _srationals(fm1)))
    if fm2 is not None:
        tags.append(Tag(50965, SRATIONAL, 9, _srationals(fm2)))
    if cal1 is not None:
        tags.append(Tag(50723, SRATIONAL, 9, _srationals(cal1)))
    if cal2 is not None:
        tags.append(Tag(50724, SRATIONAL, 9, _srationals(cal2)))
    if analog_balance is not None:
        tags.append(Tag(50727, RATIONAL, 3, _rationals(analog_balance)))
    # AsShotNeutral is not optional in practice: LibRaw derives `cam_mul` from
    # it, and `capture_source_metadata()` rejects a RAW whose red/blue
    # multipliers stay at zero. DNG's own default is (1,1,1).
    if as_shot_neutral is None:
        as_shot_neutral = [(1, 1), (1, 1), (1, 1)]
    tags.append(Tag(50728, RATIONAL, 3, _rationals(as_shot_neutral)))
    for index, payload in enumerate(opcode_lists):
        if payload is not None:
            tag = (51008, 51009, 51022)[index]
            tags.append(Tag(tag, BYTE, len(payload), payload))
    if profile is not None:
        tags.extend(profile_tags(profile))

    # Lay out the IFD first, then patch StripOffsets to the pixel data.
    skeleton = make_tiff(tags)
    pixel_at = 8 + 2 + 12 * len(tags) + 4
    for tag in tags:
        if len(tag.data) > 4:
            pixel_at += len(tag.data) + (len(tag.data) % 2)
    for tag in tags:
        if tag.tag == 273:
            tag.data = _u32s([pixel_at])
            tag.count = 1
    # Rebuild with the same sorted order and identical extra lengths, then write
    # the pixels directly after the IFD data block.
    tags_sorted = sorted(tags, key=lambda t: t.tag)
    # The patched strip offset is inline (4 bytes), so the size of the IFD does
    # not change; make_tiff re-computes the same offsets.
    blob = make_tiff(tags_sorted)
    # make_tiff appends `extra`; the pixel offset it used is the same `pixel_at`
    # only if no inline/extra layout changed. Verify and append.
    assert len(blob) == pixel_at, (len(blob), pixel_at)
    if rggb16 is not None:
        if len(rggb16) != width * height * 2:
            raise ValueError("expected a packed little-endian RGGB16 plane")
        with path.open("wb") as output:
            output.write(blob)
            output.write(rggb16)
        return
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            value = 4096 + ((x * 257 + y * 131) % 56000)
            pixels += struct.pack("<H", value)
    path.write_bytes(blob + bytes(pixels))


def profile_tags(profile: dict) -> list[Tag]:
    """`profile` is a dict of the tags to add (used for DNG-embedded profiles)."""
    tags: list[Tag] = []
    if "name" in profile:
        name = _ascii(profile["name"])
        tags.append(Tag(50936, ASCII, len(name), name))
    if "signature" in profile:
        sig = _ascii(profile["signature"])
        tags.append(Tag(50932, ASCII, len(sig), sig))
    if "illuminant1" in profile:
        tags.append(Tag(50778, U16, 1, _u16s([profile["illuminant1"]])))
    if "illuminant2" in profile:
        tags.append(Tag(50779, U16, 1, _u16s([profile["illuminant2"]])))
    if "hs_dims" in profile:
        tags.append(Tag(50937, U32, 3, _u32s(profile["hs_dims"])))
        tags.append(Tag(50938, FLOAT, len(profile["hs"]), _floats(profile["hs"])))
        if "hs2" in profile:
            tags.append(Tag(50939, FLOAT, len(profile["hs2"]), _floats(profile["hs2"])))
        if "hs_encoding" in profile:
            tags.append(Tag(51107, U32, 1, _u32s([profile["hs_encoding"]])))
    if "look_dims" in profile:
        tags.append(Tag(50981, U32, 3, _u32s(profile["look_dims"])))
        tags.append(Tag(50982, FLOAT, len(profile["look"]), _floats(profile["look"])))
        if "look_encoding" in profile:
            tags.append(Tag(51108, U32, 1, _u32s([profile["look_encoding"]])))
    if profile.get("tone_curve"):
        tags.append(Tag(50940, FLOAT, 4, _floats([0.0, 0.0, 1.0, 1.0])))
    return tags


def write_dcp(path: Path, *, name="Fixture", dims=None, data=None, data2=None,
              encoding=0, look_dims=None, look=None, look_encoding=0,
              tone_curve=False, illuminant1=ILLUMINANT_D65, illuminant2=ILLUMINANT_STANDARD_LIGHT_A,
              dng_version=False) -> None:
    profile = {"name": name, "signature": "com.synthetic.wp3i"}
    if dng_version:
        profile["dng_version"] = True
    profile["illuminant1"] = illuminant1
    profile["illuminant2"] = illuminant2
    if dims is not None:
        profile["hs_dims"] = list(dims)
        profile["hs"] = list(data)
        if data2 is not None:
            profile["hs2"] = list(data2)
        profile["hs_encoding"] = encoding
    if look_dims is not None:
        profile["look_dims"] = list(look_dims)
        profile["look"] = list(look)
        profile["look_encoding"] = look_encoding
    profile["tone_curve"] = tone_curve
    tags = profile_tags(profile)
    if dng_version:
        tags.append(Tag(50706, BYTE, 4, bytes([1, 4, 0, 0])))
    path.write_bytes(make_tiff(tags))


# ---------------------------------------------------------------------------
# DNG opcode payloads (big-endian, DNG 1.7 chapter 7).

def opcode_list(ops) -> bytes:
    out = bytearray(struct.pack(">I", len(ops)))
    for opcode_id, flags, payload in ops:
        out += struct.pack(">IIII", opcode_id, 0x01030000, flags, len(payload))
        out += payload
    return bytes(out)


def warp_payload(planes=1) -> bytes:
    out = bytearray(struct.pack(">I", planes))
    for _ in range(planes):
        for k in SPEC["opcode_warp"]["k"]:
            out += struct.pack(">d", k)
        for t in SPEC["opcode_warp"]["tangential"]:
            out += struct.pack(">d", t)
    out += struct.pack(">d", SPEC["opcode_warp"]["center_h"])
    out += struct.pack(">d", SPEC["opcode_warp"]["center_v"])
    return bytes(out)


def vignette_payload() -> bytes:
    out = bytearray()
    for k in SPEC["opcode_vignette"]["k"]:
        out += struct.pack(">d", k)
    out += struct.pack(">d", SPEC["opcode_vignette"]["center_h"])
    out += struct.pack(">d", SPEC["opcode_vignette"]["center_v"])
    return bytes(out)


# ---------------------------------------------------------------------------
# 16-bit neutral RGB TIFF (untagged -> the host reads linear ProPhoto).

def write_neutral_tiff(path: Path, *, width=8, height=8) -> None:
    value = 32768
    pixels = struct.pack("<" + "H" * (width * height * 3), *([value] * (width * height * 3)))
    entries = [(256, U32, 1, width), (257, U32, 1, height), (258, U16, 3, None),
               (259, U16, 1, 1), (262, U16, 1, 2), (273, U32, 1, None),
               (277, U16, 1, 3), (278, U32, 1, height), (279, U32, 1, len(pixels))]
    ifd_at = 8
    extra_at = ifd_at + 2 + 12 * len(entries) + 4
    bps_at = extra_at
    pix_at = bps_at + 6
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_at))
    out += struct.pack("<H", len(entries))
    for tag, kind, count, value in entries:
        out += struct.pack("<HHI", tag, kind, count)
        if tag == 258:
            out += struct.pack("<I", bps_at)
        elif tag == 273:
            out += struct.pack("<I", pix_at)
        else:
            out += struct.pack("<I", value)
    out += struct.pack("<I", 0)
    out += _u16s([16, 16, 16])
    out += pixels
    path.write_bytes(bytes(out))


# ---------------------------------------------------------------------------

def build(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}

    def record(path: Path) -> None:
        files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()

    dual = out / "dual.dng"
    write_dng(dual, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(dual)

    embedded = out / "embedded.dng"
    write_dng(embedded, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL, width=512, height=384,
              profile={"name": "Embedded HS", "hs_dims": SPEC["profile_hs_dims"],
                       "hs": SPEC["profile_hs"]})
    record(embedded)

    single = out / "single.dng"
    write_dng(single, cm1=A7IV_CM1)
    record(single)

    missing = out / "missing.dng"
    write_dng(missing, cm1=None)
    record(missing)

    equal = out / "equal.dng"
    write_dng(equal, cm2=A7IV_CM1, illuminant2=ILLUMINANT_STANDARD_LIGHT_A,
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(equal)

    same_matrix = out / "same_matrix.dng"
    write_dng(same_matrix, cm2=A7IV_CM1, illuminant2=ILLUMINANT_D65,
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(same_matrix)


    unknown = out / "unknown.dng"
    write_dng(unknown, cm2=A7IV_CM2, illuminant2=ILLUMINANT_UNKNOWN,
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(unknown)

    singular = out / "singular.dng"
    # Non-zero but rank deficient: a row repeats, so LibRaw parses the tag
    # (meaning "matrix present") while `validate()` still has to reject it.
    singular_cm1 = [(1, 1), (0, 1), (0, 1),
                    (0, 1), (1, 1), (0, 1),
                    (1, 1), (0, 1), (0, 1)]
    write_dng(singular, cm1=singular_cm1, cm2=A7IV_CM2,
              illuminant2=ILLUMINANT_D65, cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(singular)

    cal = out / "cal_nonidentity.dng"
    write_dng(cal, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              cal1=[(101, 100), (0, 1), (0, 1), (0, 1), (1, 1), (0, 1),
                    (0, 1), (0, 1), (1, 1)])
    record(cal)

    ab = out / "ab_nonidentity.dng"
    write_dng(ab, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              analog_balance=[(11, 10), (1, 1), (1, 1)],
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(ab)

    forward = out / "forward.dng"
    write_dng(forward, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              fm1=FM1, fm2=FM2, cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(forward)

    # As-shot neutral for a Standard Light A white: CM(2850) * XYZ(A),
    # normalised to the green channel = 1, stored as rationals.
    xyz_a = _xy_to_xyz(0.44757, 0.40745)
    cam_a = _apply(_matrix(A7IV_CM1), xyz_a)
    cam_a = [c / cam_a[1] for c in cam_a]
    warm = out / "dual_warm.dng"
    write_dng(warm, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              as_shot_neutral=[_rational(c) for c in cam_a],
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(warm)


    opcodes = out / "opcodes.dng"
    list1 = opcode_list([(1, 0, warp_payload())])
    list3 = opcode_list([
        (3, 0, vignette_payload()),
        (1, 0, warp_payload()),
        (9, 1, b""),                 # GainMap, optional -> skipped + reported
    ])
    write_dng(opcodes, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              opcode_lists=(list1, None, list3),
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(opcodes)

    required = out / "opcodes_required.dng"
    write_dng(required, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              opcode_lists=(None, None,
                            opcode_list([(8, 0, b"")])),    # MapPolynomial, required
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(required)

    bad = out / "opcodes_bad_payload.dng"
    payload = warp_payload()[:-8]                              # DataSize mismatch
    write_dng(bad, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65,
              opcode_lists=(None, None, opcode_list([(1, 0, payload)])),
              cal1=IDENTITY_CAL, cal2=IDENTITY_CAL)
    record(bad)

    # Regression fixture: no CameraCalibration tags (the DNG default is the
    # identity). The engine currently copies LibRaw's zero array and rejects
    # the file; see the t5 report's finding V-1.
    no_cal = out / "no_calibration.dng"
    write_dng(no_cal, cm2=A7IV_CM2, illuminant2=ILLUMINANT_D65)
    record(no_cal)

    hs = out / "hs.dcp"
    write_dcp(hs, dims=SPEC["profile_hs_dims"], data=SPEC["profile_hs"])
    record(hs)

    hs2 = out / "hs2.dcp"
    write_dcp(hs2, dims=SPEC["profile_hs_dims"], data=SPEC["profile_hs"],
              data2=SPEC["profile_hs2"],
              illuminant1=ILLUMINANT_D65, illuminant2=ILLUMINANT_STANDARD_LIGHT_A)
    record(hs2)

    look = out / "look.dcp"
    write_dcp(look, dims=SPEC["profile_hs_dims"], data=SPEC["profile_hs"],
              look_dims=SPEC["profile_look_dims"], look=SPEC["profile_look"])
    record(look)

    srgb = out / "srgb3d.dcp"
    write_dcp(srgb, dims=SPEC["profile_srgb_dims"], data=SPEC["profile_srgb"],
              encoding=1)
    record(srgb)

    skip = out / "skipsat0.dcp"
    write_dcp(skip, dims=SPEC["profile_skip_dims"],
              data=skip_sat0_table(*SPEC["profile_skip_dims"], "skip"))
    record(skip)

    zero = out / "zero.dcp"
    write_dcp(zero, dims=SPEC["profile_zero_dims"], data=SPEC["profile_zero"])
    record(zero)

    val_only = out / "val_only.dcp"
    val_table = []
    for _ in range(2 * 2 * 1):
        val_table.extend((0.0, 1.0, 1.15))
    write_dcp(val_only, dims=[2, 2, 1], data=val_table)
    record(val_only)

    bad_dims = out / "bad_dims.dcp"
    write_dcp(bad_dims, dims=[3, 2, 1], data=SPEC["profile_zero"][:-1])
    record(bad_dims)

    nan = out / "nan.dcp"
    nan_data = list(SPEC["profile_hs"])
    nan_data[4] = float("nan")
    write_dcp(nan, dims=SPEC["profile_hs_dims"], data=nan_data)
    record(nan)

    not_tiff = out / "not_tiff.dcp"
    not_tiff.write_bytes(b"not a TIFF file\0" * 4)
    record(not_tiff)

    plain = out / "plain_tiff_no_dng.dcp"
    write_dcp(plain, dims=SPEC["profile_hs_dims"], data=SPEC["profile_hs"])
    record(plain)

    tone = out / "tone_only.dcp"
    write_dcp(tone, tone_curve=True)
    record(tone)

    neutral = out / "neutral16.tif"
    write_neutral_tiff(neutral)
    record(neutral)

    manifest = {
        "generator": "engine/tests/wp3i_fixtures.py",
        "note": "deterministic synthetic fixtures; matrices from LibRaw 0.22.3 "
                "adobe_coeff ILCE-7M4 (estimated, not a vendor measurement)",
        "sha256": dict(sorted(files.items())),
        "spec": {
            "cm1": [n / d for n, d in A7IV_CM1],
            "cm2": [n / d for n, d in A7IV_CM2],
            "illuminant1": ILLUMINANT_STANDARD_LIGHT_A,
            "illuminant2": ILLUMINANT_D65,
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _matrix(rationals):
    return [[rationals[r * 3 + c][0] / rationals[r * 3 + c][1] for c in range(3)]
            for r in range(3)]


def _apply(m, v):
    return [sum(m[r][c] * v[c] for c in range(3)) for r in range(3)]


def _xy_to_xyz(x, y):
    return [x / y, 1.0, (1.0 - x - y) / y]


def _rational(value: float, limit: int = 65535) -> tuple[int, int]:
    """A positive rational approximation (numerator, denominator <= limit)."""
    best = (round(value * limit), limit)
    from math import gcd
    g = gcd(best[0], best[1]) or 1
    return best[0] // g, best[1] // g


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest = build(args.out)
    print(json.dumps({"fixtures": len(manifest["sha256"]), "out": str(args.out)}))


if __name__ == "__main__":
    main()
