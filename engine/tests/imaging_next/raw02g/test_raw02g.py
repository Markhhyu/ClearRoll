"""Synthetic protocol counterexamples. No real photographs or GPU required."""
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np
import tifffile

def local_module(name):
    path = Path(__file__).resolve().parent / (name + ".py")
    spec = importlib.util.spec_from_file_location("raw02g_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fx = local_module("fixture")
rs = local_module("response")


class FixtureTests(unittest.TestCase):
    def test_srgb_breakpoint_and_reference(self):
        np.testing.assert_array_equal(fx.encode([0, 1]), [0, 65535])
        self.assertAlmostEqual(float(fx.decode(fx.encode(.184))), .184, delta=8e-6)
        for v in (-.001, 1.001, np.nan, np.inf):
            with self.assertRaises(ValueError):
                fx.encode(v)

    def test_gray_stops_and_chart_geometry(self):
        spec = fx.description("chart")
        image = fx.render(spec)
        self.assertEqual(image.shape, (512, 768, 3))
        self.assertEqual(image.dtype, np.uint16)
        gs = [p for p in spec["patches"] if p["name"].startswith("gray_")]
        self.assertEqual(len(gs), 11)
        y = [p["decoded_srgb_linear"][0] for p in gs]
        np.testing.assert_allclose(np.diff(np.log2(y)), 1, atol=.003)
        selected = rs.masks(spec, 16)
        self.assertEqual(len(selected), 24)
        self.assertTrue(all(mask.sum() == 36 for _, mask in selected))
        self.assertTrue(all(p["neutral"] for p in gs))

    def test_real_tiff_layout_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            manifest = fx.write_cases(out)
            self.assertEqual(manifest["kind"], "encoded_srgb_rgb16")
            for key, spec in manifest["fixtures"].items():
                with tifffile.TiffFile(out / f"{key}.tif") as tf:
                    self.assertEqual(len(tf.pages), 1)
                    page = tf.pages[0]
                    self.assertEqual(page.tags[274].value, 1)
                    self.assertEqual(page.tags[34675].value, fx.ICC.read_bytes())
                    self.assertEqual(page.asarray().dtype, np.uint16)
                    np.testing.assert_array_equal(page.asarray(), fx.render(spec))
            with self.assertRaises(ValueError):
                fx.write_cases(out)

    def test_manifest_geometry_rejections(self):
        for rect in ((-1, 0, 128, 128), (0, 0, 769, 128), (1.5, 0, 128, 128)):
            spec = fx.description("chart")
            spec["patches"][0]["rect"] = rect
            with self.assertRaises(ValueError):
                rs.masks(spec, 16)
        spec = fx.description("chart")
        spec["patches"][1]["name"] = "black"
        with self.assertRaises(ValueError):
            rs.masks(spec, 16)
        with self.assertRaises(ValueError):
            rs.masks(fx.description("chart"), 64)


class ResponseTests(unittest.TestCase):
    def dump(self, root, name, a, w=768, h=512):
        (root / name).write_bytes(np.asarray(a, dtype="<f4").tobytes())
        (root / (name + ".wh")).write_bytes(struct.pack("<II", w, h))

    def prepare(self, root, gray=.184, ev=None):
        a = np.full((48 * 32, 3), gray, dtype="f4")
        for name in ("source", "input", "metered", "target"):
            self.dump(root, name, a if name != "metered" or ev is None else a * np.float32(2 ** ev))
        if ev is not None:
            (root / "ev").write_bytes(struct.pack("<d", ev))
        (root / "switches").write_bytes(struct.pack("<III", 0, 0, 0))
        return dict(schema=1, kind="encoded_srgb_rgb16", margin=16,
                    fixtures={"uniform_0": fx.description("uniform_0")})

    def test_uniform_meter_math_is_not_percentile(self):
        for gray, ev in ((.046, 2), (.184, 0), (.736, -2)):
            self.assertAlmostEqual(rs.uniform_meter_expectation(np.full((4, 3), gray)), ev)
        unequal = np.array([[.1]*3, [.2]*3, [.3]*3])
        with self.assertRaises(ValueError):
            rs.uniform_meter_expectation(unequal)
        with self.assertRaises(ValueError):
            rs.uniform_meter_expectation(np.zeros((4, 3)))

    def test_metered_gain_and_disabled_meter(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.prepare(root, .046, 2)
            got = rs.diagnose(manifest, "uniform_0", root)
            self.assertEqual(got["checks"]["metered_vs_input_gain_max_abs"], 0)
            self.assertAlmostEqual(got["checks"]["actual_minus_expected_auto_ev"], 0, places=6)
            (root / "ev").unlink()
            got = rs.diagnose(manifest, "uniform_0", root)
            self.assertIsNone(got["actual_ev"])
            self.assertTrue(got["checks"]["ev_not_recorded"])
            self.assertGreater(got["checks"]["metered_vs_input_identity_max_abs"], .1)

    def test_wrong_bytes_size_nonfinite_and_orphan(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.prepare(root)
            (root / "source.wh").write_bytes(struct.pack("<II", 512, 768))
            with self.assertRaisesRegex(ValueError, "dimensions"):
                rs.diagnose(manifest, "uniform_0", root)
            self.prepare(root)
            (root / "source").write_bytes(b"\0"*4)
            with self.assertRaisesRegex(ValueError, "length"):
                rs.diagnose(manifest, "uniform_0", root)
            self.prepare(root)
            self.dump(root, "source", np.full((1536, 3), np.nan))
            with self.assertRaisesRegex(ValueError, "nonfinite"):
                rs.diagnose(manifest, "uniform_0", root)
            self.prepare(root)
            (root / "target.wh").unlink()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                rs.diagnose(manifest, "uniform_0", root)

    def test_density_has_no_rgb_luma_or_ev(self):
        a = np.array([[1., 2., 3.], [2., 3., 4.]], dtype="f4")
        self.assertNotIn("y", rs.native_stats(a, "paper_density"))
        r = dict(fixture="chart", width=768, height=512,
                 stages={"paper": dict(domain="paper_density", patches={"p": rs.native_stats(a, "paper_density")})})
        c = dict(fixture="chart", width=768, height=512,
                 stages={"paper": dict(domain="paper_density", patches={"p": rs.native_stats(a+.25, "paper_density")})})
        got = rs.compare(r, c)[0]
        self.assertEqual(got["delta_p50"], [.25]*3)
        self.assertNotIn("delta_y_ev", got)

    def test_weighted_channels_median_is_not_median_luma(self):
        a = np.array([[.8, 0, 0], [0, .4, 0], [0, 0, .9]], dtype="f4")
        got = rs.native_stats(a, "linear_sRGB")
        self.assertNotEqual(float(np.dot(got["p50"], rs.WEIGHTS["linear_sRGB"])), got["y"]["p50"])

    def test_paper_vs_linear_and_fixture_mismatch(self):
        r = dict(fixture="chart", width=768, height=512, stages={})
        c = dict(r, fixture="uniform_0")
        with self.assertRaises(ValueError):
            rs.compare(r, c)
        for value in (np.nan, np.inf):
            with self.assertRaises(ValueError):
                rs.native_stats(np.full((2, 3), value), "XYZ")

    def test_linear_delta_ev_with_zero_and_negative(self):
        a = np.array([[.125]*3, [.125]*3], dtype="f4")
        def rep(x):
            return dict(fixture="chart", width=768, height=512, stages={
                "source": dict(domain="linear_ProPhoto",
                               patches={"p": rs.native_stats(x, "linear_ProPhoto")})})
        got = rs.compare(rep(a), rep(a*2))[0]
        self.assertEqual(got["delta_y_ev"], 1)
        self.assertIsNone(rs.compare(rep(a), rep(-a))[0]["delta_y_ev"])

    def test_invalid_ev_and_switches(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.prepare(root)
            (root / "ev").write_bytes(struct.pack("<d", np.nan))
            with self.assertRaisesRegex(ValueError, "EV range"):
                rs.diagnose(manifest, "uniform_0", root)
            (root / "ev").unlink()
            (root / "switches").write_bytes(b"x")
            with self.assertRaisesRegex(ValueError, "switches length"):
                rs.diagnose(manifest, "uniform_0", root)


if __name__ == "__main__":
    unittest.main()
