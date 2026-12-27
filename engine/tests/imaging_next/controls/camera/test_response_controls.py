"""Fail closed when observations are complete but the camera explanation is wrong."""

import json
import math
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import response_controls as c


def get(rows, mode, arm="auto"):
    return next(x for x in rows if x["arm"] == arm and x["control"] == mode)


def reject(rows):
    try:
        c.check(rows)
    except ValueError:
        return
    raise AssertionError("corrupted observation passed")


class Evidence(unittest.TestCase):
    def test_explicit_map(self):
        rows = c.sample_rows()
        self.assertEqual(
            c.check(rows[::-1]),
            {
                "cases": 31,
                "applied": 7,
                "identity_products": 8,
                "skipped": 76,
                "aborted": 2,
                "c1_executed": False,
            },
        )
        pairs = [(x["hint"], x["selected"]) for x in rows if x["reason"] == "matched"]
        self.assertEqual(
            pairs,
            [
                ("SONY ILCE-7M4", "sony_a7m4"),
                ("Sony ILCE-7M4", "sony_a7m4"),
                ("SONY ILCE-7RM2", "sony_a7r2"),
                ("Sony ILCE-7RM2", "sony_a7r2"),
                ("Sony A7 IV", "sony_a7m4"),
                ("Sony A7M4", "sony_a7m4"),
                ("Sony Sony Alpha 7 IV", "sony_a7m4"),
            ],
        )
        self.assertEqual(len({id(x["rgb"]) for x in rows}), 93)
        self.assertEqual(sum(x["attempted"] for x in rows), 17)

    def test_declaration(self):
        payload = c.FILE.read_text("utf8")
        for key, item in [
            ("executed", 0),
            ("schema", True),
            ("approved_aliases", ["A7 IV"]),
            ("fallback", {}),
            ("pending_aliases", ["A7M4"]),
            ("target", "sony_a7r2"),
        ]:
            raw = json.loads(payload)
            raw[key] = item
            self.assertRaises(ValueError, c.approval, json.dumps(raw))
        self.assertRaises(ValueError, c.approval, '{"schema":1,' + payload[1:])

    def test_nonfinite_white_and_degenerate_fit(self):
        values = c.markers("normal")
        self.assertEqual(c.step(dict(values, film_white=math.nan)), "bad_white")
        self.assertEqual(c.step(dict(values, eye_det=math.nan, film_det=0.0)), "singular_fit")

    def test_det_thresholds(self):
        for key, v, sign, answer in [
            ("eye_det", 1e-3, -1, "singular_fit"),
            ("film_det", 1e-3, -1, "singular_fit"),
            ("candidate_det", 0.65, -1, "det_low"),
            ("candidate_det", 1.45, 1, "det_high"),
            ("row_sum", 1e-6, -1, "row_collapse"),
        ]:
            initial = c.markers("normal")
            for direction in [1] if key == "candidate_det" else [-1, 1]:
                initial[key] = direction * v
                self.assertEqual(c.step(initial), "matched")
                initial[key] = direction * math.nextafter(v, v + sign)
                self.assertEqual(c.step(initial), answer)
                initial[key] = direction * math.nextafter(v, v - sign)
                self.assertEqual(c.step(initial), "matched")
        for x in (float("nan"), float("inf"), -float("inf")):
            self.assertEqual(c.step({**c.markers("normal"), "candidate_det": x}), "det_nonfinite")

    def test_common_bypass_drift(self):
        for field in ("raw", "input", "colour", "recipe", "hit"):
            rows = c.sample_rows()
            for r in rows:
                if r["arm"] == "auto":
                    continue
                if field == "raw":
                    r["raw"]["restore"] = 1
                elif field == "input":
                    r["rgb"][1, 2] = -0.0
                elif field == "colour":
                    r["colour"][0, 0] += 1
                elif field == "recipe":
                    r["recipe"]["camera_ssf_profile"] = "auto"
                else:
                    r["right_products"] = 1
            reject(rows)

    def test_output_integrity(self):
        for field in ("response", "effective", "colour", "uploaded"):
            for issue in ("nan", "type", "ulp", "shape", "layout"):
                rows = c.sample_rows()
                r = rows[0]
                old = r[field]
                if issue == "nan":
                    old[0, 0] = np.nan
                elif issue == "type":
                    r[field] = old.astype(np.float32 if old.dtype == np.float64 else np.float64)
                elif issue == "ulp":
                    old[0, 0] = np.nextafter(old[0, 0], np.array(0, dtype=old.dtype))
                elif issue == "layout":
                    r[field] = np.asfortranarray(old)
                else:
                    r[field] = old.ravel()
                reject(rows)

    def test_dimensions_and_identity(self):
        rows = c.sample_rows()
        for bad in (rows[:-1], rows + [rows[0]], rows[1:] + [rows[1]], rows[1:] + [None]):
            reject(bad)
        for field, value in [
            ("case", True),
            ("selected", "sony_a7r2"),
            ("attempted", 1),
            ("right_products", True),
            ("arm", "absent"),
            ("hint", "ILCE-7M4"),
        ]:
            rows = c.sample_rows()
            rows[0][field] = value
            reject(rows)

    def test_degradation_is_not_skipping(self):
        for control in c.FALLS:
            rows = c.sample_rows()
            auto = get(rows, control)
            self.assertEqual((auto["attempted"], auto["right_products"], auto["returned"]), (True, 1, True))
            np.testing.assert_array_equal(auto["response"], np.eye(3))
            np.testing.assert_array_equal(auto["colour"], get(rows, control, "off")["colour"])
            auto["right_products"] = 0
            reject(rows)
            rows = c.sample_rows()
            get(rows, control)["trigger"] = c.markers("normal")
            reject(rows)

    def test_false_success_and_stale_output(self):
        for mode in c.FALLS + c.HARD + ("monochrome",):
            rows = c.sample_rows()
            stale = rows[0]
            failed = get(rows, mode)
            for key in ("effective", "uploaded", "colour"):
                failed[key] = stale[key].copy()
            reject(rows)
        for mode in c.HARD:
            rows = c.sample_rows()
            failed = get(rows, mode)
            self.assertEqual(failed["returned"], False)
            self.assertTrue(all(failed[k] is None for k in ("effective", "uploaded", "response", "colour")))
            failed["returned"] = True
            reject(rows)

    def test_bw_selects_but_skips(self):
        rows = c.sample_rows()
        bw = get(rows, "monochrome")
        self.assertEqual(
            [bw[k] for k in ("selected", "attempted", "returned", "right_products")],
            ["sony_a7m4", False, None, 0],
        )
        bw.update(response=np.eye(3), attempted=True, returned=True, right_products=1)
        reject(rows)

    def test_false_profile_and_wrong_side(self):
        for old in ("ILCE-7M3", "FX3", "ILCE-7M40", "Unknown", "", "ILCE-7M4X", "A7 IVa", "A7M40"):
            rows = c.sample_rows()
            row = next(r for r in rows if r["model"] == old and r["reason"] == "unmatched")
            for k in (
                "selected",
                "effective",
                "response",
                "attempted",
                "returned",
                "uploaded",
                "colour",
                "right_products",
            ):
                row[k] = rows[0][k]
            reject(rows)
        for error in ("skipped", "double", "left"):
            rows = c.sample_rows()
            r = rows[0]
            m = r["base"]
            a = r["response"]
            r["effective"] = {"skipped": m, "double": m @ a @ a, "left": a @ m}[error]
            r["uploaded"] = r["effective"].astype("<f4")
            r["colour"] = r["rgb"] @ r["uploaded"].T
            reject(rows)


if __name__ == "__main__":
    unittest.main()
