"""Separation, custody, first differences and non-interchangeable inputs."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.resolve()))
import reference_run as run
import spectral_base as sb


def dummy():
    x, y = np.indices((192, 192), dtype=np.float64) / 191
    return np.stack((x * x, 1 + y + 0.18 * x, 2 * x * y + 0.3), axis=-1), np.eye(3), {"unit": "artificial"}


def fake_scene():
    patches = np.array([[0.184, 0.184, 0.184], [0, 0, 0], [0.3, -0.1, 0.12], [1.21, 0.22, 0.73]], "<f4")
    return np.tile(patches, (48, 16, 1)).tobytes()


class Custody(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "input"
        self.chart = fake_scene()
        self.enterContext(patch.object(sb, "SCENE_ID", sb.digest(self.chart)))
        self.enterContext(patch.object(run, "scene", return_value=self.chart))
        self.enterContext(patch.object(run.tbl, "build", side_effect=lambda src: dummy()))
        self.id = run.generate(None, None, self.path)["generated"]
        t, m, _ = dummy()
        prev = {
            "scene.f32": self.chart,
            "lut.f64": t.tobytes(),
            "matrix.f64": m.tobytes(),
            "grey_exposure.f64": run.inp.grey(m, t).tobytes(),
        }
        fp32 = np.fromfile(self.path / "input.f64", "<f8").astype("<f4")
        for k in sb.STAGES[:4]:
            prev[k + ".f32"] = fp32.tobytes()
        self.values = prev
        self.original = run.read_b1
        self.enterContext(patch.object(run, "read_b1", return_value=prev))

    def test_first_difference(self):
        for key, reason in (
            ("matrix.f64", "matrix"),
            ("lut.f64", "table"),
            ("grey_exposure.f64", "grey_exposure"),
        ):
            with self.subTest(k=key):
                data = self.values[key]
                self.values[key] = bytes(len(data))
                result = run.compare(self.path, self.id, None)
                self.assertFalse(result["same"])
                self.assertEqual(result["stop"], reason)
                self.values[key] = data
        bad = bytearray(self.values[sb.STAGES[0] + ".f32"])
        bad[:4] = np.array([100], "<f4").tobytes()
        for name in sb.STAGES[:4]:
            self.values[name + ".f32"] = bytes(bad)
        result = run.compare(self.path, self.id, None)
        self.assertEqual(result["stop"], "layer exposure")
        self.assertEqual(result["first_y_x_channel"], [0, 0, 0])
        self.assertEqual(result["input"]["all"]["outside"], 1)

    def test_happy_path(self):
        result = run.compare(self.path, self.id, None)
        self.assertTrue(result["same"])
        self.assertTrue(sb.canonical(result))
        with self.assertRaises(FileExistsError):
            run.generate(None, None, self.path)

    def test_mixed(self):
        with self.assertRaises(ValueError):
            run.compare(self.path, "a" * 64, None)
        self.values["film_blurs.f32"] = bytes(len(self.chart))
        with self.assertRaisesRegex(ValueError, "old exposure"):
            run.compare(self.path, self.id, None)
        x = self.path / "raw.f64"
        buf = x.read_bytes()
        x.write_bytes(buf[:-1])
        with self.assertRaises(ValueError):
            run.read_generated(self.path, self.id)
        x.write_bytes(buf)
        (self.path / "extra").write_bytes(b"0")
        with self.assertRaises(ValueError):
            run.read_generated(self.path, self.id)

    def test_record(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "arrays.json").write_bytes(b"{}")
            self.assertNotEqual(sb.digest(b"{}"), run.CAPTURE)
            with self.assertRaises(ValueError):
                self.original(folder)


if __name__ == "__main__":
    unittest.main()
