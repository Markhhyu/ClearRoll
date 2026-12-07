#!/usr/bin/env python3
"""Recompute the minilab catalog's profile hashes after a profile edit.

The runtime pins raw profile bytes with FNV-1a 64 (minilab.cpp) and refuses a
pair whose files moved.  Editing a pinned profile (for example to add ISO or
grain_structure) therefore needs this tool; it never touches the profiles or
the 65^3 tables, only the hash fields in minilab/index.json.

    python engine/tools/rebake_minilab_hashes.py --resources engine/resources
    python engine/tools/rebake_minilab_hashes.py --resources <staged> --write
"""
from __future__ import annotations
import argparse, json, struct, sys
from pathlib import Path

MASK = (1 << 64) - 1

def fnv1a(data: bytes) -> str:
    h = 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & MASK
    return f"{h:016x}"

def file_digest(path: Path) -> str:
    return fnv1a(path.read_bytes())

def profile_hash(resources: Path, stock: str) -> str:
    path = resources / "profiles" / f"{stock}.json"
    if not path.is_file():
        raise FileNotFoundError(path)
    return file_digest(path)

def update_pin(resources: Path, entry: dict, stock: str, hash_key: str, base_key: str, changes: list, errors: list):
    try:
        want = profile_hash(resources, stock)
    except FileNotFoundError as error:
        errors.append(f"{stock}: {error}")
        return
    if entry.get(hash_key) != want:
        changes.append((hash_key, entry.get(hash_key), want, stock))
        entry[hash_key] = want
    if base_key in entry:
        try:
            profile = json.loads((resources / "profiles" / f"{stock}.json").read_text(encoding="utf-8"))
            base = profile.get("derived_from", "")
            if not base:
                errors.append(f"{stock}: {base_key} declared but profile has no derived_from")
                return
            base_want = profile_hash(resources, base)
        except (FileNotFoundError, json.JSONDecodeError) as error:
            errors.append(f"{stock}: {error}")
            return
        if entry.get(base_key) != base_want:
            changes.append((base_key, entry.get(base_key), base_want, base))
            entry[base_key] = base_want

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resources", type=Path, required=True)
    ap.add_argument("--write", action="store_true", help="write the updated index")
    args = ap.parse_args()
    resources = args.resources.resolve()
    index_path = resources / "minilab" / "index.json"
    if not index_path.is_file():
        print(f"missing {index_path}", file=sys.stderr); return 2
    index = json.loads(index_path.read_text(encoding="utf-8"))
    changes: list = []; errors: list = []
    for pair, spaces in index.get("pairs", {}).items():
        film, paper = pair.split("|", 1)
        for space, entry in spaces.items():
            update_pin(resources, entry, film, "film_hash", "film_base_hash", changes, errors)
            update_pin(resources, entry, paper, "paper_hash", "paper_base_hash", changes, errors)
            table = resources / "minilab" / entry.get("file", "")
            dtype = entry.get("dtype", "float32")
            elem_fmt = "H" if dtype == "float16" else "f"
            expected = 28 + 65 * 65 * 65 * 3 * struct.calcsize(elem_fmt)
            if not table.is_file() or table.stat().st_size != expected or file_digest(table) != entry.get("hash"):
                errors.append(f"{pair} {space}: table {table.name} missing or changed")
    for key, old, new, stock in changes:
        print(f"{stock}: {key} {old or '(absent)'} -> {new}")
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    if not changes:
        print("minilab hashes already current")
        return 0
    if not args.write:
        print(f"{len(changes)} hash(es) stale; rerun with --write")
        return 1
    index_path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {index_path}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
