"""Replay a synthetic Minilab observation with and without an independent binding."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path
import shutil
import struct

import lut_binding
import verify_selection as native

# Extra controls where the existing marker and density samples alone are insufficient.
# case -> film, output, native marker (None means empty), expected bound verdict
EXTRA = {
    "calibration": ("F0", native.S, 1, "reject"),
    "tail": ("F0", native.S, 1, "reject"),
    "other-source": ("F0", native.S, 1, "reject"),
    "paper-spectrum": ("F0", native.S, 1, "reject"),
    "base-spectrum": ("FA", native.D, 3, "reject"),
    "dropped": ("F0", native.S, None, "reject"),
    "added": ("X", native.S, 1, "reject"),
    "format": ("F0", native.S, 1, "match"),
    "alias-wide": ("FA", native.D, 3, "match"),
}


def prepare(root, name):
    """Construct the fault in a new copy. Never invoke the index maintenance tool."""
    if name in native.CASES and name != "refresh":
        native.mutate(root, name)
        return
    index = root / native.INDEX
    doc = native.read(index)
    pairs = doc["pairs"]
    slot = pairs["F0|P"][native.S]
    table = root / "minilab" / slot["file"]
    if name in ("refresh", "paper-spectrum", "base-spectrum", "format"):
        stock = "P" if name == "paper-spectrum" else "F0"
        profile = root / "profiles" / (stock + ".json")
        if name == "refresh":
            native.mutate(root, "numeric")
        elif name == "format":
            profile.write_bytes(b"  " + profile.read_bytes() + b"\n")
        else:
            material = native.read(profile)
            material["data"]["log_sensitivity"][73][1] -= .02
            profile.write_bytes(native.encode(material))
        changed = native.pinned(doc, stock, profile.read_bytes())
        native.require(doc != changed, name)
        doc = changed
    elif name == "calibration":
        slot["calibration_space"] = native.W
    elif name == "tail":
        raw = table.read_bytes()[:-2] + struct.pack("<e", .25)
        table.write_bytes(raw)
        slot["hash"] = native.catalog.fnv1a64(raw)
    elif name == "other-source":
        slot["file"] = "alternate.lut3d"
        shutil.copyfile(table, table.with_name(slot["file"]))
    elif name == "dropped":
        del pairs["F0|P"]
    elif name == "added":
        pairs["X|P"] = deepcopy(pairs["F0|P"])
        doc = native.pinned(doc, "X", (root / "profiles/X.json").read_bytes())
    elif name == "alias-wide":
        return
    else:
        raise ValueError(name)
    index.write_bytes(native.encode(doc))


def targets(name):
    if name in EXTRA:
        film, space, marker, expected = EXTRA[name]
        yield film, space, film + "|P", marker, None, expected
    else:
        for film, space, lookup, marker, cause in native.CASES[name]:
            expected = {"matched": "match", "unlisted": "empty"}.get(cause, "reject")
            yield film, space, lookup, marker, cause, expected


def compare(probe, root, name, target, trace):
    film, space, lookup, marker, cause, expected = target
    row = native.observe(probe, root, film, space)
    trace.write(native.encode({"case": name, "native": row}))
    if cause:
        native.check_observation(row.copy(), name, lookup, marker, cause)
    else:
        expected_row = dict(lookup=lookup, declared=lookup, marker=marker, error="",
                            stage="empty" if marker is None else "selected",
                            side=0 if marker is None else 65)
        native.require(native.encode({k: row[k] for k in expected_row}) ==
                       native.encode(expected_row), (name, row))
    blind = "reject" if row["stage"] == "load" or lookup != row["request"] else "unbound"
    result = {"native": row}
    for mode, want in (("bound", expected), ("blind", blind)):
        observation = row.copy()
        answer = lut_binding.check(root, observation, trusted=mode == "bound")
        trace.write(native.encode({mode: answer}))
        native.require(native.encode(observation) == native.encode(row), (name, mode, "mutated"))
        native.require(isinstance(answer, tuple) and len(answer) == 2 and answer[0] == want
                       and isinstance(answer[1], str) and answer[1].strip(),
                       (name, mode, row, want, answer))
        result[mode] = answer
    result["rollback"] = native.observe(probe, root, film, space)
    trace.write(native.encode({"rollback": result["rollback"]}))
    native.require(native.encode(result["rollback"]) == native.encode(row), (name, result))
    return result


def replay(probe, out):
    native.require(probe.is_file(), "missing native probe")
    native.require(not out.is_relative_to(native.ENGINE.parent), "use a fresh external directory")
    out.mkdir()
    source = out / "original"
    original = native.seed(source)
    rows = []
    try:
        native.require(len(original) == 9, "unexpected seed")
        for name in (*native.CASES, *EXTRA):
            root = shutil.copytree(source, out / name)
            prepare(root, name)
            before = native.snapshot(root)
            if name == "refresh":
                native.require(before.keys() == original.keys() and
                               {k for k in before if before[k] != original[k]} ==
                               {native.F0, native.INDEX}, "M01 must retain every LUT")
            try:
                for i, target in enumerate(targets(name)):
                    with (out / f"{name}-{i}.trace").open("xb") as trace:
                        rows.append({"case": name, **compare(probe, root, name, target, trace)})
            finally:
                after = native.snapshot(root)
                (out / (name + ".json")).write_bytes(native.encode({"before": before, "after": after}))
                native.require(before == after, (name, "fixture changed"))
    finally:
        final = native.snapshot(source)
        (out / "source-check.json").write_bytes(native.encode({"before": original, "after": final}))
        native.require(original == final, "seed changed")
    native.require(len(rows) == 34, "incomplete replay")
    report = {"probe_sha256": native.sha(probe.read_bytes()), "observations": rows}
    (out / "report.json").write_bytes(native.encode(report))
    for mode in ("bound", "blind"):
        print(mode, dict(Counter(r[mode][0] for r in rows)))
    print("unchanged native replay", len(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    replay(args.probe.resolve(), args.out.resolve())
