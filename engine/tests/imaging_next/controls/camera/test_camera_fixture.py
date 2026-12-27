"""B2 controls for the reviewed declaration. No engine or photo inputs."""

import json
from pathlib import Path
import sys
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from camera_fixture import evaluate, synthetic_rows


DECLARATION = (HERE.parents[4] / "docs/imaging-next/RAW01-C1.json").read_bytes()
MODELS = ("ILCE-7M4", "ILCE-7M3", "ILCE-7RM2", "FX3", "ILCE-7M40", "Unknown", "")
TARGET, R2 = "sony_a7m4", "sony_a7r2"


def row(rows, model, arm="auto"):
    return next(r for r in rows if r["model"] == model and r["arm"] == arm)


def transplant(rows, model, source):
    """Swap the complete response, leaving the input and branch untouched."""
    dst, src = row(rows, model), row(rows, source)
    for field in ("selected", "applications", "ssf", "tc_b"):
        dst[field] = src[field]
    dst["pixels"] = dst["input"] @ dst["tc_b"].T


class CameraFixtureTest(unittest.TestCase):
    def test_frozen_roster_and_independent_matrix_examples(self):
        rows = synthetic_rows()
        self.assertEqual(len(rows), 21)
        self.assertEqual([row(rows, m)["selected"] for m in MODELS],
                         [TARGET, "", R2, "", "", "", ""])
        self.assertEqual(len({r["input_id"] for r in rows}), 7)
        self.assertEqual(evaluate(rows[::-1]), {
            "scope": "B2", "source": "synthetic", "c1_executed": False,
            "auto": 7, "bypass_pairs": 7,
            "pending_aliases": ["A7 IV", "A7M4", "Sony Alpha 7 IV"],
        })
        for arm in ("off", "absent"):
            r = row(rows, MODELS[0], arm)
            np.testing.assert_array_equal(r["tc_b"], [[1, .25, 0], [0, 1, 0], [0, 0, 1]])
            np.testing.assert_array_equal(r["pixels"][0, 0] * 16, [1.5, 2, 3])
        np.testing.assert_array_equal(row(rows, MODELS[0])["pixels"][0, 0] * 16, [1.625, 2.5, 3])
        np.testing.assert_array_equal(row(rows, MODELS[2])["pixels"][0, 0] * 16, [3.875, 3.5, 3])

    def test_declaration_cannot_promote_aliases_or_loosen_bypass(self):
        for section, key, value in (
            (None, "scope", "C1"), (None, "executed", 0), (None, "executed", True),
            (None, "approved_aliases", ["A7M4"]), (None, "pending_aliases", []),
            (None, "target", R2), ("bypass", "apply_to", "target"),
            ("bypass", "reject", []), ("bypass", "require", []),
            (None, "auto", json.loads(DECLARATION)["auto"][:-1]),
        ):
            doc = json.loads(DECLARATION)
            (doc if section is None else doc[section])[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                evaluate(synthetic_rows(), declaration=json.dumps(doc).encode())
        for bad in (DECLARATION.replace(b'"scope":', b'"scope":"C1","scope":'),
                    DECLARATION.replace(b'"expect":', b'"expect":"x","expect":'),
                    DECLARATION.replace(b'"not_target"', b'"target"', 1), b"{}", {}):
            with self.assertRaises(ValueError):
                evaluate(synthetic_rows(), declaration=bad)

    def test_every_arm_required_exactly_once(self):
        rows = synthetic_rows()
        for i in range(len(rows)):
            partial = rows[:i] + rows[i+1:]
            for bad in (partial, partial + [partial[0]]):
                with self.subTest(i=i, n=len(bad)), self.assertRaises(ValueError):
                    evaluate(bad)
        for bad in ([], rows + [rows[-1]]):
            with self.assertRaises(ValueError):
                evaluate(bad)

    def test_relabelled_inputs_and_branches(self):
        for field in ("model", "make", "input_id", "input", "arm"):
            rows = synthetic_rows()
            a, b = row(rows, MODELS[0], "off"), row(rows, "", "absent")
            a[field], b[field] = b[field], a[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                evaluate(rows)
        for field, value in (("model", "A7 IV"), ("arm", "auto"), ("node_present", False),
                             ("source", "device"), ("selected", None), ("applications", False)):
            rows = synthetic_rows()
            row(rows, "", "off")[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                evaluate(rows)

    def test_exact_positive_profiles_and_not_target_semantics(self):
        rows = synthetic_rows()
        transplant(rows, "ILCE-7M3", "ILCE-7RM2")
        self.assertEqual(evaluate(rows)["auto"], 7)
        for model in MODELS:
            rows = synthetic_rows()
            transplant(rows, model, "" if model == MODELS[0] else MODELS[0])
            with self.subTest(model=model), self.assertRaises(ValueError):
                evaluate(rows)
        rows = synthetic_rows()
        for model in (MODELS[0], MODELS[2]):
            transplant(rows, model, "")
        with self.assertRaises(ValueError):
            evaluate(rows)

    def test_identity_and_inconsistent_effect_are_not_success(self):
        for model in (MODELS[0], MODELS[2]):
            for fields in (("ssf",), ("tc_b",), ("pixels",), ("ssf", "tc_b", "pixels")):
                rows = synthetic_rows()
                for field in fields:
                    row(rows, model)[field] = row(rows, model, "off")[field]
                with self.subTest(model=model, fields=fields), self.assertRaises(ValueError):
                    evaluate(rows)

    def test_reversed_matrix_order_even_when_pixels_agree(self):
        rows = synthetic_rows()
        auto = row(rows, MODELS[0])
        auto["tc_b"] = auto["ssf"] @ row(rows, MODELS[0], "off")["tc_b"]
        auto["pixels"] = auto["input"] @ auto["tc_b"].T
        with self.assertRaises(ValueError):
            evaluate(rows)

    def test_same_model_branch_swap_and_missing_metadata(self):
        rows = synthetic_rows()
        off, absent = row(rows, "", "off"), row(rows, "", "absent")
        off["arm"], absent["arm"] = absent["arm"], off["arm"]
        with self.assertRaises(ValueError):
            evaluate(rows)
        for field in synthetic_rows()[0]:
            rows = synthetic_rows()
            del rows[0][field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                evaluate(rows)

    def test_hidden_response_even_with_equal_pixels(self):
        for arm in ("off", "absent"):
            for field, value in (("applications", 1), ("applications", 2), ("selected", TARGET),
                                 ("tc_b", np.eye(3, dtype=np.float32))):
                rows = synthetic_rows()
                row(rows, "FX3", arm)[field] = value
                with self.subTest(arm=arm, field=field, value=value), self.assertRaises(ValueError):
                    evaluate(rows)

    def test_last_bit_dtype_shape_and_nonfinite(self):
        for arm in ("auto", "off", "absent"):
            for field in ("input", "ssf", "tc_b", "pixels"):
                for change in ("bit", "shape", "dtype", "nan"):
                    rows = synthetic_rows()
                    r = row(rows, "", arm)
                    a = r[field]
                    if change == "bit":
                        a.view(np.uint32).flat[-1] ^= 1
                    elif change == "shape":
                        r[field] = a.ravel()
                    elif change == "dtype":
                        r[field] = a.astype(np.float64)
                    else:
                        a.flat[-1] = np.nan
                    with self.subTest(arm=arm, field=field, change=change), self.assertRaises(ValueError):
                        evaluate(rows)

    def test_raw_types_and_common_drift(self):
        for arms in (("off",), ("absent",), ("off", "absent")):
            for change in ("bool", "int", "float", "missing", "null", "mode", "recipe", "pixels"):
                rows = synthetic_rows()
                for arm in arms:
                    r = row(rows, MODELS[1], arm)
                    raw = r["raw_settings"]
                    if change == "bool":
                        raw["half_size"] = 0
                    elif change == "int":
                        raw["white_balance"]["temperature_k"] = 5000.0
                    elif change == "float":
                        raw["white_balance"]["tint"] = 0
                    elif change == "missing":
                        del raw["half_size"]
                    elif change == "null":
                        raw["half_size"] = None
                    elif change == "mode":
                        raw["raw_mode"] = "headroom"
                    elif change == "recipe":
                        r["recipe"]["camera_ssf_profile"] = "auto"
                    else:
                        r["pixels"][:] = 0
                with self.subTest(arms=arms, change=change), self.assertRaises(ValueError):
                    evaluate(rows)
