"""The one file can disprove the candidate. It cannot qualify a new group."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"raw02k"))
import raw02k_photo as photo


def report(name):
    doc = HERE.parents[3]/"docs/imaging-next"/("RAW02L-"+name+".json")
    return json.loads(doc.read_text(encoding="utf-8"))


class FileControl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = report("FILE")
        cls.p = cls.r["photograph"]
        cls.pairs = report("RECHECK")

    def test_no_independent_group_and_one_negative_control(self):
        s = self.r["selection"]
        self.assertEqual(s, report("INTAKE")["selection"])
        self.assertEqual(s["total"], s["unique"])
        self.assertEqual(sum(s[k] for k in (
            "excluded_prior", "excluded_direct", "excluded_suspect", "file_only_eligible")), s["unique"])
        self.assertEqual(s["groups"], s["groups_with_prior"])
        self.assertEqual(s["independent_groups_available"], 0)
        self.assertEqual(s["independent_experiment"], "not_run")
        self.assertTrue(s["no_positive_inference"] and s["indirect_only"])
        self.assertEqual((s["check"], s["selected"]), ("counterexample_only", 1))
        self.assertTrue(self.r["no_further_images"])

    def test_hosts_controls_and_same_source(self):
        m = self.r["measurement"]
        self.assertEqual(m["identity_pairs"]*2, m["processes"])
        self.assertEqual(m["processes"], 6)
        self.assertEqual(m["requests"], 5*m["processes"])
        self.assertEqual(self.p["H"]["pixels"], 7028*4688)
        self.assertTrue(all(m[key] is True for key in ("orientation_verified", "icc_match",
                            "probe_control_exact", "resource_checks", "repeated_exact")))
        for name in ("device_events", "pending", "preview_export_channel_diff"):
            self.assertEqual(m[name], 0)
        self.assertLessEqual(m["gap"], 1)
        self.assertFalse(m["timing_claims_allowed"])
        drain = self.pairs["drain_delta_mib"]
        self.assertEqual(set(drain), {a+b+"base" for a in "HKO" for b in "AX"})
        self.assertTrue(self.pairs["exclusive"])
        self.assertLessEqual(max(drain.values()), 128)
        self.assertTrue(self.r["stages"]["same_negative"])
        self.assertEqual(self.r["stages"]["negative_unpaired"], 0)

    def test_strict_points_not_components(self):
        r, ch = self.r["precision"], self.r["strict_channels"]
        self.assertEqual(r["grid"], self.r["stages"]["n"])
        self.assertEqual((r["shared"], r["cleared"], r["added"]), (8, 110, 2))
        self.assertEqual(r["shared"] + r["added"], r["K"])
        self.assertEqual(r["shared"] + r["cleared"], r["H"])
        self.assertFalse(r["no_new"])
        for a in "HK":
            self.assertEqual(r["hard_"+a], 0)
            self.assertLessEqual(r["peak_"+a], 1e-5)
            self.assertLessEqual(self.r["stages"][a+"_xyz_cpu_max"], 1e-6)
        self.assertEqual(ch["persistent"], 0)
        self.assertEqual(ch["resolved"], ch["H"])
        self.assertEqual(ch["introduced"], ch["K"])
        self.assertEqual(ch["H"]+ch["K"]+ch["neither"], 3*r["grid"])
        added = self.pairs["added_by_original_grid_order"]
        self.assertEqual(len(added), r["added"])
        self.assertTrue(self.pairs["matched"])
        self.assertEqual(ch["introduced"]-sum(a["K_over"] for a in added), r["shared"])
        for point in added:
            self.assertTrue(point["paper_changed"])
            self.assertEqual(point["H_over"], 0)
            self.assertLessEqual(point["H_peak"], 2e-6)
            self.assertGreater(point["K_peak"], 2e-6)
            self.assertGreater(point["K_over"], 0)
        for a in "HK":
            peak = [p[a+"_peak"] for p in added]
            self.assertEqual(min(peak), r["new_points"][a]["paper_min"])
            self.assertEqual(max(peak), r["new_points"][a]["paper_max"])

    def test_protections_do_not_supply_missing_denominators(self):
        t = photo.thresholds(self.p)
        self.assertEqual(t, self.p["tests"])
        self.assertEqual(sum(v is True for v in t.values()), 15)
        self.assertEqual(t["retain_black"], "N/A")
        self.assertEqual(self.r["grid_color"]["H_c3_active"], 0)
        for band in ("black", "below_002", "at_least_085"):
            x = self.r["stress"]["full"][band]
            self.assertEqual((x["H"], x["entered"], x["K"]), (0, 0, 0))
            self.assertIsNone(x["means_on_H"]["absolute"])
        self.assertEqual(self.r["stress"]["full"]["at_least_085"]["O"], 5)
        self.assertTrue(self.r["native_crops_verified"])
        self.assertEqual(self.r["panels"], len(self.p["regions"])+3)
        self.assertEqual(self.r["number_of_native_crops"], 3*self.r["panels"])
        for name, original in (("low_texture", "detail"), ("floor", "light"), ("bright", "contrast")):
            local = self.r["stress"]["regions"][name]
            for a in "HKO":
                self.assertEqual(local["metrics"][a]["p99"], self.p["regions"][original][a]["p99"])

    def test_average_benefit_does_not_erase_local_loss(self):
        o = self.p["optical"]
        self.assertEqual(o["h_closer"]+o["k_closer"]+o["tied"], o["changed"])
        self.assertLess(o["full_mae"][1], o["full_mae"][0])
        t = self.r["stress"]["regions"]["low_texture"]["texture"]
        self.assertGreater(t["edges"], 0)
        self.assertAlmostEqual(t["retention"], t["mean_abs_step"]["K"]/t["mean_abs_step"]["H"])
        self.assertGreater(t["retention"], 1)
        toe = self.p["regions"]["toe"]
        self.assertLess(toe["K"]["gradient"]/toe["H"]["gradient"], .16)


if __name__ == "__main__":
    unittest.main()
