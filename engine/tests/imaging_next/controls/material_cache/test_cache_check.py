"""Host-independent tests of a clean cache, the registered fault and unrelated corruption."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import cache_check as cc
import cache_fixture as cf
import numpy as np
import profile_extract as pr


def vec(n, v):
    return np.full(n, v, dtype="<f8")


def fake(cell, ids, bug):
    count = 0
    previous = None
    for i, tag in enumerate(ids):
        new_light = int(tag in "BC")
        target = 1 + new_light if cell != "00" else 1
        swap = ids in {"AABA", "BBAB"} and i == 2
        hit = (swap and bug) or (ids == "ACA" and i == 2) or (ids in {"AABA", "BBAB"} and i in (1, 3))
        count += int(hit)
        actual = previous if (swap and bug) else target

        def density(a, white=new_light):
            return vec(375, 10 * a + white)

        buf = {
            "sensitivity": vec(243, 1),
            "weights": vec(243, 2 + new_light if cell[0] == "1" else 1),
            "matrix": vec(9, new_light),
            "direct": vec(110592, target),
            "cached": vec(110592, actual),
            "rgb": cc.CHART.copy(),
            "direct_cmy": density(target),
            "cached_cmy": density(actual),
            "prior_cmy": density(previous or target),
        }
        yield cc.fields(cell, tag, count, i + 1 - count), buf
        previous = actual


def simulate(bug=True, edit=None):
    result = cc.Result()
    for cell, ids in cc.sequences():
        rows = list(fake(cell, ids, bug))
        if edit is not None and ids == "AABA" and cell == "11":
            edit(rows)
        result.series(cell, ids, rows.__getitem__)
    return result.report()


class CheckCache(unittest.TestCase):
    def test_business_and_controls(self):
        good = simulate(False)
        self.assertEqual(good["business"], "pass")
        self.assertEqual(good["sequences"]["11-AABA"], "MHMH")
        self.assertEqual(good["sequences"]["11-ACDEFB"], "MMMMMM")
        bad = simulate()
        self.assertEqual(len(bad["rows"]), 58)
        self.assertEqual(len(bad["sequences"]), 21)
        self.assertEqual(bad["business"], "stale_hit")
        self.assertEqual(bad["sequences"]["11-BBAB"], "MHHH")
        self.assertEqual(bad["sequences"]["00-AABA"], "MHHH")
        self.assertEqual(len(bad["stale"]), 6)
        self.assertTrue(all(k[0][:2] != "00" and k[1] == 2 for k in bad["stale"]))
        self.assertEqual(sum(row["density"]["elements"] for row in bad["rows"]), 6 * 375)

    def test_faults(self):
        for field, i in (
            ("matrix", 0),
            ("sensitivity", 0),
            ("cached", 110591),
            ("direct", 3),
            ("weights", 1),
            ("cached_cmy", 0),
            ("rgb", 4),
            ("prior_cmy", 0),
            ("direct_cmy", 0),
        ):

            def edit(rows, key=field, j=i):
                rows[2][1][key][j] += 0.01

            with self.subTest(field=field), self.assertRaises(ValueError):
                simulate(edit=edit)

    def test_wrong_identity_or_claim(self):
        for field, value in (
            ("stock", "foo"),
            ("id", "A"),
            ("light", "D55"),
            ("hits", 1),
            ("misses", False),
            ("window", 1),
            ("compress", False),
            ("entries", 2),
        ):

            def edit(rows, key=field, x=value):
                rows[2][0][key] = x

            with self.subTest(field=field), self.assertRaises(ValueError):
                simulate(edit=edit)

    def test_recovery_uses_the_actual_preceding_table(self):
        def edit(rows):
            rows[3][1]["prior_cmy"][:] = 20

        with self.assertRaisesRegex(ValueError, "prior cmy"):
            simulate(edit=edit)

    def test_missing_and_reordered(self):
        with self.assertRaisesRegex(ValueError, "coverage"):
            cc.Result().report()

        def reorder(rows):
            rows[1], rows[2] = rows[2], rows[1]

        with self.assertRaises(ValueError):
            simulate(edit=reorder)

    def test_signed_zero_and_outlier(self):
        a, b = vec(6, 0), vec(6, 0)
        b[1] = -0.0
        b[5] = 4.0
        got = cc.measure(a, b)
        self.assertEqual((got["first"], got["peak_index"], got["elements"], got["triples"]), (1, 5, 2, 2))
        self.assertAlmostEqual(got["p95"], 3.0)
        b[2] = np.inf
        with self.assertRaises(ValueError):
            cc.measure(a, b)

    def test_profile_variants(self):
        raw = json.dumps(
            {
                "metadata": {},
                "info": {"stock": cf.A, "reference_illuminant": "D55"},
                "data": {"wavelengths": [380]},
            }
        ).encode()
        variants = cf.make(raw)
        self.assertEqual(len(set(variants.values())), 6)
        self.assertEqual(variants["A"].replace(b"D55", b"D65"), variants["B"])
        self.assertEqual(cf.parse(variants["C"])["info"]["stock"], "cache_trial_c")
        with self.assertRaises(ValueError):
            cf.make(raw.replace(b"D55", b"D65"))
        with self.assertRaises(ValueError):
            cf.make(raw.replace(b'"metadata": {}', b'"a": null, "a": {}'))

    def test_source_slice(self):
        repo = Path(__file__).resolve().parents[5]
        code = pr.extract(repo / "desktop/src-tauri/src/packs/pack_validate.rs")
        self.assertIn("fn validate_profile", code)
        self.assertNotIn("fn validate_watermark", code)
        self.assertNotIn("fn validate_manifest", code)
