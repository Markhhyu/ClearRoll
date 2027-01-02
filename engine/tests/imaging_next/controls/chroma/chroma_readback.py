"""B1/B2 readback, synthetic-only. No acquisition, user metadata or path discovery."""

from __future__ import annotations

import hashlib
import json
import math
import re
import stat
from pathlib import Path

import numpy as np

if __package__:
    from . import chroma_witness as witness
else:
    import chroma_witness as witness

LAYOUTS = {
    "RGGB": (0, 1, 1, 2),
    "GRBG": (1, 0, 2, 1),
    "GBRG": (1, 2, 0, 1),
    "BGGR": (2, 1, 1, 0),
}
ORDER = ("RGB", *LAYOUTS)
LABELS = ("initial", "denoise", "both", "reset")
CASES = ("true3", "wide5", "equal3", "fringe1")
EPS = 3.0e-6
DISPATCH = ("spk_bayer_chroma_denoise", "spk_bayer_chroma_defringe")
WEIGHTS = np.array([0.2880, 0.7119, 0.0001])


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sampling(role):
    return sample_image(role, witness.image())


def sample_image(role, image):
    require(role in LAYOUTS, "CFA")
    y, x = np.indices(image.shape[:2])
    index = np.array(LAYOUTS[role])[(y & 1) * 2 + (x & 1)]
    sample = image[y, x, index].astype(np.float64)
    return np.rint(sample * 65535.0).astype("<u2"), (y, x, index)


def call_order(role):
    return [[*LAYOUTS[role], 2, mode] for mode in (0, 1, 2, 0)]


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
    if role == "RGB":
        require(
            set(o) == {"gpu", "vulkan_api_version", "math_mode", "dispatch"}
            and o["dispatch"] == list(DISPATCH),
            "direct",
        )
    else:
        require(
            o.get("gpu_available") is True
            and o.get("working_precision") == "float32"
            and o.get("render_core") == "native-vulkan"
            and o.get("host") == "native"
            and o.get("spectral") == "native",
            "backend",
        )
        require(
            o.get("bayer_calls") == call_order(role)
            and all(type(c) is int for step in o["bayer_calls"] for c in step),
            "call list",
        )
    return math_mode


def reject_constant(_):
    raise ValueError("nonfinite value")


def files(role):
    return {"input.f32", "manifest.json", *(label + ".bin" for label in LABELS)} | (
        set() if role == "RGB" else {"mosaic.u16"}
    )


def read_batch(path, role, *, frame_bytes=0):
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
            and 0 < info.st_size <= (65536 if name == "manifest.json" else max(65536, frame_bytes + 64)),
            "file",
        )
        packet[name] = p.read_bytes()
        require(len(packet[name]) == info.st_size, "length")
    return packet


def unpack(packet, role, nonce, gpu):
    return unpack_image(packet, role, nonce, gpu, witness.image())


def unpack_image(packet, role, nonce, gpu, image):
    image = image.astype("<f4", copy=False)
    limit = max(65536, image.nbytes + 64)
    require(
        role in ORDER
        and type(packet) is dict
        and set(packet) == files(role)
        and all(type(v) is bytes and 0 < len(v) <= limit for v in packet.values())
        and len(packet["manifest.json"]) <= 65536,
        "packet",
    )
    math_mode = manifest(packet["manifest.json"], role, nonce, gpu)
    identity = {k: hashlib.sha256(v).hexdigest() for k, v in packet.items()}
    fixed = image.tobytes()
    require(fixed == packet["input.f32"], "input")
    frames = []
    for name in LABELS:
        prefix = (nonce + "/" + role + "/" + name + "\n").encode("ascii")
        data = packet[name + ".bin"]
        require(data.startswith(prefix) and len(data) == len(prefix) + len(fixed), "stage")
        a = np.frombuffer(data[len(prefix) :], dtype="<f4").reshape(image.shape)
        require(np.isfinite(a).all() and float(a.min()) >= -EPS and float(a.max()) <= 1 + EPS, "domain")
        frames.append(a)
    orig = frames[0]
    require(orig.tobytes() == frames[-1].tobytes(), "reset")
    if role == "RGB":
        require(orig.tobytes() == fixed, "upload")
        sampled = None
    else:
        expected, idx = sample_image(role, image)
        require(packet["mosaic.u16"] == expected.tobytes(), "mosaic")
        err = abs(orig[idx] - expected.astype(np.float32) * np.float32(1 / 65535))
        sampled = float(err.max())
        require(sampled <= 2e-7, "photosite")
        for other in LAYOUTS:
            if role != other:
                alternative, _ = sample_image(other, image)
                require(not np.array_equal(alternative, expected), "ambiguous layout")
    return math_mode, identity, sampled, frames[:3]


