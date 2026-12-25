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
        self.assertEqual(report["external"], {k: "DEFERRED_EXTERNAL" for k in (
            "capture_one", "lightroom_classic", "dxo_photolab")})
        self.assertEqual(set(report["prohibited_claims"]), {
            "quality_superiority", "external_ranking", "full_replacement",
            "B5_signoff", "performance_claim",
        })
        self.assertIs(report["separate_film_section"], True)
        self.assertEqual(report["film_section"], ["filmpv1", "filmpv2"])
        stage = report["stage_replication"]
        self.assertEqual(set(stage["plain_control_arms"]), {
            "1", "2", "1tune", "2tune", "2tuneflat", "1head", "2head", "2tunehead",
        })
        self.assertEqual(set(stage["arms"]), set(stage["plain_control_arms"]) | {
            "1on", "2mal", "2malmatrix", "2maloff", "2matrix", "2off",
        })
        for key in ("all_arms_full_synthetic", "all_arms_repeated", "disabled_rcd_bits_zero"):
            self.assertIs(stage[key], True)
        self.assertEqual(set(report["batches"]), set(
            "sm02 sp03 fu06 ar06 st06 ft06 at06 sd07 md07 fd08 ad08 sf08 mf08 ff08 af08 "
            "ts01 tm01 tf01 ta01 ts02 tf02 ta02 ts03 tf03 ta03 ta04 s21 m21 f25 f23 f24 a21 a22 a24".split()
        ))
        for label, count in (("s21", 36), ("m21", 4), ("f25", 15), ("f23", 12), ("f24", 9),
                             ("a21", 10), ("a22", 6), ("a24", 6)):
            self.assertEqual(report["batches"][label]["processes"], count)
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
        self.assertEqual(set(frames), {m + v for m in ("none", "match", "default", "film")
                                       for v in ("pv1", "pv2")})
        self.assertEqual(frames["nonepv1"]["preview_vs_export"]["l1"], 7047787877)
        self.assertEqual(frames["filmpv1"]["preview_vs_export"]["l1"], 33426597952)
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
                p = frame["preview_vs_export"]
                self.assertEqual(p["proof_peak"], 0)
                self.assertTrue(0 <= p["over"] <= frame["pixels"])
                self.assertTrue(0 <= p["peak"] <= 65535)
                self.assertTrue(514 * p["over"] <= p["l1"] <= 3 * frame["pixels"] * p["peak"])
                if name.endswith("pv2"):
                    self.assertEqual((p["l1"], p["over"], p["peak"]), (0, 0, 0))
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
