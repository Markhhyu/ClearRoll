"""Only synthetic input. Modify private copies of one 50D profile."""
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RES = HERE.parents[3] / "resources"
FILM = "profiles/kodak_vision3_50d.json"
PINS = {
    FILM: "80f1ac75e7f9ccade3728ad659d5f67165a4040083c4b30933339e941e13961d",
    "profiles/kodak_2393.json": "ee47e7c3b0b3164764ebecdc6c121909a34531c5d81ed47ca47422bdb519cb25",
    "profiles/kodak_2383.json": "d70530a7ffe0ce291d4e5d353bfbdd2ff3fb4ae1497b0d088d039c8cd3101116",
    "neutral_print_filters.json": "00db0ac0fba7213e9bcce9b2440f88e852e398541733df68873eed6033546a76",
    "spektrafilm_constants.bin": "f2c06600606fa169171f58b6639d2669f372a2b39ebe9c72e3edeff5f6d7d31d",
}
BAD = ("absent", "missing", "short", "ragged", "text")
CASES = ("original", "gain", "restore", "reformat", *BAD, "grid", "singular", "band", "empty")
MODES = ("off", "sony_a7m4")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def canon(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def put(path, data):
    with path.open("xb") as f:
        f.write(data)


def inputs():
    rgb = [(32 + 12*i, 192 + 4*i, 896 - 13*i) for i in range(65)]
    rgb += [(n, n, n) for n in (32, 184, 832)]
    return np.array(rgb, dtype="<f4") / np.float32(1024)


def source():
    files = {k: (RES / k).read_bytes() for k in PINS}
    need({k: digest(v) for k, v in files.items()} == PINS, "resource drift")
    return files


def profile(name, original):
    need(name in CASES, name)
    if name in ("original", "restore"):
        return original
    if name == "absent":
        return None
    obj = json.loads(original)
    data = obj["data"]
    rows = data["log_sensitivity"]
    if name == "gain":
        for row in rows:
            row[0] += math.log10(2)
    elif name == "missing":
        del data["log_sensitivity"]
    elif name == "short":
        rows.pop()
    elif name == "ragged":
        rows[-1].pop()
    elif name == "text":
        rows[32][1] = "invalid"
    elif name == "grid":
        wl = data["wavelengths"]
        wl[32], wl[33] = wl[33], wl[32]
    elif name == "singular":
        for row in rows:
            row[:] = [row[1]] * 3
    elif name == "band":
        rows[32][1] += math.log10(2)
    elif name == "empty":
        for row in rows:
            row[0] = None
    return canon(obj)


def files():
    fixed = source()
    yield "linear.f32", inputs().tobytes()
    for key, buf in fixed.items():
        if not key.startswith("profiles/"):
            yield key, buf
    for name in CASES:
        for key, buf in fixed.items():
            if key.startswith("profiles/"):
                yield name + "/" + key, profile(name, buf) if key == FILM else buf


def prepare(root):
    root.mkdir()
    for rel, data in files():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if data is not None:
            put(path, data)


def unchanged(root):
    for rel, data in files():
        path = root / rel
        need(not path.exists() if data is None else path.read_bytes() == data, "fixture drift " + rel)