def core_amplitude(a):
    signal = a[4:28, 76:82, 0] - a[4:28, 76:82, 1]
    angles = np.arange(6) * math.pi / 3
    return float(abs(signal.mean(0) @ np.exp(1j * angles)) / 3)


def diff(values):
    return {"mean": float(np.mean(np.abs(values))), "peak": float(np.max(np.abs(values)))}


def metrics(a, truth, previous):
    rgbs = a.astype(np.float64)
    result = {
        "full": diff(rgbs - truth),
        "at_low": int(np.count_nonzero(rgbs <= 0)),
        "at_high": int(np.count_nonzero(rgbs >= 1)),
        "amplitude": witness.texture_amplitude(rgbs),
        "inner": core_amplitude(rgbs),
        "purple": {},
        "rois": {},
    }
    if previous is not None:
        result["changed_pixels"] = int(np.sum(np.max(np.abs(rgbs - previous), axis=2) > EPS))
    for name, (left, top, right, bottom) in witness.rois().items():
        patch = rgbs[top:bottom, left:right]
        result["rois"][name] = diff(patch - truth[top:bottom, left:right])
        if name in CASES:
            amount = np.maximum(0.0, np.minimum(patch[..., 0], patch[..., 2]) - patch[..., 1])
            result["purple"][name] = [float(op(amount)) for op in (np.mean, np.std, np.min, np.max)]
    return result


def direct_control(rows):
    for step, v in enumerate(rows):
        for name in CASES:
            expected = 0.0 if step == 2 and name in ("true3", "fringe1") else 0.06
            bounds = v["purple"][name][2:]
            require(len(bounds) == 2 and max(abs(x - expected) for x in bounds) <= EPS, "direct control")
        require(abs(v["amplitude"] - (0.004 if step == 0 else 0.003)) <= EPS, "direct texture")


def verdict(rows):
    def signal(step, case):
        return rows[step]["purple"][case][0]

    den = signal(1, "true3")
    narrow = (
        den >= 0.02
        and den - signal(2, "true3") >= 0.01
        and all(abs(signal(1, k) - signal(2, k)) <= 0.003 for k in ("wide5", "equal3"))
    )
    first = rows[0]["amplitude"]
    texture = first >= 0.001 and rows[1]["amplitude"] <= 0.9 * first
    return bool(narrow), bool(texture)


def evaluate(packet, role, nonce, gpu):
    math_mode, identity, sampled, frames = unpack(packet, role, nonce, gpu)
    truth = witness.image().astype(np.float64)
    truth[:, 56] = 0.16
    original = frames[0]
    rows = []
    for i, (frame, mode) in enumerate(zip(frames, witness.MODES, strict=True)):
        reference = witness.reference(original, mode)
        error = float(np.max(np.abs(frame - reference)))
        require(error <= EPS, "scalar check")
        y = float(np.max(np.abs((frame.astype(np.float64) - original) @ WEIGHTS)))
        require(y <= 2e-6, "luma")
        row = metrics(frame, truth, None if i == 0 else frames[i - 1])
        row["max_error"] = error
        row["max_y"] = y
        rows.append(row)
    if role == "RGB":
        direct_control(rows)
    return {
        "route": role,
        "observed": math_mode,
        "identity": identity,
        "sample_error": sampled,
        "rows": rows,
    }


def summarize(results):
    require(tuple(r["route"] for r in results) == ORDER, "order")
    require(len({r["observed"] for r in results}) == 1, "probe drift")
    direct_control(results[0]["rows"])
    decisions = [verdict(r["rows"]) for r in results[1:]]
    counts = [sum(col) for col in zip(*decisions, strict=True)]
    return {"phase_decisions": decisions, "counts": counts, "repeated": [n >= 3 for n in counts]}
