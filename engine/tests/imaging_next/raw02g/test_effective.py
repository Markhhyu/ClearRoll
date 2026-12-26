"""Counterexamples for off-tree configuration instrumentation and fixed schema."""
import importlib.util
import os
from pathlib import Path
import struct
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("raw02g_effective_tests", HERE / "effective.py")
eff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eff)
ROOT = HERE.parents[3]


class EffectiveTests(unittest.TestCase):
    def source(self):
        return '#include "trace_default.hpp"\n' + eff.ANCHOR + "\n"

    def test_effective_fields_and_duplicate(self):
        got = eff.modify(self.source())
        self.assertIn("params_.enlarger.print_exposure_compensation", got)
        self.assertIn("params_.enlarger.normalize_print_exposure", got)
        self.assertIn("raw02e::full(cur)", got)
        self.assertIn('"effective_config", raw02g_effective, 13', got)
        self.assertEqual(len(eff.FIELDS), 13)
        with self.assertRaises(ValueError):
            eff.modify(got)
        with self.assertRaises(ValueError):
            eff.modify(eff.ANCHOR)
        with self.assertRaises(ValueError):
            eff.modify(self.source() + eff.ANCHOR)

    def test_actual_RAW02E_transformation(self):
        other = importlib.util.spec_from_file_location(
            "raw02g_original_trace", HERE.parent / "raw02e/trace_default.py")
        trace = importlib.util.module_from_spec(other)
        other.loader.exec_module(trace)
        source = (ROOT / eff.REL).read_text(encoding="utf8")
        text = trace.modify("pipeline.cpp", source)
        got = eff.modify(text)
        self.assertEqual(got.count("RAW02G_EFFECTIVE_V1"), 1)
        self.assertIn("raw02e::record", got)

    def test_git_and_hardlink_refused(self):
        with self.assertRaises(ValueError):
            eff.apply(ROOT)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / eff.REL
            source.parent.mkdir(parents=True)
            source.write_text(self.source(), encoding="utf8")
            (root / ".git").write_text("gitdir: external")
            with self.assertRaises(ValueError):
                eff.apply(root)
            (root / ".git").unlink()
            alias = root / "hardlink.cpp"
            os.link(source, alias)
            with self.assertRaises(ValueError):
                eff.apply(root)
            self.assertNotIn("RAW02G_EFFECTIVE", source.read_text(encoding="utf8"))

    def test_apply_is_once_and_preserves_source_on_reject(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / eff.REL
            source.parent.mkdir(parents=True)
            source.write_text(self.source(), encoding="utf8")
            eff.apply(root)
            after = source.read_bytes()
            with self.assertRaises(ValueError):
                eff.apply(root)
            self.assertEqual(source.read_bytes(), after)

    def test_fixed_schema_and_invalid_data(self):
        good = [1, 0, .5, 0, 0, 1, 2**.5, 1, 0, 1, 0, 0, 1]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "effective_config"
            path.write_bytes(struct.pack("<13d", *good))
            got = eff.read_effective(path)
            self.assertFalse(got["enlarger.print_exposure_compensation"])
            self.assertTrue(got["minilab_executed"])
            self.assertEqual(got["camera.exposure_compensation_ev"], .5)
            for idx, value in ((0, 2), (1, .5), (2, float("nan")), (6, 0), (9, 0)):
                bad = good.copy()
                bad[idx] = value
                path.write_bytes(struct.pack("<13d", *bad))
                with self.assertRaises(ValueError):
                    eff.read_effective(path)
            path.write_bytes(b"x")
            with self.assertRaises(ValueError):
                eff.read_effective(path)


if __name__ == "__main__":
    unittest.main()
