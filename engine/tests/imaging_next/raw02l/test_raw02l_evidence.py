"""Cross-check public receipts; offline arithmetic is not a GPU or photo run."""
import json
import math
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02l_capture as c
import raw02l_replay as r

DOCS = Path(__file__).resolve().parents[4]/"docs/imaging-next"


def load(suffix):
    return json.loads((DOCS/("RAW02"+suffix+".json")).read_text(encoding="utf-8"))


class Receipts(unittest.TestCase):
    def test_actual_dispatch_inventory_and_health(self):
        chart = load("L-CHART")
        real = load("L-PAIRED")
        for batch, n in ((chart, 6144), (real, 385881)):
            self.assertEqual(batch["points_per_arm"], n)
            self.assertEqual(n+batch["padding_not_scored"], 768*512)
            self.assertEqual(batch["arms"], list(c.ARMS))
            self.assertEqual(batch["readbacks"], 5)
            self.assertEqual(batch["bindings_9_voxels_per_diagnostic"], 65**3)
            for name, key in (("primary", "sampler"), ("scanner", "scanner"), ("D0", "trace")):
                self.assertEqual(batch[name+"_sha256"], c.ID[key]["sha256"])
            self.assertEqual(batch["D_sha256"], "d49d808c8d7b5fc65e63d2c9e84f9aeb2c3e7b972a0ba82e8e5ee9f43b7ed6bb")
            self.assertEqual(batch["runner_sha256"], chart["runner_sha256"])
            self.assertTrue(all(batch[k] == 0 for k in (
                "control_vs_original_paper_xyz_different", "restored_different",
                "D0_D_a_v_positive_raw_q_different", "H_K_negative_a_v_positive_raw_q_different")))
            summary = batch["all" if batch is chart else "full"]
            self.assertEqual(set(batch["arithmetic"]), {k for k in c.ARMS if not k.endswith("control")})
            for label, result in batch["arithmetic"].items():
                tag = "K" if label.startswith("K") else "H"
                self.assertEqual(result["mismatches"], 0)
                self.assertEqual(result["channels"], n*3)
                self.assertEqual(result["different_predictions"], summary[tag]["D0_G"]["channels"])
                self.assertGreater(result["different_predictions"], 0)
                self.assertEqual(summary[tag]["D_G"], dict(points=0, channels=0, max_abs=0))
            health = batch["health"]
            self.assertGreaterEqual(health["idle_samples"], 60)
            self.assertLessEqual(health["max_gap_s"], 1)
            self.assertEqual(health["events"], dict(event4101=0, driver=0, device_errors=0))
            idle = load("L-REGISTERED") if batch is chart else health
            self.assertGreaterEqual(idle["idle_seconds"], 10)
            self.assertEqual(idle["cpu_ms" if batch is chart else "cpu_window_ms"], 50)
            self.assertEqual(set(idle["end_minus_idle_mib"]), set(c.ARMS))
            self.assertLessEqual(max(idle["end_minus_idle_mib"].values()), 128)

    def test_historical_grid_exceptions_are_not_waived(self):
        full, sub, prior = load("L-CHART"), load("L-REGISTERED"), load("K-GPU")
        self.assertEqual(full["q_exceptions"], prior["q_failures"])
        self.assertEqual(full["strict_blocks"], prior["strict"])
        self.assertEqual(full["registered"], 3972)
        self.assertEqual(set(full["per_mode"]), set("rklu"))
        self.assertEqual(full["hard_errors"], [])
        records = list(full["per_mode"].values())
        self.assertEqual(sum(v["registered_paper"]["introduced"] for v in records), 0)
        self.assertEqual(sum(v["full"]["strict_channels"]["introduced"] for v in records), 11)
        self.assertEqual(sum(v["paper"]["introduced"] for v in sub["registered"].values()), 7)
        self.assertEqual(sum(v["q_over_channels"] for v in sub["registered"].values()), 76)
        self.assertEqual(sub["actual_K_q_mask_differences"], 0)
        self.assertEqual(sub["archived_H_q_changed_components"], 0)

    def test_measured_signed_decompositions_and_stop(self):
        groups = load("L-PAIRED")["per_group"]
        baseline = load("K-PRECISION")
        cells = load("L-CELLS")
        self.assertEqual(set(groups), set(baseline))
        self.assertEqual(set(cells), set(baseline))
        for name, q in groups.items():
            orig = baseline[name]
            self.assertEqual(q["n"], orig["grid"])
            self.assertEqual(q["hard_errors"], [])
            self.assertEqual(q["paired_residual_differences"], 0)
            self.assertEqual(q["q_exceptions_introduced_by_K"], 0)
            self.assertEqual(q["grid_change_introduced_by_K"], 0)
            self.assertEqual(q["outside"]["different_channels"], 0)
            changes = q["detail"]["interventions"]
            self.assertEqual(changes["N"]["points"], q["strict"])
            self.assertEqual(changes["N"]["channels"], q["strict_channels"])
            self.assertEqual(q["strict"]["introduced"], orig["added"])
            self.assertEqual(len(q["detail"]["introduced"]), orig["added"])
            for key in ("V", "P", "Q"):
                step = changes[key]
                self.assertEqual(step["new_vs_original_H"], 0)
                self.assertEqual(step["K_still_over_at_original_new"], 0)
                self.assertLessEqual(max(step["max_H"], step["max_K"]), r.STRICT)
            for arm in "HK":
                self.assertEqual(changes["N"]["max_"+arm], orig["peak_"+arm])
                self.assertEqual(changes["N"]["points"][arm], orig[arm])
                self.assertEqual(cells[name][arm]["crossing_points"], q["changed_cell"])
                self.assertTrue(cells[name][arm]["all_axis_bounds_met"])
                self.assertEqual(cells[name][arm]["observed_strict_at_crossings"], 0)
                for space, roof in (("paper", r.PAPER), ("xyz", r.XYZ)):
                    self.assertLessEqual(q[arm][space]["total"], roof)
                    self.assertEqual(q[arm][space]["hidden_hard_channels"], 0)
            for point in q["detail"]["introduced"]:
                self.assertTrue(point["same_cell"] and all(point["active"].values()))
                for arm in "HK":
                    p = point[arm]
                    y = {k: np.asarray(v) for k, v in p["residual"].items()}
                    self.assertEqual(bool(max(abs(y["N"])) > r.STRICT), arm == "K")
                    self.assertEqual(bool(max(abs(np.asarray(p["exact_shift"]))) > r.STRICT), arm == "K")
                    for a, b, key in (("N", "A", "integral"), ("A", "V", "log_response"),
                                      ("V", "P", "curve"), ("P", "Q", "coordinate"), ("Q", "D", "sampler")):
                        np.testing.assert_array_equal(y[a]-y[b], p["stages"][key])
                    np.testing.assert_array_equal(y["D"], np.zeros(3))
                    shift = np.asarray(p["exact_shift_by_input_axis"]).sum(0)
                    np.testing.assert_allclose(shift, p["exact_shift"], atol=1e-14, rtol=0)
                    np.testing.assert_allclose(shift+p["cpu_fp32_minus_exact_at_cpu_q"]+
                                               p["exact_at_gpu_q_minus_device"], y["N"], atol=1e-14, rtol=0)
        self.assertEqual(sum(x["strict"]["introduced"] for x in groups.values()), 3)
        self.assertEqual(sum(x["strict_channels"]["introduced"] for x in groups.values()), 18)
        self.assertEqual(sum(x["detail"]["interventions"]["A"]["new_vs_original_H"]
                             for x in groups.values()), 1)
        self.assertTrue(all(math.isfinite(x["upstream"]["q"]["max_abs"]) for x in groups.values()))
