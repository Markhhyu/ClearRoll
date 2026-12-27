"""Single-variable check of the existing scanner, for synthetic B2 study only."""

from __future__ import annotations

import stat
from pathlib import Path

import numpy as np

ORDER = ("ZYZ", "ABA", "BAB", "A")
COMMON = ("src", "base", "plain", "bypass")
PHOTO = ("film", "view", "export")
LANES = COMMON + PHOTO
H, W = 96, 128
SPEC = {
    "src": ("u1", 4),
    "base": ("<f4", 3),
    "plain": ("<u2", 3),
    "bypass": ("<u2", 3),
    "film": ("<f4", 3),
    "view": ("<u2", 3),
    "export": ("<u2", 3),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decode(name, raw):
    dtype, channels = SPEC[name]
    require(type(raw) is bytes and len(raw) == H * W * channels * np.dtype(dtype).itemsize, "frame length")
    x = np.frombuffer(raw, dtype=dtype).reshape(H, W, channels)
    require(np.isfinite(x).all() and np.any(x != x[0, 0]), "blank/nonfinite")
    if name == "src":
        require(np.all(x[:, :, 3] == 255), "alpha")
    return x


def check_step(step, label, anchors):
    """Freeze controls immediately. The caller maintains anchors across processes."""
    require(type(label) is str and label in tuple("ZYAB") and set(step) == set(LANES), "channels")
    for k in LANES:
        decode(k, step[k])
    require(step["bypass"] == step["plain"] != step["view"] == step["export"], "delivery")
    require(step["base"] != step["film"], "film path")
    for name in LANES:
        key = ("-" if name in COMMON else "B" if label == "B" else "A", name)
        require(anchors.get(key, step[name]) == step[name], "non-reversible state")
        if name in PHOTO:
            other = ("A" if label == "B" else "B", name)
            require(anchors.get(other) != step[name], "no response")
    for name in LANES:
        key = ("-" if name in COMMON else "B" if label == "B" else "A", name)
        anchors[key] = step[name]


def blur(a, mode="symmetric"):
    t = np.arange(-2, 3, dtype=np.float64)
    w = np.exp(-0.5 * (t / 0.7) ** 2)
    w /= w.sum()
    pad = np.pad(a, ((2, 2), (2, 2), (0, 0)), mode=mode)
    first = sum(v * pad[k : k + H] for k, v in enumerate(w))
    return sum(v * first[:, k : k + W] for k, v in enumerate(w))


def compare(anchors):
    a, b = (decode("film", anchors[key, "film"]) for key in "AB")
    a64 = a.astype(np.float64)
    b64 = b.astype(np.float64)
    scale = max(1.0, float(np.abs(a64).max()))
    delta = a64 - blur(a64)
    predicted = a64 + 0.7 * delta
    error = np.abs(predicted - b64)
    require(np.max(error) <= 3e-6 * scale, "wrong response")
    alternatives = {
        "inactive": a64,
        "half": a64 + 0.35 * delta,
        "twice": predicted + 0.7 * (predicted - blur(predicted)),
        "wrong_edge": a64 + 0.7 * (a64 - blur(a64, "reflect")),
    }
    wrong = {k: float(np.abs(b64 - v).max()) for k, v in alternatives.items()}
    require(min(wrong.values()) > 3e-6 * scale, "indistinguishable control")
    pad = np.pad(a64, ((2, 2), (2, 2), (0, 0)), mode="symmetric")
    tile = np.lib.stride_tricks.sliding_window_view(pad, (5, 5), axis=(0, 1))
    below = tile.min(axis=(-2, -1)) - b64
    above = b64 - tile.max(axis=(-2, -1))
    ac, bc = (decode("view", anchors[key, "view"]).astype(np.int32) for key in "AB")
    code = np.abs(bc - ac)
    metrics = {
        "linear": a.view("<u4") != b.view("<u4"),
        "codes": code != 0,
        "pixels": np.any(code != 0, axis=-1),
        "low": (a >= 0) & (b < 0),
        "high": (a <= 1) & (b > 1),
        "under": below >= 1e-5,
        "over": above >= 1e-5,
    }

    def count(area):
        return {k: int(np.count_nonzero(mask[area])) for k, mask in metrics.items()}

    regions = {}
    for name, top in zip(("upper", "middle", "lower"), (0, 32, 64), strict=True):
        sub = np.s_[top + 2 : top + 30, 2:-2]
        regions[name] = dict(
            **count(sub), max_code=int(code[sub].max()), max_delta=float(np.abs(b64[sub] - a64[sub]).max())
        )
    aggregate = dict(**count(np.s_[:]), scale=scale, peak=float(error.max()), max_code=int(code.max()))
    return {
        "aggregate": aggregate,
        "regions": regions,
        "negative": wrong,
        "undershoot": max(0.0, float(below.max())),
        "overshoot": max(0.0, float(above.max())),
        "clipping": {
            "zero_enter": int(np.sum((ac > 0) & (bc == 0))),
            "white_enter": int(np.sum((ac < 65535) & (bc == 65535))),
        },
    }


def _checked(p, directory=False):
    m = p.lstat()
    ok = stat.S_ISDIR(m.st_mode) if directory else (stat.S_ISREG(m.st_mode) and m.st_nlink == 1)
    require(ok and not getattr(m, "st_file_attributes", 0) & 0x400, "not plain")
    return m


def read(root):
    """Read only the bounded, de-identified layout from PLAN.md."""
    root = Path(root)
    try:
        _checked(root, True)
        require({p.name for p in root.iterdir()} == set(ORDER), "arms")
        anchors = {}
        for seq in ORDER:
            folder = root / seq
            _checked(folder, True)
            require(
                {p.name for p in folder.iterdir()}
                == {f"{i}.{k}" for i, _ in enumerate(seq) for k in LANES},
                "files",
            )
            for i, label in enumerate(seq):
                step = {}
                for k in LANES:
                    path = folder / f"{i}.{k}"
                    dtype, channels = SPEC[k]
                    n = np.dtype(dtype).itemsize * channels * W * H
                    require(_checked(path).st_size == n, "size")
                    with path.open("rb") as f:
                        step[k] = f.read(n + 1)
                check_step(step, label, anchors)
        return compare(anchors)
    except OSError:
        raise ValueError("read error") from None


def reconcile(left, right):
    record = left["aggregate"]
    require(set(record) == set(right), "field set")
    for k, v in record.items():
        require(type(v) is type(right[k]), "type")
        require(abs(v - right[k]) <= 1e-12 if k == "peak" else v == right[k], "independent count")
    return left
