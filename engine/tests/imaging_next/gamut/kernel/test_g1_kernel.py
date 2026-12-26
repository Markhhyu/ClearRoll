"""Synthetic layout/rejection checks. Never dispatch a GPU or open a saved replay."""

import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import g1_kernel as gk


def fixture():
    """Only a transport fixture. Values here cannot pass the original input digest lock."""
    n = gk.N
    rgb = np.tile(np.array([.01, .02, .03], "<f4"), (n, 1))
    matrix = np.eye(3, dtype="<f4").tobytes()
    grid = np.arange(64*720, dtype="<f4").reshape(64, 720)+1
    k = np.array([.68, 1, 1, .2, 1.93, 37, .69, 1, 1, 110, -np.pi, np.pi/360,
                  0, 1, 6, .7, 1, 2.2, 100, 1.02, .99, .93], dtype="<f4")
    src = {"cam16_input.f32": rgb.tobytes(), "cam16.f32": rgb.tobytes(),
           "m2x.f32": matrix, "m2r.f32": matrix, "bound.f32": grid.tobytes(),
           "k.f32": k.tobytes()}
    raw = np.full(gk.WORDS, gk.FILL, dtype="<u4")
    raw[:3*n] = rgb.ravel().view("<u4")
    blank = raw.tobytes()
    trace = raw.view("<f4")[3*n:-gk.GUARD].reshape(n, gk.K)
    trace.fill(0)
    values = dict(i=np.arange(n), variant=2, r=.01, g=.02, b_input=.03, X=1, Y=2, Z=3,
                  Xn=.01, Yn=.02, Zn=.03, Lc=1, hrad=k[10], h1=1, c00=1, c01=2, c10=721,
                  c11=722, Cmax=1, safe_value=1, ca=-1)
    for key, value in values.items():
        trace[:, gk.NAMES.index(key)] = value
    return src, blank, raw.tobytes()


def changed(raw, word):
    data = bytearray(raw)
    data[word*4] ^= 1
    return bytes(data)


class KernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src, cls.a, cls.b = fixture()

    def test_generation_is_only_appended_observations(self):
        original = (gk.SHADERS/gk.BODY).read_bytes()
        shadow = gk.instrument(original)
        self.assertEqual(gk.restore(shadow), original)
        self.assertEqual(len(gk.NAMES), 72)
        for key in gk.NAMES:
            self.assertIn((" // G1:"+key+"\n").encode(), shadow)
        with self.assertRaises(ValueError):
            gk.instrument(original+b"\n")

    def test_bound_sources_and_guard(self):
        gk.output(self.src, self.a, "A")
        for arm, raw in (("A", self.a), ("B", self.b)):
            for word in (0, gk.N*3-1, gk.WORDS-1):
                with self.subTest(arm=arm, word=word), self.assertRaises(ValueError):
                    gk.output(self.src, changed(raw, word), arm)
        with self.assertRaises(ValueError):
            gk.output(self.src, changed(self.a, 3*gk.N), "A")
        with self.assertRaises(ValueError):
            gk.output(self.src, self.b[:-4], "B")
        # Replaying the same bad prefix on both arms never repairs a baseline mismatch.
        for arm in "AB":
            with self.assertRaises(ValueError):
                gk.output({**self.src, "cam16.f32": changed(self.src["cam16.f32"], 12)},
                          self.a if arm == "A" else self.b, arm)

    def test_signed_zero_is_not_bitwise_equal(self):
        zero = bytes(4)+self.src["cam16.f32"][4:]
        src = {**self.src, "cam16.f32": zero}
        for arm, raw in (("A", self.a), ("B", self.b)):
            with self.assertRaises(ValueError):
                gk.output(src, bytes.fromhex("00000080")+raw[4:], arm)

    def test_full_positive_and_deliberate_record_drift(self):
        fields = gk.output(self.src, self.b, "B")
        gk.check_fields(self.src, fields, "push")
        with self.assertRaises(ValueError):
            gk.check_fields(self.src, fields, "compact")
        for key, value in (("i", 1), ("variant", 4), ("r", .005), ("X", -1), ("Yn", -.3),
                           ("h0", 1), ("h1", 2), ("c00", 2), ("c11", 721), ("Cmax", 0),
                           ("branch", 4), ("p45", 1), ("Mp_new", .25), ("d_before", 1)):
            bad = fields[key].copy()
            bad.flat[-1] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                gk.check_fields(self.src, {**fields, key: bad}, "push")
        for bits in (gk.FILL, 0x7f800001, 0xff800000):
            bad = np.frombuffer(self.b, dtype="<u4").copy()
            bad[3*gk.N+10] = bits
            with self.assertRaises(ValueError):
                gk.output(self.src, bad.tobytes(), "B")

    def test_arguments_and_device_receipts(self):
        receipt = dict(gpu="synthetic", api="1.2", math_mode="synthetic", arm="A",
                       kernel="spk_cam16ucs_compress", jobs=gk.N, fields=72,
                       pipeline_cache_off=True, reload_directory_set=False,
                       flush_complete=True, bindings_read=6, output_words=gk.WORDS,
                       inline_bytes=[0, 36, 36, 0, 88, 16, 0], device_lost=False,
                       pending_bytes=0, pending_buffers=0, warn_events=0, critical_events=0,
                       critical_pending=False)
        data = {k: v for k, v in self.src.items() if k != "cam16.f32"}
        data.update({"trace.json": json.dumps(receipt).encode(), "meta.u32": gk.META,
                     "output.f32": self.a, "complete": b"A"})
        gk.arm_data(self.src, data, "A")
        for name in ("cam16_input.f32", "m2x.f32", "m2r.f32", "bound.f32", "k.f32", "meta.u32"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                gk.arm_data(self.src, {**data, name: changed(data[name], 0)}, "A")
        for name, value in (("inline_bytes", [0, 0, 0, 0, 0, 0, 0]), ("device_lost", True),
                            ("pending_buffers", 1), ("gpu", ""), ("warn_events", 1),
                            ("pipeline_cache_off", False), ("reload_directory_set", True),
                            ("flush_complete", False), ("bindings_read", 5), ("output_words", 0)):
            bad = json.dumps({**receipt, name: value}).encode()
            with self.subTest(name=name), self.assertRaises(ValueError):
                gk.arm_data(self.src, {**data, "trace.json": bad}, "A")
        for key in receipt:
            bad = json.dumps({k: v for k, v in receipt.items() if k != key}).encode()
            with self.subTest(key=key), self.assertRaises(ValueError):
                gk.arm_data(self.src, {**data, "trace.json": bad}, "A")

    def test_inverse_operands_are_branch_specific(self):
        f = gk.output(self.src, self.b, "B")
        self.assertTrue(np.isnan(gk.check_fields(self.src, f, "push")).all())
        for branch, ca, sa in ((4, 0, 1), (5, -1, 0)):
            # Exercise the inverse branch with its own positive operands.
            operands = dict(branch=branch, t2=1, sq2=.2, C_new=.8, ca=ca, sa=sa, p1=2.,
                            a2=ca, b2=sa, p45=2 if branch == 4 else -2)
            fields = {k: np.array([value], dtype="f8") for k, value in operands.items()}
            self.assertTrue(np.isfinite(gk.inverse_denominator(fields)).all())
            fields["p45"] *= -1
            with self.assertRaises(ValueError):
                gk.inverse_denominator(fields)
            fields["p45"] *= -1
            fields["a2" if branch == 4 else "b2"][0] = 1
            with self.assertRaises(ValueError):
                gk.inverse_denominator(fields)

    def test_impossible_activations_and_inactive_knee(self):
        f = gk.output(self.src, self.b, "B")
        for edits in (dict(t=1), dict(C=1), dict(Mp=.25, d_before=.25, d=.25, Mp_new=.25),
                      dict(d=.2, Mp_new=.2), dict(d=-0.), dict(t2=1, branch=5, p1=1, p45=-1),
                      dict(d_before=2, t=1, den=1, sq=1, C=1, Mp=2, d=2, Mp_new=2)):
            fields = f.copy()
            for key, value in edits.items():
                fields[key] = f[key].copy()
                fields[key].flat[-1] = value
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                gk.check_fields(self.src, fields, "push")

    def test_center_direction_and_inactive_denominator(self):
        f = gk.output(self.src, self.b, "B")
        f["inverse_den_hypothesis"] = gk.check_fields(self.src, f, "push")
        pair = gk.paired_values(f, (0, 2048), (5, 2048))
        self.assertEqual(pair["i"], [2048., 22533., 20485.])
        self.assertEqual(pair["inverse_den_hypothesis"], [None, None, None])
        self.assertIsNone(pair["hrad"][-1])


if __name__ == "__main__":
    unittest.main()
