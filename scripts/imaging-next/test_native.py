"""Fail closed on missing compiler flags, missing tests, or incomparable inputs."""

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import native


class Controls(unittest.TestCase):
    def test_actual_flags(self):
        command = "g++ -O3 -DNDEBUG -msse4.2 -ffp-contract=off -std=gnu++23"
        native.flags(command, 23)
        for bad in ("-std=gnu++20", "-Ofast", "-ffast-math", "-mavx2", "-ffp-contract=fast", "-flto"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                native.flags(command + " " + bad, 23)
        with self.assertRaises(ValueError):
            native.flags(command, 20)

    def test_exact_test_set(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ctest.xml"
            cases = ET.Element("testsuite")
            for name in sorted(native.TESTS):
                ET.SubElement(cases, "testcase", name=name, status="run")
            tree = ET.ElementTree(cases)
            tree.write(path)
            native.check_tests(path)
            for tag in ("skipped", "failure", "error"):
                with self.subTest(tag=tag), self.assertRaises(ValueError):
                    child = ET.SubElement(cases[0], tag)
                    tree.write(path)
                    cases[0].remove(child)
                    native.check_tests(path)
            cases[0].set("name", cases[1].get("name"))
            tree.write(path)
            with self.assertRaises(ValueError):
                native.check_tests(path)

    def test_changed_resources_or_device(self):
        a = {"gpu": "one", "inputs": {"input_assets_sha256": "first"}}
        for key, value in (("gpu", "two"), ("inputs", {"input_assets_sha256": "second"})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                native.compare(Path(), "a", "b", {"a": a, "b": {**a, key: value}}, {})

    def test_measurement_records_bit_drift(self):
        modes = {
            api: {mode: {"backend": "fixed"} for mode in native.b1.MODES} for api in native.evidence.APIS
        }
        proof = {"gpu": "one", "inputs": {"input_assets_sha256": "same"}}
        files = {"stage.f32": {"changed_elements": 1, "max_abs": 0.0}, "fixed": {"changed_elements": 0}}
        with patch.object(native.evidence, "compare_mode", return_value={"files": files}) as probe:
            result = native.compare(Path(), "a", "b", {"a": proof, "b": proof}, {"a": modes, "b": modes})
        self.assertEqual(probe.call_count, 4)
        self.assertEqual(set(result), {"1.0/default", "1.0/optical", "1.2/default", "1.2/optical"})
        self.assertTrue(all(set(changes) == {"stage.f32"} for changes in result.values()))


if __name__ == "__main__":
    unittest.main()
