"""Read a frozen synthetic cache bundle. Usage: cache_read_a.py BUNDLE NEW.json

Exit 0 means the evidence is internally consistent. Read business separately:
stale_hit is a failure of the observed cache, even when the check succeeded.
All positions are zero-based scalar indices. No raw input vectors are exported.
"""

import json
import math
import stat
import struct
import sys
from array import array
from itertools import product
from pathlib import Path

CELLS = ("11", "10", "01", "00")
TRACES = {"A": "M", "B": "M", "ACA": "MMH", "AABA": "MH?H", "BBAB": "MH?H"}
LAYOUT = {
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
SIZE = 8 * sum(LAYOUT.values())
STEPS = (0.01, 0.04, 0.18, 0.5, 0.9)
RGB = b"".join(struct.pack("<3d", *v) for v in product(STEPS, repeat=3))
COUNTERS = ("hits", "misses", "entries")


class Invalid(Exception):
    """Codes are fixed strings and never contain file paths or input data."""


def require(condition, code):
    if not condition:
        raise Invalid(code)


def traces(cell):
    return {**TRACES, "ACDEFB": "MMMMMM"} if cell == "11" else TRACES


def checked_stat(path, directory=False):
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    require(check(info.st_mode), "input_type")
    require(not (getattr(info, "st_file_attributes", 0) & 0x400), "reparse_point")
    return info


def check_names(path, names):
    checked_stat(path, directory=True)
    require({p.name for p in path.iterdir()} == names, "unexpected_or_missing_member")


def read_file(path, exact_size=None):
    size = checked_stat(path).st_size
    require(size == exact_size if exact_size is not None else 0 < size <= 4096, "input_size")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    require(len(raw) == size, "short_or_long_read")
    return raw


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate_field")
    return obj


def metadata(raw, cell, ident):
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    expected = {
        "id": ident,
        "stock": "cache_trial" if ident in "AB" else "cache_trial_" + ident.lower(),
        "light": "D65" if ident in "BC" else "D55",
        "window": cell[0] == "1",
        "compress": cell[1] == "1",
    }
    require(type(obj) is dict and set(obj) == set(expected).union(COUNTERS), "metadata_keys")
    for key, value in expected.items():
        require(type(obj[key]) is type(value) and obj[key] == value, "wrong_" + key)
    for key in COUNTERS:
        require(type(obj[key]) is int and obj[key] >= 0, "bad_" + key)
    return obj


def doubles(raw):
    if sys.byteorder == "little":
        return memoryview(raw).cast("d")
    values = array("d")
    values.frombytes(raw)
    values.byteswap()
    return values


def decode(raw):
    blocks = {}
    offset = 0
    for name, length in LAYOUT.items():
        end = offset + 8 * length
        data = raw[offset:end]
        require(all(map(math.isfinite, doubles(data))), "nonfinite_" + name)
        blocks[name] = data
        offset = end
    require(blocks["rgb"] == RGB, "rgb_grid")
    return blocks


def compare(left, right):
    """Count raw bit differences. Mean and percentile include unchanged values."""
    require(len(left) == len(right) and len(left) % 24 == 0, "compare_shape")
    if left == right:
        return {
            "elements": 0,
            "triples": 0,
            "first": None,
            "peak_index": None,
            "mean": 0.0,
            "p95": 0.0,
            "peak": 0.0,
        }
    # Word equality is endian-independent, including +0 versus -0.
    bits_l, bits_r = memoryview(left).cast("Q"), memoryview(right).cast("Q")
    errors = []
    count = triples = 0
    last_triple = -1
    first = peak_index = None
    peak = -1.0
    for i, (a, b) in enumerate(zip(doubles(left), doubles(right), strict=True)):
        if bits_l[i] != bits_r[i]:
            count += 1
            if first is None:
                first = i
            if i // 3 != last_triple:
                triples += 1
                last_triple = i // 3
        error = abs(a - b)
        require(math.isfinite(error), "difference_overflow")
        if error > peak:
            peak_index, peak = i, error
        errors.append(error)
    mean = math.fsum(errors) / len(errors)
    errors.sort()
    k, rem = divmod(95 * (len(errors) - 1), 100)
    p95 = errors[k]
    if rem:
        p95 += (errors[k + 1] - errors[k]) * (rem / 100)
    return {
        "elements": count,
        "triples": triples,
        "first": first,
        "peak_index": peak_index,
        "mean": mean,
        "p95": p95,
        "peak": peak,
    }


class Audit:
    def __init__(self, root):
        self.root = root
        self.sequence = self.index = None
        self.sensitivity = None
        self.matrices = {}
        self.weights = {}
        self.report = {
            "ok": False,
            "business": "unattributed",
            "cells": {},
            "rows": [],
            "stale_hits": [],
            "error": None,
        }

    def check_layout(self):
        wanted = {f"{cell}-{name}" for cell in CELLS for name in traces(cell)}
        check_names(self.root, wanted)
        for cell in CELLS:
            for name in traces(cell):
                self.sequence = f"{cell}-{name}"
                files = {f"{i}.{ext}" for i in range(len(name)) for ext in ("json", "bin")}
                check_names(self.root / self.sequence, files)

    def frame(self, cell, name, i, expected_event, previous_counts):
        self.sequence, self.index = f"{cell}-{name}", i
        folder = self.root / self.sequence
        row = metadata(read_file(folder / f"{i}.json"), cell, name[i])
        data = decode(read_file(folder / f"{i}.bin", SIZE))
        delta = row["hits"] - previous_counts[0], row["misses"] - previous_counts[1]
        require(delta in ((1, 0), (0, 1)), "counter_delta")
        hit = delta == (1, 0)
        row.update(
            sequence=self.sequence,
            index=i,
            hit=hit,
            status="unattributed",
            table=compare(data["direct"], data["cached"]),
            density=compare(data["direct_cmy"], data["cached_cmy"]),
        )
        self.report["rows"].append(row)
        require(expected_event in ("?", "H" if hit else "M"), "unexpected_hit_or_miss")
        require(row["entries"] == min(4, row["misses"]), "entry_count")

        light, window = row["light"], row["window"]
        if self.sensitivity is None:
            self.sensitivity = data["sensitivity"]
        require(data["sensitivity"] == self.sensitivity, "sensitivity_drift")
        matrix = self.matrices.setdefault(light, data["matrix"])
        require(matrix == data["matrix"], "matrix_drift")
        weights = self.weights.setdefault((window, light), data["weights"])
        require(weights == data["weights"], "weight_drift")
        if not window:
            require(weights == self.sensitivity, "window_off_weights")
        return row, data

    @staticmethod
    def correct(data):
        require(data["cached"] == data["direct"], "unexpected_table")
        require(data["cached_cmy"] == data["direct_cmy"], "unexpected_density")

    def cold(self, cell, name):
        row, data = self.frame(cell, name, 0, "M", (0, 0))
        self.correct(data)
        require(data["prior_cmy"] == data["direct_cmy"], "cold_prior")
        row["status"] = "cold"
        return data

    def trace(self, cell, name, pattern, cold, distinct, prior_refs):
        previous_counts = (0, 0)
        previous_table = None
        for i, event in enumerate(pattern):
            row, data = self.frame(cell, name, i, event, previous_counts)
            light = row["light"]
            target = cold[light]
            require(data["direct"] == target["direct"], "direct_table_drift")
            require(data["direct_cmy"] == target["direct_cmy"], "direct_density_drift")

            # For a distinct previous table, ACA independently pairs A's table
            # with C's current matrix and then C's table with A's current matrix.
            if previous_table is None or previous_table == target["direct"]:
                require(data["prior_cmy"] == target["direct_cmy"], "same_table_prior")
            else:
                other = "D55" if light == "D65" else "D65"
                require(previous_table == cold[other]["direct"], "unknown_previous_table")
                if name == "ACA":
                    prior_refs[light] = data["prior_cmy"]
                else:
                    require(data["prior_cmy"] == prior_refs.get(light), "cross_light_prior")

            # Only the third access in AABA or BBAB may exercise a shared key.
            if event == "?" and row["hit"] and distinct:
                require(data["cached"] != target["direct"], "hit_without_target_entry")
                require(data["cached"] == previous_table, "hit_not_previous_table")
                require(data["cached_cmy"] == data["prior_cmy"], "hit_not_prior_density")
                row["status"] = "stale_hit"
                self.report["stale_hits"].append({"sequence": self.sequence, "index": i})
            else:
                self.correct(data)
                shared = event == "?" and row["hit"] and not distinct
                row["status"] = "cold" if i == 0 else ("shared" if shared else "correct")
            previous_table = data["cached"]
            previous_counts = row["hits"], row["misses"]

    def cell(self, cell):
        a = self.cold(cell, "A")
        b = self.cold(cell, "B")
        distinct = a["direct"] != b["direct"]
        result = self.report["cells"][cell] = {
            "distinguishable": distinct,
            "matrix_distinct": a["matrix"] != b["matrix"],
            "weights_distinct": a["weights"] != b["weights"],
            "table": compare(a["direct"], b["direct"]),
            "density": compare(a["direct_cmy"], b["direct_cmy"]),
        }
        require(result["matrix_distinct"], "indistinguishable_matrices")
        require(cell != "11" or distinct, "indistinguishable_main_control")
        require(cell != "00" or not distinct, "split_negative_control")
        cold = {"D55": a, "D65": b}
        prior_refs = {}
        for name, pattern in traces(cell).items():
            if len(name) > 1:
                self.trace(cell, name, pattern, cold, distinct, prior_refs)

    def run(self):
        try:
            self.check_layout()
            for cell in CELLS:
                self.cell(cell)
            require(len(self.report["rows"]) == 58, "frame_count")
        except Invalid as exc:
            code = str(exc)
        except (OSError, ValueError, ArithmeticError, RecursionError):
            code = "invalid_input_or_numeric_range"
        else:
            self.report["ok"] = True
            self.report["business"] = "stale_hit" if self.report["stale_hits"] else "pass"
            return self.report
        self.report["error"] = {"code": code, "sequence": self.sequence, "index": self.index}
        return self.report


def main(args):
    if len(args) != 2:
        print("usage: cache_read_a.py BUNDLE NEW.json", file=sys.stderr)
        return 2
    root, dest = map(Path, args)
    if dest.suffix.lower() != ".json" or ":" in dest.name:
        print("expected a new JSON report", file=sys.stderr)
        return 2
    result = Audit(root).run()
    text = json.dumps(result, indent=2, allow_nan=False)
    try:
        with dest.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text + "\n")
    except OSError:
        print("cannot create new report", file=sys.stderr)
        return 2
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
