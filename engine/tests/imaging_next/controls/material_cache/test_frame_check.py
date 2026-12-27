"""Host-free checks for the historical witness and its negative controls."""

from __future__ import annotations

import unittest

import cache_marker as marker
import frame_check as fc
import frame_read_a as alternate
import frame_wire as policy
import numpy as np


def fake(role, bug=True):
    for i, c in enumerate(role[1:]):
        outcome = 7 if fc.target(c) == "B" else 1
        if bug and role[0] != "W" and role[1:] in ("AABA", "BBAB") and i == 2:
            outcome = 3
        yield {k: np.full(3 * 128 * 96, outcome, dtype=t).tobytes() for k, t in fc.FORMATS.items()}


def exercise(bug=True, fault=None):
    result = fc.Frames()
    for role in fc.ORDER:
        rows = list(fake(role, bug))
        if fault:
            fault(role, rows)
        result.add(role, rows)
    return result.finish()


class TestImages(unittest.TestCase):
    def test_wrong_and_right(self):
        good = exercise(False)
        self.assertFalse(good["issues"])
        self.assertEqual(len(good["measurements"]), 45)
        wrong = exercise()
        self.assertEqual(wrong["frames"], 198)
        self.assertEqual(len(wrong["issues"]), 12)
        self.assertEqual(wrong["measurements"]["R/view/AABA/target"]["peak"], 4)
        self.assertEqual(wrong["measurements"]["R/linear/BBAB/previous"]["peak"], 4)

    def test_detect_previous(self):
        def previous(role, rows):
            if role == "MAABA":
                rows[2]["view"] = rows[1]["view"]

        out = exercise(False, previous)
        self.assertEqual(out["issues"], [["M", "AABA", 2, "view", "previous"]])

    def test_reject(self):
        for k, j in (("RB", 0), ("RACA", 1), ("RAABA", 3), ("MACDEFB", 5), ("WB", 0), ("WBBAB", 2)):

            def wrong(role, rows, tag=k, n=j):
                if role == tag:
                    rows[n]["linear"] = bytes(3 * 128 * 96 * 4)

            with self.subTest(role=k), self.assertRaises(ValueError):
                exercise(True, wrong)

    def test_order(self):
        r = fc.Frames()
        with self.assertRaises(ValueError):
            r.add("MA", list(fake("MA")))
        with self.assertRaises(ValueError):
            r.add("RA", [])
        with self.assertRaises(ValueError):
            r.finish()

    def test_independent_integer_and_float(self):
        for key, dt in fc.FORMATS.items():
            v = np.array([0, 0, 0, 1, 3, 2], dtype=dt)
            other = np.array([65535, 0, 1, 2, 3, 2], dtype=dt)
            v = np.pad(v, (0, fc.W * fc.H * 3 - 6))
            other = np.pad(other, (0, fc.W * fc.H * 3 - 6))
            res = fc.differences(v, other)
            self.assertEqual(res, alternate.differences(v.tobytes(), other.tobytes(), key))
            self.assertEqual(
                (res["elements"], res["pixels"], res["first"], res["peak_index"]), (3, 2, 0, 0)
            )
            self.assertEqual(res["peak"], 65535)

    def test_layout(self):
        rgba = np.full((128 * 96, 4), 65535, "<u2")
        self.assertEqual(len(policy.display_rgb(rgba.tobytes())), 128 * 96 * 6)
        rgba[9, 3] = 2
        with self.assertRaises(ValueError):
            policy.display_rgb(rgba.tobytes())
        with self.assertRaises(ValueError):
            fc.pixels(b"!", "tiff")
        with self.assertRaises(ValueError):
            fc.pixels(np.full(128 * 96 * 3, np.inf, "<f4").tobytes(), "linear")

    def test_dispatch(self):
        self.assertTrue(policy.make_png().startswith(b"\x89PNG"))
        normal = policy.step_delta("A")
        self.assertEqual(normal, policy.step_delta("B"))
        self.assertNotEqual(normal, policy.step_delta("C"))
        self.assertEqual(set(normal), {"film_stock", "print_stock"})
        for k in fc.FORMATS:
            method, args = policy.params_for(k, 1, "trial.tif" if k == "tiff" else None)
            self.assertEqual(args["process_version"], 2)
            self.assertEqual(args["tier"], "live" if k == "linear" else "full")
            self.assertNotIn("decode", args)
            self.assertNotIn("params", args)
            self.assertEqual(
                method, {"linear": "render_linear_print", "view": "render_view", "tiff": "export_frame"}[k]
            )
        with self.assertRaises(ValueError):
            policy.params_for("tiff", 2)
        with self.assertRaises(ValueError):
            policy.params_for("view", 1, "extra")

    def test_metadata(self):
        trial = {
            "print_cached": True,
            "generation": 19,
            "timings_ms": {},
            "width": 128,
            "height": 96,
            "color_space": "sRGB",
        }
        policy.check_reply("tiff", trial, 19)
        for key, bad in (
            ("print_cached", False),
            ("timings_ms", {"source": {}}),
            ("color_space", "Display P3"),
            ("generation", 18),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                policy.check_reply("tiff", {**trial, key: bad}, 19)

    def test_exposure_disabled(self):
        params = {**policy.PARAMS, "exposure_baseline_ev": 0}
        idle = {"auto_exposure_ev": None}
        policy.check_idle_exposure(params, idle)
        for wrong in ({}, {"auto_exposure_ev": 0}, {"auto_exposure_ev": -1.0}):
            with self.assertRaises(ValueError):
                policy.check_idle_exposure(params, wrong)
        for key, value in (
            ("auto_exposure", True),
            ("exposure_baseline_ev", 1e-8),
            ("exposure_compensation_ev", False),
        ):
            with self.assertRaises(ValueError):
                policy.check_idle_exposure({**params, key: value}, idle)

    def test_negative(self):
        err = {"code": "bad_request", "message": "set_params: no profile 'cache_trial' (fixture)"}
        policy.negative(err)
        for k in ("code", "message"):
            with self.assertRaises(ValueError):
                policy.negative({**err, k: "another"})
        with self.assertRaises(ValueError):
            marker.intervention(marker.SPLICE)
