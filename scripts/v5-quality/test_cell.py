"""Offline contracts only. These tests must never construct a host."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import tifffile

import cell


class Metrics(unittest.TestCase):
    def test_full_domain_quantization(self):
        # Independent rational round-half-up, including 65535 + 128 overflow case.
        n = np.arange(65536, dtype=np.int64)
        u16 = np.repeat(n.reshape(256, 256, 1), 3, axis=2).astype(np.uint16)
        q = ((n * 255 + 32767) // 65535).astype(np.uint8)
        u8 = np.repeat(q.reshape(256, 256, 1), 3, axis=2)
        self.assertEqual(cell.compare(u8, u16)["changed"], 0)
        self.assertEqual(cell.compare(u16, u16)["peak"], 0)

    def test_count_pixels_not_components(self):
        image = np.array([[[513, 0, 0], [514, 600, 0], [0, 0, 0]]], np.uint16)
        saved = np.zeros_like(image)
        saved[0, 2, 0] = 65535
        expected = dict(pixels=3, changed=3, over=2, peak=65535, l1=67162, mae8=67162 / 9 / 257)
        self.assertEqual(cell.compare(image, saved), expected)
        self.assertEqual(cell.compare(saved, image), expected)
        low = np.array([[[0, 0, 1], [0, 2, 2], [255, 0, 0]]], np.uint8)
        self.assertEqual(cell.compare(low, saved)["over"], 1)

    def test_bad_domain(self):
        a = np.zeros((1, 2, 3), np.uint16)
        for pair in ((a, a[:, :1]), (a, a.astype(np.uint8)), (a.astype(float), a),
                     (a[:, :0], a[:, :0]), (a[..., :2], a[..., :2])):
            with self.assertRaises(cell.Stop):
                cell.compare(*pair)


class Contract(unittest.TestCase):
    def setUp(self):
        self.cfg = SimpleNamespace(source=Path("fake.arw"), pv=2, style="none")
        self.icc = bytes(36) + b"acsp" + bytes(88)
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name).resolve()
        self.enterContext(patch.object(cell, "SIZE", (3, 2)))
        self.enterContext(patch.object(cell, "stage"))

    def test_open(self):
        def opened(**overrides):
            def call(method, **args):
                self.assertEqual(method, "open")
                self.assertTrue(args["decode"]["half_size"])
                self.assertFalse(args["params"]["auto_exposure"])
                self.assertEqual(args["params"]["print_stock"], "kodak_2393")
                self.assertEqual(args["params"]["grain_seed"], 211)
                raw = dict(session="s1", params=args["params"], process_version=2,
                           kind="raw", full_resolution=False, width=3, height=2,
                           metadata=dict(model="ILCE-7M4", orientation=1),
                           timings_ms={"prefetch_hit": False})
                return {**raw, **overrides}, b""
            return cell.open_cell(call, self.cfg)

        self.cfg.style = "2393"
        self.assertEqual(opened()[0], "s1")
        for faulty in (dict(full_resolution=True), dict(width=6), dict(process_version=1),
                       dict(timings_ms={"prefetch_hit": True}), dict(params={}),
                       dict(metadata=dict(model="Other", orientation=1))):
            with self.assertRaises(cell.Stop):
                opened(**faulty)

    def frame(self, failed="", **change):
        requests = []
        rgb = np.array([[[65535, 1, 128], [129, 490, 65535], [0, 5, 9]]] * 2, np.uint16)

        def call(method, **args):
            if method == "get_params":
                return {"params": {}}, b""
            requests.append((method, args))
            proof = method == "render_proof"
            result = dict(generation=7, timings_ms={}, print_cached=False)
            if method == "export_frame":
                path = Path(args["path"])
                tifffile.imwrite(path, rgb, photometric="rgb", iccprofile=self.icc, metadata=None)
                result.update(width=3, height=2, bytes=path.stat().st_size, path=str(path),
                              content_sha256=cell.digest(path), color_space="sRGB")
                data = b""
            else:
                image = dict(width=3, height=2, source_width=3, source_height=2, geometry={},
                             color_space="sRGB", format="rgba8" if proof else "rgba16",
                             row_bytes=12 if proof else 24)
                result.update(image=image, process_version=self.cfg.pv, tier="full", file_width=3,
                              file_height=2, bit_depth=16, stats={"pixels": 6},
                              color_space="sRGB", compression_simulated=False)
                px = np.empty((2, 3, 4), np.uint8 if proof else np.uint16)
                px[:, :, :3] = ((rgb.astype(int) * 255 + 32767) // 65535) if proof else rgb
                px[:, :, 3] = 255 if proof else 65535
                data = px.tobytes()
            if method == failed:
                result.update(change)
            return result, data

        result, _ = cell.capture(call, self.cfg, self.folder, "s1", {}, 7, self.icc)
        self.assertEqual([m for m, _ in requests], ["render_view", "render_proof", "export_frame"])
        for _, args in requests:
            self.assertEqual(args["session"], "s1")
            self.assertEqual(args["no_film"], self.cfg.style == "none")
            self.assertEqual(args["long_edge"], 0)
            self.assertEqual(args["process_version"], self.cfg.pv)
        self.assertEqual(result["proof8_vs_file"]["changed"], 0)
        self.assertEqual(result["view16_vs_file"]["changed"], 0)
        self.assertFalse(list(self.folder.iterdir()))

    def test_bypass_and_film(self):
        for pv in (1, 2):
            for style in ("none", "2383", "2393"):
                self.cfg.pv, self.cfg.style = pv, style
                self.frame()

    def test_reject_stale_or_resized(self):
        for method, change in (("render_view", dict(generation=6)), ("render_view", dict(tier="live")),
                               ("render_proof", dict(print_cached=True)), ("render_proof", dict(file_width=6)),
                               ("render_proof", dict(stats={"pixels": 18})),
                               ("export_frame", dict(timings_ms={"source": {}})),
                               ("export_frame", dict(bytes=0)), ("export_frame", dict(content_sha256=""))):
            with self.assertRaises(cell.Stop):
                self.frame(method, **change)
            (self.folder / "image.tif").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
