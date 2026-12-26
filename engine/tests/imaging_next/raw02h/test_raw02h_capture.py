import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import raw02h_capture as capture
import collect
import raw02h_evidence as h

ROOT = HERE.parents[3]


class Capture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.run = Path(self.temp.name)

    def test_disposable_only(self):
        mock = self.run / "checkout"
        (mock / ".git").mkdir(parents=True)
        with self.assertRaises(ValueError):
            capture.instrument(mock)
        for source in (capture.PIPE, capture.ENGINE, capture.SHADER, capture.CORE, capture.GPU, capture.CMAKE):
            dest = self.run / source
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / source, dest)
        product = self.run / capture.SHADER
        before = h.digest(product.read_bytes())
        capture.instrument(self.run)
        self.assertEqual(before, h.digest(product.read_bytes()))
        self.assertIn("texelFetch(lut_image, ivec3(i%S", (self.run / capture.SIDE).read_text())
        self.assertIn("host_scan_chd", (self.run / capture.PIPE).read_text())
        with self.assertRaises(ValueError):
            capture.instrument(self.run)

    def test_trace_paper_is_a_control(self):
        paper = np.full((36, 3), 1.5, np.float32)
        trace = paper.copy()
        trace[8, 2] += 1e-6
        h.check_trace(trace, paper)
        trace[8, 2] += 0.5
        with self.assertRaisesRegex(ValueError, "divergent"):
            h.check_trace(trace, paper)

    def test_different_trace_path(self):
        sampler = dict(name="spk_minilab_image_push")
        h.match_trace(sampler, dict(name="spk_minilab_trace_image_push"))
        for name in ("spk_minilab_trace_push", "spk_minilab_trace_image_linear_push",
                     "spk_minilab_image_push"):
            with self.assertRaisesRegex(ValueError, "trace path"):
                h.match_trace(sampler, dict(name=name))

    def test_selector_and_transposition(self):
        public = ROOT / "engine/resources/minilab"
        catalog = json.loads((public / "index.json").read_text())
        name = catalog["pairs"][h.FILM + "|" + h.PAPER][h.SPACE]["file"]
        data = (public / name).read_bytes()
        tag = "\n".join((h.FILM, h.PAPER, h.SPACE, name, "float32"))
        (self.run / "identity").write_text(tag)
        (self.run / "loaded").write_bytes(data)
        (self.run / "upload").write_bytes(data[28:])
        lo, hi = np.frombuffer(data, "<f4", 6, 4).reshape(2, 3)
        for key in ("lo", "arg_lo"):
            lo.tofile(self.run / key)
        for key in ("inv_span", "arg_inv"):
            (np.float32(1)/(hi-lo)).tofile(self.run / key)
        rgba = np.zeros((65, 65, 65, 4), "<f4")
        rgba[..., :3] = np.frombuffer(data, "<f4", offset=28).reshape(65, 65, 65, 3)
        rgba.tofile(self.run / "device")
        rgba.tofile(self.run / "rgba")

        def check():
            return h.identity(self.run, public.parent, public, "spk_minilab_image")
        lut, proof = check()
        self.assertTrue(np.array_equal(lut, rgba[..., :3]))
        self.assertEqual(proof["bytes_uploaded"], rgba.nbytes)
        (self.run / "identity").write_text(tag.replace(h.SPACE, "sRGB"))
        with self.assertRaisesRegex(ValueError, "selection"):
            check()
        (self.run / "identity").write_text(tag)
        rgba.swapaxes(0, 2).tofile(self.run / "device")
        with self.assertRaisesRegex(ValueError, "voxel"):
            check()
        (lo + np.float32(.125)).tofile(self.run / "arg_lo")
        with self.assertRaisesRegex(ValueError, "domain"):
            check()

    def test_constant_length_and_nan(self):
        f = self.run / "x"
        np.array([0, 1, np.nan], "<f4").tofile(f)
        with self.assertRaisesRegex(ValueError, "length"):
            h.array(f, 4)
        with self.assertRaisesRegex(ValueError, "nonfinite"):
            h.array(f, 3)

    def test_scan_analytic(self):
        # Single wavelength with known absorbance and three different outputs.
        constants = dict(scan_chd=np.zeros((81, 3), np.float32), scan_base=np.zeros(81, np.float32),
                         scan_ixs=np.zeros((81, 3), np.float32),
                         scan_ep=np.array([1, 1, 1, 0, 0, 0], np.float32))
        constants["scan_chd"][3] = [1, 2, 3]
        constants["scan_ixs"][3] = [1, 2, 4]
        xyz = h.scan(np.eye(3), constants)
        np.testing.assert_allclose(xyz, [[.1, .2, .4], [.01, .02, .04], [.001, .002, .004]],
                                   atol=3e-8, rtol=1e-6)
        with self.assertRaises(ValueError):
            h.scan([[np.inf]*3], constants)

    def test_fixture_guards(self):
        gen = capture.sibling("h_test_fixture", "raw02g/fixture.py")
        gen.write_cases(self.run / "cases")
        path = self.run / "cases/chart.tif"
        collect.check_fixture(path, "chart")
        with self.assertRaises(ValueError):
            collect.check_fixture(path, "uniform_0")
        shutil.copyfile(self.run / "cases/uniform_0.tif", path)
        with self.assertRaisesRegex(ValueError, "fixture data"):
            collect.check_fixture(path, "chart")

    def test_spirv_identity(self):
        (self.run / "vulkan").mkdir()
        variant = "spk_minilab_push"
        spv = variant + ".spv"
        (self.run / "variant").write_text(variant)
        (self.run / spv).write_bytes(b"\x03\x02\x23\x07")
        (self.run / "vulkan" / spv).write_bytes(b"stale")
        with self.assertRaisesRegex(ValueError, "bound shader"):
            h.shader(self.run, self.run, "variant", variant)
        (self.run / "variant").write_text("../" + variant)
        with self.assertRaisesRegex(ValueError, "variant"):
            h.shader(self.run, self.run, "variant", variant)


if __name__ == "__main__":
    unittest.main()
