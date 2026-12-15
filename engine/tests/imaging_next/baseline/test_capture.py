"""B1 report controls. These tests exercise the checker only, without Vulkan."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import capture as c


class CaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "base"
        self.run = Path(tmp.name) / "run"

    @staticmethod
    def fixture(folder):
        report = {"version": 1, "status": "captured", "library_sha256": "dll", "probe_sha256": "probe",
                  "input_assets_sha256": "fake", "modes": {}}
        for mode in c.MODES:
            path = folder / mode
            path.mkdir(parents=True)
            for name in c.FILES:
                dtype, shape = c.LAYOUT[Path(name).suffix]
                array = np.zeros(shape, dtype=dtype)
                if mode == "optical" and name in ("print_spectral.f32", "50d_2383.u16"):
                    array[0, 0, 0] = 1
                array.tofile(path / name)
            (path / "packed.u16").write_bytes((path / "50d_2383.u16").read_bytes())
            cases = {}
            for key, (_, _, route) in c.CASES.items():
                nodes = ["filming.expose.upsample", "filming.develop.curves", "scanning.scan_spectral"]
                if route != "scan":
                    nodes.append("printing.minilab" if mode == "default" and route == "minilab"
                                 else "printing.develop.print_curves")
                cases[key] = {"params": c.recipe(key), "nodes": nodes}
            report["modes"][mode] = {
                "cases": cases, "model": "hanatos2025", "ev_restore": True,
                "probe_matched": True, "backend": {"gpu": "mock"}, "files": c.summarize(path),
            }
        c.write_json(folder / "report.json", report)
        return report

    def test_inherited_reference_flags(self):
        with patch.dict(os.environ, SPK_V2_REFERENCE_OPTICAL="", SPK_REFERENCE_COUPLERS="1",
                        SPEKTRAFILM_DISABLE_FUSION="1"):
            env = c.environment(self.run, "default")
            self.assertNotIn("SPK_V2_REFERENCE_OPTICAL", env)
            self.assertNotIn("SPK_REFERENCE_COUPLERS", env)
            self.assertNotIn("SPEKTRAFILM_DISABLE_FUSION", env)
            self.assertEqual(c.environment(self.run, "optical")["SPK_V2_REFERENCE_OPTICAL"], "1")

    def test_no_mode_or_missing_case(self):
        report = self.fixture(self.base)
        c.verify_coverage(report)
        report["modes"]["default"]["cases"].pop("e100")
        with self.assertRaisesRegex(ValueError, "incomplete coverage"):
            c.verify_coverage(report)
        report["modes"].clear()
        with self.assertRaisesRegex(ValueError, "mode count"):
            c.verify_coverage(report)

    def test_wrong_print_path(self):
        report = self.fixture(self.base)
        a, b = (report["modes"][mode] for mode in c.MODES)
        a["cases"]["50d_2383"] = b["cases"]["50d_2383"]
        with self.assertRaisesRegex(ValueError, "wrong print path"):
            c.verify_coverage(report)

    def test_invalid_frame(self):
        file = self.run.with_suffix(".f32")
        file.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "bad size"):
            c.read_array(file)
        image = c.scene()
        image[0, 0, 0] = np.nan
        image.tofile(file)
        with self.assertRaisesRegex(ValueError, "non-finite"):
            c.read_array(file)

    def test_first_changed_stage(self):
        self.fixture(self.base)
        report = self.fixture(self.run)
        self.assertEqual(c.compare(self.base, self.run, report), {})
        for mode in c.MODES:
            path = self.run / mode
            for filename in ("film_couplers.f32", "film_grain.f32"):
                image = c.read_array(path / filename)
                image[2, 7, 1] = 1e-9
                image.tofile(path / filename)
            report["modes"][mode]["files"] = c.summarize(path)
        c.verify_coverage(report)
        drift = c.compare(self.base, self.run, report)
        self.assertEqual(drift["default"]["first_changed"], "film_couplers.f32")
        self.assertEqual(drift["optical"]["index"], [2, 7, 1])

    def test_wrong_binaries_and_saved_probe(self):
        self.fixture(self.base)
        report = self.fixture(self.run)
        for key in ("library_sha256", "probe_sha256"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "wrong binary"):
                c.compare(self.base, self.run, {**report, key: "other"})
        (self.base / "default" / "packed.u16").write_bytes(b"stale")
        with self.assertRaisesRegex(ValueError, "corrupt saved probe"):
            c.compare(self.base, self.run, report)

    def test_corrupt_saved_reference(self):
        self.fixture(self.base)
        report = self.fixture(self.run)
        path = self.base / "optical" / "grey_print_gain.f64"
        np.ones(3).tofile(path)
        with self.assertRaisesRegex(ValueError, "corrupt baseline"):
            c.compare(self.base, self.run, report)


if __name__ == "__main__":
    unittest.main()
