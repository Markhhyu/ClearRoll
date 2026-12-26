"""Checks for the original Windows Vulkan subject probes on the registered device."""

import json
import math
import re
import struct

COMMON = ((1080, 720), (1536, 1024))
SIZES = {"M": COMMON, "R": ((768, 512), (683, 1025), *COMMON)}
FRAMES = {"M": 7, "R": 13}
PAIRS = {
    "paired": ("paired", "base"),
    "refined": ("painted", "base"),
    "empty record": ("empty", "base"),
    "refined vs empty record": ("painted", "empty"),
    "inverse erase": ("erased", "inverse"),
}
NAMES = {"M": tuple(PAIRS), "R": (*PAIRS, "ordered erase", "ordered add", "wide feather")}
FALLBACK = (
    "clearroll-host warn: subject model unavailable: no model configured for task "
    "'subject-segmentation' (falling back to colour matte)"
)
BATCHED = "vulkan dispatch: batched"
PIPELINE = "spk_view_local_linear"
EVENTS = {
    "vulkan_allocation": (
        ("read_staging", "upload_staging", "compute"),
        "bytes allocation_bytes memory_type memory_flags heap allocate_ms",
    ),
    "vulkan_batch": (("submit",), "dispatches elapsed_ms"),
    "vulkan_pipeline": ((PIPELINE, "spk_math_probe"), "bindings create_ms"),
    "vulkan_transfer": (("upload", "read"), "bytes elapsed_ms upload_staging_bytes read_staging_bytes"),
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def distinct(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "repeated key")
    return obj


def lines(data):
    require(0 < len(data) < 2**21 and data.endswith(b"\r\n"), "invalid diagnostic size or terminator")
    seq = data[:-2].decode("ascii").split("\r\n")
    require(all(s and s.isprintable() for s in seq), "invalid diagnostic record")
    return seq


def event(line):
    row = json.loads(line, object_pairs_hook=distinct)
    require(type(row) is dict and row, "invalid event")
    kind = next(iter(row))
    require(kind in EVENTS, "unknown event")
    allowed, fields = EVENTS[kind]
    label = row[kind]
    require(type(label) is type(allowed[0]) and label in allowed, "event value")
    require(set(row) == {kind, *fields.split()}, "event fields")
    for key in fields.split():
        value = row[key]
        if key.endswith("_ms"):
            require(type(value) in (int, float) and math.isfinite(value) and value >= 0, "time")
        else:
            require(type(value) is int and 0 <= value < 2**64, "counter")
    return kind, label, row


def mask_plan(arm, w, h):
    # Host rasterization caps the longer brush dimension at 1024 with ceil.
    scale = min(1.0, 1024.0 / max(w, h))
    grid = 4 * math.ceil(w * scale) * math.ceil(h * scale)
    sdf = 192 * 128 * 4
    stroke = (7 + 2 * 2) * 4
    if arm == "M":
        return [sdf, sdf + grid, sdf, grid, grid, sdf, grid]
    return [
        sdf,
        sdf + grid,
        sdf,
        sdf + stroke,
        sdf,
        sdf,
        sdf + stroke,
        sdf + 2 * stroke,
        sdf + 2 * stroke,
        grid + sdf + stroke,
        grid + sdf,
        sdf,
        sdf + stroke,
    ]


def trace(arm, stderr):
    seq = lines(stderr)
    require(seq[:2] == [BATCHED, FALLBACK], "missing or extra setup record")
    # Keep only the dispatch / I/O sequence. Transfer-only submits have no image dispatch.
    stream = []
    for line in seq[2:]:
        kind, label, row = event(line)
        if kind == "vulkan_pipeline":
            stream.append((label, row["bindings"]))
        elif kind == "vulkan_batch" and row["dispatches"]:
            stream.append(("submit", row["dispatches"]))
        elif kind == "vulkan_transfer":
            stream.append((label, row["bytes"]))
    pos = 0

    def take(op):
        nonlocal pos
        require(pos < len(stream) and stream[pos][0] == op, "unexpected operation")
        pos += 1
        return stream[pos - 1][1]

    total = 0
    images = 0
    for w, h in SIZES[arm]:
        masks = []
        size = w * h * 12
        for i in range(FRAMES[arm]):
            require(take("upload") == size, "image")
            require(take("upload") == (1024 if i == 1 else 512), "layers")
            masks.append(take("upload"))
            require(take("upload") == 4, "grid")
            if not images:
                # probe_math_mode is called inside the first dispatch.
                require(take("upload") == 2048 and take("spk_math_probe") == 2, "math pipeline")
                require(take("submit") == 1 and take("read") == 1024, "math probe")
                require(take(PIPELINE) == 5, "image pipeline")
            require(take("submit") == 1 and take("read") == size, "image dispatch/read")
            total += size
            images += 1
        expected = mask_plan(arm, w, h)
        # M inverse and R wide pass two render calls as function arguments.
        # Their evaluation order is unspecified. Image identity comes from a and b.
        require(masks[:-2] == expected[:-2] and sorted(masks[-2:]) == sorted(expected[-2:]), "mask upload")
    require(pos == len(stream), "trailing operation")
    return {
        "dispatches": images,
        "bytes": total,
        "math_dispatches": 1,
        "math_bytes": 1024,
        "events": len(seq) - 2,
    }


def binary32(value):
    require(0 <= value <= 3.40282347e38, "out of FP32 range")
    return struct.unpack("<f", struct.pack("<f", value))[0]


def outcome(arm, code, stdout, gpu):
    require(arm in SIZES and type(code) is int and code == (2 if arm == "M" else 0), "wrong exit")
    seq = lines(stdout)
    require(seq.pop(0) == "Vulkan 1.2 " + gpu and gpu.strip(), "GPU identity")
    n = len(NAMES[arm])
    require(len(seq) == len(SIZES[arm]) * (1 + n) + (arm == "R"), "wrong stdout length")
    num = r"([0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?)"
    result = {}
    for w, h in SIZES[arm]:
        size = f"{w}x{h}"
        require(seq.pop(0) == size, "wrong size")
        rows = result[size] = {}
        for name in NAMES[arm]:
            line = seq.pop(0)
            m = re.fullmatch(
                re.escape(name) + r" near=" + num + " far=" + num + r" far_pixels=(0|[1-9]\d*)", line
            )
            require(m, "metric order or format")
            near, far, count = float(m[1]), float(m[2]), int(m[3])
            require(all(math.isfinite(x) for x in (near, far)), "nonfinite")
            require(all(x == float(format(binary32(x), ".9g")) for x in (near, far)), "FP32 print")
            leak = arm == "M" and name in ("refined", "empty record", "inverse erase")
            require((far > 0) == (count > 0) == leak and count <= w * h, "far control")
            if name == "empty record":
                require(binary32(near) < binary32(0.001) and (arm == "M" or near == 0), "empty control")
            elif name not in ("ordered erase", "ordered add"):
                threshold = 0.05 if arm == "R" and name in ("refined", "inverse erase") else 0.01
                require(binary32(near) > binary32(threshold), "ineffective near control")
            rows[name] = [near, far, count]
        require(rows["refined"][1:] == rows["empty record"][1:], "empty and painted far field differ")
        if arm == "R":
            require(rows["refined"] == rows["refined vs empty record"], "empty must equal base")
    require(seq == (["PV2 subject locality: 4 sizes passed"] if arm == "R" else []), "bad trailer")
    return result
