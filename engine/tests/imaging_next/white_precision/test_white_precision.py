"""Offline synthetic counterexamples only. No archive, device, build or external files."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "engine/tools/imaging_next/white_precision"
saved = sys.path[:]
try:
    sys.path.insert(0, str(TOOLS))
    import precision_cases as cases
    import precision_check as check
    import precision_variant as variant
finally:
    sys.path[:] = saved


def observed(spec):
    algo = spec["algorithm"].encode()
    text = "|c" + spec["algorithm"].split("\0", 1)[0] + "".join(
        "," + format(x, ".17g") for x in spec["knee"])
    return dict(knee=spec["knee"], knee_bits=cases.bits(spec["knee"]), algorithm=spec["algorithm"],
                algorithm_hex=algo.hex(), algorithm_size=len(algo), knee_key=text[:63],
                knee_text=text, compress=spec["active"], window=True, surface=False,
                window_values=[1, 2, 3, 4], surface_values=[], rows=0, cols=0, stock="custom",
                blur=0, f4=[0, 495, 22, .28, .06])


def key(arm, row):
    return check.model_row(arm, row, dict(light="same", sensitivity="stable"))


class TestTransform(unittest.TestCase):
    def setUp(self):
        self.raw = (ROOT / "engine/src/core/setup_cache.cpp").read_bytes().replace(b"\r\n", b"\n")

    def test_fixed_fields_and_precise_sources(self):
        for arm, expected in (("fields", variant.FIELDS_SHA),
                              ("precise", "8b79b6ef5d6642c2d8dcf219b313517027333e33f02fb556f55a3275ac7c44dc")):
            data = variant.render(self.raw, arm)
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected)
            self.assertEqual(variant.render(self.raw.replace(b"\n", b"\r\n"), arm),
                             data.replace(b"\n", b"\r\n"))

    def test_only_active_fragment_changes(self):
        parent, precise = (variant.render(self.raw, arm) for arm in variant.ARMS)
        self.assertEqual(parent.replace(variant._OLD, variant._PRECISE), precise)
        self.assertIn(b"key += compress.algorithm;", precise)
        self.assertIn(b"sizeof(value)", precise)

    def test_no_reapplication_or_source_drift(self):
        for source in (b"", self.raw[:-1], self.raw + b" ", variant.render(self.raw, "fields")):
            with self.assertRaises(ValueError):
                variant.render(source, "precise")
        with self.assertRaises(ValueError):
            variant.render(self.raw, "other")

    def test_extended_driver_original_identity(self):
        source = (check.PREVIOUS / "trial.cpp").read_bytes()
        extended = cases.driver(source)
        self.assertIn(b"knee_bits", extended)
        self.assertIn(b"char text[256], key[64]", extended)
        with self.assertRaises(ValueError):
            cases.driver(source + b"\n")


class TestInputs(unittest.TestCase):
    def test_preserved_history_order_and_folder_identity(self):
        old = check.histories.schedule()
        extended = cases.extend(old)
        self.assertEqual(extended[:30], old)
        self.assertEqual(len({c["id"].casefold() for c in extended}), 42)
        self.assertEqual(sum(len(c["steps"]) for c in extended), 153)
        self.assertEqual([c["id"] for c in extended[30:]], list(cases.HISTORIES))
        for bad in ("NUL", "offKnee", "aux", "../JOB"):
            with self.assertRaises(ValueError):
                cases.extend([dict(old[0], id=bad), *old[1:]])

    def test_single_ulp_both_directions(self):
        for i, letter in enumerate("PQR"):
            v = cases.vector(letter)
            self.assertEqual(v[i], math.nextafter(cases.I[i], math.inf))
            self.assertEqual(sum(x != y for x, y in zip(v, cases.I)), 1)
            a = observed(cases.probe("I"+letter+"I", "I"))
            b = observed(cases.probe(letter+"I"+letter, letter))
            self.assertEqual(key("fields", a) == key("fields", b), i == 2)
            self.assertNotEqual(key("precise", a), key("precise", b))

    def test_zero_sign_survives_decimal_json(self):
        plus, minus = (cases.probe("zero", letter) for letter in "AB")
        self.assertEqual(plus["knee"], minus["knee"])
        row = observed(minus)
        row["knee"] = [0, *minus["knee"][1:]]
        cases.verify_compression(row, minus)
        row["knee_bits"] = cases.bits(plus["knee"])
        with self.assertRaises(ValueError):
            cases.verify_compression(row, minus)

    def test_algorithm_bytes_and_length(self):
        for name in ("nullbyte", "prefix"):
            a, b = (observed(cases.probe(name, x)) for x in "AB")
            self.assertEqual(key("fields", a), key("fields", b))
            self.assertNotEqual(key("precise", a), key("precise", b))
            for field in ("algorithm_hex", "algorithm_size"):
                with self.assertRaises(ValueError):
                    cases.verify_compression({**b, field: None}, cases.probe(name, "B"))

    def test_disabled_ignores_the_whole_spec(self):
        a, b = (observed(cases.probe("offknee", x)) for x in "AB")
        for arm in variant.ARMS:
            self.assertEqual(key(arm, a), key(arm, b))

    def test_precision_lru_is_not_a_cache_flush(self):
        model = check.key_check.Model()
        identities = []
        for index, letter in enumerate("IJKLIMIJ"):
            row = observed(cases.probe("IJKLIMIJ", letter))
            stats, _ = model.advance(key("precise", row), letter)
            identities.append(next((i for i, same in enumerate(stats["owners"]) if same), index))
        self.assertEqual(identities, [0, 1, 2, 3, 0, 5, 0, 7])
        self.assertEqual((model.misses, model.hits), (6, 2))

    def test_identity_without_table_error(self):
        self.assertEqual(check.record_verdict(dict(actual="a", target="a"), True,
                                              "fields", dict(id="prefix")), "reuse")
        with self.assertRaises(ValueError):
            check.record_verdict(dict(actual="a", target="b"), True, "precise", dict(id="knee"))

    def test_tiny_difference_does_not_pass_as_equal(self):
        a = struct.pack("<3d", 0, 1, 0)
        b = struct.pack("<3d", 0, math.nextafter(1, 2), 0)
        diff = check.key_check.difference(a, b)
        self.assertLess(diff["peak"], 1e-10)
        self.assertEqual((diff["elements"], diff["points"], diff["first"]), (1, 1, 1))
