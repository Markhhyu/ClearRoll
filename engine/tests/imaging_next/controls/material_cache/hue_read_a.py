"""Independent, read-only comparison of synthetic hue-cache sequences.

python -B -S hue_read_a.py HUE_DIR CACHE_DIR NEW.json

Only the two upstream cold 0.bin anchors are used from CACHE_DIR. All output
indices are zero-based scalar positions. Rows exclude those two anchors.
"""

import json
import math
import stat
import struct
import sys
from pathlib import Path

# Values name the upstream cold table and matrix, respectively.
TARGET = {"A": "AA", "B": "BB", "X": "AB", "Y": "BA", "G": "AA", "P": "AA"}
HISTORY = ("AABBA", "AXBYAGAPA", "BYAXBPGB")
PAIRS = ("AX", "BY", "BX", "AY", "AB", "AG")
UPSTREAM = {
    "sensitivity": 243,
    "weights": 243,
    "matrix": 9,
    "direct": 110592,
    "cached": 110592,
    "rgb": 375,
    "direct_cmy": 375,
    "cached_cmy": 375,
    "prior_cmy": 375,
}
HUE = {
    "step": 1,
    "index": 1,
    "gamma": 1,
    "tc": 110592,
    "matrix": 9,
    "chd": 243,
    "base": 81,
    "ixs": 243,
    "xy": 2,
    "print_curve": 768,
    "inverse_x": 768,
    "inverse_inv": 765,
    "inverse_y": 768,
    "unreliability": 768,
    "layers": 6144,
    "layer_lo": 3,
    "layer_scale": 3,
    "gamma_ref": 3,
    "neutral": 3,
    "map": 51200,
    "map_stats": 4,
    "scan_to_d65": 9,
    "d65_to_scan": 9,
    "gamut": 5760,
    "gamut_bounds": 2,
}
INVERSE = (
    "inverse_x",
    "inverse_inv",
    "inverse_y",
    "unreliability",
    "layers",
    "layer_lo",
    "layer_scale",
    "gamma_ref",
)
PAPER = ("ixs", "xy", "scan_to_d65", "d65_to_scan", "gamut", "gamut_bounds")
SCALAR = struct.Struct("<d")


class Rejected(Exception):
    """Only fixed diagnostic codes reach the report."""


def check(condition, code):
    if not condition:
        raise Rejected(code)


def regular(path, directory=False):
    info = path.lstat()
    predicate = stat.S_ISDIR if directory else stat.S_ISREG
    check(predicate(info.st_mode), "wrong_member_type")
    check(not (getattr(info, "st_file_attributes", 0) & 0x400), "reparse_point")
    return info


def members(folder, names):
    regular(folder, directory=True)
    check({p.name for p in folder.iterdir()} == names, "unexpected_or_missing_member")


def read_record(path, layout):
    size = sum(layout.values()) * SCALAR.size
    check(regular(path).st_size == size, "record_length")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    check(len(raw) == size, "short_or_long_read")
    fields = {}
    start = 0
    for field, count in layout.items():
        end = start + count * SCALAR.size
        block = raw[start:end]
        check(all(math.isfinite(v) for (v,) in SCALAR.iter_unpack(block)), "nonfinite_" + field)
        fields[field] = block
        start = end
    return fields


def equal_fields(row, baseline, fields, code):
    for key in fields:
        check(row[key] == baseline[key], code + "_" + key)


def compare(left, right):
    """Use word equality for counts, numeric absolute differences for magnitudes."""
    check(len(left) == len(right) and len(left) % 16 == 0, "pair_layout")
    if left == right:
        return {
            "elements": 0,
            "points": 0,
            "first": None,
            "peak_index": None,
            "mean": 0.0,
            "p95": 0.0,
            "peak": 0.0,
        }
    # Native word order is immaterial for equality of the same byte positions.
    a_bits, b_bits = memoryview(left).cast("Q"), memoryview(right).cast("Q")
    absolute = []
    elements = points = 0
    first = peak_index = None
    last_point = -1
    peak = -1.0
    for i, ((a,), (b,)) in enumerate(zip(SCALAR.iter_unpack(left), SCALAR.iter_unpack(right), strict=True)):
        if a_bits[i] != b_bits[i]:
            if first is None:
                first = i
            elements += 1
            if i // 2 != last_point:
                points += 1
                last_point = i // 2
        difference = abs(a - b)
        check(math.isfinite(difference), "difference_overflow")
        if difference > peak:
            peak_index, peak = i, difference
        absolute.append(difference)
    mean = math.fsum(absolute) / len(absolute)
    absolute.sort()
    k, remainder = divmod(95 * (len(absolute) - 1), 100)
    p95 = absolute[k]
    if remainder:
        p95 += (absolute[k + 1] - absolute[k]) * (remainder / 100)
    return {
        "elements": elements,
        "points": points,
        "first": first,
        "peak_index": peak_index,
        "mean": mean,
        "p95": p95,
        "peak": peak,
    }


