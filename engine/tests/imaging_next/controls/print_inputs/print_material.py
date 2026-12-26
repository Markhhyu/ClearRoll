"""Synthetic RGB16/RGGB16 source, EV grid and output profile contracts for the full frame."""

import datetime
import functools
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / d) for d in ("print_baseline", "dcp_path")]
import dcp_evidence as evidence
import dcp_fixture as dng
import print_baseline as base
from print_checks import H, W, fields, old, require

ck, wire = base.ck, base.wire
SPACES = {"srgb": "sRGB", "display-p3": "Display P3"}
EV = {"Z": 0, "K": 1.5, "P": 0.05, "U": 1, "D": -1}
GRIDS = "KPUD"
DNG_SHA = "d1333b6bfdc9c5299cd51203d60fbe31dc670fec7a40f69c034c487e765600fe"
P3_SHA = "3dfd223f7d08a86d2f60a1403085098696a400a181fd600f632012063219ab6c"
DECODE = {
    "raw_mode": "compatible16",
    "half_size": False,
    "white_balance": {"mode": "as_shot"},
    "lens_correction": False,
    "lens_opcodes": "ignore",
    "color_calibration": "decoder",
    "input_color_space_override": "auto",
}


def png_codes(data):
    """The old writer has a single, unfiltered IDAT and no profile."""
    require(data[:8] == b"\x89PNG\r\n\x1a\n", "PNG signature")
    offset = 8
    parts = {}
    for name in (b"IHDR", b"IDAT", b"IEND"):
        size, tag = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + size
        require(
            tag == name and zlib.crc32(data[offset + 4 : end]) == struct.unpack_from(">I", data, end)[0],
            "PNG chunk or CRC",
        )
        parts[name] = data[offset + 8 : end]
        offset = end + 4
    require(
        offset == len(data)
        and not parts[b"IEND"]
        and parts[b"IHDR"] == struct.pack(">IIBBBBB", W, H, 16, 2, 0, 0, 0),
        "PNG layout",
    )
    rows = np.frombuffer(zlib.decompress(parts[b"IDAT"]), "u1").reshape(H, W * 6 + 1)
    require(not rows[:, 0].any(), "PNG filtering")
    rgb = rows[:, 1:].view(">u2").reshape(H, W, 3)
    yy, xx = np.indices((H, W))
    grey = 22000 + 60 * xx + 30 * yy
    grey[42:118, 45:110] = 30000
    expected = np.repeat(grey[:, :, None], 3, axis=2)
    expected[:20, -30:, 0] = 60000
    require(np.array_equal(rgb, expected), "PNG chart")
    return rgb


@functools.lru_cache(maxsize=2)
def fixture(kind):
    png = old.fixture()
    rgb = png_codes(png)
    if kind == "png":
        return png
    require(kind == "dng", "fixture kind")
    yy, xx = np.indices((H, W))
    cfa = rgb[yy, xx, yy % 2 + xx % 2].astype("<u2").tobytes()
    sink = dng.Sink()
    dng.wp.write_dng(
        sink, width=W, height=H, rggb16=cfa, cal1=dng.wp.IDENTITY_CAL, as_shot_neutral=[(1, 1)] * 3
    )
    raw = sink.getvalue()
    require(old.digest(raw) == DNG_SHA, "unregistered Bayer fixture")
    tags = dng.ifd(raw)
    require(
        [tags[t] for t in (271, 272, 50708)]
        == [(2, b"Synthetic\0"), (2, b"WP3I Fixture\0"), (2, b"Synthetic WP3I\0")],
        "DNG labels",
    )
    require(
        tags[33422] == (1, b"\0\1\1\2")
        and tags[50728] == (5, struct.pack("<6I", *([1] * 6)))
        and tags[50723] == (10, struct.pack("<18i", *(v for i in range(9) for v in (int(i % 4 == 0), 1))))
        and not set(tags).intersection({50722, 50779, 50937, 50981, 51008, 51009, 51022}),
        "DNG controls",
    )
    for t, value in ((256, W), (257, H), (278, H), (279, len(cfa)), (50714, 0), (50717, 65535)):
        require(tags[t] == (4, struct.pack("<I", value)), "DNG dimensions or levels")
    require(raw[struct.unpack("<I", tags[273][1])[0] :] == cfa, "DNG sample order")
    require(
        tags[50778] == (3, struct.pack("<H", 17))
        and tags[50719] == (4, bytes(8))
        and tags[50720] == (4, struct.pack("<II", W, H)),
        "DNG illuminant and crop",
    )
    return raw


