"""Negative controls run without Vulkan before collecting data."""
import copy
import unittest

import numpy as np

import chart
import holdout
from metrics import EPS, analyze, phase_failure, projection
from model import opponents, reference
from replay import old, validate
import test_chroma_readback as fixture


class Contracts(unittest.TestCase):
    def test_cpu_driver_identity(self):
        from software import identify
        cpu = """deviceType = PHYSICAL_DEVICE_TYPE_CPU
deviceName = SwiftShader Device (Subzero)
apiVersion = 1.3.0 (4206592)
queueFlags = QUEUE_COMPUTE_BIT
timelineSemaphore = true
scalarBlockLayout = true
"""
        self.assertEqual(identify(cpu)[0], "SwiftShader Device (Subzero)")
        for bad in (cpu+cpu, cpu.replace("1.3", "1.0"), cpu.replace("CPU", "GPU"),
                    cpu.replace("true", "false"), cpu.replace("COMPUTE", "TRANSFER")):
            with self.assertRaises(ValueError):
                identify(bad)

    @classmethod
    def setUpClass(cls):
        cls.truth = holdout.scenes()
        cls.image = chart.atlas(cls.truth.astype("<f4"))
        cls.frames = [cls.image, *(a.astype("<f4") for a in reference(cls.image))]
        cls.report, cls.extra = analyze(cls.frames, True)

    def test_sealed(self):
        held = {s: holdout.measure(a, self.truth)
                for s, a in zip("ODFHT", [*self.frames, *self.extra], strict=True)}
        verdict = copy.deepcopy(self.report["decisions"])
        holdout.check(held, True, verdict)
        held["T"]["waves"][1]["noise"] += .01
        verdict["T"]["eligible"] = True
        holdout.check(held, False, verdict)
        self.assertFalse(verdict["T"]["eligible"])
        self.assertIn(["noise_or_bias", 69], verdict["T"]["held_violations"])

    def test_radii_and_pair(self):
        self.assertEqual(chart.N, 63)
        self.assertEqual(len(chart.WAVES), 15)
        for idx in range(18, 63, 3):
            c, p, m = [chart.tile(self.image, idx+k).astype(float) for k in range(3)]
            np.testing.assert_allclose(c, (p+m)/2, atol=2e-8, rtol=0)
            self.assertGreater(np.std(p-m), .002)
        # Identical observations, incompatible targets. No label passed to either candidate.
        t, f = self.report["stages"]["O"]["edges"][:2]
        self.assertEqual(t["tile"], f["tile"])
        self.assertGreater(f["band_mae"], .034)
        self.assertLess(t["band_mae"], EPS)

    def test_negative_and_missing_phase(self):
        theta = chart.carrier((1, 0, 6, 0))[chart.ROI]
        def at(offset):
            return projection(.004*np.cos(theta+offset), theta, .004)
        self.assertTrue(phase_failure(at(0), at(np.pi), .004))
        self.assertTrue(phase_failure(at(0), at(.01), .004))
        self.assertFalse(phase_failure(at(.1), at(0), .004))
        self.assertIsNone(projection(np.zeros_like(theta), theta, .004)["phase_deg"])

    def test_scalar_crosscheck(self):
        # A nonuniform patch including corners, low-Y noise and a sharp step.
        a = np.random.default_rng(85).normal(.06, .003, (9, 11, 3)).astype("<f4")
        a[:, 7:] += .42
        a[:, 6, ::2] += .027
        for mode, ref in zip(old.witness.MODES[1:], reference(a), strict=True):
            np.testing.assert_allclose(old.witness.reference(a, mode), ref, atol=1e-12, rtol=0)

    def test_skipped_shader(self):
        o, d, f = self.frames
        validate(self.frames)
        for swapped in ((o, o, f), (o, d, d), (o, f, d)):
            with self.assertRaisesRegex(ValueError, "shader reference"):
                validate(swapped)

    def test_achromatic_substitution(self):
        from diagnose import indistinguishable
        for role, expected in zip(old.LAYOUTS, ([24, 36, 48], [21, 36, 45], [24, 33, 45], [21, 33, 48]),
                                  strict=True):
            mosaic, _ = old.sample_image(role, self.image)
            self.assertEqual(indistinguishable(self.image, role, mosaic), expected)
            chart.tile(mosaic, expected[0])[0, 0] ^= 1
            with self.assertRaises(ValueError):
                indistinguishable(self.image, role, mosaic)

    def test_large_packet_and_stale_inputs(self):
        role = "RGGB"
        packet = fixture.sample_packet(role)
        image = self.image
        packet["input.f32"] = image.tobytes()
        mosaic, idx = old.sample_image(role, image)
        packet["mosaic.u16"] = mosaic.tobytes()
        raw = image.copy()
        raw[idx] = mosaic.astype("<f4")*np.float32(1/65535)
        for name in old.LABELS:
            packet[name+".bin"] = fixture.stage(role, name, raw)
        args = role, fixture.TOKEN, fixture.DEVICE
        old.unpack_image(packet, *args, image)
        with self.assertRaises(ValueError):
            old.unpack(packet, *args)
        bad = raw.copy()
        bad[0, 0, 0] = np.nan
        for k, v in (("input.f32", image[::-1].tobytes()),
                     ("mosaic.u16", old.sample_image("GBRG", image)[0].tobytes()),
                     ("denoise.bin", fixture.stage(role, "denoise", bad)),
                     ("reset.bin", packet["initial.bin"]),
                     ("both.bin", packet["both.bin"][:-1]),
                     ("initial.bin", b"z"+packet["initial.bin"][1:])):
            with self.subTest(k=k), self.assertRaises(ValueError):
                old.unpack_image({**packet, k: v}, *args, image)

    def test_analytic_texture_noise_tradeoff(self):
        rows = self.report["stages"]
        self.assertGreater(rows["O"]["waves"][0]["noise"], rows["D"]["waves"][0]["noise"])
        self.assertLess(rows["D"]["waves"][1]["signals"][0]["in_phase"], .00201)
        self.assertAlmostEqual(float(opponents(chart.PURPLE)[0]), 1.)
