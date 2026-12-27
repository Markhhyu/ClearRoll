"""Frozen manifest, domain and scalar coverage counterexamples."""

import unittest
from copy import deepcopy

import check_readback as c


def members(items):
    return ["manifest.json"] + [i["id"] + s for i in items for s in (".bin", ".lut3d")]


class BindingTests(unittest.TestCase):
    def test_expected_membership(self):
        for g, total in (("synthetic", 8), ("catalog", 22)):
            spec = c.specs(g)
            names = members(spec)
            self.assertEqual(c.binding(g, {"rows": spec}, names), spec)
            self.assertEqual(len(names), 2 * total + 1)
            for bad in (spec[1:], list(reversed(spec)), [spec[0]] * total):
                with self.assertRaises(ValueError):
                    c.binding(g, {"rows": bad}, members(bad))
            for bad in (names[:-1], names + ["t10.bin"]):
                with self.assertRaises(ValueError):
                    c.binding(g, {"rows": spec}, bad)

    def test_rejected_ids_and_unsafe_exceptions(self):
        orig = c.specs("synthetic")
        self.assertEqual([x["id"] for x in orig], ["t00", "t01", "t02", "t03", "t12", "t13", "t14", "t15"])
        for i, field, value in (
            (5, "id", "t06"),
            (7, "class", "regular"),
            (0, "class", "overflow_inverse"),
            (6, "dtype", "float32"),
            (1, "dtype", "omitted"),
        ):
            bad = deepcopy(orig)
            bad[i][field] = value
            with self.assertRaises(ValueError):
                c.binding("synthetic", {"rows": bad}, members(bad))

    def test_two_precisions(self):
        self.assertEqual([x["id"] for x in c.specs("catalog") if x["dtype"] == "omitted"], ["t16", "t17"])

    def test_reject_incomplete_catalog(self):
        bad = c.specs("catalog")
        bad[-1]["class"] = "overflow_span"
        with self.assertRaises(ValueError):
            c.binding("catalog", {"rows": bad}, members(bad))
