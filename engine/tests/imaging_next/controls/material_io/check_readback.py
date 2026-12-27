"""Retest the content and membership of all successful synthetic and catalog reads.

This checks the binary inputs supplied, not the program that generated them.
Process identity, the eight declined requests and source overlay are separate checks.
"""

from __future__ import annotations

import argparse
import stat
from pathlib import Path

import material_manifest as mm
import material_numbers as n
import material_slots as s
import numpy as np

GROUPS = {"synthetic": (*range(4), *range(12, 16)), "catalog": tuple(range(16, 38))}


def specs(group):
    items = list(mm.links())
    records = []
    for k in GROUPS[group]:
        case = n.TRIALS[k] if k < 16 else items[k - 16]
        records.append(
            {"id": f"t{k:02d}", "dtype": case.dtype, "class": case.domain if k < 16 else n.REGULAR}
        )
    return records


def binding(group, doc, names):
    want = specs(group)
    s.require(doc == {"rows": want}, "manifest coverage or role")
    expected = {"manifest.json"} | {item["id"] + ext for item in want for ext in (".bin", ".lut3d")}
    s.require(set(names) == expected, "bundle membership")
    return want


def leaf(path, directory=False):
    meta = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    s.require(
        kind(meta.st_mode)
        and path.resolve(strict=True) == path.absolute()
        and not getattr(meta, "st_file_attributes", 0) & 0x400,
        "indirect path",
    )


def read(path, limit):
    leaf(path)
    with path.open("rb") as f:
        buf = f.read(limit + 1)
    s.require(len(buf) <= limit, "oversize")
    return buf


def crosscheck(group, spec, observed, second):
    s.require(
        second["ok"] is True
        and second["errors"] == []
        and second["usable"] is observed["usable"]
        and all(second[k] == v for k, v in spec.items()),
        "scalar result",
    )
    s.require(
        second["effective_dtype"] == (n.F32 if spec["dtype"] == n.DEFAULT else spec["dtype"]),
        "effective dtype",
    )
    s.require(group == "synthetic" or second["usable"], "catalog domain")
    for kind in ("source", "native"):
        a = second[kind]
        width = 2 if kind == "source" and spec["dtype"] == n.F16 else 4
        s.require(
            a["side"] == 65
            and a["payload_words"] == n.COUNT
            and a["tail_bytes"] == 0
            and a["expected_bytes"] == a["bytes"] == 28 + width * n.COUNT,
            "size",
        )
    for i, axis in zip(range(3), second["axes"], strict=True):
        expected = spec["class"] if i == 0 else n.REGULAR
        s.require(
            axis["axis"] == i
            and axis["kind"] == axis["expected_kind"] == expected
            and axis["usable"] is (expected == n.REGULAR)
            and axis["lo"] == axis["observed_lo"] == hexword(observed["lo"][i])
            and axis["expected_inv"] == axis["observed_inv"] == hexword(observed["inverse"][i]),
            "scalar axis",
        )
    b = second["payload"]
    s.require(
        b["checked"] == n.COUNT
        and b["mismatches"] == b["zero_sign_changes"] == 0
        and b["first_mismatch"] is b["last_mismatch_index"] is None
        and b["expected"] == b["observed"],
        "scalar mismatch",
    )
    values = b["observed"]
    s.require(
        values["nonfinite"] == 0
        and values["first_nonfinite"] is None
        and all(values[k] == observed[k] for k in ("positive_zero", "negative_zero"))
        and all(values[k] == list(map(hexword, observed[k])) for k in ("first", "last")),
        "scalar payload",
    )


def hexword(v):
    return f"0x{v:08x}"


def catalog_reference(folder):
    leaf(folder, True)
    root = folder / "minilab"
    leaf(root, True)
    mm.check_index(read(root / "index.json", 1 << 20))
    names = {link.file for link in mm.links()}
    s.require({f.name for f in root.glob("*.lut3d")} == names, "reference coverage")
    return root


def compare(folder, report, resources=None):
    group = "synthetic" if resources is None else "catalog"
    leaf(folder, True)
    ref = None if resources is None else catalog_reference(resources)
    spec = binding(
        group, s.strict(read(folder / "manifest.json", 1 << 20)), [p.name for p in folder.iterdir()]
    )
    result = s.strict(read(report, 1 << 20))
    s.require(
        result["checked"] == len(spec) == len(result["rows"])
        and result["ok"] is True
        and result["failed"] == 0,
        "incomplete scalar run",
    )
    inputs = list(mm.links())
    checked = usable = 0
    distinct = {}
    limit = 28 + n.COUNT * 4
    baseline = None
    for k, item, row in zip(GROUPS[group], spec, result["rows"], strict=True):
        key = item["id"]
        source = read(folder / (key + ".lut3d"), limit)
        actual = read(folder / (key + ".bin"), limit)
        if ref is None:
            s.require(source == n.raw_table(n.TRIALS[k]), "fixture drift")
            if k == 1:
                baseline = actual
            elif k == 2:
                s.require(actual == baseline, "default")
            elif k == 3:
                diff = n.difference(*[np.frombuffer(a, "<f4", offset=28) for a in (baseline, actual)])
                s.require(
                    diff
                    == {"first": n.COUNT - 1, "last": n.COUNT - 1, "changed": 1, "zero_sign_changes": 0},
                    "tail control",
                )
        else:
            filename = inputs[k - 16].file
            s.require(source == read(ref / filename, limit), "external table mismatch")
            s.require(distinct.setdefault(filename, actual) == actual, "inconsistent shared table")
        audit = n.verify(source, actual, item["dtype"], item["class"])
        crosscheck(group, item, audit, row)
        checked += n.COUNT
        usable += int(audit["usable"])
    if ref:
        s.require(len(set(distinct.values())) == len(distinct) == 12, "distinct outputs")
    return {
        "scope": group,
        "reads": len(spec),
        "usable": usable,
        "checked": checked,
        "catalog_files": len(distinct) if ref else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("scalar_report", type=Path)
    parser.add_argument("--resources", type=Path, help="Reviewed merged resource root for the catalog arm.")
    args = parser.parse_args()
    print(s.compact(compare(args.folder, args.scalar_report, args.resources)))
