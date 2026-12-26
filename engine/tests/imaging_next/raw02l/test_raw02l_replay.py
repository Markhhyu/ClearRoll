"""Synthetic observations only. H and K are the two exact published tables."""
from itertools import product
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "raw02k"))
import raw02l_replay as r
import raw02k_table as table


def frozen():
    # Reconstruct the published bytes only. The caller verifies both digests.
    path = Path(table.__file__).resolve().parents[4]/"docs/imaging-next/RAW02K-DELTA.csv"
    delta = path.read_bytes().replace(b"\r\n", b"\n")
    r.require(r.d.digest(delta) == "14366fe59045b4e058591a25f69350e1fd53ccbe839b7df1d00d65a8220719f4",
              "frozen K patch")
    support = np.array([list(map(int, line.split(b",")[:3])) for line in delta.splitlines()[1:]])
    h = r.d.SOURCE.read_bytes()
    k = table.apply(h, delta, r.K_SHA, support)
    return r.d.volume(h), r.d.volume(k), r.d.constants()


def simulated(old, new, constants, negative):
    """Emulate separate device stages with public inputs for test purposes."""
    def make(volume):
        cpu = r.replay(negative, constants, volume)
        return dict(negative=negative, indices=np.arange(len(negative))+98934021,
                    xyz=r.scan(cpu["paper"], constants), trace_paper=cpu["paper"].copy(),
                    **{key: cpu[key] for key in ("a", "v", "raw", "positive", "q",
                                                "clamped", "outside", "cell", "frac", "paper")})
    return make(old), make(new)


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = frozen()
        grids = r.d.read()
        cls.dark = grids["r", "gray_-8"]["negative"]
        cls.mixed = np.concatenate([g["negative"] for g in grids.values()])

    def setUp(self):
        self.h, self.k = simulated(*self.tables, self.dark)

    def details(self):
        return r.decompose(self.h, self.k, *self.tables)

    def test_full_grid_intact_and_summary_redacted(self):
        h, k = simulated(*self.tables, self.mixed)
        with patch.object(r, "replay", wraps=r.replay) as replay:
            report = r.analyze(h, k, *self.tables)
        self.assertEqual([len(call.args[0]) for call in replay.call_args_list], [3972, 3972])
        self.assertEqual(report["same_cell"], 3972)
        self.assertEqual(report["outside"]["different_channels"], 0)
        self.assertEqual(report["cell_groups"]["same"]["strict"], report["strict"])
        self.assertEqual(report["cell_groups"]["changed"]["n"], 0)
        self.assertIsNone(report["cell_groups"]["changed"]["H"]["paper"]["total"])
        self.assertEqual(report["strict"]["neither"], 3972)
        self.assertTrue(report["strict_no_new"])
        self.assertTrue(report["strict_no_new_channels"])
        self.assertGreater(report["active"]["q"], 0)
        self.assertLess(report["active"]["q"], 3972)
        self.assertEqual(report["hard_errors"], [])
        for name in ("H", "K"):
            for space in ("paper", "xyz"):
                self.assertEqual(report[name][space]["total"]["max_abs"], 0.)
        data = json.dumps(report, allow_nan=False)
        self.assertNotIn("98934021", data)
        self.assertNotIn('"indices"', data)
        self.assertNotIn('"negative"', data)
        self.assertNotIn(str(HERE), data)

    def test_fixed_q_fp64_independent_corner_sum_and_endpoint(self):
        q = np.array([[.2, .125, .75], [2.75, 3.125, .375],
                      [64, 4.5, 0], [64, 64, 64]], "f")
        with patch.object(r, "sample", side_effect=AssertionError("used FP32 sampler")):
            for vol in self.tables[:2]:
                ref = r._paper64(q, vol)
                self.assertEqual(ref.dtype, np.float64)
                for i, xyz in enumerate(q.astype(float)):
                    base = np.floor(xyz).astype(int)
                    f = xyz-base
                    for c in range(3):
                        # Clamp corner indices directly (independent 64 handling).
                        value = math.fsum(math.prod(f[j] if bit else 1-f[j]
                                                   for j, bit in enumerate(bits))
                                          *float(vol[tuple(np.minimum(base+bits, 64))][c])
                                          for bits in product((0, 1), repeat=3))
                        self.assertAlmostEqual(ref[i, c], value, delta=2e-15)
        touched = np.zeros((65, 65, 65), bool)
        touched[1, 0, 0] = True
        probe = np.array([[0, 0, 0], [.5, .5, .5], [1, 0, 0]], "f")
        np.testing.assert_array_equal(r._weight(probe, touched), [0., .125, 1.])

    def test_exact_signed_terms_and_direct_q(self):
        constants = self.tables[2]
        for obs, volume in zip((self.h, self.k), self.tables[:2], strict=True):
            for key in ("raw", "cell", "frac", "outside", "clamped"):
                del obs[key]
            obs["positive"][:, 0] += np.float32(5e-7)
            obs["q"][:, 2] += np.float32(.001)
            c = r.sample(obs["q"], r.d.UNITS, volume)["paper"]
            obs["trace_paper"] = c.copy()
            obs["trace_paper"][:, 0] += np.float32(3e-6)
            obs["paper"] = obs["trace_paper"].copy()
            obs["paper"][:, 1] -= np.float32(3e-6)
            obs["xyz"] = r.scan(obs["paper"], constants)
            obs["xyz"][:, 2] += np.float32(2e-7)
        x = self.details()
        for tag, obs, volume in zip(("H", "K"), (self.h, self.k), self.tables[:2], strict=True):
            a = r.replay(obs["negative"], constants, volume)["paper"]
            b = r.sample(obs["positive"], constants, volume)["paper"]
            c = r.sample(obs["q"], r.d.UNITS, volume)["paper"]
            p = [a, b, c, obs["trace_paper"], obs["paper"]]
            xyz = [r.scan(v, constants) for v in p] + [obs["xyz"]]
            for space, nodes, terms in (("paper", p, r.TERMS), ("xyz", xyz, r.TERMS+("scan",))):
                for key, before, after in zip(terms, nodes[:-1], nodes[1:], strict=True):
                    np.testing.assert_array_equal(x[tag][space][key], before.astype(float)-after)
                np.testing.assert_allclose(sum(x[tag][space][key] for key in terms),
                                           x[tag][space]["total"], rtol=0, atol=1e-15)
            np.testing.assert_array_equal(x[tag]["paper"]["fp32_minus_fp64"],
                                          c.astype(float)-r._paper64(obs["q"], volume))
            self.assertTrue((x[tag]["paper"]["trace"][:, 1] > 0).all())
            self.assertTrue((x[tag]["xyz"]["scan"][:, 2] < 0).all())
        self.assertIn("upstream restart_q", r.summarize(x)["hard_errors"])

    def test_equal_counts_cannot_hide_new_points_or_channels(self):
        self.h["paper"][0, 1] += np.float32(3e-6)
        self.h["paper"][1, 0] += np.float32(3e-6)
        self.k["paper"][1, 1] += np.float32(3e-6)
        self.k["paper"][2, 2] += np.float32(3e-6)
        x = self.details()
        report = r.summarize(x)
        self.assertEqual(report["strict"], dict(H=2, K=2, persistent=1,
                                               introduced=1, resolved=1, neither=len(self.dark)-3))
        self.assertEqual(report["strict_channels"]["introduced"], 2)
        self.assertFalse(report["strict_no_new"])
        self.assertFalse(report["strict_no_new_channels"])
        self.assertEqual(np.flatnonzero(x["strict"]["introduced"]).tolist(), [2])
        self.assertEqual(report["groups"]["introduced"]["active"]["q"], 1)
        self.assertEqual(report["restarts"]["from_q"]["K"]["at_new_points"], 1)
        self.assertEqual(report["hard_errors"], [])

    def test_channel_only_regression_and_exact_strict_threshold(self):
        x = self.details()
        self.h["paper"][0, 1] += np.float32(3e-6)
        self.k["paper"][0, 2] += np.float32(3e-6)
        report = r.summarize(self.details())
        self.assertTrue(report["strict_no_new"])
        self.assertFalse(report["strict_no_new_channels"])
        x["K"]["paper"]["total"][0, :] = [2e-6, -2e-6, np.nextafter(2e-6, 1.)]
        points, channels = r._strict(x, "total")
        self.assertEqual(int(points["introduced"].sum()), 1)
        self.assertEqual(channels["introduced"][0].tolist(), [False, False, True])

    def test_cancelled_hard_violation_still_visible(self):
        self.k["trace_paper"][0, 1] += np.float32(2e-5)
        x = self.details()
        with self.assertRaisesRegex(ValueError, "closure"):
            x["K"]["paper"]["trace"][0, 1] = 0
            r.summarize(x)
        report = r.summarize(self.details())
        self.assertEqual(report["strict"]["K"], 0)
        self.assertEqual(report["K"]["paper"]["hidden_hard_channels"], 1)
        self.assertIn("K paper trace", report["hard_errors"])
        self.assertIn("K paper sampler", report["hard_errors"])
        self.assertEqual(report["restarts"]["sampler"]["K"]["hidden_points"], 1)

    def test_scanner_cancellation_does_not_clear_trace_or_scan(self):
        self.k["paper"][0, 0] += np.float32(.01)
        report = r.summarize(self.details())
        self.assertEqual(report["K"]["xyz"]["total"]["max_abs"], 0.)
        self.assertGreater(report["K"]["xyz"]["hidden_hard_channels"], 0)
        self.assertIn("K xyz trace", report["hard_errors"])
        self.assertIn("K xyz scan", report["hard_errors"])

    def test_changed_cell_is_separate_from_upstream_drift(self):
        for obs in (self.h, self.k):
            for key in ("raw", "cell", "frac", "outside", "clamped"):
                del obs[key]
            obs["q"][0, 0] += np.float32(1.)
            # Shift the intermediate cell on three other rows. Row 2
            # returns to the starting cell. Row 3 moves on both legs.
            obs["positive"][1:4, 0] += np.float32(1/(64*self.tables[2]["inv_span"][0]))
            obs["q"][1, 0] += np.float32(1.)
            obs["q"][3, 0] += np.float32(2.)
        report = r.summarize(self.details())
        self.assertEqual(report["changed_cell"], 3)
        self.assertEqual(report["groups"]["neither"]["changed_cell"], 3)
        self.assertEqual(report["upstream"]["q"]["over_points"], 3)
        self.assertIn("upstream restart_q", report["hard_errors"])
        self.assertIsNone(report["outside"])
        groups = report["cell_groups"]
        self.assertEqual(groups["changed"]["crossings"],
                         dict(positive_only=1, coordinate_only=1, both=1, neither=0))
        self.assertEqual(groups["changed"]["strict"]["neither"], 3)
        self.assertEqual(groups["same"]["crossings"]["both"], 1)

    def test_shared_outside_mismatch_and_table_specific_drift(self):
        for obs in (self.h, self.k):
            obs["raw"][0, 0] = -1e-7
            obs["outside"][0, 0] = True
            for key in ("clamped", "q", "cell", "frac"):
                obs[key][0, 0] = 0
        report = r.summarize(self.details())
        self.assertEqual(report["outside"]["different_channels"], 1)
        self.assertIn("common CPU-device outside", report["hard_errors"])
        self.assertTrue(report["strict_no_new"])
        sample = r.sample

        def changed(p, constants, volume):
            result = sample(p, constants, volume)
            if volume is self.tables[1] and p is self.k["positive"]:
                result["outside"][0, 0] ^= True
            return result

        with patch.object(r, "sample", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "CPU upstream changed"):
                self.details()

    def test_identity_registration_and_trace_fail_closed(self):
        for key in ("negative", "positive", "q", "indices", "a", "v", "raw"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                bad = dict(self.k, **{key: self.k[key]+1})
                r.decompose(self.h, bad, *self.tables)
        old, new, constants = self.tables
        with self.assertRaisesRegex(ValueError, "LUT identity"):
            r.decompose(self.h, self.k, new, old, constants)
        with self.assertRaisesRegex(ValueError, "constant identity"):
            r.decompose(self.h, self.k, old, new, dict(constants, lo=constants["lo"]+.1))
        for obs in (self.h, self.k):
            del obs["trace_paper"]
        with self.assertRaisesRegex(ValueError, "missing paired stages"):
            self.details()

    def test_malformed_stages_and_zero_weight_changes(self):
        for bad in (self.k["paper"][:-1], self.k["paper"].astype(float),
                    np.full_like(self.k["paper"], np.nan)):
            with self.assertRaisesRegex(ValueError, "invalid stage"):
                r.decompose(self.h, dict(self.k, paper=bad), *self.tables)
        h, k = simulated(*self.tables, self.mixed)
        where = np.flatnonzero(~r.decompose(h, k, *self.tables)["active"]["q"])[0]
        k["paper"][where, 0] = np.nextafter(k["paper"][where, 0], np.float32(10))
        report = r.analyze(h, k, *self.tables)
        self.assertEqual(report["unaffected_changes"]["paper"], 1)
        self.assertIn("zero-weight paper", report["hard_errors"])


if __name__ == "__main__":
    unittest.main()
