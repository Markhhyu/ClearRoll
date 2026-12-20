"""Negative controls for the research build and CTest gate (no GPU required)."""

import copy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import freeze


class GateTests(unittest.TestCase):
    def test_cases(self):
        valid = ["a", "b"]
        digest = hashlib.sha256(b"a\nb").hexdigest()
        self.assertEqual(freeze.validate_cases(valid, digest), valid)
        for cases in ([], valid[1:], valid + valid[:1]):
            with self.subTest(cases=cases), self.assertRaises(ValueError):
                freeze.validate_cases(cases, digest)

    def test_invocation_identity(self):
        with TemporaryDirectory() as tmp:
            build = Path(tmp).resolve()
            env = ["SPEKTRAFILM_VULKAN_API=1.0"]
            test = {"name": "probe_1_0", "command": [str(build / "engine/probe.exe"),
                    "--resources", str(build / "engine/resources")],
                    "properties": [{"name": "WORKING_DIRECTORY", "value": str(build)},
                                   {"name": "ENVIRONMENT", "value": env}]}

            def read():
                return freeze.invocation(test, build, Path("python"), Path("codecs"))
            self.assertEqual(read()["argv"][-1], "$BUILD/engine/resources")
            test["command"][-1] = str(build / "stale")
            with self.assertRaisesRegex(ValueError, "resources"):
                read()
            env.clear()
            with self.assertRaisesRegex(ValueError, "API"):
                read()

    def test_replaced_inputs(self):
        expected = {"binaries": {"host": "h", "dll": "d"}, "resources": {"shader": "s"},
                    "cases": ["case"], "production_tree_sha256": "src"}
        freeze.check_lock(expected, copy.deepcopy(expected))
        for section, key in [("binaries", "host"), ("binaries", "dll"),
                             ("resources", "shader"), ("resources", "extra")]:
            other = copy.deepcopy(expected)
            other[section][key] = "different"
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                freeze.check_lock(expected, other)

    def test_incomplete_or_failed_junit(self):
        case = '<testcase name="a" status="run"></testcase>'
        with TemporaryDirectory() as tmp:
            xml = Path(tmp) / "suite.xml"
            def write(body):
                xml.write_text(f'<testsuite tests="1">{body}</testsuite>', encoding="utf8")
            write(case)
            freeze.audit_junit(xml, ["a"])
            for bad in ("", case * 2, case.replace('"a"', '"other"'), case.replace("run", "notrun"),
                        *(case.replace("</testcase>", f"<{tag}/></testcase>")
                          for tag in ("failure", "error", "skipped"))):
                write(bad)
                with self.subTest(row=bad), self.assertRaises(ValueError):
                    freeze.audit_junit(xml, ["a"])


if __name__ == "__main__":
    unittest.main()
