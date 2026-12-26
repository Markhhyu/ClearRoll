"""Rejection tests with synthetic per-condition witnesses and intentionally shifted axes."""

import copy
import unittest
from unittest.mock import patch

import numpy as np
import spectral_io as s
import spectral_stats as stats
import spectral_study as study
from spectral_inputs import PROPHOTO
from test_spectral_comparison import positive, source


def fixtures():
    # Stand-in populations: assign distinct identifiers to each cell and model.
    d = {
        "white": np.ones((3, 7, 6)),
        "absolute": np.ones((3, 7, 32, 6)),
        "rgb": np.ones((3, 7, 32, 3)),
        "inverse_white": np.ones((3, 7, 3)),
        "condition": np.ones((3, 7)),
        "probe_raw": np.ones((6, 13, 3)),
        "probe_inputs": np.ones((13, 3)),
        "metamer_delta": np.ones(3),
        "metamer_raw": np.ones((6, 2, 3)),
        "L": np.eye(3),
        "L65": np.eye(3),
        "window_control": np.ones(1),
    }
    d.update({"metamer_" + k: np.ones((2, 3)) for k in ("camera", "XYZ", "rgb", "target")})
    d["metamer_target"][0] += 1.0
    for k in ("negative", "over_one", "nonpositive_sum", "edge"):
        for prefix, shape in (("", (3, 7, 32)), ("probe_", (13,))):
            d[prefix + k] = np.zeros(shape, dtype=int if k in ("negative", "over_one") else bool)
    anchors = d["probe_raw"][:, 5]
    anchors[:] = np.arange(1, 7)[:, None]
    d["raw"] = np.arange(1, 3 * 7 * 6 * 32 * 3 + 1, dtype=np.float64).reshape(3, 7, 6, 32, 3)
    d["frozen"] = d["raw"].copy()
    d["own"] = d["raw"] / anchors[None, None, :, None, :]
    d["target"] = d["absolute"][..., :3].copy()
    origin = {"probe": study.signature(d["probe_raw"].tobytes())}
    for i, m in enumerate(s.MODES):
        for j, k in enumerate(s.NAMES):
            origin[m + "/" + k] = {
                "layers": {
                    name: study.signature(d["raw"][i, j, q].tobytes()) for q, name in enumerate(s.MODELS)
                },
                "input": {
                    a: study.signature(d[a][i, j].tobytes())
                    for a in ("white", "absolute", "rgb", "target", "inverse_white", "condition")
                },
            }
    return d, origin


class TestWitnesses(unittest.TestCase):
    def test_scale_and_locations(self):
        d, origin = fixtures()
        self.assertTrue(study.bind(d, origin))
        for label in ("frozen", "target", "gray", "models", "lamps", "site", "low", "joint"):
            copy_d = copy.deepcopy(d)
            if label == "low":
                copy_d["own"][0, 0, 0, 0, 0] += 1e-12
            if label == "joint":
                copy_d["probe_raw"][:, 5] *= 2
                copy_d["own"] /= 2
                copy_d["frozen"] /= 2
            if label == "frozen":
                copy_d["frozen"] = copy_d["own"].copy()
            if label == "target":
                copy_d["target"][1, 3, 4, 0] = 0
            if label == "gray":
                copy_d["probe_raw"][3, 5, 1] *= 2
            if label == "models":
                for k in ("raw", "own", "frozen"):
                    copy_d[k] = copy_d[k][:, :, ::-1].copy()
                copy_d["probe_raw"] = copy_d["probe_raw"][::-1].copy()
                copy_d["frozen"] = copy_d["raw"] / copy_d["probe_raw"][0, 5]
            if label == "lamps":
                for k in ("raw", "own", "frozen"):
                    copy_d[k] = copy_d[k][:, ::-1].copy()
            if label == "site":
                for k in ("raw", "own", "frozen"):
                    copy_d[k][1, 3, :, 1, :] = d[k][1, 3, :, 2, :]
            with self.subTest(key=label), self.assertRaises(ValueError):
                study.bind(copy_d, origin)

    def test_independent_cone_witness(self):
        r, e, c, ss, controls = source()
        controls["colour/cat/CAT16"] = np.array([[0.5, 0.5, 0.0], [0.0, 1.0, 0.0], [0.25, 0.0, 0.75]])
        controls["colour/cs/" + PROPHOTO + "/matrix_RGB_to_XYZ"] = np.array(
            [[0.7, 0.2, 0.1], [0.2, 0.8, 0.0], [0.0, 0.0, 1.0]]
        )
        result = s.predict_inputs(r, e, c, ss, controls)
        other = s.predict_inputs(r, e[::-1], c, ss, controls)
        wrong = s.rgb_matrix(controls, PROPHOTO, s.xy(e[::-1], c))
        with patch.object(s, "rgb_matrix", return_value=wrong), self.assertRaises(ValueError):
            s.predict_inputs(r, e, c, ss, controls)
        for bad in (result["rgb"][:, ::-1], other["rgb"], 2 * result["rgb"]):
            with self.assertRaises(ValueError):
                s.verify_color({**result, "rgb": bad}, controls)

    def test_change_in_support(self):
        t, p = positive()
        p[0] = 2**0.1
        p[1] = 2**0.08
        p[1, 0, 0, 0] = 2.0
        truth = np.stack([t] * 3)
        pred = np.stack([p] * 3)
        pred[1, 4, 0, 0, 0] = 0
        rows = {m: stats.compare(truth[i], pred[i], m) for i, m in enumerate(s.MODES)}
        x = next(v for v in stats.endpoint_ranks(rows)["H/N"] if v[0] == "D55/near_black")
        y = next(v for v in stats.changes(truth, pred)["H/N"] if v[0] == "D55/near_black")
        self.assertEqual(x[1:], [[12, -1], [11, 1], [12, -1]])
        self.assertEqual(y[1:], [11, 1, 1, 1])
