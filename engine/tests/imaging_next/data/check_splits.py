"""Check a local B3 JSONL manifest without opening samples or exposing IDs."""

import argparse
import hashlib
import json
import re
import sys

SPLITS = ("explore", "validation", "sealed")
GROUPS = ("source", "session", "family", "roll")
KINDS = ("raw", "film", "scan", "spectrum", "synthetic")
IDENTITY = {*GROUPS, "sample", "subjects", "sha256", "kind"}
FIELDS = IDENTITY | {"split", "approved", "history", "training"}
TOKEN = re.compile(r"[0-9a-f]{32}")
SHA256 = re.compile(r"[0-9a-f]{64}")


def unique_keys(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate key")
    return record


def parse(line):
    try:
        row = json.loads(line.decode("utf-8"), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise ValueError("invalid JSON or duplicate key") from None
    if not isinstance(row, dict) or set(row) != FIELDS:
        raise ValueError("wrong fields")
    if row["split"] not in SPLITS or row["kind"] not in KINDS:
        raise ValueError("invalid split or kind")
    if row["approved"] is not True:
        raise ValueError("use not approved")
    if row["history"] not in ("unseen", "selected", "opened", "unknown"):
        raise ValueError("invalid history")
    if row["training"] not in ("excluded", "overlap", "unknown"):
        raise ValueError("invalid training status")
    if row["split"] != "explore" and (row["history"] != "unseen" or row["training"] != "excluded"):
        raise ValueError("prior use or uncertain independence")
    validate_identity(row)
    return row


def validate_identity(row):
    """Validate linkage fields shared by the manifest and historical events."""
    if not isinstance(row["sha256"], str) or not SHA256.fullmatch(row["sha256"]):
        raise ValueError("invalid sha256")
    if row["kind"] in ("film", "scan") and row["roll"] is None:
        raise ValueError("missing roll")
    subjects = row["subjects"]
    if not isinstance(subjects, list) or not subjects:
        raise ValueError("missing subjects")
    identifiers = [row["sample"], row["source"], row["session"], row["family"], *subjects]
    if row["roll"] is not None:
        identifiers.append(row["roll"])
    if not all(isinstance(item, str) and TOKEN.fullmatch(item) for item in identifiers):
        raise ValueError("invalid anonymous ID")
    if len(set(subjects)) != len(subjects):
        raise ValueError("duplicate subject")


def manifest_rows(lines):
    """Consume fully to enforce all three splits. Callers check group boundaries."""
    splits = set()
    owners = {}
    for number, line in enumerate(lines, 1):
        try:
            row = parse(line)
        except ValueError as error:
            raise ValueError(f"line {number}: {error}") from None
        for key in ("sample", "sha256"):
            first = owners.setdefault((key, row[key]), number)
            if first != number:
                raise ValueError(f"lines {first}, {number}: repeated {key}")
        splits.add(row["split"])
        yield number, line, row
    if len(splits) != len(SPLITS):
        raise ValueError("every split must be nonempty")


def check(lines):
    counts = dict.fromkeys(SPLITS, 0)
    digest = hashlib.sha256()
    owners = {}
    for number, line, row in manifest_rows(lines):
        digest.update(line)
        split = row["split"]
        counts[split] += 1
        keys = [(key, row[key]) for key in GROUPS if row[key] is not None]
        keys.extend(("subject", subject) for subject in row["subjects"])
        for key, value in keys:
            old_split, first = owners.setdefault((key, value), (split, number))
            if old_split != split:
                raise ValueError(f"lines {first}, {number}: repeated {key}")
    return {"rows": counts, "manifest_sha256": digest.hexdigest()}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Preserve usage and exit code without echoing unknown options or paths.
        super().error("invalid arguments")


def main():
    parser = Parser(prog="check_splits.py", description=__doc__)
    parser.add_argument("manifest")
    args = parser.parse_args()
    try:
        with open(args.manifest, "rb") as source:
            print(json.dumps(check(source)))
    except OSError:
        print("cannot read manifest", file=sys.stderr)
        return 2
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
