"""Independent readback of unpacked host RGB planes.

python -B -S frame_read_a.py FRAME_ROOT OUT.json

An accepted bundle can contain historical failures. Inspect each outlet's
target and previous comparisons separately. This reader has no protocol log.
"""

import json
import math
import stat
import struct
import sys
from pathlib import Path

VERSIONS = ("R", "M", "W")
SEQUENCES = ("A", "B", "ACA", "BDB", "ACDEFB", "AABA", "BBAB")
PROBES = ("AABA", "BBAB")
COLD = {"A": "A", "B": "B", "C": "B", "D": "A", "E": "A", "F": "A"}
COMPONENTS = 128 * 96 * 3
FORMATS = {"linear": struct.Struct("<f"), "view": struct.Struct("<H"), "tiff": struct.Struct("<H")}


class Invalid(Exception):
    """The reason is always a fixed code, never a user path or input value."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def entry(path, directory=False):
    info = path.lstat()
    predicate = stat.S_ISDIR if directory else stat.S_ISREG
    require(predicate(info.st_mode), "member_type")
    require(not (getattr(info, "st_file_attributes", 0) & 0x400), "reparse_point")
    return info


def members(folder, expected):
    entry(folder, directory=True)
    require({p.name for p in folder.iterdir()} == set(expected), "member_set")


def read_plane(path, outlet):
    codec = FORMATS[outlet]
    size = COMPONENTS * codec.size
    require(entry(path).st_size == size, "plane_size")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    require(len(raw) == size, "read_length")
    if outlet == "linear":
        require(all(math.isfinite(v) for (v,) in codec.iter_unpack(raw)), "nonfinite_linear")
    return raw


def differences(a, b, outlet):
    """Compare words for identity and all 36,864 decoded components for magnitude."""
    if a == b:
        return {
            "elements": 0,
            "pixels": 0,
            "first": None,
            "peak_index": None,
            "mean": 0.0,
            "p95": 0.0,
            "peak": 0.0,
        }
    codec = FORMATS[outlet]
    # Equality of aligned raw words is independent of the host byte order.
    word = "I" if outlet == "linear" else "H"
    left = memoryview(a).cast(word)
    right = memoryview(b).cast(word)
    elements = pixels = 0
    last_pixel = -1
    first = peak_index = None
    peak = -1.0
    values = []
    pairs = zip(codec.iter_unpack(a), codec.iter_unpack(b), strict=True)
    for i, ((x,), (y,)) in enumerate(pairs):
        if left[i] != right[i]:
            elements += 1
            if first is None:
                first = i
            if i // 3 != last_pixel:
                last_pixel = i // 3
                pixels += 1
        # struct widens floats to binary64 and unsigned codes to Python ints.
        delta = abs(x - y)
        values.append(delta)
        if delta > peak:
            peak, peak_index = delta, i
    require(len(values) == COMPONENTS, "component_count")
    mean = math.fsum(values) / COMPONENTS
    values.sort()
    rank = (COMPONENTS - 1) * 0.95
    lo = int(rank)
    p95 = values[lo] + (values[lo + 1] - values[lo]) * (rank - lo)
    return {
        "elements": elements,
        "pixels": pixels,
        "first": first,
        "peak_index": peak_index,
        "mean": mean,
        "p95": p95,
        "peak": peak,
    }


class Reader:
    def __init__(self, root):
        self.root = root
        self.version = self.sequence = self.index = self.outlet = None
        self.result = {"ok": False, "error": None, "frames": 0, "measurements": {}}

    def validate(self, data, reference):
        key = self.sequence, self.index, self.outlet
        actual = data[key]
        cold = COLD[self.sequence[self.index]], 0, self.outlet
        probe = self.sequence in PROBES and self.index == 2
        if self.sequence == "B":
            require(actual != data["A", 0, self.outlet], "indistinguishable_cold")
        if not probe or self.version == "W":
            require(actual == data[cold], "wrong_target")
        if self.version == "W":
            # Compare W with the paired R controls, never with the M branch.
            # A change is required precisely where the measured R probe missed
            # its own cold target. Every W output must restore that target.
            require(actual == reference[cold], "w_not_r_cold")
            needs_repair = probe and reference[key] != reference[cold]
            require((actual != reference[key]) == needs_repair, "unexpected_w_change")

    def read_version(self, version, reference):
        self.version = version
        self.sequence = self.index = self.outlet = None
        folder = self.root / version
        members(folder, SEQUENCES)
        data = {}
        for seq in SEQUENCES:
            self.sequence, self.index, self.outlet = seq, None, None
            directory = folder / seq
            members(directory, (f"{i}.{out}" for i in range(len(seq)) for out in FORMATS))
            for i in range(len(seq)):
                for outlet in FORMATS:
                    self.index, self.outlet = i, outlet
                    raw = read_plane(directory / f"{i}.{outlet}", outlet)
                    data[seq, i, outlet] = raw
                    self.result["frames"] += 1
                    self.validate(data, reference)
        return data

    def measure(self, version, data):
        results = self.result["measurements"]
        for outlet in FORMATS:
            prefix = f"{version}/{outlet}/"
            results[prefix + "AB"] = differences(data["A", 0, outlet], data["B", 0, outlet], outlet)
            for seq in PROBES:
                probe = data[seq, 2, outlet]
                target = data[COLD[seq[2]], 0, outlet]
                previous = data[seq, 1, outlet]
                results[prefix + seq + "/target"] = differences(probe, target, outlet)
                results[prefix + seq + "/previous"] = differences(probe, previous, outlet)

    def run(self):
        try:
            members(self.root, VERSIONS)
            reference = None
            for version in VERSIONS:
                data = self.read_version(version, reference)
                self.measure(version, data)
                if version == "R":
                    reference = data
            require(self.result["frames"] == 198, "frame_count")
            require(len(self.result["measurements"]) == 45, "measurement_count")
        except Invalid as exc:
            reason = str(exc)
        except (OSError, ValueError, ArithmeticError, struct.error):
            reason = "input_or_numeric_failure"
        else:
            self.result["ok"] = True
            return self.result
        self.result["error"] = {
            "code": reason,
            "version": self.version,
            "sequence": self.sequence,
            "index": self.index,
            "outlet": self.outlet,
        }
        return self.result


def main(args):
    if len(args) != 2:
        print("usage: frame_read_a.py FRAME_ROOT OUT.json", file=sys.stderr)
        return 2
    root, dest = map(Path, args)
    if dest.suffix.lower() != ".json" or ":" in dest.name:
        print("expected a new JSON report", file=sys.stderr)
        return 2
    result = Reader(root).run()
    text = json.dumps(result, allow_nan=False, indent=2)
    try:
        with dest.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text + "\n")
    except OSError:
        print("cannot create new report", file=sys.stderr)
        return 2
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
