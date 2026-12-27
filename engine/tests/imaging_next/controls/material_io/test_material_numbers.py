"""Numeric counterexamples. Fixtures use one original index in memory and no filesystem writes."""

import struct
import unittest

import material_numbers as m
import numpy as np

TRIAL = {t.name: t for t in m.TRIALS}


def expand(name):
    t = TRIAL[name]
    raw = m.raw_table(t)
    header, vec = m.decode(raw, t.dtype, t.domain)
    return raw, header + vec.tobytes()


def faults(reference):
    def word(i, v):
        pos = 28 + 4 * i
        return reference[:pos] + struct.pack("<I", v) + reference[pos + 4 :]

    return {
        "truncated": reference[:-1],
        "extended": reference + b"\0",
        "order": reference[:32] + reference[36:40] + reference[32:36] + reference[40:],
        "zero_sign": word(0, 0x80000000),
        "nonfinite": word(9, 0x7F800000),
        "last": reference[:-4] + struct.pack("<I", 1),
        "inverse": reference[:16] + bytes(4) + reference[20:],
        "lower": reference[:4] + bytes(4) + reference[8:],
        "side": struct.pack("<I", 64) + reference[4:],
    }


class NumericControls(unittest.TestCase):
    def test_half_finite(self):
        words = m.half()
        self.assertEqual(words.size, 823875)
        self.assertEqual(np.unique(words).size, 63488)
        self.assertTrue(np.isfinite(words.view("<f2")).all())
        np.testing.assert_array_equal(words[:-63488], words[63488:])
        raw, buf = expand("half_all")
        res = m.verify(raw, buf, m.F16)
        self.assertTrue(res["usable"])
        self.assertEqual((res["positive_zero"], res["negative_zero"]), (13, 13))
        self.assertEqual(res["first"], [0, 0x33800000, 0x34000000])
        self.assertEqual(res["inverse"], [0x3E800000, 0x3F2AAAAB, 0x3E4CCCCD])
        self.assertEqual(res["changed"], 0)

    def test_signless_comparison_is_insufficient(self):
        raw, reference = expand("half_all")
        target = faults(reference)["zero_sign"]
        vec = np.frombuffer(reference, "<f4", offset=28)
        mutated = np.frombuffer(target, "<f4", offset=28)
        np.testing.assert_array_equal(vec, mutated)
        self.assertEqual(
            m.difference(vec, mutated), {"first": 0, "last": 0, "changed": 1, "zero_sign_changes": 1}
        )
        with self.assertRaisesRegex(ValueError, "payload"):
            m.verify(raw, target, m.F16)

    def test_negative_readbacks(self):
        raw, buf = expand("half_all")
        for name, bad in faults(buf).items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                m.verify(raw, bad, m.F16)

    def test_single_default_and_tail(self):
        raw, native = expand("single")
        self.assertEqual(expand("omitted"), (raw, native))
        self.assertEqual(m.verify(raw, native, m.F32), m.verify(raw, native, m.DEFAULT))
        data, got = expand("tail_repin")
        self.assertEqual(data, m.raw_table(TRIAL["tail_stale"]))
        self.assertEqual(raw[:-4], data[:-4])
        self.assertEqual(
            struct.unpack_from("<I", raw, len(raw) - 4)[0] + 1,
            struct.unpack_from("<I", data, len(data) - 4)[0],
        )
        self.assertTrue(m.verify(data, got, m.F32)["usable"])
        self.assertEqual(
            m.difference(np.frombuffer(native, "<f4", offset=28), np.frombuffer(got, "<f4", offset=28)),
            {"first": 823874, "last": 823874, "changed": 1, "zero_sign_changes": 0},
        )
        with self.assertRaisesRegex(ValueError, "payload"):
            m.verify(raw, got, m.F32)

    def test_rejected_data(self):
        self.assertIsNone(m.raw_table(TRIAL["missing"]))
        for name in ("half_inf", "single_nan", "short", "omitted_half", "null_dtype", "equal"):
            t = TRIAL[name]
            with self.subTest(name=name), self.assertRaises(ValueError):
                m.decode(m.raw_table(t), t.dtype)

    def test_domains(self):
        expected = {"span": 0, "inverse": 0x7F800000, "normal_min": 0x7E800000, "normal_max": 0x00200000}
        for name, bits in expected.items():
            with self.subTest(name=name):
                t = TRIAL[name]
                raw, buf = expand(name)
                results = m.verify(raw, buf, m.F16, t.domain)
                self.assertEqual(results["inverse"][0], bits)
                self.assertEqual(results["usable"], t.domain == m.REGULAR)
                with self.assertRaises(ValueError):
                    m.verify(raw, buf, m.F16, m.REGULAR if t.domain != m.REGULAR else m.OVERFLOW)

    def test_extreme_exception_is_not_a_general_exemption(self):
        raw, buf = expand("span")
        with self.assertRaisesRegex(ValueError, "exception endpoints"):
            m.verify(raw[:8] + bytes(4) + raw[12:], buf, m.F16, m.OVERFLOW)

    def test_metadata_matches_actual_load_stage(self):
        t = TRIAL["single_nan"]
        row = {
            "id": "t06",
            "request": "F0|P",
            "lookup": "F0|P",
            "output": "sRGB",
            "stage": "load",
            "error": m.NONFINITE,
            "side": 65,
            "count": 823875,
            "film_base": "",
            "paper_base": "",
        }
        m.check_request(row, "t06", "F0|P", "sRGB", t)
        for key, value in (
            ("stage", "selected"),
            ("error", ""),
            ("count", 0),
            ("side", 0),
            ("paper_base", "F0"),
            ("lookup", "F1|P"),
            ("id", "t05"),
        ):
            with self.assertRaises(ValueError):
                m.check_request(dict(row, **{key: value}), "t06", "F0|P", "sRGB", t)
