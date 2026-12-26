"""Public H and rejected I controls, plus small synthetic score counterexamples."""
import csv
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02k_assess as k


class PublicReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = k.scope.load_evidence()
        cls.h, cls.i = [k.assess(cls.e[name]) for name in ("old", "new")]

    def _h_trajectory_failures(self):
        # RAW-02J D10/D11: only these three H steps can change classification
        # across platforms. The 4e-9 check locates them, never shifts a limit.
        old, constants = self.e["old"], self.e["constants"]
        _, trajectory = k.d.patch_report(self.e["grids"], constants, old, old)
        paths = dict(k.d.paths(trajectory, constants, 4, 1024))
        total = 0
        for mode, critical, stable, prefixes in (("r", 2883, 680, 2009),
                                                 ("k", 2857, 814, 2269),
                                                 ("l", 3881, 815, 1619)):
            row = self.h["profiles"]["traj/"+mode]
            self.assertEqual((row["step_threshold"], row["fall_threshold"]), (-1e-6, 2e-6))
            paper = k.sample(paths[mode], k.d.UNITS, old)["paper"]
            y = k.scan(paper, constants)[:, 1].astype(float)
            delta = np.diff(y)
            self.assertEqual(len(delta), 4096)
            self.assertLessEqual(abs(delta[critical]+1e-6), 4e-9)
            self.assertEqual(np.count_nonzero(np.delete(delta, critical) < -1e-6), stable)
            steps = int(np.count_nonzero(delta < -1e-6))
            falls = int(np.count_nonzero(np.maximum.accumulate(y)-y > 2e-6))
            self.assertEqual(steps, stable + int(delta[critical] < -1e-6))
            self.assertEqual(falls, prefixes)
            self.assertEqual((row["step_fails"], row["fall_fails"]), (steps, falls))
            total += steps + falls
        return total

    def test_two_rejections_and_exact_denominators(self):
        for report, count, extra in ((self.h, 2747, self._h_trajectory_failures()), (self.i, 728, 0)):
            self.assertEqual(report["G3"], dict(n=8465, violations=count,
                                                trajectory_n=24576, trajectory_violations=extra))
            self.assertIn("G3 near-neutral interiors", report["errors"])
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertEqual(k.d.SOURCE.read_bytes(), self.e["source"])
        self.assertEqual((self.h["changed"], self.h["cells"]), (0, 0))
        self.assertEqual(self.h["color"]["interiors"]["c15"]["status"], "N/A")

    def test_gray_exposures_and_optical(self):
        self.assertEqual((self.h["gray"]["violations"], self.i["gray"]["violations"]), (3, 1))
        self.assertIn("G4 k dark contrast", self.h["errors"])
        self.assertNotIn("G4 k dark contrast", self.i["errors"])
        self.assertIn("G3 l gray steps", self.i["errors"])
        for m, r in self.i["gray"]["exposures"].items():
            self.assertEqual(r["failed_from_ev"], [-8] if m == "l" else [])
            self.assertLess(r["old_step"], 0)
            self.assertGreater(r["new_step"], 0)
            self.assertGreater(r["optical_step"], 0)
            self.assertEqual(len(r["steps"]), 4)
            self.assertLessEqual(r["toe_shift"], 4e-4)
        self.assertAlmostEqual(self.i["gray"]["rmse"]["new"], 1.67068e-5, delta=1e-7)
        self.assertEqual(self.i["black_anchor"]["abs_change"], 0.)
        self.assertNotEqual(self.i["guards"]["chart_black"]["r"]["new_y"],
                            self.i["black_anchor"]["new_y"])

    def test_complete_lines(self):
        p = self.i["profiles"]
        self.assertEqual(len(p), 15)
        self.assertEqual(sum(val["steps"] for key, val in p.items() if key.startswith("offset")), 2183)
        self.assertEqual(p["index"]["peak_q"], [4.59375]*3)
        self.assertEqual(p["index"]["trough_q"], [5.]*3)
        self.assertEqual((p["index"]["step_fails"], p["index"]["fall_fails"]), (36, 55))
        self.assertLess(p["equal"]["fall"], 2e-6)
        self.assertGreater(p["equal"]["old_fall"], 1e-3)
        for m in "rkl":
            self.assertEqual(p["traj/"+m]["steps"], 4096)

    def test_prefix_includes_recovery_and_uses_current_table(self):
        def probe(q, constants, vol):
            if vol is self.e["old"]:
                return np.ones(len(q))
            y = np.full(len(q), .5)
            y[1:7] -= np.array([.8, 1.6, 2.4, 3.2, 2.4, 1.6])*1e-6
            return y

        with patch.object(k.scope, "_curve_q", side_effect=probe):
            errors = []
            curves = k._profiles(self.e, self.e["new"], errors)
        self.assertEqual(curves["equal"]["step_fails"], 0)
        self.assertEqual(curves["equal"]["fall_fails"], 3)
        self.assertIn("G3 equal prefix fall", errors)
        self.assertNotIn("G3 offset+1 prefix fall", errors)

    def test_all_local_pairs_and_historical_coordinates(self):
        a, b = self.h["local"], self.i["local"]
        self.assertEqual((a["cells"], a["n"], a["violations"]), (85, 2295, 568))
        self.assertEqual((b["violations"], b["persistent"], b["introduced"], b["resolved"]),
                         (336, 247, 89, 321))
        self.assertEqual(a["prior_i_89"]["violations"], 0)
        self.assertEqual(b["prior_i_89"]["violations"], 89)
        root = Path(k.chroma.__file__).resolve().parents[4]
        with (root/"docs/imaging-next/RAW02J-PAIRED.csv").open(encoding="utf8", newline="") as f:
            expected = [[int(row[axis])+float(row["f"+frac]) for axis, frac in zip("ijk", "xyz")]
                        for row in csv.DictReader(f) if row["status"] == "introduced"]
        self.assertEqual(a["prior_i_89"]["at"], expected)
        self.assertEqual(b["prior_i_89"]["failed_at"], expected)
        self.assertEqual(a["pair_887"], b["pair_887"])
        for pair, delta in zip(a["pair_887"], (-1.060776e-5, -1.916336e-5), strict=True):
            self.assertTrue(pair["failed"])
            self.assertAlmostEqual(pair["new"], delta, delta=2e-8)

    def test_incidence_and_actual_weight(self):
        self.assertEqual((self.i["changed"], self.i["cells"]), (34, 87))
        self.assertEqual(self.i["faces"], dict(shared=192, exterior=102, walls=36,
                                              points_per_face=81, max_density_gap=0.))
        color = self.i["color"]
        self.assertEqual(color["dense"]["n"], 87*729)
        self.assertEqual(color["dense"]["active"], 52803)
        self.assertEqual(color["boundary"]["n"] + color["interiors"]["n"], 52803)
        self.assertEqual(color["quarter"]["n"], 87*8)
        self.assertEqual(color["interiors"]["n"], 87*343)
        self.assertLess(color["dense"]["max_uv"], .015)

    def test_coarse_panel_misses_color_failures(self):
        c = self.i["color"]
        for label, n in (("spread_vertices", 13), ("quarter", 332)):
            self.assertEqual(c[label]["c15"]["n"], n)
            self.assertEqual(c[label]["c15"]["status"], "PASS")
        for label in ("vertices", "interiors"):
            self.assertEqual(c[label]["c3"], dict(n=0, status="N/A"))
            self.assertLess(c[label]["c15"]["min_ratio"], .50)
            self.assertGreater(c[label]["c15"]["max_deg"], 25)
            self.assertIn("G4 "+label+" c15", self.i["errors"])
        self.assertGreater(c["boundary"]["low"]["max_delta_e"], 2.5)
        self.assertIn("G4 boundary low chroma or delta E", self.i["errors"])

    def test_protected_labels_and_points(self):
        g = self.i["guards"]
        self.assertEqual((g["n"], g["changed"], g["unweighted_changes"]), (3972, 576, 0))
        self.assertEqual(g["trace_unweighted_changes"], 0)
        self.assertEqual(len(g["patches"]), 73)
        self.assertEqual(g["groups"]["uniform"]["n"], 1380)
        self.assertEqual(g["groups"]["color"]["n"], 1188)
        for row in k.scope._doc_csv("RAW02I-PATCHES.csv"):
            p = g["patches"][row["mode"]+"/"+row["patch"]]
            self.assertEqual((p["n"], p["changed"]), (int(row["n"]), int(row["n_changed"])))
            if p["active"] == 0:
                self.assertEqual((p["changed"], p["trace_changed"], p["max_xyz_change"]), (0, 0, 0))

    def test_historical_precision_is_not_a_new_veto(self):
        for report in (self.h, self.i):
            p = report["precision"]
            self.assertEqual((p["core_points"], p["extra_points"]), (1920, 2052))
            self.assertEqual(p["prior_core_q_fail"], {"l/gray_-8": 7})
            self.assertEqual(p["prior_extra_q_fail"], 65)
            self.assertEqual(p["prior_paper_strict_fail"],
                             ["k/gray_-8", "l/gray_-8", "l/gray_-7", "l/gray_-5"])
            for path in ("from_negative", "from_trace"):
                self.assertEqual(p[path]["n"], 1920)
                self.assertLessEqual(p[path]["paper"], 2e-5)
                self.assertLessEqual(p[path]["xyz"], 1e-6)
            self.assertFalse(p["gpu_measured"])
            self.assertFalse(any(issue.startswith("G5 ") for issue in report["errors"]))
            local = p["local_replay"]
            self.assertEqual((local["points"], local["channels"]), (3972, 11916))
            self.assertEqual(local["q_channels"], self.h["precision"]["local_replay"]["q_channels"])
            counts = {key: len({idx for idx, axis in pairs})
                      for key, pairs in local["q_channels"].items()}
            self.assertEqual(counts, {**local["core_q_fail"], **local["extra_q_by_patch"]})
            self.assertEqual(local["extra_q_fail"], sum(local["extra_q_by_patch"].values()))
            self.assertEqual(local["new_strict"], [])
            self.assertEqual(local["restart_above_strict"], p["restart_above_strict"])

    def test_history_rejects_changed_evidence_and_mislabeled_patches(self):
        saved = k.scope._doc_csv("RAW02I-PATCHES.csv")
        rows = [dict(r, n=int(r["n"]), core=int(r["core"])) for r in saved]
        with patch.dict(k.HISTORY, {"RAW02H-PATH.csv": "0"*64}):
            with self.assertRaisesRegex(ValueError, "historical evidence drift"):
                k._history(self.e, rows)
        with self.assertRaisesRegex(ValueError, "historical patch inventory"):
            k._history(self.e, rows[::-1])
        with patch.object(k.scope, "_doc_csv", return_value=saved):
            saved[0]["q_failed"] = "1"
            with self.assertRaisesRegex(ValueError, "historical exceptions drift"):
                k._history(self.e, rows)

    def test_local_q_requires_identical_points_and_channels(self):
        q = np.zeros((2, 3), "f")
        q[0, 0] = 2e-5
        grid = dict(indices=[5, 401], trace_q=np.zeros_like(q), negative=None)
        e = dict(grids={("r", "black"): grid}, old=None, constants=None)
        row = dict(mode="r", patch="black", core=0, n=2, q_failed=1, q_peak=float(q.max()),
                   old_cpu_gpu_paper=2.1e-6, old_restart=2e-6, new_restart=2e-6)

        def check(other):
            with patch.object(k.d, "replay", side_effect=[dict(q=q), dict(q=other)]):
                return k._q_channels(e, None, [row])

        for axis in (0, 1):
            with self.assertRaisesRegex(ValueError, "q exception mask drift"):
                check(np.roll(q, 1, axis=axis))
        with self.assertRaisesRegex(ValueError, "q coordinate drift"):
            check(q*2)
        channels = check(q.copy())
        self.assertEqual(channels, {"r/black": [[5, 0]]})
        # The local H replay differs from the Windows aggregate. The local
        # comparison remains exact and reports both historical differences.
        saved = dict(q_failed="0", old_cpu_gpu_paper="2e-6")
        errors = []
        report = k._local_replay([row], [saved], channels, errors)
        self.assertEqual(errors, [])
        self.assertEqual(report["extra_q_fail"], 1)
        self.assertEqual(report["q_drift"], ["r/black"])
        self.assertEqual(report["strict_drift"], ["r/black"])
        self.assertEqual(report["paper_strict_fail"], ["r/black"])

    def test_one_changed_protected_sample_and_relabeling_are_detected(self):
        e, old = self.e, self.e["old"]
        rows, _ = k.d.patch_report(e["grids"], e["constants"], old, old)
        touched = np.zeros(old.shape[:3], bool)
        with self.assertRaisesRegex(ValueError, "inventory"):
            k._guards(e, old, rows[::-1], touched, [])
        negative = np.concatenate([data["negative"] for data in e["grids"].values()])
        replay = k.d.replay(negative, e["constants"], old)
        changed = dict(replay, paper=replay["paper"].copy())
        changed["paper"][-1, 0] = np.nextafter(changed["paper"][-1, 0], np.float32(5))
        errors = []
        with patch.object(k.d, "replay", side_effect=[replay, changed]):
            guard = k._guards(e, old, rows, touched, errors)
        self.assertEqual(guard["patches"]["u/uniform"]["changed"], 1)
        self.assertIn("G4 uniform changed", errors)
        self.assertIn("G4 changed paper outside nonzero support", errors)

    def test_precision_new_failures_are_identified(self):
        e, old = self.e, self.e["old"]
        rows, _ = k.d.patch_report(e["grids"], e["constants"], old, old)
        rows[0].update(old_restart=2e-6, new_restart=3e-6)
        rows[1]["new_restart"] = 2e-5
        # A historical CPU/GPU exception cannot mask a new CPU restart failure.
        historical = next(r for r in rows if k._label(r) == "l/gray_-7")
        historical.update(old_restart=2e-6, new_restart=2.1e-6)
        rows[2]["old_restart"] = 1.1e-5
        controls = dict(from_negative=dict(n=1920, paper=2.1e-5, xyz=1e-6),
                        from_trace=dict(n=1920, paper=2e-5, xyz=1.1e-6))
        errors = []
        with patch.object(k.d, "controls", return_value=controls):
            k._precision(e, old, rows, errors)
        self.assertIn("G5 new strict paper exception r/black", errors)
        self.assertIn("G5 new strict paper exception l/gray_-7", errors)
        self.assertIn("G5 H restarted paper hard bound r/gray_-7", errors)
        self.assertIn("G5 restarted paper hard bound r/gray_-8", errors)
        self.assertIn("G5 offline precision from_negative", errors)
        self.assertIn("G5 offline precision from_trace", errors)


