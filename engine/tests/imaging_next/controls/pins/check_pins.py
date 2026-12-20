"""Reproduce the B2 raw minilab pin failure and exercise a complete private copy."""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

TESTS = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(TESTS), str(TESTS.parent / "tools")]
import minilab_catalog_check as catalog
import rebake_minilab_hashes as rebake

INDEX = Path("minilab/index.json")
INDEX_SHA = "36b1fc942f33b88fa1bc4fc6bb255c0ccf1f1853014cda3df07e6cfd657307be"
FILM = "kodak_portra_400"
PROFILE = Path("profiles") / (FILM + ".json")
TABLE_PAIR = "kodak_vision3_50d|kodak_2383"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pinned_index(raw):
    require(hashlib.sha256(raw).hexdigest() == INDEX_SHA, "unexpected B0 index SHA-256")
    return json.loads(raw)["pairs"]


def inputs(pairs):
    profiles = {Path("profiles") / (s + ".json") for pair in pairs for s in pair.split("|")}
    tables = {Path("minilab") / row["file"] for spaces in pairs.values() for row in spaces.values()}
    return profiles, tables


def snapshot(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def copy_files(source, target, paths):
    for rel in paths:
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, path)


def normalize(data, crlf):
    lf = data.replace(b"\r\n", b"\n")
    require(b"\r" not in lf and b"\n" in lf, "unexpected profile line endings")
    return lf.replace(b"\n", b"\r\n") if crlf else lf


def change_density(data):
    # Change exactly one number in the original bytes, preserving all newlines.
    doc = json.loads(data)
    density = doc["data"]["base_density"]
    old = str(density[20]).encode()
    density[20] += 0.01
    require(data.count(old) == 1, "ambiguous base-density sample")
    edited = data.replace(old, str(density[20]).encode())
    require(json.loads(edited) == doc, "wrong density changed")
    return edited


def pin_changes(root, pairs):
    profiles, _ = inputs(pairs)
    digests = {path.stem: catalog.fnv1a64((root / path).read_bytes()) for path in profiles}
    changes = []
    for pair, spaces in pairs.items():
        for row in spaces.values():
            for role, stock in zip(("film_hash", "paper_hash"), pair.split("|")):
                if row[role] != digests[stock]:
                    changes.append(f"{stock}: {role} {row[role]} -> {digests[stock]}")
    return changes


def tool(root, results, case, changes, *, write=False, errors=()):
    # Invoke the actual CLI parser and entry point in-process. The only --write
    # callers operate on the freshly created, fully copied temporary catalog.
    argv = [rebake.__file__, "--resources", str(root)] + (["--write"] if write else [])
    before = snapshot(root)
    stdout, stderr = io.StringIO(), io.StringIO()
    with patch.object(sys, "argv", argv), redirect_stdout(stdout), redirect_stderr(stderr):
        code = rebake.main()
    lines = stdout.getvalue().splitlines()
    problems = stderr.getvalue().splitlines()
    results[case] = {"write": write, "exit": code, "changes": len(changes),
                     "stdout": lines, "stderr": problems}
    expected = list(changes)
    if not errors:
        if not changes:
            expected.append("minilab hashes already current")
        elif write:
            expected.append(f"wrote {root / INDEX}")
        else:
            expected.append(f"{len(changes)} hash(es) stale; rerun with --write")
    require(lines == expected and problems == list(errors) and
            code == int(bool(errors or (changes and not write))), f"{case}: wrong tool outcome")
    after = snapshot(root)
    if write and changes and not errors:
        before[INDEX.as_posix()] = after[INDEX.as_posix()]
    require(before == after, f"{case}: unexpected file changes")


def verify_catalog(root, results, case, expected=(), count=12):
    problems, entries, tables = catalog.check(root)
    results[case]["catalog"] = {"entries": entries, "tables": tables, "problems": problems}
    require((entries, tables) == (22, count) and sorted(problems) == sorted(expected),
            f"{case}: wrong catalog outcome")


