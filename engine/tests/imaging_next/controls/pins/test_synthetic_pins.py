"""R4-01: characterize both material tools using only synthetic bytes."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

import check_pins as pins


# The real tools check the length and hash of a table, not its rendering behavior.
TABLE = bytes(28 + 65 ** 3 * 3 * 2)
PAPER = b"{}"
CRLF = b'{\r\n"x":1\r\n}'
LF = CRLF.replace(b"\r\n", b"\n")
MIXED = b'{\r\n"x":1\n}'
DIGIT = CRLF.replace(b"1", b"2")
# Fixed FNV-1a 64 values for CRLF, the paper and the all-zero float16 table.
FILM_HASH = "e0dd1faa32498a58"
PAPER_HASH = "08f44b07b5901a25"
TABLE_HASH = "048bda08ec17506d"

# Name, film, space keys, table, then catalog exit and problem count,
# dry run exit and stale count, write exit and whether the index changed.
# Duplicate keys characterize a known blind spot, not a safe acceptance rule.
CASES = (
    ("base",           CRLF,  "AB",  "ok",      0, 0, 0, 0, 0, 0),
    ("lf",             LF,    "AB",  "ok",      0, 0, 1, 2, 0, 1),
    ("mixed",          MIXED, "AB",  "ok",      1, 2, 1, 2, 0, 1),
    ("digit",          DIGIT, "AB",  "ok",      1, 2, 1, 2, 0, 1),
    ("dup_first_bad",  CRLF,  "XAB", "ok",      0, 0, 0, 0, 0, 0),
    ("dup_last_bad",   CRLF,  "AXB", "ok",      1, 1, 1, 0, 1, 0),
    ("missing",        LF,    "AB",  "missing", 1, 2, 1, 2, 1, 0),
    ("bitflip",        LF,    "AB",  "bitflip", 1, 2, 1, 2, 1, 0),
)
REASONS = {
    "mixed": "film identity",
    "digit": "film identity",
    "dup_last_bad": "missing absent.bin",
    "missing": "missing lut.bin",
    "bitflip": "payload hash",
}
DAMAGED = [f"f|p {space}: table lut.bin missing or changed" for space in "AB"]
TABLE_ERRORS = {
    "dup_last_bad": ["f|p A: table absent.bin missing or changed"],
    "missing": DAMAGED,
    "bitflip": DAMAGED,
}


def write_catalog(root, film, keys, state):
    profiles = root / "profiles"
    profiles.mkdir()
    (profiles / "f.json").write_bytes(film)
    (profiles / "p.json").write_bytes(PAPER)
    folder = root / "minilab"
    folder.mkdir()
    if state == "ok":
        (folder / "lut.bin").write_bytes(TABLE)
    elif state == "bitflip":
        (folder / "lut.bin").write_bytes(TABLE[:-1] + b"\x01")
    elif state != "missing":
        raise ValueError(state)

    # X is an A that points to an absent file. Construct the JSON text
    # directly so a Python dict cannot collapse the duplicate before the test.
    row = dict(file="lut.bin", side=65, dtype="float16", hash=TABLE_HASH,
               film_hash=FILM_HASH, paper_hash=PAPER_HASH)
    fragments = []
    for key in keys:
        value = dict(row, file="absent.bin") if key == "X" else row
        fragments.append(json.dumps("A" if key == "X" else key) + ":" + json.dumps(value))
    raw = '{"version":1,"pairs":{"f|p":{' + ",".join(fragments) + '}}}'
    index = folder / "index.json"
    index.write_bytes(raw.encode("ascii"))
    return index


class SyntheticPins(unittest.TestCase):
    def test_catalog_and_rebake(self):
        for name, film, keys, state, check, errors, dry, stale, write, changed in CASES:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "resources"
                root.mkdir()
                index = write_catalog(root, film, keys, state)
                before = pins.snapshot(root)
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(pins.catalog.main(["check", str(root)]), check)
                lines = output.getvalue().splitlines()
                self.assertEqual(len(lines) - 1, errors)
                if not errors:
                    self.assertIn("2 entries, 1 table files", lines[0])
                else:
                    spaces = "A" if name == "dup_last_bad" else "AB"
                    self.assertEqual([line.strip() for line in lines[1:]],
                                     [f"f|p {s}: {REASONS[name]}" for s in spaces])
                self.assertEqual(pins.snapshot(root), before)

                # pins.tool also checks stdout, stderr and every file outside
                # the permitted index write. A failed write must change nothing.
                digest = pins.catalog.fnv1a64(film)
                changes = [f"f: film_hash {FILM_HASH} -> {digest}"] * stale
                problems = TABLE_ERRORS.get(name, [])
                results = {}
                expected = json.loads(index.read_bytes())
                pins.tool(root, results, "dry", changes, errors=problems)
                self.assertEqual(results["dry"]["exit"], dry)
                pins.tool(root, results, "write", changes, write=True, errors=problems)
                self.assertEqual(results["write"]["exit"], write)
                self.assertEqual(pins.snapshot(root) != before, bool(changed))
                if changed:
                    for row in expected["pairs"]["f|p"].values():
                        row["film_hash"] = digest
                    self.assertEqual(json.loads(index.read_bytes()), expected)
                    self.assertEqual(pins.catalog.check(root), ([], 2, 1))


if __name__ == "__main__":
    unittest.main()
