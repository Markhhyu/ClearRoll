"""Anonymous RAW-02C receipt consistency. Does not attest to execution."""
import json
import unittest
from pathlib import Path


class Receipt(unittest.TestCase):
    def test_public_evidence(self):
        path = Path(__file__).resolve().parents[4] / "docs/imaging-next/RAW02C.json"
        report = json.loads(path.read_text(encoding="utf8"))
        self.assertEqual(report["campaign_kind"], "quality_only")
        self.assertIs(report["no_ground_truth"], True)
        for k in ("timing_claims_allowed", "ranking_allowed", "product_eligible", "white_gray_matched"):
            self.assertIs(report[k], False)
        self.assertEqual(report["size"], [7028, 4688])
        self.assertEqual(report["target"], [0.10, 0.46, 0.90])
        self.assertEqual(report["tolerance"], 0.03)
        for item in report["batches"].values():
            self.assertGreater(item["processes"], 0)
            self.assertGreater(item["sample_count"], 5 * item["processes"])
            self.assertLess(item["device_peak_mib"], 8188 * 0.78)
            self.assertLess(item["temperature_max"], 85)
            self.assertTrue(0 < item["gap_max"] <= 1)
            self.assertGreater(item["min_memory_mib"], 6144)
            self.assertLessEqual(item["max_end_delta_mib"], 128)
        frames = report["photos"]
        self.assertEqual(report["native_png"], len(frames) * 6)
        for name, frame in frames.items():
            with self.subTest(name=name):
                self.assertEqual(frame["pixels"], 7028 * 4688)
                self.assertTrue(0 <= frame["black"] + frame["clip"] <= frame["pixels"])
                self.assertEqual(len(frame["target_levels"]), 3)
                lo, mid, hi = frame["target_levels"]
                self.assertTrue(0 <= lo <= mid <= hi <= 1)
                if name.startswith("match"):
                    hit = all(abs(x - t) <= 0.03 for x, t in zip((lo, mid, hi), report["target"]))
                    self.assertIs(frame["in_target"], hit)
                r = frame["registration"]
                self.assertGreater(r["zero"], max(0.25, r["alternative"], r["reversed"] + 0.05))
                if name.endswith("pv1"):
                    self.check_counts(frames[name[:-1] + "2"], frame, "endpoints_from_pv2")
                if name.startswith("match"):
                    self.check_counts(frames["none" + name[-3:]], frame, "endpoints_from_neutral")
        self.assertEqual(frames["nonepv1"]["clip"], 1368181)
        self.assertEqual(frames["nonepv2"]["clip"], 0)
        self.assertEqual(frames["matchpv1"]["black"], 0)
        self.assertEqual(frames["matchpv2"]["black"], 213655)

    def check_counts(self, left, right, field):
        for endpoint in ("clip", "black"):
            counts = right[field][endpoint]
            self.assertTrue(all(type(n) is int and n >= 0 for n in counts.values()))
            self.assertEqual(left[endpoint], counts["both"] + counts["reference_only"])
            self.assertEqual(right[endpoint], counts["both"] + counts["candidate_only"])
