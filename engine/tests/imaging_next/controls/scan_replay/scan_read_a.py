"""Independent read-only check of the ten synthetic scanner states."""

import math
import stat
import struct
from pathlib import Path

WIDTH, HEIGHT = 128, 96
PIXELS = WIDTH * HEIGHT
SEQUENCES = ("ZYZ", "ABA", "BAB", "A")
FIXED = ("src", "base", "plain", "bypass")
FINISHED = ("film", "view", "export")
CHANNELS = FIXED + FINISHED
FLOATS = struct.Struct(f"<{3 * PIXELS}f")
WORDS = struct.Struct(f"<{3 * PIXELS}I")
RGB16 = struct.Struct("<3H")
SIGMA = 0.7
AMOUNT = 0.7


def _require(condition, code):
    if not condition:
        raise ValueError(code)


def _entry(path, directory=False):
    info = path.lstat()
    predicate = stat.S_ISDIR if directory else stat.S_ISREG
    _require(predicate(info.st_mode), "member_type")
    _require(not (getattr(info, "st_file_attributes", 0) & 0x400), "reparse_point")
    if not directory:
        _require(info.st_nlink == 1, "linked_file")
    return info


def _members(folder, names):
    _entry(folder, directory=True)
    _require({p.name for p in folder.iterdir()} == names, "member_set")


def _read(path, channel):
    linear = channel in ("base", "film")
    stride = 12 if linear else (4 if channel == "src" else RGB16.size)
    size = PIXELS * stride
    _require(_entry(path).st_size == size, "length_" + channel)
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    _require(len(raw) == size, "read_length_" + channel)
    if channel == "src":
        _require(raw[3::4] == b"\xff" * PIXELS, "alpha")
    if linear:
        values = FLOATS.unpack(raw)
        _require(all(map(math.isfinite, values)), "nonfinite_" + channel)
        # Signed zero alone does not provide a spatially varying control.
        varied = any(values[i] != values[i % 3] for i in range(3, len(values)))
    else:
        varied = raw != raw[:stride] * PIXELS
    _require(varied, "constant_" + channel)
    return raw


def _controls(root):
    _members(root, set(SEQUENCES))
    fixed = {}
    states = {}
    for sequence in SEQUENCES:
        folder = root / sequence
        _members(folder, {f"{i}.{ch}" for i in range(len(sequence)) for ch in CHANNELS})
        for i, name in enumerate(sequence):
            frame = {ch: _read(folder / f"{i}.{ch}", ch) for ch in CHANNELS}
            _require(frame["plain"] == frame["bypass"], "bypass_delivery")
            _require(frame["view"] == frame["export"], "finished_delivery")
            _require(frame["bypass"] != frame["view"], "indistinct_bypass")
            _require(frame["base"] != frame["film"], "indistinct_linear")
            for ch in FIXED:
                _require(frame[ch] == fixed.setdefault(ch, frame[ch]), "drift_" + ch)
            current = {ch: frame[ch] for ch in FINISHED}
            _require(current == states.setdefault(name, current), "state_drift")
    _require(states["Z"] == states["Y"] == states["A"], "inactive_filter")
    a, b = states["A"], states["B"]
    for ch in FINISHED:
        _require(a[ch] != b[ch], "no_response_" + ch)
    return a, b


def _reflect(index, extent):
    # The two-pixel halo needs at most one reflection, including the edge.
    if index < 0:
        return -1 - index
    if index >= extent:
        return 2 * extent - 1 - index
    return index


def _predict(a_raw, b_raw):
    a, b = FLOATS.unpack(a_raw), FLOATS.unpack(b_raw)
    linear = sum(x != y for x, y in zip(WORDS.unpack(a_raw), WORDS.unpack(b_raw), strict=True))
    scale = max(1.0, max(map(abs, a)))
    # Compute and normalize a full two-dimensional kernel. Each channel uses
    # all 25 samples directly, with no intermediate filtered image or clipping.
    offsets = [(dy, dx) for dy in range(-2, 3) for dx in range(-2, 3)]
    kernel = [math.exp(-(dy * dy + dx * dx) / (2 * SIGMA * SIGMA)) for dy, dx in offsets]
    total = math.fsum(kernel)
    weights = [w / total for w in kernel]
    peak = 0.0
    low = high = under = over = 0
    for y in range(HEIGHT):
        for x in range(WIDTH):
            center = 3 * (y * WIDTH + x)
            neighbors = [
                3 * (_reflect(y + dy, HEIGHT) * WIDTH + _reflect(x + dx, WIDTH)) for dy, dx in offsets
            ]
            for channel in range(3):
                samples = [a[pos + channel] for pos in neighbors]
                blurred = math.fsum(v * w for v, w in zip(samples, weights, strict=True))
                before, after = a[center + channel], b[center + channel]
                predicted = before + AMOUNT * (before - blurred)
                peak = max(peak, abs(after - predicted))
                low += before >= 0 and after < 0
                high += before <= 1 and after > 1
                under += min(samples) - after >= 1e-5
                over += after - max(samples) >= 1e-5
    _require(peak <= 3e-6 * scale, "prediction_error")
    return peak, scale, linear, low, high, under, over


def _codes(a_raw, b_raw):
    codes = pixels = max_code = 0
    pairs = zip(RGB16.iter_unpack(a_raw), RGB16.iter_unpack(b_raw), strict=True)
    for left, right in pairs:
        pixels += left != right
        for x, y in zip(left, right, strict=True):
            codes += x != y
            max_code = max(max_code, abs(x - y))
    return codes, pixels, max_code


def inspect(root: Path):
    """Return aggregate scalars only. Reject incomplete or inconsistent controls."""
    try:
        a, b = _controls(Path(root))
        peak, scale, linear, low, high, under, over = _predict(a["film"], b["film"])
        codes, pixels, max_code = _codes(a["view"], b["view"])
        return {
            "peak": peak,
            "scale": scale,
            "linear": linear,
            "codes": codes,
            "pixels": pixels,
            "max_code": max_code,
            "low": low,
            "high": high,
            "under": under,
            "over": over,
        }
    except (OSError, TypeError, ArithmeticError, struct.error):
        raise ValueError("unreadable_or_invalid_bundle") from None
