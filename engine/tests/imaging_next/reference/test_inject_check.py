"""Synthetic fault injection only. No renderer, original materials or unsealed data."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inject_check as g
import test_spectral_base as fixtures
from inject_check import sb


def matrix(role="I", mode=1):
    return np.array(
        [
            [
                i,
                mode,
                mode,
                3072,
                5 if i == 2 else 2,
                4 if i == 2 else 1,
                0x40000000 if i == 2 and role == "F" else 0x3F800000,
                192,
                3072,
                1,
                36,
                589824 if mode else 442368,
                36864,
                65536,
            ]
            for i in range(3)
        ],
        dtype="<u4",
    )


def records(role):
    old = fixtures.mock_run("W")
    # Identical FP32 after upload, distinguishable CPU input bits.
    vals = {}
    for key, field in (("matrix", "matrix.f64"), ("table", "lut.f64")):
        v = np.frombuffer(old[field], "<f8").copy()
        v[0] = np.nextafter(v[0], np.inf)
        vals[key] = v
    extra = g.inputs(vals, role)
    extra["calls.u32"] = matrix(role).tobytes()
    for i in range(3):
        extra[f"obs_{i}_scene.f32"] = old["scene.f32"]
        for k, f in (("matrix", "matrix.f64"), ("table", "lut.f64")):
            extra[f"obs_{i}_{k}.f64"] = old[f] if i != 2 else vals[k].tobytes()
    for k in g.PLANES:
        extra["i_" + k] = old[k]
        if role == "F" and k.endswith(".f32"):
            data = 2 * np.frombuffer(old[k], "<f4")
            if k == "log_e.f32":
                data = np.log10(np.arange(1, 9217, dtype="<f4") * 2)
            extra["i_" + k] = data.astype("<f4").tobytes()
    if role == "F":
        a = np.frombuffer(old["packed.u16"], "<u2").reshape(48, 64, 4).copy()
        a[:, :, :3] *= 2
        extra["i_packed.u16"] = a.tobytes()
    extra["i_reupload.f32"] = extra["i_film_scale_and_expose.f32"]
    return old, vals, extra


class Injection(unittest.TestCase):
    def test_schedule(self):
        for role in ("I", "F"):
            for mode in (0, 1):
                a = matrix(role, mode)
                self.assertEqual(g.calls(a.tobytes(), role), "image" if mode else "buffer")
                for i in range(3):
                    for k in (*range(4), *range(6, 14)):
                        b = a.copy()
                        b[i, k] = 128
                        with self.subTest(role=role, mode=mode, i=i, k=k), self.assertRaises(ValueError):
                            g.calls(b.tobytes(), role)
                for i, k, v in (
                    (0, 4, 1),
                    (1, 5, 3),
                    (2, 5, 1),
                    (2, 4, 2),
                    (1, 4, 5),
                    (2, 4, 7),
                    (1, 12, 73728),
                    (2, 13, 36865),
                    (2, 13, 0xFFFFFFFF),
                ):
                    b = a.copy()
                    b[i, k] = v
                    with self.assertRaises(ValueError):
                        g.calls(b.tobytes(), role)
                for b in (a[:-1], np.tile(a, (2, 1)), a[::-1]):
                    with self.assertRaises(ValueError):
                        g.calls(b.tobytes(), role)

    def test_numeric(self):
        for role in ("I", "F"):
            base, values, d = records(role)
            self.assertEqual(g.numbers(d, role, base, values)["role"], role)
            for key in d:
                with self.subTest(role=role, k=key), self.assertRaises(ValueError):
                    g.numbers({k: v for k, v in d.items() if k != key}, role, base, values)
            for key in (
                "obs_2_matrix.f64",
                "obs_2_table.f64",
                "obs_0_scene.f32",
                "i_log_e.f32",
                "i_film_scale_and_expose.f32",
                "i_reupload.f32",
                "i_packed.u16",
                "in_gain.f32",
            ):
                original = d[key]
                edit = bytearray(original)
                edit[-1] ^= 1
                with self.subTest(k=key), self.assertRaises(ValueError):
                    g.numbers({**d, key: bytes(edit)}, role, base, values)
            for k, f in (("obs_2_table.f64", "lut.f64"), ("obs_2_matrix.f64", "matrix.f64")):
                with self.assertRaises(ValueError):
                    g.numbers({**d, k: base[f]}, role, base, values)

    def test_replaced_upload(self):
        b, values, d = records("I")
        values["matrix"] *= 2
        for k in ("in_matrix.f64", "obs_2_matrix.f64"):
            d[k] = values["matrix"].tobytes()
        with self.assertRaises(ValueError):
            g.numbers(d, "I", b, values)

    def test_hidden_bias(self):
        b, values, d = records("I")
        for key in g.PLANES:
            if key == "packed.u16":
                continue
            result = bytearray(d["i_" + key])
            result[0] ^= 1
            with self.assertRaises(ValueError):
                g.numbers({**d, "i_" + key: bytes(result)}, "I", b, values)
        b, values, d = records("F")
        for names in ((0, 1, 2, 3), (4,), (5, 6), (7, 8), (9, 10), (11, 13), (12,)):
            wrong = d.copy()
            for n in names:
                wrong["i_" + g.PLANES[n]] = b[g.PLANES[n]]
            if 0 in names:
                wrong["i_reupload.f32"] = b[g.PLANES[0]]
            with self.assertRaises(ValueError):
                g.numbers(wrong, "F", b, values)
        for names in ((4,), (5, 6), (9, 10)):
            for substitute in (d["i_log_e.f32"], b["film_blurs.f32"]):
                c = d.copy()
                for pos in names:
                    c["i_" + g.PLANES[pos]] = substitute
                with self.assertRaises(ValueError):
                    g.numbers(c, "F", b, values)
        a = np.zeros((48, 64, 3), "<f4")
        z = g.compare((-a).tobytes(), a.tobytes(), "zeros.f32")
        self.assertEqual((z["first_byte"], z["bits"], z["different"]), (3, 9216, 0))

    def test_complete(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(g, "PARAMETERS", fixtures.observed("W")["params"]),
        ):
            root = Path(tmp)
            rows = []
            reg = "d" * 64
            for i, role in enumerate(g.ORDER, 1):
                b, v, d = records(role)
                folder = root / f"{i:02}-{role}"
                folder.mkdir()
                for k, buf in {**b, **d}.items():
                    (folder / k).write_bytes(buf)
                rows.append(g.observation(folder, i, role, fixtures.DEVICE, b, v, fixtures.INPUTS, rows))
            receipt = g.seal(rows, reg)
            (root / "receipt.json").write_bytes(receipt)

            def check(signature):
                return g.replay(root, reg, signature, fixtures.DEVICE, b, v, fixtures.INPUTS)

            self.assertEqual(check(sb.digest(receipt))["arms"], 3)
            with self.assertRaises(ValueError):
                g.seal(rows[::-1], reg)
            with self.assertRaises(ValueError):
                check("0" * 64)
            bad = root / "03-I" / "film_log_and_curves.f32"
            bad.write_bytes(bad.read_bytes()[::-1])
            with self.assertRaises(ValueError):
                check(sb.digest(receipt))


if __name__ == "__main__":
    unittest.main()
