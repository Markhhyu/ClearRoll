"""Replay published public bytes, then exercise cutoffs on synthetic controls."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import warnings

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import raw02k_verify as check
import raw02k_photo as photo
import raw02k_shadow as shadow
from raw02k_table import digest, apply, scope
from raw02k_gpu import catalog, fnv64, NAME
from raw02k_device_check import pair_inventory


class ReleasedBytes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e, cls.pool, cls.b, cls.patch = check.published()
        cls.h = cls.e["source"]
        cls.report = json.loads((check.DOCS/"RAW02K-RESULT.json").read_text(encoding="utf8"))

    def test_provenance_and_inverse(self):
        self.assertEqual(digest(self.b), check.DIGEST)
        self.assertEqual(apply(self.b, self.patch, check.DIGEST, self.pool, reverse=True), self.h)
        self.assertEqual(len(check.controls(self.e, self.pool, self.b, self.patch)), 8)
        with self.assertRaises(ValueError):
            apply(self.h, self.patch, check.DIGEST, self.pool[:5])

    def test_frozen_budget(self):
        check.check_receipt(self.report["solve"], self.pool)
        for key, bad in (("calls", 65), ("seconds", 1800.01), ("candidates", 2),
                         ("source", check.DIGEST), ("pins", {}), ("trace", ""), ("pool", "")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check.check_receipt(dict(self.report["solve"], **{key: bad}), self.pool)

    def test_gpu_catalog_and_cold_controls(self):
        original = (scope.d.SOURCE.parent/"index.json").read_bytes()
        result = catalog(original, self.b)
        pin = fnv64(self.b).encode()
        self.assertEqual(result.replace(pin, scope.d.IDENTITY["catalog_pin"].encode()), original)
        self.assertEqual(result.count(NAME.encode()), 1)
        self.assertEqual(len(pair_inventory()), 36)
        self.assertIn(("AkU", "RkU"), pair_inventory())
        with self.assertRaises(ValueError):
            catalog(original, self.h)
        with self.assertRaises(ValueError):
            catalog(original+original, self.b)

    def test_replay_signed_candidate(self):
        current = check.recheck()
        self.assertEqual(current["errors"], [])
        for field in ("changed", "cells", "conflict_corners", "G3", "rejected_controls", "faces", "other_cells"):
            self.assertEqual(current[field], self.report[field])
        self.assertEqual(current["changed"], 97)
        self.assertEqual(current["local"]["prior_i_89"]["violations"], 0)
        self.assertEqual(current["local"]["violations"], 0)
        self.assertEqual(current["G3"], dict(n=8465, violations=0, trajectory_n=24576,
                                            trajectory_violations=0))
        self.assertLess(current["color"]["baseline_bound"]["total"], 3.)
        self.assertTrue(current["color"]["baseline_bound"]["excludes_high"])
        self.assertTrue(current["color"]["candidate_bound"]["excludes_high"])
        self.assertEqual(current["color"]["unique"]["n"], 99350)
        self.assertEqual(current["color"]["unique"]["to_c3"], 0)
        self.assertEqual(current["color"]["unique"]["c3"], {"n": 0, "status": "N/A"})
        # Reduction to a tiny *negative* second increment is not positivity.
        first, second = current["local"]["pair_887"]
        self.assertGreater(first["new"], 0.)
        self.assertTrue(-5e-6 <= second["new"] < 0.)
        p = current["precision"]
        for field in ("prior_core_q_fail", "prior_extra_q_fail", "prior_paper_strict_fail"):
            self.assertEqual(p[field], self.report["precision"][field])
        local = p["local_replay"]
        self.assertEqual(local["new_strict"], [])
        self.assertFalse(p["gpu_measured"])
        # Keep drift visible in captured CI logs even when H and K agree.
        if local["q_drift"] or local["strict_drift"]:
            warnings.warn(
                f"RAW-02K native vs recorded replay differs. Local q core {local['core_q_fail']}, "
                f"extra {local['extra_q_fail']}, strict {local['paper_strict_fail']}. "
                f"Changed q counts {local['q_drift']}, strict blocks {local['strict_drift']}. "
                "No new device measurement.", stacklevel=2)
        self.assertAlmostEqual(current["gray"]["rmse"]["new"],
                               self.report["gray"]["rmse"]["new"], delta=1.e-8)

    def test_published_pair_with_log_rounded_from_double(self):
        # Exercise a different FP32 rounding path. No particular backend or
        # number of changes relative to the capture machine is assumed.
        log = np.log

        def rounded(x):
            return log(x.astype(np.float64)).astype(x.dtype)

        e = self.e
        volume = scope.d.volume(self.b)
        with patch.object(np, "log", rounded):
            rows, _ = scope.d.patch_report(e["grids"], e["constants"], e["old"], volume)
            issues = []
            p, _ = check.score._precision(e, volume, rows, issues)
        self.assertEqual(issues, [])
        local = p["local_replay"]
        self.assertEqual(local["new_strict"], [])
        self.assertEqual(local["extra_q_fail"], sum(r["q_failed"] for r in rows if not r["core"]))
        self.assertEqual(p["prior_extra_q_fail"], 65)
        self.assertEqual(p["prior_core_q_fail"], {"l/gray_-8": 7})


class PublishedMeasurements(unittest.TestCase):
    """Check the consistency of aggregates. This does not recreate a GPU or RAW capture."""

    def test_device_measurements_and_controls(self):
        data = json.loads((check.DOCS/"RAW02K-GPU.json").read_text(encoding="utf8"))
        self.assertEqual(data["errors"], [])
        ids, stats = data["identity"], data["batch"]
        self.assertEqual(ids["A"], ids["R"])
        self.assertEqual(ids["A"]["file_sha256"], check.t.SOURCE)
        self.assertEqual(ids["K"]["file_sha256"], check.DIGEST)
        self.assertNotEqual(ids["A"]["device_sha256"], ids["K"]["device_sha256"])
        for arm in ids.values():
            self.assertEqual(arm["bytes_uploaded"], 65**3*4*4)
        self.assertEqual(stats["health"], dict(count=36, loss=0, event4101=0))
        self.assertEqual((stats["exact_pairs"], stats["processes"], stats["requests"],
                          stats["view_export_channel_differences"]), (len(pair_inventory()), 36, 180, 0))
        self.assertNotIn("device", stats)
        self.assertEqual(stats["distinct_devices"], 1)
        self.assertGreaterEqual(stats["idle_samples"], 60)
        self.assertGreaterEqual(stats["min_drain"], 4)
        self.assertEqual(data["points"], dict(core=1920, extra=2052))
        self.assertEqual(data["protected"], 3000)
        self.assertEqual(data["q_failures"], dict(core=7, extra=65))
        self.assertEqual(data["strict"]["A_core"], scope.d.IDENTITY["strict_paper_exceptions"])
        self.assertEqual(data["strict"]["K_core"], ["l/gray_-8"])
        self.assertEqual((data["strict"]["A_extra"], data["strict"]["K_extra"]), ([], []))
        for part in ("core", "extra"):
            self.assertLessEqual(set(data["strict"]["K_"+part]), set(data["strict"]["A_"+part]))
        self.assertLessEqual(data["maxima"]["paper"], 1.e-5)
        self.assertLessEqual(data["maxima"]["xyz"], 1.e-6)
        self.assertEqual(data["surface"]["u"], dict(pixels=0, max_codes=0))
        for mode in "rkl":
            self.assertGreater(data["surface"][mode]["pixels"], 0)
        self.assertEqual(len(data["blocks"]), 15)
        failures = []
        actual = check.score.prior.check_gray(data["blocks"], failures)
        self.assertEqual(failures, [])
        self.assertEqual(actual["exposures"], data["gray"]["exposures"])
        for key in ("old", "new"):
            self.assertAlmostEqual(actual["rmse"][key], data["gray"]["rmse"][key], delta=1.e-13)
        for curve in actual["exposures"].values():
            self.assertLess(curve["old_step"], 0)
            self.assertGreater(curve["new_step"], 0)

    def test_precision_preserves_reported_strict_failure(self):
        reports = json.loads((check.DOCS/"RAW02K-PHOTO.json").read_text(encoding="utf8"))
        data = json.loads((check.DOCS/"RAW02K-PRECISION.json").read_text(encoding="utf8"))
        self.assertEqual(reports.keys(), data.keys())
        for tag, n_new in (("S01", 0), ("S09", 2), ("S07", 1)):
            row = data[tag]
            capture = reports[tag]["stages"]
            self.assertEqual(row["grid"], capture["n"])
            self.assertEqual(row["H"], row["cleared"] + row["shared"])
            self.assertEqual(row["K"], row["added"] + row["shared"])
            self.assertEqual(row["added"], n_new)
            self.assertIs(row["no_new"], n_new == 0)
            for name in "HK":
                self.assertEqual(row["hard_"+name], 0)
                self.assertEqual(row["peak_"+name], capture[name+"_paper_cpu_max"])
            if n_new:
                h, k = [row["new_points"][a] for a in "HK"]
                self.assertLessEqual(h["paper_max"], 2.e-6)
                self.assertGreater(k["paper_min"], 2.e-6)
                self.assertLessEqual(k["paper_max"], 1.e-5)
                self.assertLessEqual(k["xyz"], 1.e-6)
                self.assertEqual(k["at_cpu_positive"]["n"], n_new)
            else:
                self.assertIsNone(row["new_points"])

    def test_native_reports(self):
        reports = json.loads((check.DOCS/"RAW02K-PHOTO.json").read_text(encoding="utf8"))
        extra = json.loads((check.DOCS/"RAW02K-SHADOW.json").read_text(encoding="utf8"))
        self.assertEqual(set(reports), {"S01", "S09", "S07"})
        self.assertEqual(reports.keys(), extra.keys())
        for key, row in reports.items():
            with self.subTest(key=key):
                self.assertEqual(row["failed"], [])
                self.assertEqual(row["unresolved"], [])
                self.assertEqual(photo.thresholds(row), row["tests"])
                na = {"retain_black", "warm_delta"} if key == "S09" else {"retain_black"}
                self.assertEqual({k for k, v in row["tests"].items() if v is not True}, na)
                self.assertTrue(all(row["tests"][k] == "N/A" for k in na))
                self.assertEqual(set(row["regions"]), set(photo.NAMES))
                self.assertEqual(row["native_crops"], 3*len(photo.NAMES))
                for arm in "HKO":
                    self.assertEqual(row[arm]["pixels"], np.prod(row["dimensions"]))
                c = row["capture"]
                self.assertEqual((c["identity_pairs"], c["processes"], c["requests"]), (3, 6, 30))
                self.assertTrue(all(c[k] is True for k in ("probe_control_exact", "repeated_exact",
                                    "icc_match", "resource_checks", "orientation_verified")))
                self.assertEqual((c["preview_export_channel_diff"], c["device_events"], c["pending"]),
                                 (0, 0, 0))
                self.assertFalse(c["timing_claims_allowed"])
                self.assertGreaterEqual(c["idle"], 60)
                self.assertLessEqual(c["gap"], 1.)
                grid, optical = row["stages"], row["optical"]
                self.assertTrue(grid["same_negative"])
                self.assertEqual(grid["negative_unpaired"], 0)
                self.assertGreater(grid["paper_changed"], 0)
                self.assertEqual(optical["changed"], row["K"]["changed"])
                self.assertEqual(optical["changed"], sum(optical[k] for k in ("tied", "k_closer", "h_closer")))
                # The common unmodified contribution must cancel between the two full-frame sums.
                change_fraction = optical["changed"]/row["H"]["pixels"]
                full_h, full_k = optical["full_mae"]
                changed_h, changed_k = optical["changed_mae"]
                self.assertAlmostEqual(full_h-full_k, (changed_h-changed_k)*change_fraction, delta=1.e-12)
                d50 = extra[key]["d50"]
                self.assertEqual((d50["grid"], d50["active"]), (grid["n"], grid["paper_changed"]))
                self.assertGreater(d50["H_c3"], 0)
                self.assertEqual((d50["H_c3_active"], d50["cross_to_c3"]), (0, 0))
                for tag in ("toe", "detail"):
                    info = extra[key]["steps"][tag]
                    self.assertEqual(info["steps"], photo.SIDE*(photo.SIDE-1))
                    self.assertLessEqual(info["weaker_closer"]+info["weaker_further"], info["weaker"])
                    self.assertLessEqual(info["weaker"], info["changed"])
                    self.assertLessEqual(info["changed"], info["steps"])


class NativeDiagnostics(unittest.TestCase):
    def test_strict_threshold_is_paired_even_if_total_declines(self):
        a = np.array([3.e-6, 4.e-6, 2.e-6, 1.1e-5])
        b = np.array([0., 0., np.nextafter(2.e-6, 1.), 1.e-5])
        mask, item = shadow.strict_positions(a, b)
        self.assertEqual(mask.tolist(), [False, False, True, False])
        self.assertFalse(item["no_new"])
        self.assertEqual((item["H"], item["K"], item["shared"], item["cleared"]), (3, 2, 1, 2))
        self.assertEqual((item["hard_H"], item["hard_K"]), (1, 0))
        for bad in (a[:-1], -a, a*np.nan):
            with self.assertRaises(ValueError):
                shadow.strict_positions(bad, b)

    def test_additional_diagnostics_keep_sign_and_activation(self):
        a, b = [np.repeat(np.array([[[0], [x]]], np.uint16), 3, axis=-1) for x in (100, 50)]
        self.assertEqual(shadow.horizontal(a, b, b)["weaker_closer"], 1)
        self.assertEqual(shadow.horizontal(a, b[:, ::-1], a)["weaker_further"], 1)
        with self.assertRaises(ValueError):
            shadow.horizontal(a, b, a[:, :1])
        h = np.array([[.96422, 1., .82521], [.12, .32, .34]])
        k = h.copy()
        k[0, 0] += .003
        none = shadow.grid_color(h, h, h, h)
        self.assertIsNone(none["min_ratio"])
        color = shadow.grid_color(h, k, h, k)
        self.assertEqual((color["active"], color["H_c3"], color["H_c3_active"]), (1, 1, 0))
        with self.assertRaises(ValueError):
            shadow.grid_color(h, k, h, h)

    def test_edge_across_strip_and_threshold(self):
        a = np.zeros((384, 5, 3), np.uint16)
        a[192:] = 2000
        self.assertEqual(photo.edge_pairs(a, a), dict(eligible=5, reversed=0))
        self.assertEqual(photo.edge_pairs(a, a[::-1]), dict(eligible=5, reversed=5))
        self.assertEqual(photo.edge_pairs(a, a[::-1]//2), dict(eligible=5, reversed=0))

    def test_pixel_and_channel_new_endpoints(self):
        a = np.array([[[1, 2, 3], [0, 0, 0], [65535, 1, 1]]], np.uint16)
        b = np.array([[[0, 0, 0], [5, 1, 3], [65535, 65535, 1]]], np.uint16)
        r = photo.full(a, b)
        self.assertEqual((r["new_black"], r["lifted"], r["new_channel_top"]), (1, 1, 1))
        self.assertEqual(r["changed"], 3)
        self.assertEqual(photo.warm(a, b)["new_channel_endpoints"], 4)

    def test_optical_tie_and_selection(self):
        # Scale by two so the last pixel is exactly tied on every BLAS implementation.
        h = np.repeat(np.array([[[0], [20], [60], [0]]], np.uint16), 3, axis=-1)
        k = np.repeat(np.array([[[0], [30], [50], [2]]], np.uint16), 3, axis=-1)
        o = np.repeat(np.array([[[10], [20], [50], [1]]], np.uint16), 3, axis=-1)
        report = photo.optical_deltas(dict(H=h, K=k, O=o))
        self.assertEqual((report["changed"], report["h_closer"], report["k_closer"],
                          report["tied"]), (3, 1, 1, 1))
        self.assertEqual(report["darker"], 1)
        self.assertIsNone(photo.optical_deltas(dict(H=h, K=h, O=o))["changed_mae"])

    def test_disjoint_native_windows(self):
        a = np.zeros((1536, 1536, 3), np.uint16)
        a[1024:, 1024:, 1] = 65535
        boxes = photo.select(a)
        self.assertEqual(set(boxes), set(photo.NAMES))
        self.assertEqual(len({b[:2] for b in boxes.values()}), 7)
        for entry in boxes.values():
            self.assertEqual(photo.crop(a, entry).shape, (512, 512, 3))
        with self.assertRaises(ValueError):
            photo.crop(a, [1025, 0, 512, 0.])
        with self.assertRaises(ValueError):
            photo.select(a[:512])

    def test_vetoes_cannot_cancel(self):
        region = dict(gradient=1., residual=1., black=0, p99=.8)
        paint = dict(old=dict(chroma=.02), new=dict(chroma=.02), hue=3., delta_ab=.006,
                     delta_e=.02, new_channel_endpoints=0)
        r = {name: dict(H=dict(region), K=dict(region), colors=copy.deepcopy(paint)) for name in photo.NAMES}
        record = dict(H=dict(iqr=.3, p50=.4), K=dict(iqr=.3, p50=.4, new_black=0, new_channel_top=0,
                                                    old_black=2, kept=1, lift_p95=.002, changed=1),
                      regions=r, edges=dict(eligible=1, reversed=0))
        self.assertTrue(all(v is True for v in photo.thresholds(record).values()))
        record["K"].update(new_black=1, new_channel_top=1, lift_p95=.00201, iqr=.28, changed=0)
        r["detail"]["K"]["gradient"] = .949
        r["warm"]["colors"]["hue"] = None
        r["color"]["colors"]["delta_e"] = .02001
        r["dark"]["H"]["residual"] = 0.
        record["edges"]["reversed"] = 1
        tests = photo.thresholds(record)
        for key in ("no_new_black", "no_new_clip", "retain_black", "iqr", "texture", "color_delta", "edges"):
            self.assertIs(tests[key], False)
        for key in ("warm_hue", "residual", "effect_coverage"):
            self.assertEqual(tests[key], "unknown")


if __name__ == "__main__":
    unittest.main()
