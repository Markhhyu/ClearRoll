"""Black-box tests for the offline B5 CLI using synthetic records."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import preflight


SCRIPT = Path(__file__).resolve().with_name("preflight.py")
INVALID = {"status": "invalid", "product_eligible": False, "routes": []}


def route(task, **changes):
    gates = ["B4", "B3", "B2", "B1"]
    if task == "A1":
        gates.append("B0")
    return {
        "task": task,
        "author": "alpha",
        "reviewer": "beta",
        "scope": "合成",
        "checks": [{"gate": gate, "state": "verified", "evidence": "ref"} for gate in gates],
        **changes,
    }


def encode(*routes):
    return json.dumps({"schema": 1, "routes": routes}, ensure_ascii=False).encode("utf-8")


def result(task, *issues):
    return {
        "task": task,
        "status": "blocked" if issues else "ready_for_review",
        "issues": [{"gate": gate, "code": code} for gate, code in issues],
    }


class PreflightTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "合成 input.json"

    def invoke(self, code, expected, *args):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            cwd=self.path.parent,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(proc.returncode, code)
        report = json.loads(proc.stdout.decode("utf-8"))
        self.assertIs(report["product_eligible"], False)
        self.assertEqual(report, expected)
        return proc.stdout

    def check_report(self, raw, code, *results):
        self.path.write_bytes(raw)
        status = ("ready_for_review", "blocked", "invalid")[code]
        expected = {"status": status, "product_eligible": False, "routes": list(results)}
        return self.invoke(code, expected, self.path)

    def test_all_verified_sorted_and_opaque(self):
        tasks = ["A1", "C1", "D1", "D2", "G1", "L1", "P1", "S1"]
        routes = [route(task) for task in reversed(tasks)]
        routes[0]["checks"][0].update(evidence="nonexistent/ref", reason="", unlock=" \n")
        raw = encode(*routes).replace(b"alpha", br"\ud83d\ude00")
        self.check_report(raw, 0, *(result(task) for task in tasks))
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_na_matrix(self):
        required = {
            "A1": ["B0", "B1", "B2", "B3", "B4"],
            "C1": ["B1", "B2", "B3"],
            "D1": ["B1", "B2", "B3"],
            "D2": ["B1", "B2", "B3"],
            "G1": ["B1", "B2"],
            "L1": ["B1", "B2", "B3", "B4"],
            "P1": ["B1", "B2"],
            "S1": ["B1", "B2", "B3"],
        }
        routes = [route(task) for task in required]
        for item in routes:
            for check in item["checks"]:
                check.update(state="na", reason="synthetic boundary")
        expected = [result(t, *((g, "required_na") for g in gates)) for t, gates in required.items()]
        self.check_report(encode(*routes), 1, *expected)

    def test_optional_na_needs_reason_on_declared_route_only(self):
        item = route("P1")
        by_gate = {check["gate"]: check for check in item["checks"]}
        by_gate["B3"].update(state="na", unlock="not a reason")
        by_gate["B4"].update(state="na", reason="out of scope")
        self.check_report(encode(item), 1, result("P1", ("B3", "reason_missing")))
        by_gate["B3"]["reason"] = "no material"
        self.check_report(encode(item), 0, result("P1"))

    def test_empty_checks_and_blank_identities(self):
        raw = encode({"task": "A1", "checks": [], "reviewer": " \t\u3000"})
        self.check_report(raw, 1, result(
            "A1",
            ("B0", "missing"), ("B1", "missing"), ("B2", "missing"),
            ("B3", "missing"), ("B4", "missing"),
            ("route", "author_missing"), ("route", "reviewer_missing"), ("route", "scope_missing"),
        ))

    def test_accumulation_isolation_casefold_and_repeatability(self):
        partial = route("L1", author="\t Straße ", reviewer="STRASSE\u00a0", scope="\u3000", checks=[
            {"gate": "B4", "state": "blocked", "reason": "why", "unlock": "how", "evidence": "ref"},
            {"gate": "B2", "state": "na", "reason": "\n", "unlock": "how"},
            {"gate": "B1", "state": "verified", "evidence": " ", "reason": "why"},
        ])
        optional = route("P1", checks=[
            {"gate": "B3", "state": "blocked", "unlock": "\t"},
            {"gate": "B4", "state": "na", "reason": "why"},
        ])
        raw = encode(optional, route("D1"), partial)
        expected = [
            result("D1"),
            result("L1",
                   ("B1", "evidence_missing"),
                   ("B2", "evidence_missing"), ("B2", "reason_missing"), ("B2", "required_na"),
                   ("B3", "missing"), ("B4", "blocked"),
                   ("route", "scope_missing"), ("route", "self_review")),
            result("P1",
                   ("B1", "missing"), ("B2", "missing"),
                   ("B3", "blocked"), ("B3", "evidence_missing"), ("B3", "reason_missing"),
                   ("B3", "unlock_missing"), ("B4", "evidence_missing")),
        ]
        first = self.check_report(raw, 1, *expected)
        self.assertEqual(self.check_report(raw, 1, *expected), first)

    def test_reason_and_unlock_are_not_interchangeable(self):
        item = route("L1")
        by_gate = {check["gate"]: check for check in item["checks"]}
        by_gate["B1"].update(state="blocked", reason="not measured")
        by_gate["B2"].update(state="blocked", unlock="repeat measurement")
        self.check_report(encode(item), 1, result(
            "L1",
            ("B1", "blocked"), ("B1", "unlock_missing"),
            ("B2", "blocked"), ("B2", "reason_missing"),
        ))

    def test_windows_share_paths_are_rejected_before_file_access(self):
        # Exercise the same branch on both platforms without contacting a share.
        with patch.object(preflight, "os") as system, patch("builtins.open") as reader:
            system.name = "nt"
            for path in (r"\\server\share\x", "//server/share/x", r"\\?\UNC\server\share\x"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    preflight._read(path)
            system.path.isfile.assert_not_called()
            reader.assert_not_called()

            local = r"\\?\C:\data\x"
            reader.return_value.__enter__.return_value.read.return_value = b"ok"
            self.assertEqual(preflight._read(local), b"ok")
            system.path.isfile.assert_called_once_with(local)
            reader.assert_called_once_with(local, "rb")

    def test_arguments_and_io(self):
        self.path.write_bytes(encode(route("A1")))
        bad_args = [
            (), ("--help",), ("absent",), (self.path.parent,),
            (str(self.path) + "/",), (self.path, self.path),
        ]
        for args in bad_args:
            with self.subTest(args=args):
                self.invoke(2, INVALID, *args)
        expected = {"status": "ready_for_review", "product_eligible": False, "routes": [result("A1")]}
        self.invoke(0, expected, self.path.name)
        if sys.platform == "win32" and self.path.drive.endswith(":"):
            self.invoke(0, expected, "\\\\?\\" + str(self.path))

    def test_byte_limit_inclusive(self):
        raw = encode(route("G1")).ljust(1_048_576)
        self.check_report(raw, 0, result("G1"))
        self.check_report(raw + b" ", 2)

    def test_invalid_encoding_json_numbers_and_duplicate_keys(self):
        good = encode(route("A1"))
        cases = [
            b"", b"\xef\xbb\xbf" + good, good.decode().encode("utf-16"), good + b"{}",
            b"[" * 2000 + b"]" * 2000, good.replace(b"alpha", b"\xff"),
            good.replace(b"alpha", br"\ud800"), good.replace(b"ref", br"\udfff"),
            good.replace(b'"schema"', br'"sch\u0065ma":1,"schema"'),
            good.replace(b'"task"', b'"task":"A1","task"'),
            good.replace(b'"state"', b'"state":"verified","state"', 1),
        ]
        for token in (b"true", b"1.0", b"1e0", b"1e999", b"NaN", b"Infinity", b"-Infinity", b"2", b'"1"'):
            cases.append(good.replace(b": 1,", b": " + token + b","))
        for index, raw in enumerate(cases):
            with self.subTest(index=index):
                self.check_report(raw, 2)

    def test_invalid_document(self):
        for value in [None, [], {}, {"routes": [route("C1")]}, {"schema": 1},
                      {"schema": 1, "routes": []}, {"schema": 1, "routes": {}},
                      {"schema": 1, "routes": [route("P1")], "extra": True}]:
            with self.subTest(value=value):
                self.check_report(json.dumps(value).encode(), 2)

    def test_late_structure_error_overrides_all_findings(self):
        bad_routes = [
            None, [], {}, {"task": "A1"}, {"checks": []}, route("V1"), route("A1 "),
            route("P1"), route("C1", task_extra="x"), route("C1", checks={}),
            route("C1", author=None), route("C1", reviewer=1), route("C1", scope=[]),
            {"task": {}, "checks": []},
        ]
        valid = {"gate": "B1", "state": "verified"}
        for check in [
            None, [], {}, {"gate": "B2"}, {"state": "na"}, valid,
            {"gate": "B0", "state": "verified"}, {"gate": "B5", "state": "verified"},
            {"gate": " B2", "state": "na"}, {"gate": [], "state": "verified"},
            {"gate": "B2", "state": "NA"}, {"gate": "B2", "state": "verified "},
            {"gate": "B2", "state": {}}, {"gate": "B2", "state": "verified", "extra": "x"},
            {"gate": "B2", "state": "verified", "evidence": False},
            {"gate": "B2", "state": "verified", "reason": None},
            {"gate": "B2", "state": "verified", "unlock": {}},
        ]:
            bad_routes.append(route("S1", checks=[valid, check]))
        for item in bad_routes:
            with self.subTest(item=item):
                self.check_report(encode({"task": "P1", "checks": []}, item), 2)


if __name__ == "__main__":
    unittest.main()