def opened(info, kind):
    if kind == "png":
        ck.opened(info)
        raw_config = None
    else:
        # Retain the RAW-04 G0 protocol, but no RAW-04 table, fixture size or recipe.
        fields(
            info,
            {
                "kind": "raw",
                "width": W,
                "height": H,
                "full_resolution": True,
                "process_version": 2,
                "output_color_space": "ProPhoto RGB",
            },
            "DNG input",
        )
        require("input_profile" not in info, "DNG profile override")
        fields(info["detected_input"], dict(ck.ENCODING, input_color_space_source="caller"), "DNG")
        fields(info["params"], ck.EXPECTED, "DNG params")
        fields(info["timings_ms"], {"prefetch_hit": False}, "DNG prefetch")
        raw = info["timings_ms"]["raw"]
        raw_config = {k: raw[k] for k in ("fused_pack", "openmp_enabled", "workers")}
        require(
            type(raw["fused_pack"]) is bool
            and type(raw["openmp_enabled"]) is bool
            and type(raw["workers"]) is int
            and raw["workers"] >= 1
            and (raw["openmp_enabled"] or raw["workers"] == 1),
            "DNG configuration",
        )
        meta = info["metadata"]
        fields(meta, {"make": "Synthetic", "model": "WP3I Fixture", "orientation": 1}, "DNG identity")
        evidence.check_profile(meta["profile"], None, None)
        fields(meta["lens_correction"], {"applied": False}, "DNG lens")
        fields(
            meta["lens_opcodes"],
            {
                "requested": "ignore",
                "present": False,
                "applied": False,
                "lists": {"1": 0, "2": 0, "3": 0},
                "applied_ids": [],
                "skipped_optional": [],
                "skipped_unsupported": [],
                "deferred_full_size": False,
            },
            "DNG opcodes",
        )
        cal = meta["color_calibration"]
        fields(cal, {"requested": "decoder", "available": False}, "DNG calibration")
        require(not {"camera_to_output", "gain", "matrices_from"}.intersection(cal), "dual calibration")
    require("camera_model_hint" not in info["params"], "internal camera hint on wire")
    stable = {k: v for k, v in info.items() if k not in ("session", "timings_ms")}
    return dict(stable, raw_config=raw_config)


def brush(arm):
    if arm == "A":
        return []
    layers = ck.layers("C")
    layers[0]["ev"] = EV[arm]
    return layers


@functools.lru_cache(maxsize=1)
def weights():
    """Independent unit exposure. FP32 brush plane, interpolated samples, FP32 weights."""
    yy, xx = np.indices((H, W))
    x, y = (xx + 0.5) / W, (yy + 0.5) / H
    dx, dy = x - 0.22, (y - 0.28) * H / W
    ax, ay = 0.26 - 0.22, (0.30 - 0.28) * H / W
    t = np.clip((dx * ax + dy * ay) / (ax * ax + ay * ay), 0, 1)
    f = np.clip((0.08 - np.hypot(dx - ax * t, dy - ay * t)) / (0.35 * 0.08), 0, 1)
    plane = (f * f * (3 - 2 * f)).astype("<f4").astype(float)
    for axis, coord in ((1, x * W - 0.5), (0, y * H - 0.5)):
        low = np.floor(coord).astype(int)
        frac = coord - low
        a, b = [
            np.take_along_axis(plane, np.clip(k, 0, plane.shape[axis] - 1), axis) for k in (low, low + 1)
        ]
        plane = a * (1 - frac) + b * frac
    weight = plane.astype("<f4").astype(float)
    weight.setflags(write=False)
    return weight


def check_grid(data, arm):
    require(arm in tuple(GRIDS) and len(data) == W * H * 5, "active grid")
    weight = weights()
    # C++ starts the accumulator at +0.0 even for a negative-EV stroke.
    expected = (0.0 + EV[arm] * weight).astype("<f4")
    mask = np.floor(weight * 255 + 0.5).astype("u1")
    require(data == expected.tobytes() + mask.tobytes(), f"{arm} coverage or EV plane")
    if arm == "K":
        ck.check_grid(data, "C")
    return {
        "ev": EV[arm],
        "sha256": old.digest(data),
        "plane": old.digest(expected.tobytes()),
        "coverage": old.digest(mask.tobytes()),
        "nonzero": int(np.count_nonzero(expected)),
    }


