"""Analytic checks of the RAW-08 fixture without invoking a lens corrector."""

import json
import math
import unittest

import numpy as np

if __package__:
    from . import lens_scene as lens
else:
    import lens_scene as lens


class LensSceneTests(unittest.TestCase):
    def test_nominal_inputs_and_ideal_outputs(self):
        for kind in ("flat", "distortion", "tca"):
            image = lens.scene(kind)
            self.assertEqual(image.shape, (256, 384, 3))
            self.assertEqual(image.dtype, np.float64)
            self.assertTrue(image.flags.c_contiguous)
            self.assertTrue(np.isfinite(image).all())
            self.assertFalse(lens.measure(kind, image.astype(np.float32))["passed"])
            ref = lens.ideal(kind)
            report = lens.measure(kind, ref)
            self.assertTrue(report["passed"])
            self.assertEqual(report["max_abs"], 0)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_flat_field_uses_half_diagonal(self):
        r2 = (191.5**2 + 127.5**2) / (192**2 + 128**2)
        loss = 0.32 * r2 - 0.06 * r2**2 + 0.02 * r2**3
        for profile, strength in (("nominal", 1), ("half", 0.5), ("reverse", -1)):
            frame = lens.scene("flat", profile)
            expected = np.array([0.25, 0.50, 0.75]) * (1 - strength * loss)
            np.testing.assert_allclose(frame[0, 0], expected, rtol=0, atol=1e-15)
            report = lens.measure("flat", frame)
            self.assertFalse(report["passed"])
            for corner in report["corner_to_center"]:
                for ratio in corner:
                    self.assertGreater(strength * (1 - ratio), 0.05)

    def test_flat_field_limit_includes_every_pixel_and_channel(self):
        for error in (4.9e-5, 5.1e-5):
            image = lens.ideal("flat")
            image[32, 77, 2] -= error
            self.assertEqual(lens.measure("flat", image)["passed"], error < 5e-5)

    def test_poly5_corner_direction_and_line_bow(self):
        radius = math.hypot(136, 80)
        r2 = (radius / 128) ** 2
        displacement = radius * (0.020 * r2 + 0.003 * r2**2)
        for profile, strength in (("nominal", 1), ("half", 0.5), ("reverse", -1)):
            report = lens.measure("distortion", lens.scene("distortion", profile))
            self.assertFalse(report["passed"])
            self.assertLess(report["tca_max_px"], 1e-10)
            self.assertIsNone(report["points"][12]["radial_px"])
            self.assertLess(max(report["points"][12]["error_px"]), 1e-10)
            self.assertGreater(strength * report["row_sag_px"][0][1], 0.4)
            self.assertLess(strength * report["row_sag_px"][-1][1], -0.4)
            for i in (0, 4, 20, 24):
                # A finite Gaussian's centroid includes the local area change.
                green = report["points"][i]["radial_px"][1]
                self.assertAlmostEqual(green, strength * displacement, delta=0.06)

    def test_tca_rays_and_the_unmoved_centre(self):
        radius = math.hypot(136, 80)
        for name, shift in (("nominal", 0.012), ("half", 0.006), ("reverse", -0.012)):
            report = lens.measure("tca", lens.scene("tca", name))
            self.assertFalse(report["passed"])
            self.assertLess(report["center_rb_px"], 1e-9)
            self.assertLess(report["line_max_px"], 1e-9)
            for i in (0, 4, 20, 24):
                p = report["points"][i]
                np.testing.assert_allclose(
                    p["radial_px"], [radius * shift, 0, -radius * shift], rtol=0, atol=1e-6
                )
                self.assertAlmostEqual(p["rb_px"], 2 * radius * abs(shift), delta=1e-6)

    def test_colour_mixture_occurs_after_channel_displacement(self):
        # Independently evaluate a single off-centre pixel. Other spots are
        # more than 15 sigmas away in the nearest direction.
        point = lens.scene("tca")[208, 327]
        sensor = []
        for k in (1.012, 1.0, 0.988):
            d2 = (135.5 / k - 136) ** 2 + (80.5 / k - 80) ** 2
            sensor.append(0.125 + 0.5 * math.exp(-d2 / (2 * 2.4**2)))
        expected = [(11 * v - sum(sensor)) / 8 for v in sensor]
        np.testing.assert_allclose(point, expected, rtol=0, atol=1e-14)
        self.assertGreater(np.max(np.abs(point - sensor)), 0.01)

    def test_reported_scale_and_translation_are_observable(self):
        for scale in (0.95, 1.001, 1.08, 1.12):
            image = lens.ideal("distortion", scale).astype(np.float32)
            aligned = lens.measure("distortion", image, scale)
            self.assertTrue(aligned["passed"])
            self.assertLess(aligned["point_max_px"], 1e-5)
            self.assertEqual(
                aligned["points"][24]["expected_xy"], [191.5 + 136 * scale, 127.5 + 80 * scale]
            )
        # All lines remain straight in both wrong cases. Point positions fail.
        zoom = lens.measure("distortion", lens.ideal("distortion", 1.001), 1.0)
        translated = lens.measure("distortion", np.roll(lens.ideal("distortion"), 1, axis=1))
        for report in (zoom, translated):
            self.assertFalse(report["passed"])
            self.assertLess(report["line_max_px"], 1e-6)

    def test_tca_requires_relative_alignment_too(self):
        gray = lens.ideal("tca")[..., 0]
        red = 0.96 * gray + 0.04 * np.roll(gray, 1, axis=1)
        green = 0.96 * gray + 0.04 * np.roll(gray, -1, axis=1)
        frame = np.stack((red, green, gray), axis=-1) @ lens.CAMERA_TO_OUTPUT.T
        report = lens.measure("tca", frame)
        self.assertLess(report["point_max_px"], 0.05)
        self.assertAlmostEqual(report["tca_max_px"], 0.08, delta=1e-6)
        self.assertFalse(report["passed"])

    def test_missing_spots_and_invalid_contract(self):
        ref = lens.ideal("tca")
        for wrong in (
            ref[:, :-1],
            ref[..., 0],
            ref * np.nan,
            np.full_like(ref, 0.125),
            np.full_like(ref, 0.6),
        ):
            with self.assertRaises(ValueError):
                lens.measure("tca", wrong)
        with self.assertRaises(TypeError):
            lens.measure("tca", ref.astype(np.uint16))
        for scale in (0, 0.94, 1.13, math.nan, math.inf):
            with self.assertRaises(ValueError):
                lens.ideal("distortion", scale)
        with self.assertRaises(TypeError):
            lens.ideal("tca", True)
        with self.assertRaises(ValueError):
            lens.ideal("flat", 1.001)
        with self.assertRaises(ValueError):
            lens.scene("tca", "unknown")
        with self.assertRaises(ValueError):
            lens.scene("unknown")


if __name__ == "__main__":
    unittest.main()
