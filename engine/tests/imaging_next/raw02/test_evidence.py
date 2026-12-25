import unittest

from evidence import check_capture


class Declarations(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "frame": "SYN-01",
            "size": [32, 24],
            "pv": 2,
            "mode": "neutral",
        }
        self.row = dict(
            self.expected,
            origin=[0, 0],
            scope="full_frame",
            upright=True,
            unscaled=True,
            full_resolution=True,
            kernel="RCD",
            raw_mode="compatible16",
            headroom=False,
            build="observed",
            observation="dispatch",
            icc_equal=True,
            format="sRGB TIFF16",
            no_film=True,
            white_gray_matched=True,
            preview_peak=0,
            proof_peak=0,
            warm_peak=0,
            restore_peak=0,
            instrument_peak=0,
        )

    def test_route_and_geometry(self):
        self.assertEqual(check_capture(self.row, **self.expected), [])
        for k, v in {
            "frame": "F-01",
            "size": [24, 32],
            "pv": True,
            "origin": [0, 1],
            "scope": "window",
            "upright": False,
            "unscaled": False,
            "full_resolution": False,
            "kernel": "Malvar",
            "observation": "open",
            "build": "stock",
            "raw_mode": "headroom",
            "headroom": True,
            "icc_equal": False,
            "format": "TIFF8",
            "white_gray_matched": False,
            "mode": "default",
        }.items():
            with self.subTest(k=k):
                self.assertTrue(
                    check_capture(dict(self.row, **{k: v}), **self.expected)
                )
        for frame in ("missing", "unknown", "directory/name", "F-02.png"):
            self.assertIn(
                "frame",
                check_capture(
                    dict(self.row, frame=frame), **dict(self.expected, frame=frame)
                ),
            )

    def test_multiple_errors_and_pv1(self):
        del self.row["warm_peak"]
        errors = check_capture(dict(self.row, frame="F-02"), **self.expected)
        self.assertEqual(errors, ["frame", "warm_peak"])
        self.row.update(warm_peak=0)
        for k in (
            "preview_peak",
            "proof_peak",
            "warm_peak",
            "restore_peak",
            "instrument_peak",
        ):
            self.assertEqual(
                check_capture(dict(self.row, **{k: 1}), **self.expected), [k]
            )
        self.row.update(preview_peak=65535, pv=1, kernel="Malvar")
        self.assertEqual(check_capture(self.row, **dict(self.expected, pv=1)), [])

    def test_recipe(self):
        self.expected.update(mode="film")
        self.row.update(
            mode="film",
            stock="kodak_vision3_50d",
            paper="kodak_2383",
            seed=211,
            auto_exposure=False,
            no_film=False,
            grain=False,
            halation=False,
            glare=False,
        )
        self.assertEqual(check_capture(self.row, **self.expected), [])
        for k, v in {
            "paper": "kodak_2393",
            "seed": None,
            "auto_exposure": True,
            "grain": True,
            "glare": True,
            "halation": True,
        }.items():
            self.assertEqual(
                check_capture(dict(self.row, **{k: v}), **self.expected), ["film"]
            )

    def test_recovery(self):
        self.expected.update(mode="recovery", target=[0.1, 0.5, 0.9], tolerance=0.01)
        self.row.update(
            mode="recovery", target=[0.1, 0.5, 0.9], luminance=[0.105, 0.5, 0.899]
        )
        self.assertEqual(check_capture(self.row, **self.expected), [])
        for values in (
            None,
            [0.5],
            [0.1, 0.5, 1],
            [0, 0.5, 0.9],
            [0.1, float("nan"), 0.9],
        ):
            self.assertIn(
                "recovery",
                check_capture(dict(self.row, luminance=values), **self.expected),
            )
        self.row.update(target=[0.2, 0.4, 0.8], luminance=[0.2, 0.4, 0.8])
        self.assertIn("recovery", check_capture(self.row, **self.expected))
