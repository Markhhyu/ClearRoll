"""Authenticate controlled packet shape and compare in sensor coordinates.

Device selection and binary, link and input provenance belong to the outside
collector. Never infer a pass from a zero count without all controls.
"""

from __future__ import annotations

import hashlib
import json
import re
import stat
import struct
from pathlib import Path

import numpy as np

LAYOUTS = {
    "RGGB": (0, 1, 1, 2),
    "GRBG": (1, 0, 2, 1),
    "GBRG": (1, 2, 0, 1),
    "BGGR": (2, 1, 1, 0),
}
ORDER = tuple(side + phase for phase in LAYOUTS for side in "UT")
LABELS = ("open", "rotate", "again")
WIDTH, HEIGHT = 39, 537
STRIDE = WIDTH * 3
SIZE = WIDTH * HEIGHT * 3
PASSES = [
    "spk_bayer_" + name
    for name in (
        "highlights",
        "rcd_direction",
        "rcd_green",
        "rcd_opposite",
        "rcd_rgb_strip",
        "chroma_defringe",
    )
]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def chart():
    y, x = np.indices((HEIGHT, WIDTH))
    pos = y % 16
    return (3000 + 400 * pos + 18000 * ((x + pos // 2) % 7 < 3)).astype("<u2")


def series(role):
    require(role in ORDER, "role")
    trace = role.startswith("T")
    data = [0.0] * 4 + [1 / 65535] * 4 + [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0] + [65535.0] * 4
    packed = int.from_bytes(bytes(LAYOUTS[role[1:]]), "little")
    words = list(struct.unpack("<22I", struct.pack("<22f", *data)))
    return [
        {
            "done": int(trace),
            "flip": flip if trace else -1,
            "cfa": packed if trace else 0,
            "target": flip,
            "words": words if trace else [],
            "names": PASSES * 3 if trace else [],
            "mode": 2,
            "pv": 2,
            "width": HEIGHT if flip else WIDTH,
            "height": WIDTH if flip else HEIGHT,
        }
        for flip in (0, 6, 0)
    ]


def decode_unique(items):
    require(len(items) == len(dict(items)), "duplicated key")
    return dict(items)


def manifest(blob, role, nonce, gpu):
    data = json.loads(blob.decode("utf-8"), object_pairs_hook=decode_unique, parse_constant=reject_constant)
    require(type(data) is dict and set(data) == {"route", "nonce", "observed"}, "keys")
    require(role in ORDER and data["route"] == role and data["nonce"] == nonce, "identity")
    require(type(nonce) is str and re.fullmatch("[0-9a-f]{32}", nonce), "token")
    o = data["observed"]
    require(
        type(o) is dict and type(gpu) is str and gpu.strip() and gpu != "none" and o.get("gpu") == gpu,
        "device",
    )
    require(o.get("vulkan_api_version") == "1.2", "API")
    math_mode = o.get("math_mode")
    require(
        type(math_mode) is str
        and math_mode.startswith("Vulkan probe passed (")
        and math_mode.endswith("full shader parity pending)"),
        "precision probe",
    )

    require(
        o.get("gpu_available") is True
        and o.get("working_precision") == "float32"
        and o.get("render_core") == "native-vulkan"
        and o.get("host") == "native"
        and o.get("spectral") == "native",
        "backend",
    )
    require(
        json.dumps(o.get("sequence"), sort_keys=True) == json.dumps(series(role), sort_keys=True),
        "step, sensor parameters or kernel dispatch",
    )
    return math_mode


def reject_constant(_):
    raise ValueError("nonfinite value")


def files(role):
    require(role in ORDER, "route")
    return {"mosaic.u16", "manifest.json", *(k + ".bin" for k in LABELS)}


def read_batch(path, role):
    path = Path(path).absolute()
    require(path == path.resolve(strict=True) and path.is_dir() and role in ORDER, "root")
    names = files(role)
    require({p.name for p in path.iterdir()} == names, "coverage")
    packet = {}
    for name in sorted(names):
        p = path / name
        info = p.lstat()
        require(
            p == p.resolve(strict=True)
            and stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and 0 < info.st_size <= 262144,
            "file",
        )
        packet[name] = p.read_bytes()
        require(len(packet[name]) == info.st_size, "length")
    return packet


def unpack(packet, role, nonce, gpu):
    require(
        role in ORDER
        and type(packet) is dict
        and set(packet) == files(role)
        and all(type(v) is bytes and 0 < len(v) <= 262144 for v in packet.values()),
        "packet",
    )
    math_mode = manifest(packet["manifest.json"], role, nonce, gpu)
    identity = {k: hashlib.sha256(v).hexdigest() for k, v in packet.items()}

    require(packet["mosaic.u16"] == chart().tobytes(), "wrong chart")
    frames = []
    for name in LABELS:
        prefix = (nonce + "/" + role + "/" + name + "\n").encode("ascii")
        data = packet[name + ".bin"]
        require(data.startswith(prefix) and len(data) == len(prefix) + SIZE * 4, "wrong step")
        rgb = np.frombuffer(data[len(prefix) :], dtype="<f4")
        if name == "rotate":
            rgb = np.rot90(rgb.reshape(WIDTH, HEIGHT, 3))
        else:
            rgb = rgb.reshape(HEIGHT, WIDTH, 3)
        require(
            np.isfinite(rgb).all() and rgb.max() > 0 and rgb.min() < 1 and np.any(rgb != rgb[0, 0]),
            "constant or invalid chart",
        )
        frames.append(rgb.copy())
    for frame in frames[1:]:
        require(frame.tobytes() == frames[0].tobytes(), "rotation or reopen mismatch")
    return math_mode, identity, frames


def windows(frame):
    """Return two [off-count, displaced count, peak, first sensor index] rows."""
    require(
        frame.dtype == np.dtype("<f4") and frame.shape == (HEIGHT, WIDTH, 3) and np.isfinite(frame).all(),
        "plane",
    )
    rows = []
    for start in (248, 504):
        end = start + 17
        a = frame[start:end]
        b = frame[start - 128 : end - 128]
        displaced = frame[start - 127 : end - 127]
        require(a.size == b.size == displaced.size == 1989, "window")
        at = np.flatnonzero(a.view("<u4") != b.view("<u4"))
        delta = np.abs(a.astype(np.float64) - b.astype(np.float64))
        count = int(np.count_nonzero(a.view("<u4") != displaced.view("<u4")))
        require(count > 0, "insensitive to phase")
        rows.append(
            [int(at.size), count, float(delta.max()), int(at[0]) + start * STRIDE if at.size else None]
        )
    return rows


def evaluate(packet, role, nonce, gpu):
    mode, ident, decoded = unpack(packet, role, nonce, gpu)
    return {
        "role": role,
        "identity": ident,
        "mode": mode,
        "anchor": hashlib.sha256(decoded[0].tobytes()).hexdigest(),
        "rows": {role + "/" + k: windows(v) for k, v in zip(LABELS, decoded, strict=True)},
    }


def clean(result):
    return all(
        count == 0 and wrong > 0 and peak == 0 and first is None
        for pair in result["rows"].values()
        for count, wrong, peak, first in pair
    )


def summarize(results):
    require([r["role"] for r in results] == list(ORDER), "missing group or order")
    require(len({r["mode"] for r in results}) == 1, "device probe")
    for i in range(0, len(results), 2):
        require(results[i]["anchor"] == results[i + 1]["anchor"], "observer changed frame")
    rows = {}
    for role, result in zip(ORDER, results, strict=True):
        require(set(result["rows"]) == {role + "/" + k for k in LABELS}, "step list")
        rows.update(result["rows"])
    return {"rows": rows}