def run_fixture(source, tmp, report):
    raw = (source / INDEX).read_bytes()
    pairs = pinned_index(raw)
    profiles, tables = inputs(pairs)
    all_paths = profiles | tables | {INDEX}
    root = tmp / "full"
    copy_files(source, root, all_paths)
    original = snapshot(root)
    require(original[INDEX.as_posix()] == INDEX_SHA, "index changed during copy")
    report["source_sha256"] = original
    report["tools_sha256"] = {Path(m.__file__).name: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
                              for m in (catalog, rebake)}
    report["coverage"] = dict(profiles=len(profiles), tables=len(tables), pairs=len(pairs), pins=44)
    results = report["cases"]
    changes = pin_changes(root, pairs)
    tool(root, results, "raw", changes)
    report["raw"] = "FAIL" if changes else "PASS"
    verify_catalog(root, results, "raw")

    for label, crlf, expected in (("lf", False, 44), ("crlf", True, 0)):
        for path in profiles:
            p = root / path
            p.write_bytes(normalize(p.read_bytes(), crlf))
        changes = pin_changes(root, pairs)
        require(len(changes) == expected, f"{label}: unexpected pin count")
        tool(root, results, label, changes)
        verify_catalog(root, results, label)

    # Rebuild the historical one-pair fixture under a known-good CRLF baseline.
    # The tool returns 1 here *without* the stale marker because inputs are missing.
    partial = tmp / "one-pair"
    first = next(iter(pairs))
    subset = {first: pairs[first]}
    one_profiles, one_tables = inputs(subset)
    copy_files(root, partial, one_profiles | one_tables | {INDEX})
    initial = (root / PROFILE).read_bytes()
    edited = initial + b"\n"
    (partial / PROFILE).write_bytes(edited)
    (root / PROFILE).write_bytes(edited)
    changed = pin_changes(root, pairs)
    require(len(changed) == 4, "Portra 400 must affect four entries")
    missing = []
    for pair, spaces in list(pairs.items())[1:]:
        for space, row in spaces.items():
            for stock in pair.split("|"):
                path = partial / "profiles" / (stock + ".json")
                if not path.exists():
                    missing.append(f"{stock}: {path}")
            missing.append(f"{pair} {space}: table {row['file']} missing or changed")
    tool(partial, results, "one_pair", changed, errors=missing)

    tool(root, results, "stale", changed)
    tool(root, results, "rebake", changed, write=True)
    expected_index = json.loads(raw)
    for pair, spaces in expected_index["pairs"].items():
        if pair.split("|")[0] == FILM:
            for row in spaces.values():
                row["film_hash"] = catalog.fnv1a64(edited)
    require(json.loads((root / INDEX).read_bytes()) == expected_index, "unexpected index diff")
    tool(root, results, "current", [])
    verify_catalog(root, results, "current")

    # Restore the frozen pins and leave a valid JSON edit pending while probing
    # table damage. Neither error may let --write commit even a partial update.
    (root / INDEX).write_bytes(raw)
    (root / PROFILE).write_bytes(change_density(initial))
    changed = pin_changes(root, pairs)
    require(len(changed) == 4, "missing density change")
    identities = [f"{pair} {space}: film identity" for pair, spaces in pairs.items()
                  if pair.split("|")[0] == FILM for space in spaces]
    tool(root, results, "density", changed)
    verify_catalog(root, results, "density", identities)
    spaces = pairs[TABLE_PAIR]
    table = root / "minilab" / spaces["sRGB"]["file"]
    binary = table.read_bytes()
    labels = [f"{TABLE_PAIR} {space}:" for space in spaces]
    errors = [f"{label} table {table.name} missing or changed" for label in labels]
    table.rename(table.with_suffix(".held"))
    tool(root, results, "missing", changed, write=True, errors=errors)
    verify_catalog(root, results, "missing",
                   identities + [f"{label} missing {table.name}" for label in labels], count=11)
    table.write_bytes(binary[:-1] + bytes([binary[-1] ^ 1]))
    tool(root, results, "bitflip", changed, write=True, errors=errors)
    verify_catalog(root, results, "bitflip", identities + [f"{label} payload hash" for label in labels])
    require(all(hashlib.sha256((source / rel).read_bytes()).hexdigest() == digest
                for rel, digest in original.items()), "source changed during run")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resources", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    source, out = args.resources.resolve(), args.out.resolve()
    if out.is_relative_to(source) or out.is_relative_to(TESTS.parents[1]) or out.exists():
        ap.error("use a fresh output path outside resources and the checkout")
    out.mkdir(parents=True)
    report = {"raw": "NOT_RUN", "controls": "ERROR", "cases": {}}
    try:
        with tempfile.TemporaryDirectory(dir=out) as directory:
            run_fixture(source, Path(directory), report)
        report["controls"] = "PASS"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report["error"] = str(exc)
    finally:
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"raw={report['raw']} controls={report['controls']} {report.get('error', '')}")
    return 2 if report["controls"] != "PASS" else int(report["raw"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