class Reader:
    def __init__(self, hue, cache):
        self.hue, self.cache = hue, cache
        self.sequence = self.index = None
        self.anchors = {}
        self.cold = {}
        self.result = {"ok": False, "rows": 0, "pairs": {}, "AP": None, "error": None}

    def anchors_from_cache(self):
        regular(self.cache, directory=True)
        for name in "AB":
            self.sequence, self.index = "11-" + name, 0
            folder = self.cache / self.sequence
            regular(folder, directory=True)
            source = read_record(folder / "0.bin", UPSTREAM)
            check(source["direct"] == source["cached"], "upstream_first_table")
            check(
                source["direct_cmy"] == source["cached_cmy"] == source["prior_cmy"],
                "upstream_first_density",
            )
            self.anchors[name] = source
        a, b = self.anchors["A"], self.anchors["B"]
        check(a["sensitivity"] == b["sensitivity"], "upstream_sensitivity")
        check(a["direct"] != b["direct"], "upstream_indistinct_tables")
        check(a["matrix"] != b["matrix"], "upstream_indistinct_matrices")

    def frame(self, sequence, i):
        self.sequence, self.index = sequence, i
        name = sequence[i]
        row = read_record(self.hue / sequence / f"{i}.bin", HUE)
        check(row["step"] == SCALAR.pack(ord(name)), "step")
        check(row["index"] == SCALAR.pack(i), "index")
        check(row["gamma"] == SCALAR.pack(1.1 if name == "G" else 1.0), "gamma")
        table, matrix = TARGET[name]
        check(row["tc"] == self.anchors[table]["direct"], "table_anchor")
        check(row["matrix"] == self.anchors[matrix]["matrix"], "matrix_anchor")
        return row

    def control(self, name, row):
        baseline = self.cold["A"]
        equal_fields(row, baseline, ("chd", "base", "print_curve"), "fixed")
        if name != "G":
            equal_fields(row, baseline, INVERSE, "inverse_control")
        else:
            for field in ("inverse_y", "layers"):
                check(row[field] != baseline[field], "gamma_did_not_change_" + field)
        if name != "P":
            equal_fields(row, baseline, PAPER, "paper_control")
        else:
            for field in ("ixs", "xy", "scan_to_d65"):
                check(row[field] != baseline[field], "lamp_did_not_change_" + field)
            equal_fields(row, baseline, ("neutral", "map", "map_stats"), "lamp_changed_film")

    def evaluate(self):
        sequences = (*TARGET, *HISTORY)
        members(self.hue, set(sequences))
        for sequence in sequences:
            self.sequence = sequence
            members(self.hue / sequence, {f"{i}.bin" for i in range(len(sequence))})
        self.sequence = None
        self.anchors_from_cache()
        for name in TARGET:
            row = self.frame(name, 0)
            if name != "A":
                self.control(name, row)
            self.cold[name] = row
            self.result["rows"] += 1
        # A history may change only the index, which is checked independently.
        fields = tuple(key for key in HUE if key != "index")
        for sequence in HISTORY:
            for i, name in enumerate(sequence):
                row = self.frame(sequence, i)
                equal_fields(row, self.cold[name], fields, "history")
                self.result["rows"] += 1
        self.sequence = self.index = None
        check(self.result["rows"] == 28, "row_count")
        for pair in PAIRS:
            a, b = pair
            self.result["pairs"][pair] = compare(self.cold[a]["map"], self.cold[b]["map"])
        gamut = compare(self.cold["A"]["gamut"], self.cold["P"]["gamut"])
        self.result["AP"] = {"elements": gamut["elements"], "peak": gamut["peak"]}
        self.result["ok"] = True

    def report(self):
        try:
            self.evaluate()
        except Rejected as exc:
            code = str(exc)
        except (OSError, ValueError, ArithmeticError, struct.error):
            code = "input_or_arithmetic_failure"
        else:
            return self.result
        self.result["error"] = {"code": code, "sequence": self.sequence, "index": self.index}
        return self.result


def main(args):
    if len(args) != 3:
        print("usage: hue_read_a.py HUE_DIR CACHE_DIR NEW.json", file=sys.stderr)
        return 2
    hue, cache, dest = map(Path, args)
    if dest.suffix.lower() != ".json" or ":" in dest.name:
        print("expected a new JSON report", file=sys.stderr)
        return 2
    result = Reader(hue, cache).report()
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
