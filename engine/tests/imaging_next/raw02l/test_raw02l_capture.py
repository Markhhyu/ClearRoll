"""Offline negative controls. No production bridge, GPU or private resources."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02l_capture as c


class CaptureTests(unittest.TestCase):
    def test_padding_and_endpoints(self):
        q = np.array([[0, 64, -0.], [0.5, 0.25, 1.25]], dtype="<f4")
        full = c.pack(q)
        self.assertEqual(full.shape, (768*512, 3))
        self.assertTrue(c.same(q, full[:2]))
        self.assertTrue(c.same(full[:1], full[-1:]))
        full[-1, 0] = 3
        self.assertTrue(c.same(full, c.pack(full)))
        for invalid in (q[:0], q.astype(float), q.ravel(), np.full_like(q, np.inf),
                        np.zeros((c.N+1, 3), "<f4")):
            with self.assertRaisesRegex(ValueError, "grid"):
                c.pack(invalid)

    def test_signed_zero_and_order(self):
        x = np.array([[0., 1., 1.], [-0., 1., 1.]], "<f4")
        self.assertFalse(c.same(x, x[::-1]))
        self.assertFalse(c.same(x, x.view("u4")))
        self.assertFalse(c.same(x, x.reshape(3, 2)))

    @staticmethod
    def inputs():
        fields = ("negative", "paper", "xyz", "trace_paper", *c.REGS)
        data = {name: {key: np.arange(9, dtype="<f4").reshape(3, 3) for key in fields}
                for name in c.ARMS}
        for key in "HK":
            data[key+"_legacy"]["trace_paper"][0, 1] += np.float32(2**-23)
        return data

    def test_all_controls_required(self):
        c.crosscheck(self.inputs())
        for name in c.ARMS:
            data = self.inputs()
            del data[name]
            with self.assertRaisesRegex(ValueError, "arm inventory"):
                c.crosscheck(data)

    def test_one_bit_contradictions(self):
        for name, fields in (("R_trace", ("negative", "xyz", "trace_paper", *c.REGS)),
                             ("H_legacy", c.REGS), ("K_control", ("negative", "paper", "xyz")),
                             ("K_trace", ("trace_paper",))):
            for field in fields:
                data = self.inputs()
                data[name][field][0, 0] = -0.
                with self.subTest(name=name, field=field), self.assertRaises(ValueError):
                    c.crosscheck(data)

    def test_common_observer_drift_on_only_one_arm(self):
        data = self.inputs()
        for tag in ("K_trace", "K_legacy"):
            data[tag]["q"] = data[tag]["q"][::-1]
        with self.assertRaisesRegex(ValueError, "upstream q"):
            c.crosscheck(data)

    def test_reject_unexpected_source_or_shader(self):
        with self.assertRaisesRegex(ValueError, "expected H diagnostic"):
            c.diagnostic("void main() {}")
        with TemporaryDirectory() as tmp:
            old, obs = (Path(tmp)/key for key in ("old", "obs"))
            old.mkdir()
            obs.mkdir()
            (old/c.SPV).write_bytes(b"old")
            (obs/c.SPV).write_bytes(b"unexpected")
            with self.assertRaisesRegex(ValueError, "shader isolation"):
                c.audit_shader_dir(old, obs, "a"*64)