@functools.lru_cache(maxsize=1)
def p3_template():
    """ICC v2.1 in output.cpp, with the volatile UTC field cleared. No TIFF under test is used."""

    def xyz(values):
        return b"XYZ " + bytes(4) + struct.pack(">3i", *(round(v * 65536) for v in values))

    white = (0.9642, 1, 0.8249)
    name = b"Display P3\0"
    tags = [
        (b"desc", b"desc" + bytes(4) + struct.pack(">I", len(name)) + name + bytes(78)),
        (b"cprt", b"text" + bytes(4) + b"No copyright, use freely\0"),
        (b"wtpt", xyz(white)),
        (b"rXYZ", xyz((0.5151215, 0.2411957, -0.0010529))),
        (b"gXYZ", xyz((0.2919769, 0.6922455, 0.0418854))),
        (b"bXYZ", xyz((0.1571045, 0.0665588, 0.7840729))),
    ]
    code = np.arange(1024, dtype=np.float32) / np.float32(1023)
    base_rgb = (code + np.float32(0.055)) / np.float32(1.055)
    linear = np.where(
        code <= np.float32(0.040449936),
        code / np.float32(12.92),
        (base_rgb.astype(float) ** float(np.float32(2.4))).astype("<f4"),
    )
    table = np.floor((linear * np.float32(65535)).astype(float) + 0.5).astype(">u2")
    trc = b"curv" + bytes(4) + struct.pack(">I", 1024) + table.tobytes()
    tags.extend((k, trc) for k in (b"rTRC", b"gTRC", b"bTRC"))
    start = 132 + len(tags) * 12
    records, body, offsets = b"", b"", {}
    for key, value in tags:
        if value not in offsets:
            offsets[value] = start + len(body)
            body += value + bytes((-len(value)) % 4)
        records += struct.pack(">4sII", key, offsets[value], len(value))
    head = bytearray(128)
    struct.pack_into(">III12s", head, 0, start + len(body), 0, 0x02100000, b"mntrRGB XYZ ")
    head[36:40] = b"acsp"
    head[68:80] = xyz(white)[8:]
    profile = bytes(head) + struct.pack(">I", len(tags)) + records + body
    require(old.digest(profile) == P3_SHA, "ICC reference changed")
    return profile


def tiff16(data, space):
    require(data[:8] == b"II*\0\x08\0\0\0", "TIFF root")
    count = struct.unpack_from("<H", data, 8)[0]
    end = 10 + count * 12
    require(data[end : end + 4] == bytes(4), "additional image")
    tags = {}
    for pos in range(10, end, 12):
        key, kind, size, value = struct.unpack_from("<HHII", data, pos)
        require(
            key not in tags and key not in {254, 317, 322, 323, 324, 325, 330, 338, 339},
            "unsupported TIFF tag",
        )
        tags[key] = kind, size, value
    for t, n in {256: W, 257: H, 278: H, 279: W * H * 6}.items():
        require(tags[t] == (4, 1, n), "TIFF extent")
    for t, n in {259: 1, 262: 2, 274: 1, 277: 3, 284: 1}.items():
        require(tags[t] == (3, 1, n), "TIFF encoding")
    _, size, offset = tags[34675]
    start = tags[273][2]
    require(
        tags[273] == (4, 1, start)
        and start % 16 == 0
        and start + W * H * 6 == len(data)
        and end + 4 <= tags[258][2]
        and tags[258][2] + 6 <= offset
        and offset + size <= start,
        "TIFF overlaps",
    )
    rgb, profile = old.tiff16(data)
    if space == "srgb":
        require(profile == ck.ICC, "sRGB ICC")
    else:
        raw = data[offset : offset + size]
        require(space == "display-p3" and len(raw) == len(p3_template()), "P3 size")
        datetime.datetime(*struct.unpack_from(">6H", raw, 24))
        require(raw[:24] + bytes(12) + raw[36:] == p3_template(), "Display P3 ICC")
    return rgb