class PanelControls(unittest.TestCase):
    @staticmethod
    def score(old, new, degrees=0.):
        # Invert the linear toe of Lab at fixed Y. These are synthetic XYZ
        # observations only, with no fitted or perturbed table entries.
        def xyz(c, angle):
            t = np.radians(angle)
            inv = 3*(6/29)**2
            return np.array([[.004 + inv*c*np.cos(t)/500, .004,
                              .004 - inv*c*np.sin(t)/200]]) * [.96422, 1., .82521]

        errors = []
        report = k._panel("probe", np.zeros((1, 3)), xyz(old, 0), xyz(new, degrees), errors)
        return report, errors

    def test_high_and_moderate_are_distinct(self):
        p, errors = self.score(3.5, 3.5, 21)
        self.assertEqual(p["c15"]["status"], "PASS")
        self.assertEqual(p["c3"]["hue_fails"], 1)
        self.assertIn("G4 probe c3", errors)
        p, _ = self.score(3.5, 3.5*.59)
        self.assertEqual((p["c15"]["ratio_fails"], p["c3"]["ratio_fails"]), (0, 1))
        self.assertTrue(p["c15"]["mean_fail"])
        p, _ = self.score(2, 2, 26)
        self.assertEqual(p["c15"]["hue_fails"], 1)
        self.assertEqual(p["c3"]["status"], "N/A")

    def test_low_and_all_weighted_uv_controls(self):
        p, errors = self.score(.4, 2.3)
        self.assertEqual((p["low"]["c_fails"], p["low"]["de_fails"]), (1, 0))
        self.assertIn("G4 probe low chroma or delta E", errors)
        p, _ = self.score(1.4, 1.4, 180.)
        self.assertEqual((p["low"]["c_fails"], p["low"]["de_fails"]), (0, 1))
        p, errors = self.score(.5, 8.)
        self.assertEqual((p["low"]["to_c3"], p["to_c3"], p["uv_fails"]), (1, 1, 1))
        self.assertIn("G4 probe delta uv", errors)

    def test_reject_invalid_volumes_before_replay(self):
        shape = (65, 65, 65, 3)
        for value in (np.zeros(3, dtype="f"), np.broadcast_to(0., shape),
                      np.broadcast_to(np.float32(np.nan), shape)):
            with self.assertRaises(ValueError):
                k.assess(value)


if __name__ == "__main__":
    unittest.main()
