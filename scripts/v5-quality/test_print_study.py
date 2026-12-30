"""Independent expected cases for the offline R-05 B comparison protocol."""
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

import print_study as study


# Taken from the frozen sources. Do not construct expectations with examples().
FILM = "80f1ac75e7f9ccade3728ad659d5f67165a4040083c4b30933339e941e13961d"
TABLE = "21bacee2a13584f98b9a4e13e496b380a4fefb198045f949adc7aa856a82a88e"
CC1 = (0., 50.56998940268494, 57.61856208793342)
CC2 = (0., 60.15255680401095, 70.85597546370028)
SITES = ((81, 37, 91), (523, 498, 497), (39, 105, 301))
A = study.Arm("kodak_2383", "d70530a7ffe0ce291d4e5d353bfbdd2ff3fb4ae1497b0d088d039c8cd3101116",
              CC1, "table", False, None, TABLE, SITES, film_digest=FILM)
F = replace(A, route="fused", table_digest=None)
D = study.Arm("kodak_2393", "ee47e7c3b0b3164764ebecdc6c121909a34531c5d81ed47ca47422bdb519cb25",
              CC1, "fused", False, None, None, SITES, film_digest=FILM)
E = replace(D, cc=CC2)
H = replace(E, hue=True)
S = replace(F, route="split")
B = replace(S, grid=study.Grid(True, True, True, (0., 0., 0.)))
C = replace(S, grid=study.Grid(True, True, False, (0., 1.5, 0.)),
            rgb=(SITES[0], (512, 497, 498), SITES[2]))


class PrintStudy(unittest.TestCase):
    def expect(self, first, second, expected):
        for a, b in ((first, second), (second, first)):
            with self.subTest(a=a, b=b):
                self.assertEqual(study.contrast(a, b), expected)

    def test_source_catalog(self):
        self.assertEqual(study.catalog(), {
            "kodak_2383": dict(slots=["ProPhoto RGB", "sRGB"], neutral_cc=CC1,
                               edr_calibration="kodak_portra_400"),
            "kodak_2393": dict(slots=[], neutral_cc=CC2, edr_calibration="kodak_portra_400"),
            "unequal_rows": dict(wavelengths=0, log_exposure=0, log_sensitivity=81,
                                 density_curves=256, channel_density=75, base_density=81),
            "unequal_fit_coefficients": dict(centers=9, amplitudes=9, sigmas=9),
        })

    def test_source_drift_even_without_a_table(self):
        original = Path.read_bytes
        for suffix in ("kodak_2393.json", ".lut3d", "neutral_print_filters.json"):
            def changed(path):
                return original(path) + (b" " if path.name.endswith(suffix) else b"")

            with patch.object(Path, "read_bytes", changed), self.assertRaisesRegex(ValueError, "asset changed"):
                study.catalog()

    def test_stock_path_and_head_are_distinct_interventions(self):
        self.expect(A, H, "mixed")
        self.expect(A, D, "mixed")
        self.expect(A, F, "table_to_optical")
        self.expect(F, D, "stock_fixed_head")
        self.expect(D, E, "head")
        self.expect(F, E, "stock_and_head")
        self.expect(E, H, "hue")
        self.expect(F, H, "mixed")

    def test_material_names_are_insufficient(self):
        self.expect(F, replace(D, paper_digest=A.paper_digest), "material")
        self.expect(F, replace(D, film_digest=""), "material")
        self.expect(F, replace(D, route="table", table_digest=TABLE), "table")
        self.expect(F, replace(A, table_digest=None), "table")
        self.expect(F, replace(A, table_digest="unverified"), "table")
        self.expect(F, replace(D, table_digest=TABLE), "table")

    def test_confounded_switch_or_unobserved_dispatch(self):
        for value in ("1", "0", ""):
            self.expect(E, replace(H, reference_optical=value), "other_nodes")
        self.expect(F, replace(F, hue=True), "other_nodes")
        self.expect(E, replace(H, hue=None), "unknown_dispatch")
        self.expect(F, replace(D, route="optical?"), "unknown_dispatch")
        self.expect(D, replace(F, fourth_layer=True), "other_nodes")
        for effect in ("mask", "blur", "edr", "random", "global_fusion", "bw_correction", "curve_morph"):
            self.expect(F, replace(D, other_effects=(effect,)), "other_nodes")

    def test_only_comparable_cold_arms(self):
        for delta in (dict(batch="other"), dict(source=""), dict(geometry="other"),
                      dict(negative="second negative"), dict(endpoint="PV1/TIFF16"),
                      dict(endpoint="PV2/proof8"), dict(exposure=(-.5, .5, 1.)),
                      dict(cc=(0., float("nan"), 55.))):
            self.expect(F, replace(D, **delta), "conditions")
        for arm in (F, B, C):
            for flag in (True, None):
                self.expect(replace(arm, print_cached=flag), D, "no_fresh_print")
        self.expect(S, S, "no_contrast")
        self.expect(S, replace(S, rgb=C.rgb), "unstable")

    def test_first_paint_contrasts(self):
        self.expect(A, C, "mixed")
        self.expect(A, S, "mixed")
        self.expect(F, S, "fusion")
        self.expect(S, B, "active_zero")
        self.expect(S, replace(B, rgb=C.rgb), "activation_offset")
        self.expect(S, C, "need_active_zero")
        self.expect(B, C, "local_stroke")
        self.expect(B, replace(C, paper=D.paper, paper_digest=D.paper_digest), "mixed")
        self.expect(B, replace(C, cc=CC2), "mixed")

    def test_no_active_zero_without_post_clear_binding_and_sampling(self):
        for delta in (dict(active=False), dict(sampled=False), dict(after_clear_test=False),
                      dict(readback=(0., -0., 0.)), dict(readback=(0., .01, 0.))):
            self.expect(replace(B, grid=replace(B.grid, **delta)), C, "map")
        self.expect(B, replace(C, route="fused"), "map")
        self.expect(B, replace(C, grid=replace(C.grid, sampled=False)), "map")

    def test_locality_requires_quiet_far_field_and_centre_response(self):
        for i, pixel in ((0, (82, 37, 91)), (2, (39, 105, 300))):
            self.expect(B, replace(C, rgb=C.rgb[:i] + (pixel,) + C.rgb[i+1:]), "far_changed")
        self.expect(B, replace(C, rgb=SITES), "no_expected_response")
        self.expect(B, replace(C, rgb=(SITES[0], (512, 499, 498), SITES[2])), "no_expected_response")
        for bad in ((), (SITES[0], (0, 0, 65536), SITES[2]), (SITES[0], (0, False, 0), SITES[2])):
            self.expect(B, replace(C, rgb=bad), "samples")


if __name__ == "__main__":
    unittest.main()
