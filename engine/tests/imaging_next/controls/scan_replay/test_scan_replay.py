"""Generated scanner fixtures. No application, photographs or external artifacts."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import scan_read as owner
import scan_read_a as independent


def fixture(root):
    h, w = owner.H, owner.W
    i, j, k = np.indices((h, w, 3))
    a = np.where((3 * i + 5 * j + k) % 7 < 3, 0.01, 0.99)
    b = np.asarray(a + 0.7 * (a - owner.blur(a)), dtype="<f4")
    src = np.empty((h, w, 4), np.uint8)
    src[:, :, :3] = (a * 250).astype("u1")
    src[:, :, 3] = 255
    plain = (a * 54000).astype("<u2").tobytes()
    common = {
        "src": src.tobytes(),
        "plain": plain,
        "bypass": plain,
        "base": (a / 3).astype("<f4").tobytes(),
    }
    for seq in owner.ORDER:
        d = root / seq
        d.mkdir()
        for i, name in enumerate(seq):
            linear = b if name == "B" else a
            view = (np.clip(linear, 0, 1) * 65535).astype("<u2").tobytes()
            step = dict(**common, film=linear.astype("<f4").tobytes(), view=view, export=view)
            for k, v in step.items():
                (d / f"{i}.{k}").write_bytes(v)


class Scan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Path(tmp.name)
        fixture(self.r)

    def refused(self):
        for reader in (owner.read, independent.inspect):
            with self.subTest(reader=reader.__module__), self.assertRaises(ValueError):
                reader(self.r)

    def inject(self, mode):
        a = owner.decode("film", (self.r / "A" / "0.film").read_bytes()).astype(float)
        b = a + 0.7 * (a - owner.blur(a))
        candidate = {
            "twice": b + 0.7 * (b - owner.blur(b)),
            "mirror": a + 0.7 * (a - owner.blur(a, "reflect")),
            "amount": a + 0.35 * (a - owner.blur(a)),
            "stale": a,
        }[mode]
        for d in owner.ORDER:
            for i, name in enumerate(d):
                if name == "B":
                    (self.r / d / f"{i}.film").write_bytes(candidate.astype("<f4").tobytes())
        self.refused()

    def test_agree(self):
        rec = owner.read(self.r)
        alt = independent.inspect(self.r)
        owner.reconcile(rec, alt)
        self.assertEqual(alt["pixels"], 128 * 96)
        for k in ("low", "high", "under", "over"):
            self.assertGreater(alt[k], 0)
        self.assertGreater(rec["clipping"]["zero_enter"], 0)
        for k in ("codes", "peak", "scale"):
            with self.subTest(key=k), self.assertRaises(ValueError):
                owner.reconcile(rec, {**alt, k: alt[k] + 1})

    def test_twice(self):
        self.inject("twice")

    def test_wrong_mirror(self):
        self.inject("mirror")

    def test_wrong_amount(self):
        self.inject("amount")

    def test_unchanged(self):
        self.inject("stale")

    def test_warm_stale(self):
        for key in owner.PHOTO:
            (self.r / "ABA" / f"2.{key}").write_bytes((self.r / "ABA" / f"1.{key}").read_bytes())
        self.refused()

    def test_bypass_drift(self):
        path = self.r / "BAB" / "0.plain"
        data = bytearray(path.read_bytes())
        data[12] ^= 1
        path.write_bytes(data)
        path.with_suffix(".bypass").write_bytes(data)
        self.refused()

    def test_export_drift(self):
        p = self.r / "A" / "0.export"
        b = bytearray(p.read_bytes())
        b[-1] ^= 1
        p.write_bytes(b)
        self.refused()

    def test_bad_alpha(self):
        p = self.r / "ZYZ" / "2.src"
        p.write_bytes(p.read_bytes()[:-1] + b"\x00")
        self.refused()

    def test_nan(self):
        p = self.r / "ABA" / "0.base"
        p.write_bytes(p.read_bytes()[:-4] + b"\x00\x00\xc0\x7f")
        self.refused()

    def test_non_spatial(self):
        p = self.r / "ABA" / "0.base"
        v = np.tile(np.array([-0.0, 1.0, 0.4, 0.0, 1.0, 0.4], dtype="<f4"), 128 * 48)
        p.write_bytes(v.tobytes())
        with self.assertRaises(ValueError):
            owner.decode("base", p.read_bytes())
        self.refused()

    def test_zero_sigma_leak(self):
        for key in owner.PHOTO:
            (self.r / "ZYZ" / f"1.{key}").write_bytes((self.r / "BAB" / f"0.{key}").read_bytes())
        self.refused()

    def test_manifest(self):
        p = self.r / "ZYZ" / "0.src"
        p.rename(p.with_suffix(".wrong"))
        self.refused()

    def test_length(self):
        p = self.r / "A" / "0.film"
        p.write_bytes(p.read_bytes() + b"\0")
        self.refused()
