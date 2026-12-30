"""Recompute the complete synthetic matrix from observations. No decoder or image I/O."""

import argparse
import base64
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack
import zlib

from phase_fixture import CASES, HEIGHT, WHITE, WIDTH, WB, dng

COMMON = "version decoder workers"
STATE = "geometry filters fc fc_request fc_landed black cblack maximum linear_max"
PACKED = (
    "geometry supported output common maximum channels repeat pattern linear_max cfa black white "
    "wb_bits inv_span_bits scale_bits clipped bayer"
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def fields(row, names):
    require(type(row) is dict and row.keys() == set(names.split()), f"expected keys {names}")


def integer(value, limit=0xFFFFFFFF):
    require(type(value) is int and 0 <= value <= limit, "expected unsigned integer")
    return value


def vector(values, n, limit=0xFFFFFFFF):
    require(type(values) is list and len(values) == n, f"expected {n} integers")
    return [integer(x, limit) for x in values]


def unique_object(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate JSON field")
    return result


def parse(line):
    require(0 < len(line) <= 65536, "record length")
    return json.loads(line, object_pairs_hook=unique_object)


def bits(value):
    return unpack("<I", pack("<f", value))[0]


def shift(tile, dy, dx):
    return [tile[(y ^ (dy % 2)) * 2 + (x ^ (dx % 2))] for y in range(2) for x in range(2)]


def geometry(case):
    top, left, bottom, right = case.area
    y, x = top + top % 2, left + left % 2
    return [WIDTH, HEIGHT, y, x, right - x, bottom - y, 0]


def channels(phase):
    # Independent of the writer's numeric tile table. Identify each G by its row neighbour.
    return [3 if c == "G" and phase[i ^ 1] == "B" else "RGB".index(c) for i, c in enumerate(phase)]


def planes(case):
    sensor = case.sensor()
    _, _, top, left, w, h, _ = geometry(case)
    active = [sensor[y * WIDTH + x] for y in range(top, top + h) for x in range(left, left + w)]
    return sensor, active


def words(values):
    return pack(f"<{len(values)}H", *values)


def encode_plane(observed, reference):
    """Lossless XOR against generated samples. Always store the SHA of *observed* uint16 LE."""
    data = words(vector(observed, len(reference), 65535))
    delta = bytes(a ^ b for a, b in zip(data, words(reference), strict=True))
    return {"sha256": sha256(data).hexdigest(), "xor_z": base64.b64encode(zlib.compress(delta)).decode()}


def decode_plane(record, reference):
    fields(record, "sha256 xor_z")
    size = len(reference) * 2
    require(type(record["xor_z"]) is str and len(record["xor_z"]) < 8192, "plane length")
    decoder = zlib.decompressobj()
    delta = decoder.decompress(base64.b64decode(record["xor_z"], validate=True), size + 1)
    require(len(delta) == size and decoder.eof and not decoder.unused_data, "invalid compressed plane")
    data = bytes(a ^ b for a, b in zip(delta, words(reference), strict=True))
    require(sha256(data).hexdigest() == record["sha256"], "plane digest")
    return list(unpack(f"<{len(reference)}H", data))


def check_state(state, case, effective):
    fields(state, STATE)
    require(vector(state["geometry"], 7) == geometry(case), "LibRaw geometry")
    fc = vector(state["fc"], 16, 3)
    filters = integer(state["filters"])
    require(fc == [(filters >> (2 * i)) & 3 for i in range(16)], "FC vs filter bits")
    require(fc == effective * 4, "FC vs physical green and Bayer sites")
    require(vector(state["fc_landed"], 4, 3) == effective, "FC plus landed margin")
    request = vector(state["fc_request"], 4, 3)
    require(request == channels(case.phase) == shift(fc, *case.start), "FC plus requested margin")
    require(integer(state["maximum"]) == WHITE, "sensor white")
    require(vector(state["linear_max"], 4) in ([0] * 4, [WHITE] * 4), "per-channel white")
    common = integer(state["black"], WHITE - 1)
    levels = state["cblack"]
    require(type(levels) is list and 6 <= len(levels) <= 10, "cblack layout")
    rows, cols = vector(levels[4:6], 2, 2)
    require((rows, cols) in ((0, 0), (1, 1), (2, 2)), "unexpected black repeat")
    vector(levels, 6 + rows * cols, WHITE - 1)
    return [
        common + levels[fc[i]] + (levels[6 + (i // 2 % rows) * cols + i % 2 % cols] if rows else 0)
        for i in range(4)
    ]


def clip_bits(w, h, top, left):
    # Exactly the absolute block (8,12)..(9,13) reaches white on every site.
    mask = [0] * ((w * h + 31) // 32)
    for y in (8, 9):
        for x in (12, 13):
            i = (y - top) * w + x - left
            mask[i // 32] |= 1 << (i % 32)
    return mask


def check_arm(arm):
    require(arm["version"] == "0.22.3-Release", "LibRaw version")
    require(arm["decoder"] == "packed_dng_load_raw()", "decoder")
    require(integer(arm["workers"]) == 1, "worker budget")


def check_raw(case, raw):
    fields(raw, COMMON + " open unpack pitch sensor")
    check_arm(raw)
    require(integer(raw["pitch"]) == WIDTH * 2, "sensor pitch")
    effective = shift(channels(case.phase), *(origin % 2 for origin in case.start))
    state = raw["unpack"]
    levels = check_state(state, case, effective)
    require(check_state(raw["open"], case, effective) == levels, "open/unpack levels")
    require(raw["open"] == state, "open/unpack metadata")
    sensor = case.sensor()
    require(decode_plane(raw["sensor"], sensor) == sensor, "raw sensor codes including guards")
    return effective, levels


def inspect(case, record):
    """Reject path, geometry, signal, channel, metadata and mask drift independently."""
    fields(record, "case input_sha256 libraw production")
    require(record["case"] == case.key, "missing, repeated or out-of-order case")
    require(record["input_sha256"] == sha256(dng(case)).hexdigest(), "synthetic DNG digest")
    raw, result = record["libraw"], record["production"]
    effective, levels = check_raw(case, raw)
    state = raw["unpack"]
    fields(result, COMMON + " " + PACKED)
    check_arm(result)
    layout = geometry(case)
    _, _, top, left, w, h, _ = layout
    require(vector(result["geometry"], 7) == layout, "production geometry")
    require(integer(result["supported"]) == 1, "Bayer unsupported")
    require(vector(result["output"], 8) == [w, h, w, h, 0, 0, 0, 1], "full-size path")
    dy, dx = top - case.start[0], left - case.start[1]
    _, active = planes(case)
    actual = decode_plane(result["bayer"], active)
    require(max(actual) < 50000, "guard leak")
    require(actual == active, "active Bayer code or position")
    cfa = vector(result["cfa"], 4, 2)
    require(cfa == [1 if c == 3 else c for c in effective], "production Bayer colors")

    cb, common = state["cblack"], state["black"]
    require(integer(result["common"]) == common, "common black")
    require(vector(result["channels"], 4) == [common + c for c in cb[:4]], "channel black")
    require(vector(result["repeat"], 2) == cb[4:6], "pattern dimensions")
    require(vector(result["pattern"], len(cb) - 6) == cb[6:], "pattern payload")
    require(vector(result["black"], 4) == levels, "production black arithmetic")
    require(integer(result["maximum"]) == WHITE, "common white")
    require(vector(result["linear_max"], 4) == state["linear_max"], "white metadata")
    require(vector(result["white"], 4) == [WHITE] * 4, "production white")
    require(vector(result["wb_bits"], 4) == [bits(v) for v in WB], "WB normalization")
    span = WHITE - common
    require(integer(result["inv_span_bits"]) == bits(1 / span), "uniform inverse span")
    require(vector(result["scale_bits"], 4) == [bits(WB[c] / span) for c in effective], "WB/green scale")
    mask = clip_bits(w, h, top, left)
    require(vector(result["clipped"], len(mask)) == mask, "all-four clipping and padding")

    declared = list(case.black) * (4 // len(case.black))
    truth = shift(declared, dy, dx)
    patch = [actual[(y - top) * w + x - left] for y in (8, 9) for x in (8, 9)]
    require(patch == truth, "black reference patch")
    residual = [sample - level for sample, level in zip(patch, levels, strict=True)]
    return {
        "phase": "".join("RGBG"[c] for c in cfa),
        "request_fc_wrong": state["fc_request"] != effective,
        "pixels": w * h,
        "guards": WIDTH * HEIGHT - case.size[0] * case.size[1],
        "odd_size": bool((w | h) & 1),
        "mismatched_pixels": sum(
            ((h + 1 - i // 2) // 2) * ((w + 1 - i % 2) // 2) for i, r in enumerate(residual) if r
        ),
        "black": {"reported": levels, "truth": truth, "residual": residual, "as_declared": levels == declared},
    }


def summarize(records):
    results = []
    counts = Counter()
    groups = {}
    for case, record in zip(CASES, records, strict=True):
        try:
            item = inspect(case, record)
        except (ValueError, zlib.error) as exc:
            raise ValueError(f"{case.key}: {exc}") from exc
        results.append(item)
        counts[item["phase"]] += 1
        key = f"t{case.start[0]}l{case.start[1]}-b{len(case.black)}"
        require(groups.setdefault(key, item["black"]) == item["black"], "inconsistent phase/size controls")
    require(counts == dict.fromkeys(("RGGB", "GRBG", "GBRG", "BGGR"), 20), "effective phase balance")
    errors = [item for item in results if item["mismatched_pixels"]]
    residuals = [abs(v) for r in results for v in r["black"]["residual"]]
    return {
        "scope": "synthetic_dng_full_bayer_only",
        "real_error_signed": False,
        "nomination_allowed": False,
        "cases": len(results),
        "effective_phases": dict(sorted(counts.items())),
        "odd_requested_origin": sum(any(v % 2 for v in case.start) for case in CASES),
        "odd_landed_origin": 0,  # Every geometry was compared with the even-origin prediction.
        "odd_landed_size": sum(r["odd_size"] for r in results),
        "wrong_if_request_readded": sum(r["request_fc_wrong"] for r in results),
        "checked_sensor_codes": len(results) * WIDTH * HEIGHT,
        "checked_guard_codes": sum(r["guards"] for r in results),
        "checked_active_codes": sum(r["pixels"] for r in results),
        "checked_fc_entries_per_stage": 16 * len(results),
        "checked_clip_bits_including_padding": sum((r["pixels"] + 31) // 32 * 32 for r in results),
        "clipped_pixels": 4 * len(results),
        "black_aligned": not errors,
        "black_mismatch_cases": len(errors),
        "black_mismatch_slots": sum(v != 0 for v in residuals),
        "black_mismatch_pixels": sum(r["mismatched_pixels"] for r in results),
        "black_max_abs_dn": max(residuals),
        "black_groups": groups,
    }


def read(path):
    with path.open("rb") as stream:
        for line in iter(lambda: stream.readline(65537), b""):
            yield parse(line)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    print(json.dumps(summarize(read(parser.parse_args().observations)), indent=2, sort_keys=True))
