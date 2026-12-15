"""R4-03: read-only material catalog audit tests using synthetic bytes."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

import audit_material_catalog as audit
import check_pins as pins
import test_synthetic_pins as synth


def fnv(data: bytes) -> str:
    h = 14695981039346656037
    for byte in data:
        h = ((h ^ byte) * 1099511628211) & ((1 << 64) - 1)
    return f"{h:016x}"


@contextlib.contextmanager
def temp_dir(prefix="r4-03-audit-"):
    # Path.mkdir() avoids the 0o700 directory ACL that Python 3.14's
    # TemporaryDirectory applies on Windows; restricted sandboxes need a
    # writable directory for nested fixture files.
    base = Path(tempfile.gettempdir())
    path = base / f"{prefix}{uuid.uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def snapshot(root: Path) -> dict:
    return {path.relative_to(root).as_posix():
            (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
            for path in sorted(root.rglob("*")) if path.is_file()}


FILM_CRLF = b'{\r\n"x":1\r\n}'
FILM_LF = FILM_CRLF.replace(b"\r\n", b"\n")
FILM_MIXED = b'{\r\n"x":1\n}'
FILM_DIGIT = FILM_CRLF.replace(b"1", b"2")
FILM_BARE_CR = b'{\n"x":1\n}\r'
PAPER = b"{}"
ALIAS = b'{"derived_from":"base"}'
BASE_CRLF = b'{\r\n"x":1\r\n}'
BASE_LF = BASE_CRLF.replace(b"\r\n", b"\n")
BASE_MIXED = b'{\r\n"x":1\n}'
HEADER = struct.pack("<i3f3f", 65, -1.0, -1.0, -1.0, 1.0, 1.0, 1.0)
TABLE_F16 = HEADER + bytes(65 ** 3 * 3 * 2)
TABLE_F32 = HEADER + bytes(65 ** 3 * 3 * 4)


def entry_for(file_name, table_bytes, *, dtype="float16", film_hash=None,
              paper_hash=None, **extra):
    entry = {
        "file": file_name,
        "side": 65,
        "dtype": dtype,
        "hash": fnv(table_bytes),
        "film_hash": fnv(FILM_CRLF) if film_hash is None else film_hash,
        "paper_hash": fnv(PAPER) if paper_hash is None else paper_hash,
    }
    entry.update(extra)
    return entry


def write_fixture(root, *, film=FILM_CRLF, paper=PAPER, profiles=None, tables=None,
                  index_text=None, pairs=None, standard_profiles=True):
    root = Path(root)
    (root / "minilab").mkdir(parents=True, exist_ok=True)
    (root / "profiles").mkdir(parents=True, exist_ok=True)
    if standard_profiles:
        (root / "profiles" / "f.json").write_bytes(film)
        (root / "profiles" / "p.json").write_bytes(paper)
    for name, data in (profiles or {}).items():
        path = root / "profiles" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if tables is None:
        tables = {"lut.bin": TABLE_F16}
    for name, data in tables.items():
        path = root / "minilab" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if index_text is None:
        if pairs is None:
            entry = entry_for("lut.bin", TABLE_F16,
                              film_hash=fnv(film), paper_hash=fnv(paper))
            pairs = {"f|p": {"A": entry, "B": entry}}
        index_text = json.dumps({"version": 1, "pairs": pairs}, indent=2) + "\n"
    if isinstance(index_text, str):
        index_text = index_text.encode("utf-8")
    (root / "minilab" / "index.json").write_bytes(index_text)
    return root


def standard_root(root, *, film=FILM_CRLF, paper=PAPER, table=TABLE_F16,
                  table_file="lut.bin", keys=("A", "B"), film_hash=None,
                  paper_hash=None, table_hash=None, entry_extra=None,
                  profiles=None, tables=None, standard_profiles=True):
    film_hash = fnv(film) if film_hash is None else film_hash
    paper_hash = fnv(paper) if paper_hash is None else paper_hash
    table_hash = fnv(table) if table_hash is None else table_hash
    entry = {
        "file": table_file,
        "side": 65,
        "dtype": "float16",
        "hash": table_hash,
        "film_hash": film_hash,
        "paper_hash": paper_hash,
    }
    if entry_extra:
        entry.update(entry_extra)
    pairs = {"f|p": {key: entry for key in keys}}
    if tables is None:
        tables = {table_file: table} if table is not None else {}
    return write_fixture(root, film=film, paper=paper, profiles=profiles,
                         tables=tables, pairs=pairs,
                         standard_profiles=standard_profiles)


def manual_index(pair_fragments):
    pair_parts = []
    for pair_key, spaces in pair_fragments:
        space_parts = []
        for space_key, value in spaces:
            raw = value if isinstance(value, str) else json.dumps(
                value, separators=(",", ":"))
            space_parts.append(json.dumps(space_key) + ":" + raw)
        pair_parts.append(json.dumps(pair_key) + ":{" + ",".join(space_parts) + "}")
    return '{"version":1,"pairs":{' + ",".join(pair_parts) + "}}"


def codes(report, policy):
    return [problem["code"] for problem in report["policies"][policy]["problems"]]


def count_code(report, policy, code):
    return sum(1 for problem in report["policies"][policy]["problems"]
               if problem["code"] == code)


class MaterialCatalogAuditTests(unittest.TestCase):
    def run_cli(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = audit.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_fnv_and_classification_vectors(self):
        self.assertEqual(audit.fnv1a64(FILM_CRLF), "e0dd1faa32498a58")
        self.assertEqual(audit.fnv1a64(PAPER), "08f44b07b5901a25")
        self.assertEqual(audit.fnv1a64(bytes(28 + 65 ** 3 * 3 * 2)),
                         "048bda08ec17506d")
        self.assertEqual(fnv(FILM_CRLF), audit.fnv1a64(FILM_CRLF))
        self.assertEqual(len(HEADER), 28)
        self.assertEqual(len(TABLE_F16), 1647778)
        self.assertEqual(len(TABLE_F32), 3295528)
        self.assertTrue(audit.parse_table_header(TABLE_F16)["valid"])
        self.assertFalse(audit.parse_table_header(b"short")["valid"])

        raw = audit.classify_profile_bytes(FILM_CRLF, fnv(FILM_CRLF))
        self.assertEqual(raw["classification"], "raw-match")
        lf = audit.classify_profile_bytes(FILM_LF, fnv(FILM_CRLF))
        self.assertEqual((lf["classification"], lf["direction"]),
                         ("newline-only", "LF->CRLF"))
        self.assertEqual(lf["alternate_hash"], fnv(FILM_CRLF))
        crlf = audit.classify_profile_bytes(FILM_CRLF, fnv(FILM_LF))
        self.assertEqual((crlf["classification"], crlf["direction"]),
                         ("newline-only", "CRLF->LF"))
        mixed = audit.classify_profile_bytes(FILM_MIXED, fnv(FILM_CRLF))
        self.assertEqual(mixed["classification"], "mixed-newlines")
        bare = audit.classify_profile_bytes(FILM_BARE_CR, fnv(FILM_CRLF))
        self.assertEqual(bare["classification"], "irregular-newline")
        content = audit.classify_profile_bytes(FILM_DIGIT, fnv(FILM_CRLF))
        self.assertEqual(content["classification"], "content-change")
        no_newline = audit.classify_profile_bytes(PAPER, fnv(b"{ }"))
        self.assertEqual(no_newline["classification"], "content-change")

    def test_parse_json_document_never_exposes_folded_duplicates(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":2,"a":1}'):
            value, duplicates, error = audit.parse_json_document(raw)
            self.assertIsNone(value)
            self.assertIsNone(error)
            self.assertEqual(duplicates, [
                {"path": "$", "key": "a", "occurrences": [0, 1]}])

        value, duplicates, error = audit.parse_json_document(
            b'{"a":1,"b":{"c":2}}')
        self.assertEqual(value, {"a": 1, "b": {"c": 2}})
        self.assertEqual(duplicates, [])
        self.assertIsNone(error)

        value, duplicates, error = audit.parse_json_document(
            b'{"outer":{"x":1,"x":2},"tail":3}')
        self.assertIsNone(value)
        self.assertIsNone(error)
        self.assertEqual(duplicates, [
            {"path": '$["outer"]', "key": "x", "occurrences": [0, 1]}])

        value, duplicates, error = audit.parse_json_document(
            b'{"outer":{"x":1,"x":2},"outer":{"y":3,"y":4}}')
        self.assertIsNone(value)
        self.assertIsNone(error)
        diagnostics = {(item["path"], item["key"], tuple(item["occurrences"]))
                       for item in duplicates}
        self.assertEqual(diagnostics, {
            ("$", "outer", (0, 1)),
            ('$["outer"]', "x", (0, 1)),
            ('$["outer"]', "y", (0, 1)),
        })

        value, duplicates, error = audit.parse_json_document(
            b'{"items":[{"z":1,"z":2}]}')
        self.assertIsNone(value)
        self.assertEqual(duplicates, [
            {"path": '$["items"][0]', "key": "z", "occurrences": [0, 1]}])

        value, duplicates, error = audit.parse_json_document(b'{"a":')
        self.assertIsNone(value)
        self.assertEqual(duplicates, [])
        self.assertEqual(error["code"], "invalid-json")

    def test_deep_json_reports_error_without_touching_inputs(self):
        with temp_dir() as tmp:
            root = standard_root(tmp / "resources")
            depth = sys.getrecursionlimit() + 100
            (root / "minilab" / "index.json").write_bytes(
                b"[" * depth + b"1" + b"]" * depth)
            before = snapshot(root)
            path = tmp / "report.json"
            code, _, err = self.run_cli([
                "--resources", str(root), "--report", str(path)])
            self.assertEqual(code, 1, err)
            self.assertEqual(snapshot(root), before)
            report = json.loads(path.read_bytes())
            for policy in audit.POLICIES:
                self.assertEqual(codes(report, policy), ["invalid-json"])

    def test_policy_matrix(self):
        cases = (
            ("raw", FILM_CRLF, fnv(FILM_CRLF), True, True,
             "raw-match", 0, 0),
            ("lf_vs_crlf_pin", FILM_LF, fnv(FILM_CRLF), False, True,
             "newline-only", 2, 0),
            ("crlf_vs_lf_pin", FILM_CRLF, fnv(FILM_LF), False, True,
             "newline-only", 2, 0),
            ("mixed", FILM_MIXED, fnv(FILM_CRLF), False, False,
             "mixed-newlines", 0, 2),
            ("bare_cr", FILM_BARE_CR, fnv(FILM_CRLF), False, False,
             "irregular-newline", 0, 2),
            ("digit", FILM_DIGIT, fnv(FILM_CRLF), False, False,
             "content-change", 0, 2),
        )
        for name, film, film_pin, strict_ok, newline_ok, classification, strict_only, common in cases:
            with self.subTest(case=name), temp_dir() as tmp:
                root = standard_root(tmp / "resources", film=film,
                                     film_hash=film_pin)
                before = snapshot(root)
                report = audit.audit_catalog(root, "both")
                self.assertEqual(snapshot(root), before)
                self.assertEqual(report["policies"]["strict"]["passed"], strict_ok)
                self.assertEqual(report["policies"]["newline"]["passed"], newline_ok)
                self.assertEqual(report["exit_code"], int(not (strict_ok and newline_ok)))
                self.assertEqual(len(report["comparison"]["strict_only_problems"]),
                                 strict_only)
                self.assertEqual(report["comparison"]["common_problem_count"], common)
                self.assertEqual(len(report["comparison"]["newline_only_problems"]), 0)
                counts = report["catalog"]["profile_classifications"]["direct"]
                if classification == "raw-match":
                    self.assertEqual(counts["raw-match"], 4)
                else:
                    self.assertEqual(counts[classification], 2)
                    self.assertEqual(counts["raw-match"], 2)
                for check in report["profile_checks"]:
                    if check["role"] == "film":
                        self.assertEqual(check["classification"], classification)
                        self.assertEqual(check["policy_ok"]["strict"], strict_ok)
                        self.assertEqual(check["policy_ok"]["newline"], newline_ok)
                    else:
                        self.assertEqual(check["classification"], "raw-match")

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources")
            (root / "profiles" / "f.json").unlink()
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertFalse(report["policies"]["strict"]["passed"])
            self.assertFalse(report["policies"]["newline"]["passed"])
            self.assertEqual(count_code(report, "strict", "profile-missing"), 2)
            self.assertEqual(count_code(report, "newline", "profile-missing"), 2)
            self.assertEqual(
                report["catalog"]["profile_classifications"]["direct"]["missing"], 2)
            self.assertEqual(
                report["catalog"]["profile_classifications"]["direct"]["raw-match"], 2)

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources", paper_hash=fnv(b"{ }"))
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertFalse(report["policies"]["strict"]["passed"])
            self.assertFalse(report["policies"]["newline"]["passed"])
            self.assertEqual(count_code(report, "strict", "profile-content-change"), 2)
            self.assertEqual(count_code(report, "newline", "profile-content-change"), 2)

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources", film=FILM_LF,
                                 film_hash=fnv(FILM_CRLF))
            before = snapshot(root)
            code, out, _ = self.run_cli(["--resources", str(root), "--policy", "strict"])
            self.assertEqual(code, 1)
            self.assertIn("strict: FAIL", out)
            self.assertIn("newline: PASS", out)
            self.assertIn("comparison: strict_only=2", out)
            code, out, _ = self.run_cli(["--resources", str(root), "--policy", "newline"])
            self.assertEqual(code, 0)
            self.assertIn("policy=newline exit=0", out)
            code, out, _ = self.run_cli(["--resources", str(root), "--policy", "both"])
            self.assertEqual(code, 1)
            self.assertIn("policy=both exit=1", out)
            self.assertEqual(snapshot(root), before)

    def test_duplicate_keys_rejected_before_overwrite(self):
        good = entry_for("lut.bin", TABLE_F16)
        bad = entry_for("absent.bin", TABLE_F16)
        raw_entry = (
            '{"file":"lut.bin","file":"absent.bin","side":65,"dtype":"float16",'
            f'"hash":"{fnv(TABLE_F16)}","film_hash":"{fnv(FILM_CRLF)}",'
            f'"paper_hash":"{fnv(PAPER)}"}}')
        cases = (
            ("space_bad_first",
             manual_index([("f|p", [("A", bad), ("A", good), ("B", good)])]),
             "A", 1),
            ("space_bad_last",
             manual_index([("f|p", [("A", good), ("A", bad), ("B", good)])]),
             "A", 1),
            ("space_both_good",
             manual_index([("f|p", [("A", good), ("A", good), ("B", good)])]),
             "A", 1),
            ("pair_duplicate",
             manual_index([("f|p", [("A", good)]), ("f|p", [("A", bad)])]),
             "f|p", 1),
            ("entry_field_duplicate",
             manual_index([("f|p", [("A", raw_entry), ("B", good)])]),
             "file", 1),
            ("root_duplicate",
             '{"version":1,"version":1,"pairs":{"f|p":{"A":'
             + json.dumps(good, separators=(",", ":")) + '}}}',
             "version", 1),
        )
        for name, index_text, key, expected_count in cases:
            with self.subTest(case=name), temp_dir() as tmp:
                root = write_fixture(tmp / "resources", index_text=index_text,
                                     tables={"lut.bin": TABLE_F16})
                before = snapshot(root)
                report = audit.audit_catalog(root, "both")
                self.assertEqual(snapshot(root), before)
                self.assertFalse(report["catalog"]["checked"])
                self.assertEqual(report["profile_checks"], [])
                self.assertEqual(report["table_checks"], [])
                for policy in ("strict", "newline"):
                    self.assertFalse(report["policies"][policy]["passed"])
                    self.assertEqual(codes(report, policy), ["duplicate-key"] * expected_count)
                    problem = report["policies"][policy]["problems"][0]
                    self.assertEqual(problem["duplicate"]["key"], key)
                    self.assertEqual(problem["duplicate"]["occurrences"], [0, 1])
                self.assertEqual(report["documents"][0]["status"], "duplicate-keys")
                code, _, _ = self.run_cli(
                    ["--resources", str(root), "--policy", "newline"])
                self.assertEqual(code, 1)
                self.assertEqual(snapshot(root), before)

        profile_cases = (
            ("profile_duplicate", b'{"x":1,"x":2}', "x", 1),
            ("profile_nested_duplicate", b'{"data":[{"a":1,"a":2}]}', "a", 1),
            ("profile_alias_duplicate",
             b'{"derived_from":"base","derived_from":"other"}', "derived_from", 1),
        )
        for name, profile_bytes, key, expected_count in profile_cases:
            with self.subTest(case=name), temp_dir() as tmp:
                root = standard_root(tmp / "resources", film=profile_bytes,
                                     film_hash=fnv(profile_bytes))
                before = snapshot(root)
                report = audit.audit_catalog(root, "both")
                self.assertEqual(snapshot(root), before)
                self.assertTrue(report["catalog"]["checked"])
                for policy in ("strict", "newline"):
                    self.assertFalse(report["policies"][policy]["passed"])
                    self.assertEqual(codes(report, policy),
                                     ["duplicate-key"] * expected_count)
                    problem = report["policies"][policy]["problems"][0]
                    self.assertEqual(problem["path"], "profiles/f.json")
                    self.assertEqual(problem["duplicate"]["key"], key)
                    self.assertEqual(problem["duplicate"]["occurrences"], [0, 1])
                self.assertEqual(
                    report["catalog"]["profile_classifications"]["direct"]["raw-match"], 4)

    def test_shared_tables_and_table_integrity(self):
        def shared_fixture(root, *, table=TABLE_F16, table_present=True,
                           entry_overrides=None):
            entry = entry_for("shared.lut3d", table)
            if entry_overrides:
                entry.update(entry_overrides)
            pairs = {
                "f|p": {"A": entry, "B": entry},
                "f2|p": {"A": entry, "B": entry},
            }
            profiles = {"f2.json": FILM_CRLF}
            tables = {"shared.lut3d": table} if table_present else {}
            return write_fixture(root, profiles=profiles, tables=tables, pairs=pairs)

        with temp_dir() as tmp:
            root = shared_fixture(tmp / "resources")
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertTrue(report["policies"]["strict"]["passed"])
            self.assertTrue(report["policies"]["newline"]["passed"])
            catalog = report["catalog"]
            self.assertEqual(catalog["table_references"], 4)
            self.assertEqual(catalog["unique_tables"], 1)
            self.assertEqual(len(catalog["shared_tables"]), 1)
            self.assertEqual(len(catalog["shared_tables"][0]["references"]), 4)
            self.assertEqual(catalog["profile_references"], 8)
            self.assertEqual(catalog["unique_profiles"], 3)
            self.assertEqual(
                catalog["profile_classifications"]["direct"]["raw-match"], 8)

        with temp_dir() as tmp:
            root = shared_fixture(tmp / "resources")
            table = root / "minilab" / "shared.lut3d"
            table.write_bytes(TABLE_F16[:-1] + b"\x01")
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "table-hash"), 4)
                self.assertEqual(count_code(report, policy, "table-size"), 0)
            outcomes = report["table_checks"][0]["outcomes"]
            self.assertEqual(len(outcomes), 4)
            self.assertTrue(all(issues == ["table-hash"] for issues in outcomes.values()))

        with temp_dir() as tmp:
            root = shared_fixture(tmp / "resources", table_present=False)
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "table-missing"), 4)
            self.assertFalse(report["table_checks"][0]["exists"])
            self.assertTrue(all(issues == ["table-missing"]
                                for issues in report["table_checks"][0]["outcomes"].values()))

        with temp_dir() as tmp:
            root = shared_fixture(tmp / "resources")
            (root / "minilab" / "shared.lut3d").write_bytes(TABLE_F16[:-1])
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "table-size"), 4)
                self.assertEqual(count_code(report, policy, "table-hash"), 4)
                self.assertEqual(count_code(report, policy, "table-header"), 0)

        bad_side = struct.pack("<i3f3f", 64, -1.0, -1.0, -1.0, 1.0, 1.0, 1.0) \
            + bytes(65 ** 3 * 3 * 2)
        bad_domain = struct.pack("<i3f3f", 65, -1.0, -1.0, -1.0, -1.0, 1.0, 1.0) \
            + bytes(65 ** 3 * 3 * 2)
        for name, bad_table in (("side", bad_side), ("domain", bad_domain)):
            with self.subTest(case=name), temp_dir() as tmp:
                root = shared_fixture(tmp / "resources", table=bad_table)
                before = snapshot(root)
                report = audit.audit_catalog(root, "both")
                self.assertEqual(snapshot(root), before)
                for policy in ("strict", "newline"):
                    self.assertEqual(count_code(report, policy, "table-header"), 4)
                    self.assertEqual(count_code(report, policy, "table-hash"), 0)
                    self.assertEqual(count_code(report, policy, "table-size"), 0)

        with temp_dir() as tmp:
            root = shared_fixture(
                tmp / "resources",
                entry_overrides={"hash": "0" * 16})
            # Both entries share the wrong pin, so every reference fails.
            report = audit.audit_catalog(root, "both")
            self.assertEqual(count_code(report, "strict", "table-hash"), 4)

        with temp_dir() as tmp:
            root = write_fixture(
                tmp / "resources",
                tables={"shared.lut3d": TABLE_F16},
                pairs={"f|p": {
                    "A": entry_for("shared.lut3d", TABLE_F16),
                    "B": entry_for("shared.lut3d", TABLE_F16, hash="0" * 16),
                }})
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertEqual(count_code(report, "strict", "table-hash"), 1)
            self.assertEqual(count_code(report, "newline", "table-hash"), 1)
            outcomes = report["table_checks"][0]["outcomes"]
            self.assertEqual(outcomes["f|p [A] table"], [])
            self.assertEqual(outcomes["f|p [B] table"], ["table-hash"])

        with temp_dir() as tmp:
            root = write_fixture(
                tmp / "resources",
                tables={"shared.lut3d": TABLE_F16},
                pairs={"f|p": {
                    "A": entry_for("shared.lut3d", TABLE_F16, dtype="float32"),
                    "B": entry_for("shared.lut3d", TABLE_F16, dtype="float32"),
                }})
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "table-size"), 2)
                self.assertEqual(count_code(report, policy, "table-hash"), 0)

        with temp_dir() as tmp:
            outside = tmp / "outside.lut3d"
            outside.write_bytes(TABLE_F16)
            before_outside = outside.read_bytes()
            root = write_fixture(
                tmp / "resources",
                tables={},
                pairs={"f|p": {
                    "A": entry_for("../outside.lut3d", TABLE_F16),
                    "B": entry_for("sub/lut.bin", TABLE_F16),
                }})
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertEqual(outside.read_bytes(), before_outside)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "table-name-invalid"), 2)
                self.assertEqual(count_code(report, policy, "table-missing"), 0)
            self.assertEqual(report["catalog"]["table_references"], 0)
            self.assertEqual(report["catalog"]["unique_tables"], 0)

    def test_profile_references_alias_and_overlay(self):
        def alias_fixture(root, *, film=ALIAS, base=BASE_CRLF,
                          base_pin=None, include_base=True, entry_extra=None,
                          base_present=True):
            if base_pin is None:
                base_pin = fnv(base)
            entry = {
                "file": "lut.bin", "side": 65, "dtype": "float16",
                "hash": fnv(TABLE_F16),
                "film_hash": fnv(film),
                "paper_hash": fnv(PAPER),
            }
            if include_base:
                entry["film_base_hash"] = base_pin
            if entry_extra:
                entry.update(entry_extra)
            profiles = {"base.json": base} if base_present else {}
            pairs = {"f|p": {"A": entry, "B": entry}}
            return write_fixture(root, film=film, profiles=profiles,
                                 tables={"lut.bin": TABLE_F16}, pairs=pairs)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources")
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertTrue(report["policies"]["strict"]["passed"])
            self.assertTrue(report["policies"]["newline"]["passed"])
            self.assertEqual(report["catalog"]["direct_profile_references"], 4)
            self.assertEqual(report["catalog"]["base_profile_references"], 2)
            self.assertEqual(report["catalog"]["unique_profiles"], 3)
            self.assertEqual(
                report["catalog"]["profile_classifications"]["base"]["raw-match"], 2)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources")
            (root / "profiles" / "base.json").write_bytes(b'{"x":2}')
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertFalse(report["policies"][policy]["passed"])
                self.assertEqual(count_code(report, policy, "base-content-change"), 2)
            self.assertEqual(
                report["catalog"]["profile_classifications"]["base"]["content-change"], 2)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources", base=BASE_LF,
                                 base_pin=fnv(BASE_CRLF))
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertFalse(report["policies"]["strict"]["passed"])
            self.assertTrue(report["policies"]["newline"]["passed"])
            self.assertEqual(count_code(report, "strict", "base-newline-only"), 2)
            self.assertEqual(count_code(report, "newline", "base-newline-only"), 0)
            self.assertEqual(len(report["comparison"]["strict_only_problems"]), 2)
            self.assertEqual(
                report["catalog"]["profile_classifications"]["base"]["newline-only"], 2)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources", base=BASE_MIXED,
                                 base_pin=fnv(BASE_CRLF))
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "base-mixed-newlines"), 2)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources", base_present=False)
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "base-profile-missing"), 2)
            self.assertEqual(
                report["catalog"]["profile_classifications"]["base"]["missing"], 2)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources", include_base=False)
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(
                    count_code(report, policy, "profile-alias-without-base-hash"), 2)
            self.assertEqual(report["catalog"]["base_profile_references"], 0)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources", film=FILM_CRLF,
                                 base_pin=fnv(BASE_CRLF))
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(
                    count_code(report, policy, "profile-base-hash-without-alias"), 2)
            self.assertEqual(report["catalog"]["base_profile_references"], 0)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources",
                                 film=b'{"derived_from":"../base"}')
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(
                    count_code(report, policy, "profile-invalid-derived-from"), 1)
            self.assertEqual(report["catalog"]["base_profile_references"], 0)

        with temp_dir() as tmp:
            root = alias_fixture(tmp / "resources", base_pin="bad")
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertFalse(report["policies"][policy]["passed"])
                self.assertEqual(count_code(report, policy, "entry-profile-pin"), 2)
            self.assertEqual(report["catalog"]["base_profile_references"], 0)

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources", film=b'{"x":',
                                 film_hash=fnv(b'{"x":'))
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "invalid-json"), 1)
            self.assertEqual(
                report["catalog"]["profile_classifications"]["direct"]["raw-match"], 4)

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources", film=b"[]",
                                 film_hash=fnv(b"[]"))
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            for policy in ("strict", "newline"):
                self.assertEqual(count_code(report, policy, "invalid-json"), 1)

        with temp_dir() as tmp:
            root = write_fixture(
                tmp / "resources",
                profiles={"p.json": PAPER},
                tables={"lut.bin": TABLE_F16},
                pairs={"f|p": {
                    "A": entry_for("lut.bin", TABLE_F16,
                                   film_hash=fnv(FILM_CRLF),
                                   paper_hash=fnv(PAPER)),
                    "B": entry_for("lut.bin", TABLE_F16,
                                   film_hash=fnv(FILM_CRLF),
                                   paper_hash=fnv(PAPER)),
                }},
                standard_profiles=False)
            overlay = tmp / "resources_product" / "profiles"
            overlay.mkdir(parents=True)
            (overlay / "f.json").write_bytes(FILM_CRLF)
            before_root = snapshot(root)
            before_overlay = snapshot(tmp / "resources_product")
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before_root)
            self.assertEqual(snapshot(tmp / "resources_product"), before_overlay)
            self.assertTrue(report["policies"]["strict"]["passed"])
            self.assertTrue(report["policies"]["newline"]["passed"])
            sources = {(check["stock"], check["profile"], check["source"])
                       for check in report["profile_checks"]}
            self.assertIn(("f", "resources_product/profiles/f.json",
                           "resources_product"), sources)
            self.assertIn(("p", "profiles/p.json", "resources"), sources)

    def test_r4_01_reproduction_and_write_safety(self):
        def run_rebake_write(root):
            out, err = io.StringIO(), io.StringIO()
            with patch.object(sys, "argv",
                              ["rebake", "--resources", str(root), "--write"]), \
                    contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                code = pins.rebake.main()
            return code, out.getvalue(), err.getvalue()

        for case in synth.CASES:
            name, film, keys, state = case[:4]
            with self.subTest(case=name), temp_dir() as tmp:
                root = tmp / "resources"
                root.mkdir()
                synth.write_catalog(root, film, keys, state)
                before = snapshot(root)
                report = audit.audit_catalog(root, "both")
                self.assertEqual(snapshot(root), before)
                if name in ("dup_first_bad", "dup_last_bad"):
                    self.assertFalse(report["catalog"]["checked"])
                    for policy in ("strict", "newline"):
                        self.assertEqual(codes(report, policy), ["duplicate-key"])
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        catalog_code = pins.catalog.main(["check", str(root)])
                    self.assertEqual(catalog_code, 0 if name == "dup_first_bad" else 1)
                    self.assertEqual(snapshot(root), before)
                    code, _, _ = run_rebake_write(root)
                    self.assertEqual(code, 0 if name == "dup_first_bad" else 1)
                    self.assertEqual(snapshot(root), before)
                elif name == "base":
                    for policy in ("strict", "newline"):
                        self.assertEqual(count_code(report, policy, "table-header"), 2)
                        self.assertEqual(codes(report, policy), ["table-header"] * 2)
                    self.assertEqual(
                        report["catalog"]["profile_classifications"]["direct"]["raw-match"], 4)
                elif name == "lf":
                    self.assertFalse(report["policies"]["strict"]["passed"])
                    self.assertFalse(report["policies"]["newline"]["passed"])
                    self.assertEqual(count_code(report, "strict", "profile-newline-only"), 2)
                    self.assertEqual(count_code(report, "newline", "profile-newline-only"), 0)
                    self.assertEqual(count_code(report, "strict", "table-header"), 2)
                    self.assertEqual(count_code(report, "newline", "table-header"), 2)
                    self.assertEqual(len(report["comparison"]["strict_only_problems"]), 2)
                    self.assertEqual(
                        report["catalog"]["profile_classifications"]["direct"]["newline-only"], 2)
                elif name == "mixed":
                    for policy in ("strict", "newline"):
                        self.assertEqual(count_code(report, policy, "profile-mixed-newlines"), 2)
                        self.assertEqual(count_code(report, policy, "table-header"), 2)
                elif name == "digit":
                    for policy in ("strict", "newline"):
                        self.assertEqual(count_code(report, policy, "profile-content-change"), 2)
                        self.assertEqual(count_code(report, policy, "table-header"), 2)
                elif name == "missing":
                    self.assertEqual(count_code(report, "strict", "table-missing"), 2)
                    self.assertEqual(count_code(report, "newline", "table-missing"), 2)
                    self.assertEqual(count_code(report, "strict", "profile-newline-only"), 2)
                    self.assertEqual(count_code(report, "newline", "profile-newline-only"), 0)
                    self.assertEqual(count_code(report, "strict", "table-header"), 0)
                    code, _, _ = run_rebake_write(root)
                    self.assertEqual(code, 1)
                    self.assertEqual(snapshot(root), before)
                elif name == "bitflip":
                    for policy in ("strict", "newline"):
                        self.assertEqual(count_code(report, policy, "table-hash"), 2)
                        self.assertEqual(count_code(report, policy, "table-header"), 2)
                    self.assertEqual(count_code(report, "strict", "profile-newline-only"), 2)
                    self.assertEqual(count_code(report, "newline", "profile-newline-only"), 0)
                    code, _, _ = run_rebake_write(root)
                    self.assertEqual(code, 1)
                    self.assertEqual(snapshot(root), before)

        # Characterize the unmodified rebake tool's remaining duplicate-key gap:
        # with a stale film pin it rewrites the index and collapses the duplicate.
        with temp_dir() as tmp:
            root = tmp / "resources"
            root.mkdir()
            synth.write_catalog(root, synth.LF, "XAB", "ok")
            before = snapshot(root)
            report = audit.audit_catalog(root, "both")
            self.assertEqual(snapshot(root), before)
            self.assertFalse(report["catalog"]["checked"])
            self.assertEqual(codes(report, "strict"), ["duplicate-key"])
            code, _, _ = run_rebake_write(root)
            self.assertEqual(code, 0)
            self.assertNotEqual(snapshot(root), before)
            spaces = json.loads((root / "minilab" / "index.json").read_bytes())["pairs"]["f|p"]
            self.assertEqual(set(spaces), {"A", "B"})

    def test_actual_resources_read_only(self):
        resources = Path(__file__).resolve().parents[4] / "resources"
        index = resources / "minilab" / "index.json"
        if not index.is_file():
            self.skipTest("actual engine/resources catalog not present")
        self.assertEqual(hashlib.sha256(index.read_bytes()).hexdigest(), pins.INDEX_SHA)
        before = snapshot(resources)
        with temp_dir() as tmp:
            report_path = tmp / "report.json"
            code, out, err = self.run_cli([
                "--resources", str(resources), "--policy", "newline",
                "--report", str(report_path)])
            self.assertEqual(code, 0, err)
            self.assertEqual(snapshot(resources), before)
            self.assertEqual(sorted(path.name for path in tmp.iterdir()),
                             ["report.json"])
            report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertIn("strict: FAIL", out)
        self.assertIn("newline: PASS", out)
        self.assertIn("comparison: strict_only=44 newline_only=0 common=0", out)
        self.assertEqual(report["schema"], 1)
        self.assertEqual(report["policy"], "newline")
        self.assertEqual(report["exit_code"], 0)
        self.assertTrue(report["policies"]["newline"]["passed"])
        self.assertEqual(report["policies"]["newline"]["problem_count"], 0)
        self.assertFalse(report["policies"]["strict"]["passed"])
        self.assertEqual(report["policies"]["strict"]["problem_count"], 44)
        self.assertEqual({problem["code"]
                          for problem in report["policies"]["strict"]["problems"]},
                         {"profile-newline-only"})
        self.assertEqual(len(report["comparison"]["strict_only_problems"]), 44)
        self.assertEqual(report["comparison"]["newline_only_problems"], [])
        catalog = report["catalog"]
        self.assertTrue(catalog["checked"])
        self.assertEqual(catalog["pairs"], 11)
        self.assertEqual(catalog["entries"], 22)
        self.assertEqual(catalog["table_references"], 22)
        self.assertEqual(catalog["unique_tables"], 12)
        self.assertEqual(len(catalog["shared_tables"]), 10)
        self.assertTrue(all(len(item["references"]) == 2
                            for item in catalog["shared_tables"]))
        self.assertIn("kodak_vision3_50d__kodak_2383.lut3d",
                      {item["file"] for item in catalog["shared_tables"]})
        self.assertEqual(catalog["profile_references"], 44)
        self.assertEqual(catalog["direct_profile_references"], 44)
        self.assertEqual(catalog["base_profile_references"], 0)
        self.assertEqual(catalog["unique_profiles"], 14)
        self.assertEqual(
            catalog["profile_classifications"]["direct"]["newline-only"], 44)
        self.assertEqual(
            catalog["profile_classifications"]["direct"]["raw-match"], 0)
        for check in report["table_checks"]:
            self.assertTrue(check["exists"])
            self.assertTrue(check["header"]["valid"])
            self.assertTrue(all(issues == [] for issues in check["outcomes"].values()))

    def test_cli_contract_and_report_atomicity(self):
        with temp_dir() as tmp:
            root = standard_root(tmp / "resources")
            before = snapshot(root)
            code, out, err = self.run_cli(["--resources", str(root)])
            self.assertEqual(code, 0, err)
            self.assertIn("policy=newline exit=0", out)
            self.assertIn("strict: PASS", out)
            self.assertIn("newline: PASS", out)
            out_dir = tmp / "out"
            out_dir.mkdir()
            report_path = out_dir / "report.json"
            code, _, err = self.run_cli([
                "--resources", str(root), "--report", str(report_path)])
            self.assertEqual(code, 0, err)
            self.assertEqual(sorted(path.name for path in out_dir.iterdir()),
                             ["report.json"])
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], 1)
            self.assertEqual(report["policy"], "newline")
            self.assertEqual(report["exit_code"], 0)
            self.assertTrue(report["policies"]["strict"]["passed"])
            self.assertTrue(report["policies"]["newline"]["passed"])
            report_path.write_text("stale", encoding="utf-8")
            code, _, err = self.run_cli([
                "--resources", str(root), "--report", str(report_path)])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(report_path.read_text(encoding="utf-8"))["exit_code"], 0)
            self.assertEqual(snapshot(root), before)

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources", film=FILM_LF,
                                 film_hash=fnv(FILM_CRLF))
            before = snapshot(root)
            code, out, _ = self.run_cli(["--resources", str(root)])
            self.assertEqual(code, 0)
            self.assertIn("policy=newline exit=0", out)
            self.assertIn("strict: FAIL", out)
            self.assertIn("newline: PASS", out)
            for policy, expected in (("strict", 1), ("newline", 0), ("both", 1)):
                code, _, _ = self.run_cli(
                    ["--resources", str(root), "--policy", policy])
                self.assertEqual(code, expected)
            out_dir = tmp / "out"
            out_dir.mkdir()
            report_path = out_dir / "report.json"
            code, _, _ = self.run_cli([
                "--resources", str(root), "--policy", "both",
                "--report", str(report_path)])
            self.assertEqual(code, 1)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["exit_code"], 1)
            self.assertFalse(report["policies"]["strict"]["passed"])
            self.assertTrue(report["policies"]["newline"]["passed"])
            self.assertEqual(len(report["comparison"]["strict_only_problems"]), 2)
            self.assertEqual(snapshot(root), before)

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources")
            before = snapshot(root)
            with self.assertRaises(SystemExit) as caught, \
                    contextlib.redirect_stderr(io.StringIO()):
                audit.main([])
            self.assertEqual(caught.exception.code, 2)
            with self.assertRaises(SystemExit) as caught, \
                    contextlib.redirect_stderr(io.StringIO()):
                audit.main(["--resources", str(root), "--policy", "bogus"])
            self.assertEqual(caught.exception.code, 2)
            self.assertEqual(self.run_cli(["--resources", str(tmp / "missing")])[0], 2)
            self.assertEqual(self.run_cli(
                ["--resources", str(root / "minilab" / "index.json")])[0], 2)
            inside = root / "minilab" / "report.json"
            self.assertEqual(self.run_cli(
                ["--resources", str(root), "--report", str(inside)])[0], 2)
            self.assertFalse(inside.exists())
            overlay = tmp / "resources_product"
            overlay.mkdir()
            overlay_report = overlay / "report.json"
            self.assertEqual(self.run_cli(
                ["--resources", str(root), "--report", str(overlay_report)])[0], 2)
            self.assertFalse(overlay_report.exists())
            missing_parent = tmp / "nope" / "report.json"
            self.assertEqual(self.run_cli(
                ["--resources", str(root), "--report", str(missing_parent)])[0], 2)
            self.assertFalse(missing_parent.parent.exists())
            out_dir = tmp / "out"
            out_dir.mkdir()
            self.assertEqual(self.run_cli(
                ["--resources", str(root), "--report", str(out_dir)])[0], 2)
            self.assertEqual(snapshot(root), before)

        with temp_dir() as tmp:
            root = standard_root(tmp / "resources")
            out_dir = tmp / "out"
            out_dir.mkdir()
            report_path = out_dir / "report.json"
            report_path.write_text('{"old": true}\n', encoding="utf-8")
            before = snapshot(root)
            with patch.object(audit.os, "replace", side_effect=OSError("boom")):
                code, _, err = self.run_cli([
                    "--resources", str(root), "--report", str(report_path)])
            self.assertEqual(code, 2)
            self.assertIn("cannot write report", err)
            self.assertEqual(report_path.read_text(encoding="utf-8"),
                             '{"old": true}\n')
            self.assertEqual(list(out_dir.iterdir()), [report_path])
            self.assertEqual(snapshot(root), before)

    def test_python_and_cli_default_policy_report_both(self):
        self.assertEqual(audit.DEFAULT_POLICY, "newline")
        with temp_dir() as tmp:
            root = standard_root(tmp / "resources", film=FILM_LF,
                                 film_hash=fnv(FILM_CRLF))
            before = snapshot(root)
            report = audit.audit_catalog(root)
            self.assertEqual(snapshot(root), before)
            self.assertEqual(report["policy"], "newline")
            self.assertEqual(report["exit_code"], 0)
            self.assertEqual(set(report["policies"]), {"strict", "newline"})
            self.assertFalse(report["policies"]["strict"]["passed"])
            self.assertTrue(report["policies"]["newline"]["passed"])
            self.assertEqual(len(report["comparison"]["strict_only_problems"]), 2)

            args = audit.build_parser().parse_args(["--resources", str(root)])
            self.assertEqual(args.policy, audit.DEFAULT_POLICY)
            code, out, err = self.run_cli(["--resources", str(root)])
            self.assertEqual(code, report["exit_code"], err)
            self.assertIn("policy=newline exit=0", out)
            self.assertIn("strict: FAIL", out)
            self.assertIn("newline: PASS", out)
            self.assertIn("comparison: strict_only=2", out)

            out_dir = tmp / "out"
            out_dir.mkdir()
            report_path = out_dir / "report.json"
            code, _, err = self.run_cli([
                "--resources", str(root), "--report", str(report_path)])
            self.assertEqual(code, 0, err)
            cli_report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(cli_report["policy"], report["policy"])
            self.assertEqual(cli_report["exit_code"], report["exit_code"])
            self.assertEqual(set(cli_report["policies"]), {"strict", "newline"})
            self.assertEqual(len(cli_report["comparison"]["strict_only_problems"]), 2)
            self.assertEqual(snapshot(root), before)


if __name__ == "__main__":
    unittest.main()
