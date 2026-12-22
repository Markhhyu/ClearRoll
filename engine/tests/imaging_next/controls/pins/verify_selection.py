"""Replay B2 synthetic material bindings against the existing tools and a CPU probe."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[3]
sys.path[:0] = [str(HERE), str(ENGINE / "tests")]
import audit_material_catalog as audit
import minilab_catalog_check as catalog
import verify_fixtures

INDEX = "minilab/index.json"
S, W, D = "sRGB", "ProPhoto RGB", "Display P3"
# Independent of the generated manifest and any post-mutation filename or pin.
MARKERS = {"F0|P": {S: 1, W: 2}, "F1|P": {S: 3, W: 3}, "FA|P": {S: 3, W: 3}}
DENSITY = {"F0": .11, "F1": .12, "FA": .11, "X": .11, "P": .15}
F0 = "profiles/F0.json"
STALE = "minilab: profile identity changed for F0"
BAD_TABLE = "minilab: missing, changed or corrupt table f0_p_srgb.lut3d"


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def encode(doc):
    return (json.dumps(doc, indent=2, allow_nan=False) + "\n").encode()


def read(path):
    return json.loads(path.read_bytes())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(root):
    return {p.relative_to(root).as_posix(): sha(p.read_bytes())
            for p in sorted(root.rglob("*")) if p.is_file()}


def expected_payload(marker):
    return struct.pack("<I6fe", 65, -1, -1, -1, 4, 4, 4, marker) + bytes(65**3 * 6 - 2)


def seed(root):
    verify_fixtures.make_catalog(root)
    # A real profile without a catalog entry exercises the empty-table branch.
    extra = read(root / F0)
    extra["info"]["stock"] = "X"
    (root / "profiles/X.json").write_bytes(encode(extra))
    pairs = read(root / INDEX)["pairs"]
    require(set(pairs) == set(MARKERS), "unexpected starting pairs")
    for pair, slots in MARKERS.items():
        require(set(pairs[pair]) == set(slots), pair)
        for slot, marker in slots.items():
            file = pairs[pair][slot]["file"]
            require(Path(file).name == file and
                    (root / "minilab" / file).read_bytes() == expected_payload(marker),
                    (pair, slot, "unexpected initial payload"))
    return snapshot(root)


def invoke(args, root):
    return subprocess.run(args, cwd=root, capture_output=True, encoding="utf8", timeout=45)


def maintenance(root, write=False):
    args = [sys.executable, "-B", "-X", "utf8", ENGINE / "tools/rebake_minilab_hashes.py",
            "--resources", "."]
    result = invoke(args + (["--write"] if write else []), root)
    return {"code": result.returncode, "out": result.stdout.splitlines(),
            "err": result.stderr.splitlines()}


def inspect(root, fault=""):
    before = snapshot(root)
    problems, entries, unique = catalog.check(root)
    policies = audit.audit_catalog(root, "both")["policies"]
    codes = {k: dict(Counter(p["code"] for p in v["problems"])) for k, v in policies.items()}
    check = maintenance(root)
    evidence = {"catalog": problems, "entries": entries, "unique": unique,
                "audit": codes, "check": check, "files": before}
    require(snapshot(root) == before, "read-only step modified a file")
    require(entries == 6, evidence)
    expected, strict, newline = [], {}, {}
    if fault in ("numeric", "newline", "redirect-stale"):
        kind = "newline-only" if fault == "newline" else "content-change"
        strict = {"profile-" + kind: 2, "base-" + kind: 2}
        if fault != "newline":
            newline = strict
            expected = [f"{pair} {space}: film {prefix}identity"
                        for pair, prefix in (("F0|P", ""), ("FA|P", "base "))
                        for space in (S, W)]
        require(check["code"] == 1 and not check["err"] and
                check["out"][-1:] == ["4 hash(es) stale; rerun with --write"], evidence)
    elif fault in ("missing", "broken"):
        name = "f0_p_srgb.lut3d"
        missing = fault == "missing"
        expected = ["F0|P sRGB: " + ("missing " + name if missing else "payload hash")]
        strict = newline = {"table-missing" if missing else "table-hash": 1}
        require(check == {"code": 1, "out": [],
                          "err": [f"F0|P sRGB: table {name} missing or changed"]}, evidence)
    else:
        require(check == {"code": 0, "out": ["minilab hashes already current"], "err": []}, evidence)
    require(sorted(problems) == sorted(expected) and codes == {"strict": strict, "newline": newline},
            evidence)
    return evidence


def pinned(index, stock, raw):
    """Predict exactly the direct and inherited fields that may change in these fixtures."""
    changed = deepcopy(index)
    digest = catalog.fnv1a64(raw)
    for pair, slots in changed["pairs"].items():
        for entry in slots.values():
            for role, name in zip(("film", "paper"), pair.split("|")):
                if stock == name:
                    entry[role + "_hash"] = digest
            if pair == "FA|P" and stock == "F0":
                entry["film_base_hash"] = digest
    return changed


def refresh(root):
    # The caller always supplies a new disposable copy of the stale case.
    before = snapshot(root)
    old = read(root / INDEX)
    expected = pinned(old, "F0", (root / F0).read_bytes())
    result = maintenance(root, True)
    after = snapshot(root)
    require(result["code"] == 0 and not result["err"] and old != expected and
            read(root / INDEX) == expected and before != after and
            after == {**before, INDEX: after[INDEX]}, ("unexpected write", result))
    return {"before": before, "after": after, "write": result}


def observe(probe, root, film, space):
    result = invoke([probe, ".", film, "P", space], root)
    require(result.returncode == 0 and not result.stderr, (result.returncode, result.stderr))
    row = json.loads(result.stdout)
    doc = read(root / f"profiles/{film}.json")
    paper = read(root / "profiles/P.json")
    row["declared"] = doc["info"]["stock"] + "|" + paper["info"]["stock"]
    require(row["request"] == film + "|P" and row["output"] == space and
            row["base"] == doc.get("derived_from", "") and
            row["film_density"] == DENSITY[film] and row["paper_density"] == DENSITY["P"],
            row)
    return row


def diagnose(row):
    """Classify the observation without the case name or a candidate-supplied mapping."""
    request = row["request"]
    if row["stage"] == "load":
        if row["error"] == STALE:
            return "profile-pin"
        if row["error"] == BAD_TABLE:
            return "table-unavailable"
        if row["error"] == "minilab: nonfinite payload":
            return "nonfinite"
        raise ValueError(row)
    require(not row["error"] and row["stage"] in ("selected", "empty"), row)
    if request != row["lookup"]:
        if row["stage"] == "empty":
            return "M06-bypass"
        return "M06-redirect" if request in MARKERS else "M06-unexpected-hit"
    if request not in MARKERS:
        require(row["stage"] == "empty", row)
        return "unlisted"
    slot = S if row["output"] == S else W
    markers = MARKERS[request]
    require(row["stage"] == "selected" and row["marker"] in (1, 2, 3), row)
    if row["marker"] != markers[slot]:
        return "M02-space" if row["marker"] in markers.values() else "M02-material"
    if row["film_density40"] != round(DENSITY[request.split("|")[0]] + .04, 6):
        return "M01-old-table"
    return "matched"


def mutate(root, name):
    index = read(root / INDEX)
    pairs = index["pairs"]
    a, b = pairs["F0|P"], pairs["F1|P"]
    first = root / "minilab" / a[S]["file"]
    if name == "anchor":
        return
    if name == "newline":
        data = (root / F0).read_bytes()
        require(b"\r" not in data and b"\n" in data, "need uniform LF")
        (root / F0).write_bytes(data.replace(b"\n", b"\r\n"))
        return
    if name == "numeric":
        profile = read(root / F0)
        require(profile["data"]["base_density"][40] == .15, "unexpected starting density")
        profile["data"]["base_density"][40] = .25
        (root / F0).write_bytes(encode(profile))
        return
    if name == "missing":
        first.unlink()  # This file was just created in an isolated copy.
        return
    if name == "broken":
        raw = first.read_bytes()
        first.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        return
    if name == "nonfinite":
        raw = first.read_bytes()[:-2] + struct.pack("<e", float("inf"))
        first.write_bytes(raw)
        a[S]["hash"] = catalog.fnv1a64(raw)
    elif name == "same-path":
        first.write_bytes((root / "minilab" / b[S]["file"]).read_bytes())
        a[S]["hash"] = b[S]["hash"]
    elif name == "cross":
        for key in ("file", "hash"):
            a[S][key] = b[S][key]
    elif name == "swap":
        for key in ("file", "hash"):
            a[S][key], a[W][key] = a[W][key], a[S][key]
    else:
        old, new = {"redirect": ("F0", "F1"), "redirect-stale": ("F0", "F1"),
                    "bypass": ("F0", "X"),
                    "hit": ("X", "F0"), "paper": ("P", "Q"),
                    "alias": ("FA", "F1")}[name]
        path = root / f"profiles/{old}.json"
        profile = read(path)
        profile["info"]["stock"] = new
        path.write_bytes(encode(profile))
        if name != "redirect-stale":
            index = pinned(index, old, path.read_bytes())
    if index != read(root / INDEX):
        (root / INDEX).write_bytes(encode(index))


# Request, destination, expected effective pair, actual sample or no table, diagnosis.
CASES = {
    "anchor": [("F0", S, "F0|P", 1, "matched"), ("F0", W, "F0|P", 2, "matched"),
               ("F0", D, "F0|P", 2, "matched"), ("F1", S, "F1|P", 3, "matched"),
               ("F1", W, "F1|P", 3, "matched"), ("FA", S, "FA|P", 3, "matched"),
               ("X", S, "X|P", None, "unlisted")],
    "newline": [("F0", S, "F0|P", 1, "matched")],
    "numeric": [("F0", S, "F0|P", None, "profile-pin")],
    "refresh": [("F0", S, "F0|P", 1, "M01-old-table")],
    "cross": [("F0", S, "F0|P", 3, "M02-material")],
    "same-path": [("F0", S, "F0|P", 3, "M02-material")],
    "swap": [("F0", S, "F0|P", 2, "M02-space"), ("F0", W, "F0|P", 1, "M02-space"),
             ("F0", D, "F0|P", 1, "M02-space")],
    "redirect": [("F0", S, "F1|P", 3, "M06-redirect")],
    "redirect-stale": [("F0", S, "F1|P", 3, "M06-redirect")],
    "bypass": [("F0", S, "X|P", None, "M06-bypass")],
    "hit": [("X", S, "F0|P", 1, "M06-unexpected-hit")],
    "paper": [("F0", S, "F0|Q", None, "M06-bypass")],
    "alias": [("FA", S, "FA|P", 3, "matched")],
    "missing": [("F0", S, "F0|P", None, "table-unavailable"), ("F0", W, "F0|P", 2, "matched")],
    "broken": [("F0", S, "F0|P", None, "table-unavailable")],
    "nonfinite": [("F0", S, "F0|P", None, "nonfinite")],
}


def check_observation(row, name, lookup, marker, cause):
    expected_density = .25 if name in ("numeric", "refresh") else round(row["film_density"] + .04, 6)
    declared = "F1|P" if name == "alias" else lookup
    stage = "selected" if marker is not None else (
        "empty" if cause in ("unlisted", "M06-bypass") else "load")
    row["diagnosis"] = diagnose(row)
    require((row["declared"], row["lookup"], row["marker"], row["stage"],
             row["film_density40"], row["diagnosis"]) ==
            (declared, lookup, marker, stage, expected_density, cause), (name, row))
    if stage != "load":
        require(row["side"] == (65 if stage == "selected" else 0), row)


def replay(probe, out):
    require(probe.is_file(), "missing native probe")
    require(not out.is_relative_to(ENGINE.parent), "output must be outside the checkout")
    out.mkdir()
    source = out / "original"
    original = seed(source)
    report = {"original": original, "probe_sha256": sha(probe.read_bytes()), "cases": {},
              "rendered": False, "color_effect": "unknown"}
    try:
        for name, targets in CASES.items():
            root = out / name
            if name == "refresh":
                shutil.copytree(out / "numeric", root)
                report["refresh"] = refresh(root)
            else:
                shutil.copytree(source, root)
                mutate(root, name)
            evidence = inspect(root, name)
            evidence["observations"] = []
            for film, space, lookup, marker, cause in targets:
                row = observe(probe, root, film, space)
                check_observation(row, name, lookup, marker, cause)
                evidence["observations"].append(row)
            require(snapshot(root) == evidence["files"], f"{name}: probe changed files")
            if name in ("missing", "broken"):
                copy = shutil.copytree(root, out / (name + "-write"))
                result = maintenance(copy, True)
                require(result == evidence["check"] and snapshot(copy) == evidence["files"],
                        (name, "unexpected write or error", result))
                evidence["write"] = result
            report["cases"][name] = evidence
            print(name, ", ".join(row["diagnosis"] for row in evidence["observations"]), flush=True)
    finally:
        final = snapshot(source)
        (out / "source-check.json").write_bytes(encode({"before": original, "after": final}))
        require(original == final, "original changed")
    (out / "report.json").write_bytes(encode(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="fresh directory outside the repository")
    args = parser.parse_args()
    replay(args.probe.resolve(), args.out.resolve())
