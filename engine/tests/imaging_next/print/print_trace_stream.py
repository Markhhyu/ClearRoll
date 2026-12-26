"""Read sealed P1-N side streams. Never launch a process or accept a user-provided X frame."""

import hashlib
import re
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import print_narrow_math as visible
import print_trace_check as numeric

pm = visible.pm
ck = pm.ck
require, equal = ck.require, ck.equal
ORDER = ("TA", "TC", "TQ", "UB", "TB", "US", "TS", "UF", "TF")
NUMBERS = {"A": 1, "C": 4, "Q": 9, "B": 4, "S": 1, "F": 1}
LANES = {"preview": "v", "proof": "p", "tiff16": "t"}
X = "d8bcaaaf362a57eaa4a88423f5798459b8826af1106c3f662a74f63e6c09c447"
INV = "e9103d0bad42d8a5517e29f0d8f19755129d79c0663df381bf542d8b54a8920e"
N = 320 * 240
UPLOADED = {
    "curve_x": 768,
    "curve_inv": 765,
    "curve_y": 768,
    "scan_chd": 243,
    "scan_base": 81,
    "scan_ixs": 243,
    "matrix": 9,
    "chd": 243,
    "base": 81,
    "ixs": 243,
}
OPTICAL = ("spk_spectral_epilogue", "spk_print_exposure", "spk_optical_dodge_burn", "spk_curves")
FUSION = "spk_print_expose_develop"
PRODUCT = "spk_matmul3"
BINDINGS = {
    OPTICAL[0]: "rrrrrpw",
    OPTICAL[1]: "rrpw",
    OPTICAL[2]: "rriw",
    OPTICAL[3]: "rrrrpw",
    PRODUCT: "rrpw",
    FUSION: "rrrrrrrrpw",
    **{name: "rrrrpprrr" + ("r" if name == numeric.TABLE[0] else "l") + "ppw" for name in numeric.TABLE},
}
EXPECTED_READ = 27_719_508
# 50D × 2383, pinned lut3d header, bytes 4:28. See minilab.cpp:163-172.
# hi = FP32 word 0x3F3851EC. Both subtraction and division round to FP32.
BOUNDS = {
    "low": struct.pack("<3I", *([0xC00B41C2] * 3)),
    "inv_span": struct.pack("<3I", *([0x3EB0CD69] * 3)),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def anchors(root, surface):
    """Verify all 88, then extract only this endpoint's authenticated cold anchors."""
    root = Path(root)
    require(surface in LANES, "surface")
    summary = pm.analyze(root)
    require(summary["files"] == 88 and summary["pairs"] == 42, "old group")
    pm.listing(root)
    rows = ck.decode(pm.sealed(root, "records.json", 48660, pm.SEAL["records.json"]))[surface]
    output = {}
    dtype, channels = pm.FORMATS[surface]
    for role in "ACQ":
        number = NUMBERS[role]
        r = rows[2 * number - 1]
        pm.check_row(r, surface, number, False)
        output[role] = pm.sealed(
            root,
            pm.name(surface, number, False),
            144 * 192 * channels * np.dtype(dtype).itemsize,
            r["digest"],
        )
    grids = {c: pm.sealed(root, c + ".bin", 384000, pm.SEAL[c + ".bin"])[: 4 * N] for c in "CQ"}
    return output, grids


def cfg(surface, arm, nonce):
    require(
        surface in LANES and arm in ORDER and type(nonce) is str and re.fullmatch("[0-9a-f]{32}", nonce),
        "arm binding",
    )
    return (arm + LANES[surface] + nonce).encode("ascii")


def split(blob):
    require(type(blob) is bytes and 0 < len(blob) <= 8 * 2**20, "evidence size")
    pairs = {}
    pos = 0
    while pos < len(blob):
        newline = blob.find(b"\n", pos, pos + 48)
        require(newline > pos, "trace header")
        match = re.fullmatch(rb"([a-z][a-z_0-9]{0,32}) ([1-9][0-9]{0,6})", blob[pos:newline])
        require(match is not None, "trace syntax")
        name, size = match[1].decode("ascii"), int(match[2])
        pos = newline + 1
        require(
            size <= 1 << 20 and pos + size <= len(blob) and name not in pairs and len(pairs) < 128, "member"
        )
        pairs[name] = blob[pos : pos + size]
        pos += size
    return pairs


def meta(raw):
    require(len(raw) in (4, 8, 12, 16), "uint metadata")
    return list(struct.unpack("<" + "I" * (len(raw) // 4), raw))


def description(name):
    require(name in BINDINGS, "unknown kernel")
    spec = name
    request = numeric.TABLE[1] if spec == numeric.TABLE[2] else spec
    variant = spec + ("_compact" if spec == PRODUCT else "" if spec == OPTICAL[2] else "_push")
    threads = 3 * N if spec == OPTICAL[1] else N
    return f"{request} {spec} {variant} {threads} {threads // 256} 1 {len(BINDINGS[name])}".encode()


def sequence(role, first):
    if role == "A":
        require(first in numeric.TABLE, "table path")
        path = [first]
    elif role == "F":
        path = [FUSION]
    elif role == "S":
        path = [OPTICAL[0], OPTICAL[1], OPTICAL[3]]
    else:
        path = list(OPTICAL)
    return path + [OPTICAL[0], PRODUCT]


def operands(name, scan):
    if name in numeric.TABLE:
        return {4: "table_ep", 5: "table_meta", 10: "low", 11: "inv_span", 12: "cmy"}
    if name == OPTICAL[0]:
        prefix = "scan_" if scan else ""
        return {
            1: prefix + "chd",
            2: prefix + "base",
            3: prefix + "ixs",
            4: prefix + "ep",
            5: "scan_meta" if scan else "spectral_meta",
            **({} if scan else {6: "spectral"}),
        }
    if name == OPTICAL[1]:
        return {1: "gain", 2: "exposure_count", 3: "exposure"}
    if name == OPTICAL[2]:
        return {1: "readback_map", 2: "params", 3: "curve_input"}
    if name == OPTICAL[3]:
        return {1: "curve_x", 2: "curve_inv", 3: "curve_y", 4: "curve_meta", 5: "cmy"}
    if name == FUSION:
        return {
            1: "chd",
            2: "base",
            3: "ixs",
            4: "fused_ep",
            5: "curve_x",
            6: "curve_inv",
            7: "curve_y",
            8: "fused_meta",
            9: "cmy",
        }
    require(name == PRODUCT, "unknown operand layout")
    return {1: "matrix", 2: "pixels", 3: "working"}


def map_hash(data):
    require(type(data) is bytes and len(data) == 4 * N, "grid bytes")
    value = 0xCBF29CE484222325
    for byte in data:
        value = ((value ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return struct.pack("<Q", value)


def parse(blob, surface, arm, nonce, lock):
    """The outer caller binds blob, nonce, release tree, shaders, RPC and driver log separately."""
    require(type(blob) is bytes and digest(blob) == lock, "side stream signature")
    pairs = split(blob)
    require(pairs.get("id") == cfg(surface, arm, nonce), "session drift")
    role = arm[1]
    require(
        pairs.get("tier") == (b"live" if surface == "preview" else b"full")
        and pairs.get("done") == role.encode("ascii"),
        "wrong lane or no exit",
    )
    names = ["id", "tier"]
    if arm[0] == "U":
        require(list(pairs) == names + ["done"], "instrumented control")
        return None, {}
    result = {}
    if role in "BCQ":
        names += ["original_map", "effective_map"]
        for k in names[-2:]:
            result[k] = pairs.get(k)
        names.append("state_hash")
        require(pairs.get("state_hash") == map_hash(result["effective_map"]), "tier content hash")
    host = {}
    for k, words in {**UPLOADED, "@": 9}.items():
        key = "recipe" if k == "@" else "host_" + k
        names.append(key)
        data = pairs.get(key, b"")
        require(len(data) == 4 * words and np.isfinite(np.frombuffer(data, "<f4")).all(), key)
        host[k] = data
    require(digest(host["curve_x"]) == X and digest(host["curve_inv"]) == INV, "paper axis")
    require(host["@"][24:] == struct.pack("<3f", 1, 1, 1), "gain")
    first = pairs.get("k0", b"").split()
    require(len(first) == 7, "first dispatch")
    ops = sequence(role, first[1].decode("ascii"))
    result["ops"] = ops
    result["negative"] = pairs.get("negative")
    reads = ["negative"]
    for i, op in enumerate(ops):
        tag = "k" + str(i)
        names.append(tag)
        require(pairs.get(tag) == description(op), "dispatch " + tag)
        layout = BINDINGS[op]
        for slot, key in operands(op, i == len(ops) - 2).items():
            label = f"{tag}_{slot}"
            require(label in pairs and key not in result, "missing or reused " + label)
            value = pairs[label]
            if layout[slot] in "pi":
                names.append(label)
            else:
                reads.append(label)
            if key.endswith("_meta"):
                result[key] = meta(value)
            elif key in ("pixels", "exposure_count"):
                require(
                    len(value) == 4 and meta(value) == [N if key == "pixels" else N * 3], "thread metadata"
                )
                if key != "pixels":
                    result[key] = meta(value)[0]
            elif key in ("low", "inv_span"):
                require(
                    len(value) == 12
                    and np.isfinite(np.frombuffer(value, "<f4")).all()
                    and (key == "low" or (np.frombuffer(value, "<f4") > 0).all()),
                    "table bounds",
                )
                require(value == BOUNDS[key], "wrong LUT header " + key)
            else:
                result[key] = value
        names.extend([tag + "_bindings", "s" + str(i), "f" + str(i)])
        require(
            pairs.get(names[-3]) == layout.encode()
            and pairs.get(names[-2]) == pairs.get(names[-1]) == b"1",
            "binding/flush " + tag,
        )
    require(list(pairs) == names + reads + ["read", "done"], "out-of-order/missing/extra")
    size = sum(len(pairs[k]) for k in reads)
    require(pairs["read"] == str(size).encode(), "logical readback")
    if role != "A":
        result["k"] = 256
        if role == "S":
            result["curve_input"] = result["exposure"]
        constants = result["fused_ep"] if role == "F" else result["ep"] + result["gain"]
        require(constants == host["@"], "exposure binding")
    for k in UPLOADED:
        if k in result:
            require(result[k] == host[k], "upload mismatch " + k)
    numeric._validate(arm, result)
    return result, {
        "read": size,
        "dispatches": [description(op).decode() for op in ops],
        "host": {k: digest(v) for k, v in host.items() if k in UPLOADED or k == "@"},
    }


def validate_combination(surface, old, samples, traces, details, grids):
    require(list(samples) == list(ORDER), "mixed endpoint")
    require(set(traces) == set(details) == set(numeric.ARMS), "roles")
    require(sum(d["read"] for d in details.values()) == EXPECTED_READ, "total readback")
    require(all(d["host"] == details["TA"]["host"] for d in details.values()), "constant drift")
    measure = numeric.analyze(traces, grids)
    display = visible.analyze(surface, old, samples)
    return {"observations": details, "internal": measure, "display": display}


def request_path(role, receipt, warm=False):
    """Check actual timing keys before using the original cold RPC checker.

    The old checker has only A/C/Q. S/F are two tightly bounded no-map paths.
    Do not alter values in the receipt or suppress additional kernels.
    """
    require(not warm and role in NUMBERS, "cold request")
    active = role in "BCQ"
    nodes = receipt["progress"]["node_times"]
    stem = ck.OPTICAL if active else ck.TABLE
    if role == "S":
        stem = ck.OPTICAL - {"printing.expose.optical_dodge_burn"}
    if role == "F":
        stem = {"printing.develop.print_curves"}
    require(type(nodes) is dict and set(nodes) == ck.FILM | ck.SCAN | stem, "timing keys")
    require(
        all(type(n) in (float, int) and 0 <= n < float("inf") for n in nodes.values()), "invalid timing"
    )
    return sorted(nodes)


def cold_step(arm, record, surface, sid, params, target):
    """Separate S and F timing gates. No invented minilab node."""
    require(arm in ORDER and surface in LANES, "target")
    role = arm[1]
    number = NUMBERS[role]
    request_path(role, record)
    if role not in "SF":
        return ck.check_step(record, surface, number, False, sid, target, params)
    equal(record["args"], ck.request(surface, number, sid, target), "no layer request")
    equal(record["params"], params, "parameter drift")
    reply = record["result"]
    ck.fields(reply, {"generation": 1, "print_cached": False}, "cold optical")
    optical = reply["optical_dodge_burn"]
    ck.fields(optical, {"active": False, "uploaded": False, "width": 0, "height": 0, "bytes": 0}, "no map")
    require(type(optical["ms"]) in (int, float) and optical["ms"] == 0, "no raster")
    progress = record["progress"]
    ck.fields(
        progress,
        {
            "done": True,
            "cancelled": False,
            "pct": 100,
            "auto_exposure_ev": None,
            "memory_pressure_critical": False,
        },
        "completed",
    )
    pid = progress["progress_id"]
    require(
        "strip_segments" not in progress
        and type(pid) is str
        and re.fullmatch(r"p[1-9][0-9]{0,9}", pid)
        and int(pid[1:]) <= 0xFFFFFFFF,
        "progress",
    )
    return pid, ck.resident(record["memory"], False)
