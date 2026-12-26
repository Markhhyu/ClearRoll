"""Synthetic algebra, proof-of-path and fail-closed capture tests. No GPU."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

if __package__:
    from . import filter_frames as fr
    from . import filter_units as u
else:
    import filter_frames as fr
    import filter_units as u


def fake_stock():
    wave = np.arange(81, dtype=np.float64)[:, None] / 80
    t = np.concatenate([wave * 0.8, (1 - wave) * 0.84, 0.25 + wave * 0.33], axis=1)
    return {
        "white": 1.0 + wave[:, 0],
        "neutral": np.array([0.0, 51.0, 58.0]),
        "paper": 0.2 + t[:, ::-1],
        "head": np.stack([t + k * 0.02 for k in range(4)]),
    }


def fake_constants(root):
    stock = fake_stock()
    density = np.linspace(0.2, 1.0, 81)
    density[~u.LIVE] = np.nan
    u.prepare(root, "C")
    with (root / "sequence").open("xb") as f:
        for i in range(112):
            f.write(f"{i:03d}/\n".encode())
            d = root / f"{i:03d}"
            h, scale, m, y = u.control(i)
            shift = np.array([0.0, m, y]) * (scale or 1.0)
            light, ixs, _, gain = u.optical(
                density, stock["white"], stock["head"][h], stock["paper"], stock["neutral"], shift
            )
            data = {
                **stock,
                "head": stock["head"][h],
                "density": density,
                "comp": density,
                "light": light,
                "ixs": ixs,
                "gain": gain,
                "offset": np.zeros(3),
            }
            for k, v in data.items():
                v.astype("<f8").tofile(d / (k + ".f64"))
            params = {
                "filter_shift_scale": 1.0,
                **u.recipe(i),
                "enlarger_illuminant": "TH-KG3",
                "print_exposure": 1.0,
                "preflash_exposure": 0.0,
                "camera_ssf_profile": "off",
                "exposure_compensation_ev": 0.0,
                "c_filter_neutral": 0.0,
                "m_filter_neutral": 51.0,
                "y_filter_neutral": 58.0,
            }
            (d / "params.json").write_text(json.dumps(params), encoding="ascii")
    return stock


class Controls(unittest.TestCase):
    def test_counts_reversal_and_scene_bytes(self):
        self.assertEqual(len(set(u.ROLES)), 14)
        self.assertEqual(sum(len(u.order(k)) for k in u.ROLES if k[0] == "U"), 352)
        self.assertEqual(sum(len(u.order(k)) for k in u.ROLES if k[0] == "W"), 96)
        self.assertEqual(u.order("U5M"), u.order("U0M")[::-1])
        self.assertEqual(u.scene("U5O"), u.scene("WM"))
        self.assertEqual(u.scene("U1O"), np.full((64, 64, 3), 0.046, "<f4").tobytes())
        self.assertEqual(u.order("U4M"), (*range(8), *range(28, 40)))
        for role in ("", "U6M", "WU", "C0"):
            with self.assertRaises(ValueError):
                u.order(role)

    def test_shift_scale_is_omitted_only_for_original_conditions(self):
        for i in range(112):
            self.assertEqual("filter_shift_scale" not in u.recipe(i), i < 24)
        self.assertEqual(u.control(32), (0, 40.0, 0.01, 0.01))
        self.assertEqual(u.control(45), (1, 40.0, 0.0, 0.05))
        self.assertEqual(u.control(49), (0, 1.0, 0.0, 0.0))
        self.assertEqual(u.control(60), (0, 40.0, 0.0, -0.4))
        for i in (-1, 112, True, 1.0):
            with self.assertRaises(ValueError):
                u.recipe(i)

    def test_single_axis_scale_swap(self):
        x = np.arange(4, dtype=float)
        sample = 0.13 + np.exp(-0.004 * np.log(10.0) * x)
        self.assertEqual(u.sweep(sample[:, None], 0.4)["n"], 1)
        for bad in (16.0, -0.4):
            with self.assertRaises(ValueError):
                u.sweep(sample[:, None], bad)

    def test_moved_or_filled_gap_rejected(self):
        r = fake_stock()
        d = np.where(u.LIVE, 0.7, np.nan)

        def check(density):
            return u.optical(density, r["white"], r["head"][1], r["paper"], r["neutral"], np.zeros(3))

        light, ixs, _, _ = check(d)
        self.assertTrue((light > 0).all())
        self.assertEqual(np.count_nonzero(ixs), 213)
        self.assertFalse(ixs[~u.LIVE].any())
        for variant in (np.roll(d, 1), np.nan_to_num(d), np.where(u.WAVE == 550, np.inf, d)):
            with self.assertRaisesRegex(ValueError, "density"):
                check(variant)

    def test_rest_divisor_is_the_same_head(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            rows, stats = u.constants(root, fake_constants(root))
            self.assertEqual(stats["n"], 112)
            self.assertEqual(len(stats["bands"]), 16)
            self.assertTrue(all(b["n"] == 81 for b in stats["bands"]))
            for i in range(4):
                np.testing.assert_array_equal(rows[i]["observed"], np.ones(3))
                np.testing.assert_array_equal(rows[i + 4]["ratio"], rows[i + 32]["ratio"])
            wrong = rows[5]["mid"] / rows[0]["mid"]
            with self.assertRaises(ValueError):
                u.close(wrong, rows[5]["ratio"], "denominator")
            p = root / "000" / "ixs.f64"
            raw = np.fromfile(p, "<f8")
            raw[0] = 0.001
            raw.tofile(p)
            with self.assertRaisesRegex(ValueError, "ixs"):
                u.constants(root, fake_stock())

    def test_strict_readback_binding(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            for value in ('{"a":1,"a":2}', '{"a":NaN}', "[]"):
                (root / "params.json").write_text(value, encoding="ascii")
                with self.assertRaises(ValueError):
                    u.record(root / "params.json")
            (root / "in.json").write_bytes(u.encode(40))
            with self.assertRaisesRegex(ValueError, "input"):
                u.settings(root, 44, np.zeros(3), [])

    def test_directory_and_sequence(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            u.prepare(root, "U1M")
            text = "".join(f"{x:03d}/\n" for x in u.order("U1M"))
            (root / "sequence").write_bytes(text.encode())
            self.assertEqual(len(u.validate_bindings(root, "U1M")), 20)
            with self.assertRaises(FileExistsError):
                u.prepare(root, "U1M")
            (root / "048").mkdir()
            with self.assertRaisesRegex(ValueError, "folders"):
                u.validate_bindings(root, "U1M")
            (root / "sequence").write_bytes(text[::-1].encode())
            with self.assertRaisesRegex(ValueError, "sequence"):
                u.validate_bindings(root, "U1M")

    def test_colliding_or_wrong_kernel_metadata(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "kernel").write_bytes(b"spk_minilab_image")
            np.array([4096, 81, 16, 65], "<u4").tofile(root / "meta.u32")
            ep = np.array([1, 1, 1, 0, 0, 0], "<f4")
            ep.tofile(root / "ep.f32")
            row = {"ratio": np.ones(3), "observed": np.ones(3)}
            self.assertEqual(fr.check_dispatch(root, True, row)["ulp"], 0)
            for grid in (64, 66):
                np.array([4096, 81, 16, grid], "<u4").tofile(root / "meta.u32")
                with self.assertRaises(ValueError):
                    fr.check_dispatch(root, True, row)
            np.array([4096, 81, 16, 65], "<u4").tofile(root / "meta.u32")
            (root / "kernel").write_bytes(b"spk_print_expose_develop")
            with self.assertRaises(ValueError):
                fr.check_dispatch(root, True, row)

    def test_upload_is_exact_and_secondary_has_one_ulp(self):
        a = np.ones(3, dtype="<f4")
        b = np.nextafter(a, np.float32(2.0))
        c = np.nextafter(b, np.float32(2.0))
        self.assertEqual(fr.compare_words(a, a, b), 1)
        for x, y, z in [(a, b, b), (a, a, c), (a, a, -a), (a, a, a * np.nan)]:
            with self.assertRaises(ValueError):
                fr.compare_words(x, y, z)

    def test_no_unrecognised_alpha_or_trailing_data(self):
        with tempfile.TemporaryDirectory() as name:
            d = Path(name)
            p = d / "pixel.u16"
            y = np.full((64, 64, 4), 65535, "<u2")
            y.tofile(p)
            self.assertEqual(fr.pixels(d).shape, (64, 64, 3))
            y[50, 4, -1] = 65534
            y.tofile(p)
            with self.assertRaisesRegex(ValueError, "alpha"):
                fr.pixels(d)
            with p.open("ab") as f:
                f.write(b"!")
            with self.assertRaisesRegex(ValueError, "length"):
                fr.pixels(d)

    def test_same_cc_and_equal_table_rest(self):
        frames = {i: np.full((1, 1, 3), 100 + i % 4, np.uint16) for i in u.order("U2M")}
        fr.summaries(frames, False)
        with self.assertRaisesRegex(ValueError, "table rest"):
            fr.summaries(frames, True)
        frames[34][0, 0, 2] += 1
        with self.assertRaisesRegex(ValueError, "equal CC"):
            fr.summaries(frames, False)

    def test_negative_bit_drift(self):
        a = np.ones((3, 1), np.float32)
        b = a.copy()
        b.view(np.uint32)[0, 0] ^= 1
        with self.assertRaisesRegex(ValueError, "negative"):
            u.identity(a, b, "negative")


if __name__ == "__main__":
    unittest.main()
